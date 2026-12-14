"""URL canonicalization, safety validation, and registration Form link extraction."""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import parse_qsl, urlencode, urljoin, urlparse, urlunparse

from neu_hunter.utils.text import strip_vietnamese_accents

_RAW_URL_REGEX = re.compile(
    r"(?:https?://|www\.)[^\s<>\"'\)\]\},;]+",
    re.IGNORECASE,
)

# Tracking parameters stripped during URL canonicalization
_TRACKING_QUERY_PARAMS = {
    "fbclid",
    "gclid",
    "igshid",
    "mc_cid",
    "mc_eid",
    "ref",
    "ref_src",
    "ref_url",
    "__tn__",
    "__cft__[0]",
    "__xts__[0]",
    "mibextid",
    "rdid",
    "share_url",
}

# Known direct form & registration platforms (highest confidence)
_DIRECT_FORM_PATTERNS = (
    "docs.google.com/forms",
    "forms.gle/",
    "forms.office.com/",
    "forms.microsoft.com/",
    "forms.cloud.microsoft/",
    "airtable.com/",
    "typeform.com/",
    "tally.so/",
    "jotform.com/",
    "surveymonkey.com/",
    "kobotoolbox.org/",
    "lu.ma/",
    "eventbrite.com/",
    "ticketbox.vn/",
    "quickom.net/",
)

# URL shorteners frequently used by NEU fanpages/CLBs to wrap Google Forms
_SHORTENER_DOMAINS = {
    "bit.ly",
    "tinyurl.com",
    "s.net.vn",
    "bom.so",
    "by.com.vn",
    "by.tn",
    "rg.link",
    "shorturl.at",
    "cutt.ly",
    "rb.gy",
    "rebrand.ly",
    "linktr.ee",
    "beacons.ai",
    "bio.link",
    "t.ly",
    "is.gd",
    "bom.to",
    "s.pro.vn",
    "go.neu.edu.vn",
}

# Domains that should NOT be treated as registration form links by themselves
_NON_FORM_DOMAINS = {
    "facebook.com",
    "www.facebook.com",
    "m.facebook.com",
    "fb.com",
    "instagram.com",
    "www.instagram.com",
    "tiktok.com",
    "www.tiktok.com",
    "youtube.com",
    "www.youtube.com",
    "youtu.be",
    "zalo.me",
    "t.me",
    "x.com",
    "twitter.com",
}

_REGISTRATION_HINTS = (
    "dang ky",
    "dang ki",
    "form",
    "register",
    "registration",
    "apply",
    "tham gia",
    "tham du",
    "nop don",
    "nop minh chung",
    "mo don",
    "link tai day",
    "tai day",
    "check-in",
    "checkin",
)


@dataclass(frozen=True)
class RankedLink:
    url: str
    score: int
    reason: str


def is_safe_http_url(url: str | None) -> bool:
    """Return True only for well-formed http/https URLs."""
    if not url or not isinstance(url, str):
        return False
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return False
    return parsed.scheme in ("http", "https") and bool(parsed.netloc)


def clean_extracted_url(raw_url: str, base_url: str | None = None) -> str | None:
    """Clean trailing punctuation and normalize scheme for an extracted URL."""
    if not raw_url:
        return None
    url = raw_url.strip().rstrip(".,;:!?)\"'»”’]")
    if not url:
        return None
    if url.lower().startswith("www."):
        url = "https://" + url
    if base_url and not url.startswith(("http://", "https://")):
        if url.startswith(("#", "javascript:", "mailto:", "tel:")):
            return None
        url = urljoin(base_url, url)
    if not is_safe_http_url(url):
        return None
    return url


def normalize_url(url: str) -> str:
    """Canonicalize URL for deduplication (strip tracking params, fragment, trailing slash)."""
    cleaned = clean_extracted_url(url)
    if not cleaned:
        return url.strip()
    parsed = urlparse(cleaned)
    query_items = [
        (k, v)
        for k, v in parse_qsl(parsed.query, keep_blank_values=False)
        if not k.lower().startswith("utm_")
        and k.lower() not in _TRACKING_QUERY_PARAMS
        and not k.lower().startswith("__cft__")
    ]
    path = parsed.path.rstrip("/") or "/"
    normalized = urlunparse(
        (
            parsed.scheme.lower(),
            parsed.netloc.lower(),
            path,
            "",
            urlencode(sorted(query_items)),
            "",
        )
    )
    return normalized


def extract_urls_from_text(text: str) -> list[str]:
    """Extract unique HTTP(S) URLs from raw text while preserving order."""
    if not text:
        return []
    seen: set[str] = set()
    results: list[str] = []
    for match in _RAW_URL_REGEX.finditer(text):
        cleaned = clean_extracted_url(match.group(0))
        if cleaned and cleaned not in seen:
            seen.add(cleaned)
            results.append(cleaned)
    return results


