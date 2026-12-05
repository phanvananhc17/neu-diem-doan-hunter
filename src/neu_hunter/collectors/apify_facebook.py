"""Facebook Fanpage & Keyword Search collectors powered by Apify REST API v2."""

from __future__ import annotations

import logging
import time
from typing import Any

import httpx

from neu_hunter.config import ApifyConfig, FacebookPageTarget
from neu_hunter.models import PriorityLevel, RawItem
from neu_hunter.utils.links import clean_extracted_url, extract_urls_from_text, normalize_url
from neu_hunter.utils.text import clean_whitespace, parse_flexible_datetime

logger = logging.getLogger(__name__)

APIFY_API_BASE = "https://api.apify.com/v2"
TERMINAL_RUN_STATUSES = {"SUCCEEDED", "FAILED", "ABORTED", "TIMED-OUT"}


def normalize_actor_id(actor_id: str) -> str:
    """Convert Apify actor ID format 'username/actor-name' to REST path 'username~actor-name'."""
    return actor_id.strip().replace("/", "~")


class ApifyFacebookCollector:
    """Runs Apify Facebook Page Posts and Keyword Search actors and normalizes dataset items."""

    def __init__(
        self,
        api_token: str,
        config: ApifyConfig,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.api_token = api_token.strip()
        self.config = config
        self._external_client = http_client

    def _get_client(self) -> httpx.Client:
        if self._external_client is not None:
            return self._external_client
        return httpx.Client(
            timeout=httpx.Timeout(30.0, connect=15.0),
            headers={
                "Authorization": f"Bearer {self.api_token}",
                "Content-Type": "application/json",
            },
        )

    def _run_actor_and_fetch_items(self, actor_id: str, payload: dict[str, Any]) -> list[dict[str, Any]]:
        """Trigger an Apify actor run, poll until completion, and return its default dataset items."""
        actor_slug = normalize_actor_id(actor_id)
        client = self._get_client()
        should_close = self._external_client is None
        headers = {"Authorization": f"Bearer {self.api_token}"}

        try:
            start_url = f"{APIFY_API_BASE}/acts/{actor_slug}/runs"
            logger.info("Bắt đầu chạy Apify Actor '%s'...", actor_id)
            resp = client.post(start_url, json=payload, headers=headers)
            resp.raise_for_status()
            run_data = resp.json().get("data", {})
            run_id = run_data.get("id")
            if not run_id:
                raise RuntimeError(f"Apify không trả về run ID cho actor {actor_id}")

            deadline = time.monotonic() + self.config.timeout_seconds
            status = run_data.get("status", "RUNNING")
            dataset_id = run_data.get("defaultDatasetId")

            while status not in TERMINAL_RUN_STATUSES:
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        f"Apify Actor '{actor_id}' (run={run_id}) quá thời gian {self.config.timeout_seconds}s"
                    )
                time.sleep(self.config.poll_interval_seconds)
                poll_resp = client.get(f"{APIFY_API_BASE}/actor-runs/{run_id}", headers=headers)
                poll_resp.raise_for_status()
                poll_data = poll_resp.json().get("data", {})
                status = poll_data.get("status", "RUNNING")
                dataset_id = poll_data.get("defaultDatasetId") or dataset_id

            if status != "SUCCEEDED":
                raise RuntimeError(
                    f"Apify Actor '{actor_id}' (run={run_id}) kết thúc với trạng thái {status}"
                )

            if not dataset_id:
                logger.warning("Apify run=%s không có defaultDatasetId", run_id)
                return []

            items_url = f"{APIFY_API_BASE}/datasets/{dataset_id}/items"
            items_resp = client.get(
                items_url,
                params={"clean": "true", "format": "json"},
                headers=headers,
            )
            items_resp.raise_for_status()
            raw_items = items_resp.json()
            if not isinstance(raw_items, list):
                return []
            # Flatten nested arrays if an actor wraps search result groups
            flattened: list[dict[str, Any]] = []
            for entry in raw_items:
                if isinstance(entry, dict):
                    flattened.append(entry)
                elif isinstance(entry, list):
                    flattened.extend(sub for sub in entry if isinstance(sub, dict))
            logger.info("Apify Actor '%s' trả về %d mục", actor_id, len(flattened))
            return flattened
        finally:
            if should_close:
                client.close()

    def collect_fanpages(self) -> list[RawItem]:
        """Scrape latest posts from configured NEU Facebook Fanpages."""
        cfg = self.config.pages_scraper
        if not self.config.enabled or not cfg.enabled or not cfg.pages:
            return []
        if not self.api_token:
            logger.warning("Thiếu APIFY_API_TOKEN — bỏ qua quét Fanpage Facebook.")
            return []

        payload: dict[str, Any] = {
            "startUrls": [{"url": page.url} for page in cfg.pages],
            "resultsLimit": cfg.results_limit_per_page,
            "captionText": False,
        }
        if cfg.only_posts_newer_than:
            payload["onlyPostsNewerThan"] = cfg.only_posts_newer_than

        page_lookup = self._build_page_lookup(cfg.pages)
        dataset_items = self._run_actor_and_fetch_items(cfg.actor_id, payload)
        results: list[RawItem] = []

        for raw in dataset_items:
            item = self._parse_facebook_item(
                raw=raw,
                source_type="facebook_page",
                page_lookup=page_lookup,
                default_source="Facebook Fanpage NEU",
                default_priority="high",
            )
            if item:
                results.append(item)
        return results

    def collect_keyword_search(self) -> list[RawItem]:
        """Search public Facebook posts by NEU Diem Doan keywords via Apify."""
        cfg = self.config.search_scraper
        if not self.config.enabled or not cfg.enabled or not cfg.keywords:
            return []
        if not self.api_token:
            logger.warning("Thiếu APIFY_API_TOKEN — bỏ qua tìm kiếm từ khóa Facebook.")
            return []

        if cfg.input_mode == "query_list":
            payload: dict[str, Any] = {
                "queries": cfg.keywords,
                "maxItems": cfg.results_limit,
                "searchType": cfg.search_type,
            }
        else:
            # Official apify/facebook-search-scraper schema
            payload = {
                "categories": cfg.keywords,
                "searchType": cfg.search_type,
                "resultsLimit": cfg.results_limit,
            }
            if cfg.locations:
                payload["locations"] = cfg.locations

        if cfg.extra_input:
            payload.update(cfg.extra_input)

        dataset_items = self._run_actor_and_fetch_items(cfg.actor_id, payload)
        results: list[RawItem] = []
        for raw in dataset_items:
            item = self._parse_facebook_item(
                raw=raw,
                source_type="facebook_search",
                page_lookup={},
                default_source="Facebook Search (Từ khóa Điểm Đoàn)",
                default_priority="high",
            )
            if item:
                results.append(item)
        return results

    @staticmethod
    def _build_page_lookup(pages: list[FacebookPageTarget]) -> dict[str, FacebookPageTarget]:
        lookup: dict[str, FacebookPageTarget] = {}
        for p in pages:
            norm = normalize_url(p.url)
            lookup[norm] = p
            slug = norm.rstrip("/").rsplit("/", 1)[-1].lower()
            if slug:
                lookup[slug] = p
        return lookup

    def _parse_facebook_item(
        self,
        raw: dict[str, Any],
        source_type: str,
        page_lookup: dict[str, FacebookPageTarget],
        default_source: str,
        default_priority: PriorityLevel,
    ) -> RawItem | None:
        """Convert diverse Apify Facebook dataset records into a clean RawItem."""
        post_url = self._first_str(
            raw.get("url"),
            raw.get("topLevelUrl"),
            raw.get("postUrl"),
            raw.get("facebookUrl"),
            raw.get("link") if "facebook.com" in str(raw.get("link") or "") else None,
        )
        if not post_url:
            return None

        text_parts: list[str] = []
        main_text = self._first_str(
            raw.get("text"),
            raw.get("message"),
            raw.get("postText"),
            raw.get("caption"),
            raw.get("description"),
            raw.get("content"),
        )
        if main_text:
            text_parts.append(main_text)

        # Capture shared link title/description or OCR text from media if available
        shared_title = self._first_str(raw.get("title"), raw.get("sharedTitle"))
        if shared_title and shared_title not in main_text:
            text_parts.append(shared_title)

        links: list[str] = []
        # 1. Direct external link fields
        for link_field in ("link", "externalUrl", "sharedUrl", "website"):
            val = raw.get(link_field)
            if isinstance(val, str):
                cleaned = clean_extracted_url(val)
                if cleaned:
                    links.append(cleaned)

        # 2. Media & attachments
        for container_key in ("media", "attachments"):
            entries = raw.get(container_key)
            if isinstance(entries, list):
                for entry in entries:
                    if not isinstance(entry, dict):
                        continue
                    for ukey in ("url", "targetUrl", "link", "externalUrl"):
                        val = entry.get(ukey)
                        if isinstance(val, str):
                            cleaned = clean_extracted_url(val)
                            if cleaned:
                                links.append(cleaned)
                    ocr = entry.get("ocrText")
                    if isinstance(ocr, str) and ocr.strip():
                        text_parts.append(f"[OCR ảnh]: {ocr.strip()}")

        # 3. Top comments (NEU pages frequently drop Google Form registration links in 1st comment!)
        top_comments = raw.get("topComments") or raw.get("comments")
        if isinstance(top_comments, list):
            comment_snippets: list[str] = []
            for comment in top_comments[:5]:
                if not isinstance(comment, dict):
                    continue
                c_text = self._first_str(comment.get("text"), comment.get("message"))
                if c_text:
                    c_urls = extract_urls_from_text(c_text)
                    links.extend(c_urls)
                    if c_urls or any(
                        kw in c_text.lower() for kw in ("link", "form", "đăng ký", "dang ky")
                    ):
                        comment_snippets.append(c_text)
            if comment_snippets:
                text_parts.append("[Bình luận nổi bật]:\n" + "\n".join(comment_snippets))

        full_text = clean_whitespace("\n\n".join(text_parts))
        if not full_text:
            return None

        links.extend(extract_urls_from_text(full_text))
        unique_links = self._dedupe_preserve_order(links)

        # Author / page identification
        user_obj = raw.get("user") if isinstance(raw.get("user"), dict) else {}
        author_obj = raw.get("author") if isinstance(raw.get("author"), dict) else {}
        author = self._first_str(
            raw.get("pageName"),
            raw.get("authorName"),
            user_obj.get("name"),
            author_obj.get("name"),
            raw.get("profileName"),
        )

        # Match configured page metadata when scraping fanpages
        source_name = default_source
        priority: PriorityLevel = default_priority
        fb_page_url = self._first_str(raw.get("facebookUrl"), raw.get("pageUrl"))
        matched_page = None
        if fb_page_url:
            norm_page = normalize_url(fb_page_url)
            matched_page = page_lookup.get(norm_page) or page_lookup.get(
                norm_page.rstrip("/").rsplit("/", 1)[-1].lower()
            )
        if not matched_page and author:
            matched_page = page_lookup.get(author.lower())

        if matched_page:
            source_name = matched_page.name
            priority = matched_page.priority
        elif author:
            source_name = (
                f"FB: {author}" if source_type == "facebook_page" else f"FB Search ({author})"
            )

        published_raw = (
            raw.get("time")
            or raw.get("timestamp")
            or raw.get("date")
            or raw.get("publishedAt")
            or raw.get("createdAt")
        )
        published_at = parse_flexible_datetime(published_raw)

        # Short headline from first non-empty line of the post
        first_line = full_text.splitlines()[0][:140]
        external_id = self._first_str(raw.get("postId"), raw.get("id"), raw.get("facebookId")) or None

        return RawItem(
            source_type=source_type,  # type: ignore[arg-type]
            source_name=source_name,
            url=clean_extracted_url(post_url) or post_url,
            title=first_line,
            content=full_text,
            author=author,
            published_at=published_at,
            extracted_links=unique_links,
            priority=priority,
            external_id=external_id,
        )

    @staticmethod
    def _first_str(*values: Any) -> str:
        for v in values:
            if isinstance(v, str) and v.strip():
                return v.strip()
        return ""

    @staticmethod
    def _dedupe_preserve_order(urls: list[str]) -> list[str]:
        seen: set[str] = set()
        out: list[str] = []
        for u in urls:
            key = normalize_url(u)
            if key not in seen:
                seen.add(key)
                out.append(u)
        return out
