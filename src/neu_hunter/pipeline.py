"""End-to-end hunting pipeline: collect -> dedup -> prefilter -> AI -> notify -> persist."""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from pathlib import Path

from neu_hunter.ai.gemini_filter import GeminiEventFilter
from neu_hunter.autofill.form_filler import EventAutoRegistrar
from neu_hunter.autofill.profile import StudentProfile
from neu_hunter.collectors.apify_facebook import ApifyFacebookCollector
from neu_hunter.collectors.neu_web import NeuWebCollector
from neu_hunter.config import AppSettings, SourcesConfig
from neu_hunter.filters.prefilter import EventPrefilter
from neu_hunter.models import DiscoveredEvent, RawItem, RunStats
from neu_hunter.notifier.github_issue_notifier import GitHubIssueNotifier
from neu_hunter.notifier.gmail_notifier import GmailNotifier, render_html_email
from neu_hunter.storage.state_store import SeenStateStore, make_event_fingerprint, make_item_url_key
from neu_hunter.utils.links import verify_live_form_url
from neu_hunter.utils.text import now_vn

logger = logging.getLogger(__name__)


class DiemDoanHunterPipeline:
    """Coordinates all collectors, filters, AI analysis, auto-registration, alerts, and state."""

    def __init__(
        self,
        settings: AppSettings,
        sources: SourcesConfig,
        apify_collector: ApifyFacebookCollector | None = None,
        web_collector: NeuWebCollector | None = None,
        ai_filter: GeminiEventFilter | None = None,
        state_store: SeenStateStore | None = None,
        notifier: GmailNotifier | None = None,
        github_notifier: GitHubIssueNotifier | None = None,
        auto_registrar: EventAutoRegistrar | None = None,
    ) -> None:
        self.settings = settings
        self.sources = sources
        self.prefilter = EventPrefilter(sources.prefilter)

        self.apify_collector = apify_collector or ApifyFacebookCollector(
            api_token=settings.apify_api_token,
            config=sources.apify,
        )
        self.web_collector = web_collector or NeuWebCollector(config=sources.web_sources)
        self.ai_filter = ai_filter or GeminiEventFilter(
            api_key=settings.gemini_api_key,
            model=settings.gemini_model,
            min_confidence=settings.min_confidence,
            include_likely=settings.include_likely_events,
            github_token=settings.github_token,
            github_model=settings.github_models_model,
        )
        self.state_store = state_store or SeenStateStore(
            path=settings.state_path,
            retention_days=settings.state_retention_days,
        )
        self._custom_notifier_provided = notifier is not None
        self.notifier = notifier or GmailNotifier(
            gmail_user=settings.gmail_user,
            gmail_app_password=settings.gmail_app_password,
            recipients=settings.recipient_list(),
        )
        self.github_notifier = github_notifier or GitHubIssueNotifier(
            github_token=settings.github_token,
            repository=settings.github_repository,
            owner_login=settings.github_repository_owner,
        )
        student_profile = None
        if settings.student_profile_json.strip():
            try:
                student_profile = StudentProfile.from_json_secret(settings.student_profile_json)
            except Exception as exc:
                logger.error("Không thể đọc STUDENT_PROFILE_JSON: %s", exc)
        self.auto_registrar = auto_registrar or EventAutoRegistrar(
            profile=student_profile,
            enabled=settings.auto_register_enabled,
        )

    def run(
        self,
        dry_run: bool = False,
        skip_facebook: bool = False,
        skip_web: bool = False,
        preview_html_path: str | Path | None = None,
        reference_time: datetime | None = None,
    ) -> tuple[list[DiscoveredEvent], RunStats]:
        """Execute a complete scan cycle and return (notified_or_discovered_events, stats)."""
        run_time = reference_time or now_vn()
        stats = RunStats()
        self.state_store.load()
        seen_urls = self.state_store.all_seen_urls()

        raw_items: list[RawItem] = []

        # 1. Collect from Facebook via Apify (Fanpages + Keyword Search)
        if not skip_facebook and self.sources.apify.enabled:
            try:
                page_items = self.apify_collector.collect_fanpages()
                stats.facebook_pages_fetched = len(page_items)
                raw_items.extend(page_items)
            except Exception as exc:
                msg = f"Lỗi Apify Fanpage Scraper: {exc}"
                logger.error(msg)
                stats.errors.append(msg)

            try:
                search_items = self.apify_collector.collect_keyword_search()
                stats.facebook_search_fetched = len(search_items)
                raw_items.extend(search_items)
            except Exception as exc:
                msg = f"Lỗi Apify Facebook Search Scraper: {exc}"
                logger.error(msg)
                stats.errors.append(msg)

        # 2. Collect from NEU RSS feeds & Faculty/Institute websites
        if not skip_web and self.sources.web_sources.enabled:
            try:
                web_items, web_errors = self.web_collector.collect_all(
                    seen_urls=seen_urls,
                    detail_prefilter_fn=self.prefilter.is_candidate,
                )
                stats.web_fetched = len(web_items)
                stats.errors.extend(web_errors)
                raw_items.extend(web_items)
            except Exception as exc:
                msg = f"Lỗi bộ thu thập Website/RSS NEU: {exc}"
                logger.error(msg)
                stats.errors.append(msg)

        logger.info(
            "Tổng thu thập: %d bài (FB Pages=%d, FB Search=%d, Web/RSS NEU=%d)",
            len(raw_items),
            stats.facebook_pages_fetched,
            stats.facebook_search_fetched,
            stats.web_fetched,
        )

        # 3. Filter unseen, fresh, prefilter-matching candidates
        age_cutoff = run_time - timedelta(days=self.settings.max_item_age_days)
        candidates: list[RawItem] = []
        rejected_to_mark: list[tuple[RawItem, str]] = []
        batch_seen_urls: set[str] = set()

        for item in raw_items:
            if self.state_store.is_item_seen(item):
                stats.skipped_already_seen += 1
                continue

            url_key = make_item_url_key(item)
            if url_key in batch_seen_urls:
                stats.skipped_already_seen += 1
                continue
            batch_seen_urls.add(url_key)

            if item.published_at and item.published_at < age_cutoff:
                stats.skipped_too_old += 1
                rejected_to_mark.append((item, "too_old"))
                continue

            if not self.prefilter.is_candidate(item):
                stats.skipped_prefilter += 1
                rejected_to_mark.append((item, "prefilter_skipped"))
                continue

            candidates.append(item)

        logger.info(
            "Sau lọc sơ bộ: %d ứng viên gửi tới AI (đã thấy=%d, quá cũ=%d, loại sơ bộ=%d)",
            len(candidates),
            stats.skipped_already_seen,
            stats.skipped_too_old,
            stats.skipped_prefilter,
        )

        # 4. Classify & extract structured info with Gemini AI / GitHub Models
        discovered: list[DiscoveredEvent] = []
        accepted_items_to_mark: list[RawItem] = []
        batch_event_keys: set[str] = set()

        for item in candidates:
            stats.sent_to_gemini += 1
            try:
                analysis, validated_reg_url = self.ai_filter.analyze(item, reference_time=run_time)
            except Exception as exc:
                msg = f"Lỗi AI phân tích '{item.title[:60]}' ({item.url}): {exc}"
                logger.error(msg)
                stats.errors.append(msg)
                continue

            if not self.ai_filter.should_notify(analysis):
                logger.debug(
                    "AI loại bỏ '%s' (status=%s, conf=%.2f, reason=%s)",
                    item.title[:60],
                    analysis.diem_doan_status,
                    analysis.confidence,
                    analysis.reason,
                )
                rejected_to_mark.append((item, "ai_rejected"))
                continue

            stats.gemini_accepted += 1
            if validated_reg_url and not dry_run:
                validated_reg_url = verify_live_form_url(validated_reg_url)
                analysis.registration_url = validated_reg_url

            event_key = make_event_fingerprint(
                event_title=analysis.event_title,
                registration_url=validated_reg_url,
                event_time=analysis.event_time,
            )

            if self.state_store.is_event_seen(event_key) or event_key in batch_event_keys:
                stats.deduped_events += 1
                rejected_to_mark.append((item, "duplicate_event"))
                continue

            batch_event_keys.add(event_key)
            accepted_items_to_mark.append(item)
            discovered.append(
                DiscoveredEvent(
                    event_key=event_key,
                    item=item,
                    analysis=analysis,
                    registration_url=validated_reg_url,
                    discovered_at=run_time,
                )
            )

        # 4b. Auto-register for events with Điểm Đoàn and ZERO penalty points
        if discovered and self.auto_registrar.is_ready():
            for ev in discovered:
                reg_res = self.auto_registrar.try_register(ev, dry_run=dry_run)
                ev.auto_reg_status = reg_res.status
                ev.auto_reg_reason = reg_res.reason
                ev.auto_reg_fields = reg_res.submitted_fields
                if reg_res.status == "registered":
                    stats.auto_registered_events += 1
                elif reg_res.status == "blocked_penalty":
                    stats.blocked_penalty_events += 1

        discovered.sort(
            key=lambda e: (
                0 if e.auto_reg_status == "registered" else 1,
                0 if e.analysis.diem_doan_status == "confirmed" else 1,
                0 if e.registration_url else 1,
                -e.analysis.confidence,
            )
        )

        if preview_html_path and discovered:
            out_path = Path(preview_html_path)
            out_path.parent.mkdir(parents=True, exist_ok=True)
            out_path.write_text(render_html_email(discovered, run_time=run_time), encoding="utf-8")
            logger.info("Đã lưu bản xem trước email HTML tại: %s", out_path)

        # 5. Send notification: Gmail SMTP primary, GitHub Issue (@owner -> GitHub email) zero-secret fallback
        notification_succeeded = True
        if discovered and not dry_run:
            use_gmail = self._custom_notifier_provided or self.settings.has_gmail_credentials()
            if use_gmail:
                try:
                    self.notifier.send_events(discovered, run_time=run_time)
                    stats.notified_events = len(discovered)
                except Exception as exc:
                    notification_succeeded = False
                    msg = f"Lỗi gửi Gmail thông báo: {exc}"
                    logger.error(msg)
                    stats.errors.append(msg)
            elif self.settings.enable_github_issue_fallback and self.github_notifier.is_configured():
                try:
                    self.github_notifier.send_events(discovered, run_time=run_time)
                    stats.notified_events = len(discovered)
                except Exception as exc:
                    notification_succeeded = False
                    msg = f"Lỗi gửi thông báo qua GitHub Issue: {exc}"
                    logger.error(msg)
                    stats.errors.append(msg)
            else:
                notification_succeeded = False
                msg = "Chưa cấu hình Gmail hoặc GITHUB_TOKEN — tạm giữ sự kiện để gửi ở lượt sau."
                logger.warning(msg)
                stats.errors.append(msg)

        # 6. Persist deduplication state (never mark accepted events as seen if notification failed)
        if not dry_run:
            for item, reason_status in rejected_to_mark:
                self.state_store.mark_item_seen(item, status=reason_status, timestamp=run_time)

            if notification_succeeded:
                for item in accepted_items_to_mark:
                    self.state_store.mark_item_seen(item, status="notified", timestamp=run_time)
                for event in discovered:
                    self.state_store.mark_event_notified(event, timestamp=run_time)

            # 7. Check Gmail Inbox for confirmation emails of registered events -> push to Google Calendar
            try:
                from neu_hunter.calendar_sync import GmailCalendarConfirmationSync

                cal_sync = GmailCalendarConfirmationSync(
                    gmail_user=self.settings.gmail_user,
                    gmail_app_password=self.settings.gmail_app_password,
                )
                synced_count = cal_sync.sync_confirmed_events(self.state_store.seen_events)
                if synced_count:
                    logger.info("Đã đồng bộ %d sự kiện có mail xác nhận vào Google Calendar!", synced_count)
            except Exception as exc:
                logger.warning("Bỏ qua bước đồng bộ Google Calendar: %s", exc)

            self.state_store.save(reference_time=run_time)
            logger.info("Đã cập nhật trạng thái chống trùng tại %s", self.state_store.path)

        return discovered, stats
