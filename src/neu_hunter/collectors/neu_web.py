"""NEU official RSS/Atom feed and Faculty/Institute HTML website collector."""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from urllib.parse import urlparse

import feedparser
import httpx
from bs4 import BeautifulSoup, Tag

from neu_hunter.config import WebSiteTarget, WebSourcesConfig
from neu_hunter.models import RawItem
from neu_hunter.utils.links import clean_extracted_url, extract_urls_from_text, normalize_url
from neu_hunter.utils.text import (
    clean_whitespace,
    parse_flexible_datetime,
    strip_vietnamese_accents,
)

logger = logging.getLogger(__name__)

DEFAULT_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "vi-VN,vi;q=0.9,en-US;q=0.8,en;q=0.7",
}

# Skip obvious non-article navigation paths when scraping listing pages
_IGNORED_PATH_SEGMENTS = (
    "/wp-login",
    "/wp-admin",
    "/wp-content/",
    "/tag/",
    "/author/",
    "/page/",
    "/feed",
    "/cart",
    "/checkout",
    "/lien-he",
    "/contact",
    "/gioi-thieu",
    "/about",
    "/sitemap",
    "/search",
    "/tim-kiem",
)

_IGNORED_FILE_EXTS = (
    ".jpg",
    ".jpeg",
    ".png",
    ".gif",
    ".webp",
    ".svg",
    ".zip",
    ".rar",
    ".mp4",
    ".mp3",
    ".css",
    ".js",
)