def score_registration_link(
    url: str,
    context_text: str = "",
    source_url: str | None = None,
) -> RankedLink:
    """Score how likely a URL is a direct registration Form link."""
    cleaned = clean_extracted_url(url)
    if not cleaned:
        return RankedLink(url=url, score=0, reason="invalid")

    if source_url and normalize_url(cleaned) == normalize_url(source_url):
        return RankedLink(url=cleaned, score=0, reason="same_as_source")

    parsed = urlparse(cleaned)
    host = parsed.netloc.lower()
    host_no_www = host[4:] if host.startswith("www.") else host
    lower_full = cleaned.lower()
    lower_path = parsed.path.lower()

    # Reject image/static assets
    if any(
        lower_path.endswith(ext)
        for ext in (".jpg", ".jpeg", ".png", ".gif", ".webp", ".svg", ".css", ".js", ".ico")
    ):
        return RankedLink(url=cleaned, score=0, reason="static_asset")

    # Reject social profile/post URLs as registration forms (unless explicitly facebook event)
    if host in _NON_FORM_DOMAINS or host_no_www in _NON_FORM_DOMAINS:
        return RankedLink(url=cleaned, score=0, reason="social_url")

    # Reject internal NEU news/announcement article URLs (they are articles, NOT registration forms)
    if (host == "neu.edu.vn" or host.endswith(".neu.edu.vn")) and host_no_www != "go.neu.edu.vn":
        return RankedLink(url=cleaned, score=0, reason="internal_neu_article")

    norm_context = strip_vietnamese_accents(context_text)
    has_reg_context = any(hint in norm_context for hint in _REGISTRATION_HINTS)

    # 1. Direct Form platforms
    for pattern in _DIRECT_FORM_PATTERNS:
        if pattern in lower_full:
            bonus = 15 if has_reg_context else 0
            return RankedLink(url=cleaned, score=100 + bonus, reason=f"direct_form:{pattern}")

    # 2. URL path itself suggests registration / form
    if any(tok in lower_path for tok in ("dang-ky", "dangky", "register", "form", "checkin", "apply")):
        return RankedLink(url=cleaned, score=85 if has_reg_context else 75, reason="url_path_hint")

    # 3. URL shorteners (very common for NEU Google Forms on Facebook)
    if host_no_www in _SHORTENER_DOMAINS and len(parsed.path.strip("/")) >= 2:
        score = 80 if has_reg_context else 60
        return RankedLink(url=cleaned, score=score, reason=f"shortener:{host_no_www}")

    # 4. External URL explicitly wrapped in registration anchor/context text
    if has_reg_context and len(parsed.path.strip("/")) >= 1:
        return RankedLink(url=cleaned, score=55, reason="context_hint")

    return RankedLink(url=cleaned, score=10, reason="generic_url")


def rank_registration_links(
    candidate_links: list[str],
    text: str = "",
    anchor_map: dict[str, str] | None = None,
    source_url: str | None = None,
) -> list[RankedLink]:
    """Return candidate links sorted from most likely Form URL to least likely."""
    all_urls: list[str] = []
    seen: set[str] = set()

    for u in list(candidate_links) + extract_urls_from_text(text):
        cleaned = clean_extracted_url(u)
        if not cleaned:
            continue
        key = normalize_url(cleaned)
        if key not in seen:
            seen.add(key)
            all_urls.append(cleaned)

    ranked: list[RankedLink] = []
    for u in all_urls:
        context_parts: list[str] = []
        if anchor_map and u in anchor_map:
            context_parts.append(anchor_map[u])
        if text:
            idx = text.find(u)
            if idx == -1:
                idx = text.find(u.replace("https://", "").replace("http://", ""))
            if idx != -1:
                start = max(0, idx - 120)
                end = min(len(text), idx + len(u) + 80)
                context_parts.append(text[start:end])
        ranked.append(score_registration_link(u, " ".join(context_parts), source_url=source_url))

    ranked.sort(key=lambda r: r.score, reverse=True)
    return [r for r in ranked if r.score > 0]


def pick_best_registration_url(
    ai_url: str | None,
    candidate_links: list[str],
    text: str = "",
    source_url: str | None = None,
) -> str | None:
    """Validate AI-selected registration URL against real extracted links, or pick top deterministic form URL."""
    ranked = rank_registration_links(candidate_links, text=text, source_url=source_url)
    allowed_normalized = {normalize_url(r.url): r.url for r in ranked}
    # Also allow raw candidate URLs even if low-scored, as long as they actually exist in post
    for raw in list(candidate_links) + extract_urls_from_text(text):
        cleaned = clean_extracted_url(raw)
        if cleaned and (not source_url or normalize_url(cleaned) != normalize_url(source_url)):
            allowed_normalized.setdefault(normalize_url(cleaned), cleaned)

    if ai_url:
        cleaned_ai = clean_extracted_url(ai_url)
        if cleaned_ai:
            norm_ai = normalize_url(cleaned_ai)
            if norm_ai in allowed_normalized:
                # Reject social URLs even if AI picked one
                if score_registration_link(cleaned_ai, source_url=source_url).score >= 50:
                    return allowed_normalized[norm_ai]

    for item in ranked:
        if item.score >= 55:
            return item.url
    return None


_DEAD_PAGE_MARKERS = (
    "sorry, the file you have requested does not exist",
    "make sure that you have the correct url and the file exists",
    "tệp bạn yêu cầu không tồn tại",
    "không tìm thấy trang",
    "no longer accepting responses",
    "không còn chấp nhận phản hồi",
    "biểu mẫu này đã đóng",
)


def verify_live_form_url(url: str | None, timeout: float = 12.0) -> str | None:
    """Return resolved live URL if reachable and not a deleted Google Drive/Form 404 page, else None."""
    if not url or not is_safe_http_url(url):
        return None

    import httpx

    try:
        with httpx.Client(
            follow_redirects=True,
            timeout=httpx.Timeout(timeout, connect=6.0),
            headers={
                "User-Agent": (
                    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
                )
            },
        ) as client:
            resp = client.get(url)
            if resp.status_code in (404, 410):
                return None
            lower_snippet = resp.text[:12000].lower()
            if any(marker in lower_snippet for marker in _DEAD_PAGE_MARKERS):
                return None
            return url
    except Exception:
        # Keep original URL on transient network hiccup rather than dropping valid forms offline
        return url
