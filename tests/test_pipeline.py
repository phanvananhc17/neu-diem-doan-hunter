"""End-to-end integration tests for DiemDoanHunterPipeline."""

from datetime import datetime
from unittest.mock import MagicMock

from neu_hunter.config import AppSettings, PrefilterConfig, SourcesConfig
from neu_hunter.models import EventAnalysis, RawItem
from neu_hunter.pipeline import DiemDoanHunterPipeline
from neu_hunter.storage.state_store import SeenStateStore
from neu_hunter.utils.text import VN_TZ


def _make_mock_pipeline(tmp_path, fb_items, web_items, analyses_by_url, notifier=None):
    settings = AppSettings(
        apify_api_token="apify_tok",
        gemini_api_key="gemini_key",
        gmail_user="me@gmail.com",
        gmail_app_password="abcd efgh ijkl mnop",
        state_path=str(tmp_path / "seen_events.json"),
        max_item_age_days=14,
    )
    sources = SourcesConfig(
        prefilter=PrefilterConfig(
            enabled=True,
            positive_keywords=["diem doan", "hoi thao", "talkshow"],
            negative_title_prefixes=["nhin lai"],
        )
    )

    apify = MagicMock()
    apify.collect_fanpages.return_value = fb_items
    apify.collect_keyword_search.return_value = []

    web = MagicMock()
    web.collect_all.return_value = (web_items, [])

    ai_filter = MagicMock()
    ai_filter.analyze.side_effect = lambda item, reference_time=None: (
        analyses_by_url[item.url],
        analyses_by_url[item.url].registration_url,
    )
    ai_filter.should_notify.side_effect = lambda a: a.is_neu_diem_doan_event and a.confidence >= 0.65

    state = SeenStateStore(path=tmp_path / "seen_events.json")
    gmail = notifier or MagicMock()

    return (
        DiemDoanHunterPipeline(
            settings=settings,
            sources=sources,
            apify_collector=apify,
            web_collector=web,
            ai_filter=ai_filter,
            state_store=state,
            notifier=gmail,
        ),
        gmail,
        state,
    )


def test_pipeline_deduplicates_cross_source_event_and_sends_once(tmp_path):
    now = datetime(2026, 12, 4, 14, 0, tzinfo=VN_TZ)
    shared_form = "https://forms.gle/SharedNEUForm2026"

    fb_item = RawItem(
        source_type="facebook_page",
        source_name="Đoàn Thanh niên NEU",
        url="https://www.facebook.com/YouthNEU/posts/777",
        title="Talkshow Khởi nghiệp NEU (+5 điểm Đoàn)",
        content=f"Đăng ký ngay: {shared_form}",
        published_at=now,
        extracted_links=[shared_form],
        priority="high",
    )
    web_repost = RawItem(
        source_type="neu_web",
        source_name="Khoa CNTT NEU",
        url="https://fit.neu.edu.vn/post/talkshow-khoi-nghiep-neu",
        title="Talkshow Khởi nghiệp NEU - Mở đơn đăng ký (+5 điểm Đoàn)",
        content=f"Form đăng ký chung: {shared_form}",
        published_at=now,
        extracted_links=[shared_form],
        priority="normal",
    )

    analysis = EventAnalysis(
        is_neu_diem_doan_event=True,
        diem_doan_status="confirmed",
        confidence=0.96,
        event_title="Talkshow Khởi nghiệp NEU 2026",
        points_info="+5 điểm Đoàn",
        registration_url=shared_form,
        summary="Talkshow dành cho sinh viên NEU có cộng điểm Đoàn.",
    )

    pipeline, gmail, _ = _make_mock_pipeline(
        tmp_path,
        fb_items=[fb_item],
        web_items=[web_repost],
        analyses_by_url={fb_item.url: analysis, web_repost.url: analysis},
    )

    preview_file = tmp_path / "preview.html"
    events, stats = pipeline.run(dry_run=False, preview_html_path=preview_file, reference_time=now)

    assert len(events) == 1
    assert stats.deduped_events == 1
    assert stats.notified_events == 1
    assert preview_file.exists()
    gmail.send_events.assert_called_once()

    # Second run 3.5 hours later should skip everything already seen and NOT send another email
    gmail.send_events.reset_mock()
    events2, stats2 = pipeline.run(dry_run=False, reference_time=now)
    assert events2 == []
    assert stats2.skipped_already_seen == 2
    gmail.send_events.assert_not_called()


def test_pipeline_does_not_mark_events_notified_if_gmail_fails(tmp_path):
    now = datetime(2026, 12, 4, 14, 0, tzinfo=VN_TZ)
    item = RawItem(
        source_type="facebook_page",
        source_name="NEU Youth",
        url="https://www.facebook.com/YouthNEU/posts/888",
        title="Hội thảo Điểm Đoàn NEU",
        content="Đăng ký ngay tại https://forms.gle/RetryMe",
        published_at=now,
        extracted_links=["https://forms.gle/RetryMe"],
    )
    analysis = EventAnalysis(
        is_neu_diem_doan_event=True,
        diem_doan_status="confirmed",
        confidence=0.95,
        event_title="Hội thảo Điểm Đoàn NEU",
        registration_url="https://forms.gle/RetryMe",
    )

    failing_gmail = MagicMock()
    failing_gmail.send_events.side_effect = RuntimeError("SMTP network error")

    pipeline, _, _ = _make_mock_pipeline(
        tmp_path,
        fb_items=[item],
        web_items=[],
        analyses_by_url={item.url: analysis},
        notifier=failing_gmail,
    )

    events, stats = pipeline.run(dry_run=False, reference_time=now)
    assert len(events) == 1
    assert stats.notified_events == 0
    assert any("Lỗi gửi Gmail" in e for e in stats.errors)

    # Confirm the event was NOT marked seen so next scheduled run retries delivery
    reloaded = SeenStateStore(path=tmp_path / "seen_events.json")
    reloaded.load()
    assert reloaded.is_item_seen(item) is False
    assert reloaded.is_event_seen(events[0].event_key) is False