class NeuWebCollector:
    """Collects news & event announcements from NEU RSS feeds and Faculty/Institute websites."""

    def __init__(
        self,
        config: WebSourcesConfig,
        http_client: httpx.Client | None = None,
    ) -> None:
        self.config = config
        self._external_client = http_client

    def _make_client(self, verify_ssl: bool | None = None) -> httpx.Client:
        if self._external_client is not None:
            return self._external_client
        effective_ssl = self.config.verify_ssl if verify_ssl is None else verify_ssl
        return httpx.Client(
            headers=DEFAULT_HEADERS,
            timeout=httpx.Timeout(self.config.request_timeout_seconds, connect=10.0),
            follow_redirects=True,
            verify=effective_ssl,
        )

    def collect_all(
        self,
        seen_urls: set[str] | None = None,
        detail_prefilter_fn: callable | None = None,
    ) -> tuple[list[RawItem], list[str]]:
        """Scan all configured NEU websites/RSS feeds concurrently and enrich matching articles."""
        if not self.config.enabled or not self.config.sites:
            return [], []

        seen_norm = seen_urls or set()
        collected: list[RawItem] = []
        errors: list[str] = []

        # Step 1: Collect listing items (RSS or HTML) concurrently
        with ThreadPoolExecutor(max_workers=self.config.max_workers) as pool:
            future_map = {
                pool.submit(self._collect_single_site, site): site for site in self.config.sites
            }
            for future in as_completed(future_map):
                site = future_map[future]
                try:
                    site_items = future.result()
                    collected.extend(site_items)
                except Exception as exc:
                    msg = f"Lỗi quét website '{site.name}' ({site.url}): {exc}"
                    logger.warning(msg)
                    errors.append(msg)

        # Deduplicate across sites by normalized URL
        unique_items: list[RawItem] = []
        local_seen: set[str] = set()
        for item in collected:
            norm = normalize_url(item.url)
            if norm not in local_seen:
                local_seen.add(norm)
                unique_items.append(item)

        # Step 2: Fetch full article content + registration Form links for unseen promising items
        to_enrich: list[RawItem] = []
        for item in unique_items:
            norm = normalize_url(item.url)
            if norm in seen_norm:
                continue
            needs_enrichment = len(item.content) < 400 or not item.extracted_links
            if not needs_enrichment:
                continue
            if detail_prefilter_fn is not None and item.priority != "high":
                if not detail_prefilter_fn(item):
                    continue
            to_enrich.append(item)

        to_enrich = to_enrich[: self.config.max_detail_fetches_per_run]
        if to_enrich:
            logger.info("Đang tải chi tiết %d bài viết NEU để trích xuất nội dung & link Form...", len(to_enrich))
            with ThreadPoolExecutor(max_workers=self.config.max_workers) as pool:
                enrich_futures = {pool.submit(self._enrich_item_detail, item): item for item in to_enrich}
                for future in as_completed(enrich_futures):
                    item = enrich_futures[future]
                    try:
                        future.result()
                    except Exception as exc:
                        logger.debug("Không thể tải chi tiết %s: %s", item.url, exc)

        logger.info("Quét xong %d nguồn web/RSS NEU: thu được %d bài viết.", len(self.config.sites), len(unique_items))
        return unique_items, errors

    def _collect_single_site(self, site: WebSiteTarget) -> list[RawItem]:
        client = self._make_client(verify_ssl=site.verify_ssl)
        should_close = self._external_client is None
        try:
            if site.mode == "rss":
                feed_target = site.feed_url or site.url
                return self._fetch_rss(client, site, feed_target)

            if site.mode == "html":
                return self._fetch_html_listing(client, site)

            # mode == "auto"
            if site.feed_url:
                try:
                    rss_items = self._fetch_rss(client, site, site.feed_url)
                    if rss_items:
                        return rss_items
                except Exception as exc:
                    logger.debug("RSS %s không khả dụng (%s), chuyển sang quét HTML", site.feed_url, exc)

            # Fetch homepage once: try discovering RSS link, else parse HTML links directly
            resp = client.get(site.url)
            resp.raise_for_status()
            html_text = resp.text
            discovered_feed = self._discover_rss_url(html_text, str(resp.url))
            if discovered_feed:
                try:
                    rss_items = self._fetch_rss(client, site, discovered_feed)
                    if rss_items:
                        return rss_items
                except Exception as exc:
                    logger.debug("Feed phát hiện %s lỗi (%s), dùng HTML", discovered_feed, exc)

            return self._parse_html_listing(html_text, str(resp.url), site)
        finally:
            if should_close:
                client.close()

    def _fetch_rss(self, client: httpx.Client, site: WebSiteTarget, feed_url: str) -> list[RawItem]:
        resp = client.get(feed_url)
        resp.raise_for_status()
        parsed = feedparser.parse(resp.text)
        entries = getattr(parsed, "entries", []) or []
        if not entries:
            return []

        items: list[RawItem] = []
        for entry in entries[: self.config.max_items_per_site]:
            link = clean_extracted_url(entry.get("link", ""), base_url=site.url)
            title = clean_whitespace(entry.get("title", ""))
            if not link or not title:
                continue

            # Extract full HTML content or summary from RSS entry
            raw_html = ""
            if entry.get("content") and isinstance(entry["content"], list):
                raw_html = entry["content"][0].get("value", "") or ""
            if not raw_html:
                raw_html = entry.get("summary", "") or entry.get("description", "") or ""

            text_content, links = self._extract_text_and_links_from_html_fragment(raw_html, link)
            published_raw = (
                entry.get("published")
                or entry.get("updated")
                or entry.get("created")
            )
            published_at = parse_flexible_datetime(published_raw)

            items.append(
                RawItem(
                    source_type="neu_rss",
                    source_name=site.name,
                    url=link,
                    title=title,
                    content=text_content,
                    author=entry.get("author", "") or site.name,
                    published_at=published_at,
                    extracted_links=links,
                    priority=site.priority,
                    external_id=entry.get("id") or link,
                )
            )
        return items

    def _fetch_html_listing(self, client: httpx.Client, site: WebSiteTarget) -> list[RawItem]:
        resp = client.get(site.url)
        resp.raise_for_status()
        return self._parse_html_listing(resp.text, str(resp.url), site)

    def _parse_html_listing(self, html: str, base_url: str, site: WebSiteTarget) -> list[RawItem]:
        soup = BeautifulSoup(html, "lxml")
        base_host = urlparse(base_url).netloc.lower()

        # Prefer main/article containers if available to reduce header/footer noise
        candidate_anchors: list[Tag] = []
        for selector in (
            "main a[href]",
            "article a[href]",
            ".news-list a[href]",
            ".post-title a[href]",
            ".entry-title a[href]",
            ".list-news a[href]",
            "h2 a[href], h3 a[href], h4 a[href]",
        ):
            found = soup.select(selector)
            if found:
                candidate_anchors.extend(found)

        if len(candidate_anchors) < 5:
            # Remove obvious nav/footer/header before scanning body links
            body_copy = BeautifulSoup(html, "lxml")
            for tag_name in ("script", "style", "noscript", "nav", "footer"):
                for tag in body_copy.find_all(tag_name):
                    tag.decompose()
            candidate_anchors.extend(body_copy.find_all("a", href=True))

        items: list[RawItem] = []
        seen_links: set[str] = set()
        base_norm = normalize_url(base_url)

        for anchor in candidate_anchors:
            href = anchor.get("href", "")
            full_url = clean_extracted_url(href, base_url=base_url)
            if not full_url:
                continue

            norm = normalize_url(full_url)
            if norm == base_norm or norm in seen_links:
                continue

            parsed_url = urlparse(full_url)
            host = parsed_url.netloc.lower()
            # Keep links on the same NEU host or *.neu.edu.vn
            if host != base_host and not host.endswith(".neu.edu.vn"):
                continue

            lower_path = parsed_url.path.lower()
            if lower_path in ("", "/") or any(seg in lower_path for seg in _IGNORED_PATH_SEGMENTS):
                continue
            if any(lower_path.endswith(ext) for ext in _IGNORED_FILE_EXTS):
                continue

            title = clean_whitespace(anchor.get_text(" ", strip=True))
            if len(title) < 16 or len(title) > 260:
                continue

            # Skip generic button labels like "Xem thêm bài viết"
            norm_title = strip_vietnamese_accents(title)
            if norm_title in ("xem them", "doc tiep", "chi tiet", "xem chi tiet", "xem cac tin khac"):
                continue

            # Try to find a date string in the immediate parent container
            parent_text = ""
            if anchor.parent:
                parent_text = clean_whitespace(anchor.parent.get_text(" ", strip=True))
            published_at = parse_flexible_datetime(parent_text)

            seen_links.add(norm)
            items.append(
                RawItem(
                    source_type="neu_web",
                    source_name=site.name,
                    url=full_url,
                    title=title,
                    content="",
                    author=site.name,
                    published_at=published_at,
                    extracted_links=[],
                    priority=site.priority,
                    external_id=norm,
                )
            )
            if len(items) >= self.config.max_items_per_site:
                break

        return items

    def _enrich_item_detail(self, item: RawItem) -> None:
        """Fetch an article page to populate full text, publish date, and embedded Form URLs."""
        item_host = urlparse(item.url).netloc.lower()
        site_ssl: bool | None = None
        for s in self.config.sites:
            if urlparse(s.url).netloc.lower() == item_host and s.verify_ssl is not None:
                site_ssl = s.verify_ssl
                break
        client = self._make_client(verify_ssl=site_ssl)
        should_close = self._external_client is None
        try:
            resp = client.get(item.url)
            resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "lxml")

            # Remove boilerplate elements
            for tag_name in ("script", "style", "noscript", "iframe", "header", "footer", "nav", "aside"):
                for tag in soup.find_all(tag_name):
                    tag.decompose()

            # Locate primary article container
            content_node = None
            for selector in (
                "article",
                ".entry-content",
                ".post-content",
                ".article-content",
                ".content-detail",
                ".detail-content",
                ".detail-news",
                "#dnn_ContentPane",
                ".DNNModuleContent",
                "main",
            ):
                node = soup.select_one(selector)
                if node and len(node.get_text(" ", strip=True)) >= 120:
                    content_node = node
                    break
            if content_node is None:
                content_node = soup.body or soup

            raw_text = content_node.get_text("\n", strip=True)
            for junk in ("##LOC[OK]##", "##LOC[Cancel]##", "{1}", "Some text in the modal."):
                raw_text = raw_text.replace(junk, "")
            extracted_text = clean_whitespace(raw_text)
            links: list[str] = list(item.extracted_links)

            for a in content_node.find_all("a", href=True):
                href = clean_extracted_url(a.get("href", ""), base_url=str(resp.url))
                if href:
                    links.append(href)
            links.extend(extract_urls_from_text(extracted_text))

            # Deduplicate links preserving order
            deduped_links: list[str] = []
            seen: set[str] = set()
            for u in links:
                k = normalize_url(u)
                if k not in seen:
                    seen.add(k)
                    deduped_links.append(u)

            if len(extracted_text) > len(item.content):
                item.content = extracted_text
            item.extracted_links = deduped_links

            # Try to fill missing publish date from meta tags or content header
            if item.published_at is None:
                meta_date = soup.find("meta", attrs={"property": "article:published_time"}) or soup.find(
                    "meta", attrs={"name": "pubdate"}
                )
                if meta_date and meta_date.get("content"):
                    item.published_at = parse_flexible_datetime(meta_date["content"])
                else:
                    time_tag = soup.find("time")
                    if time_tag:
                        item.published_at = parse_flexible_datetime(
                            time_tag.get("datetime") or time_tag.get_text(" ", strip=True)
                        )
        finally:
            if should_close:
                client.close()

    @staticmethod
    def _discover_rss_url(html: str, base_url: str) -> str | None:
        soup = BeautifulSoup(html, "lxml")
        for link_tag in soup.find_all("link", rel=True):
            link_type = (link_tag.get("type") or "").lower()
            if "rss" in link_type or "atom" in link_type:
                href = link_tag.get("href")
                cleaned = clean_extracted_url(href, base_url=base_url) if href else None
                if cleaned and "comments" not in cleaned.lower():
                    return cleaned
        return None

    @staticmethod
    def _extract_text_and_links_from_html_fragment(fragment: str, base_url: str) -> tuple[str, list[str]]:
        if not fragment:
            return "", []
        soup = BeautifulSoup(fragment, "lxml")
        links: list[str] = []
        for a in soup.find_all("a", href=True):
            cleaned = clean_extracted_url(a.get("href", ""), base_url=base_url)
            if cleaned:
                links.append(cleaned)
        text = clean_whitespace(soup.get_text("\n", strip=True))
        links.extend(extract_urls_from_text(text))
        seen: set[str] = set()
        unique: list[str] = []
        for u in links:
            k = normalize_url(u)
            if k not in seen:
                seen.add(k)
                unique.append(u)
        return text, unique
