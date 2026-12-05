"""Vietnamese text normalization, cleanup, and flexible date parsing utilities."""

from __future__ import annotations

import re
import unicodedata
from datetime import UTC, datetime, timedelta, timezone

from dateutil import parser as date_parser

VN_TZ = timezone(timedelta(hours=7))

_VN_DATE_REGEX = re.compile(
    r"(?<!\d)(\d{1,2})[./-](\d{1,2})[./-](\d{4})(?:\s+(\d{1,2})[:h](\d{2}))?(?!\d)"
)
_VN_TEXT_DATE_REGEX = re.compile(
    r"(\d{1,2})\s+th[aá]ng\s+(\d{1,2})[,]?\s+(\d{4})", re.IGNORECASE
)


def now_vn() -> datetime:
    """Return current timezone-aware datetime in Vietnam time (GMT+7)."""
    return datetime.now(VN_TZ)


def strip_vietnamese_accents(text: str) -> str:
    """Convert Vietnamese text into lowercase ASCII without diacritics for robust matching."""
    if not text:
        return ""
    replaced = text.replace("đ", "d").replace("Đ", "D")
    normalized = unicodedata.normalize("NFKD", replaced)
    without_marks = "".join(ch for ch in normalized if not unicodedata.combining(ch))
    return re.sub(r"\s+", " ", without_marks).strip().lower()


def clean_whitespace(text: str) -> str:
    """Collapse excessive whitespace while preserving readable paragraph breaks."""
    if not text:
        return ""
    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()]
    non_empty = [line for line in lines if line]
    return "\n".join(non_empty)


def truncate_text(text: str, max_chars: int = 6000) -> str:
    """Truncate text cleanly to keep LLM prompt sizes predictable."""
    cleaned = clean_whitespace(text)
    if len(cleaned) <= max_chars:
        return cleaned
    return cleaned[: max_chars - 3].rstrip() + "..."


def parse_flexible_datetime(value: str | int | float | None) -> datetime | None:
    """Parse timestamps from Unix epoch, ISO-8601, RSS RFC-2822, or Vietnamese dd/mm/yyyy strings."""
    if value is None or value == "":
        return None

    if isinstance(value, (int, float)):
        ts = float(value)
        # Handle millisecond epoch timestamps
        if ts > 1e12:
            ts /= 1000.0
        if ts <= 0:
            return None
        try:
            return datetime.fromtimestamp(ts, tz=UTC).astimezone(VN_TZ)
        except (OverflowError, OSError, ValueError):
            return None

    raw = str(value).strip()
    if not raw:
        return None

    # Check purely numeric unix timestamp string
    if raw.isdigit():
        return parse_flexible_datetime(int(raw))

    # 1. Exact ISO-8601 first (prevents YYYY-MM-DD from ever being day/month swapped)
    try:
        iso_candidate = raw[:-1] + "+00:00" if raw.endswith(("Z", "z")) else raw
        parsed_iso = datetime.fromisoformat(iso_candidate)
        if parsed_iso.tzinfo is None:
            parsed_iso = parsed_iso.replace(tzinfo=VN_TZ)
        return parsed_iso.astimezone(VN_TZ)
    except ValueError:
        pass

    # 2. Vietnamese "dd tháng mm, yyyy" format
    m_vn_text = _VN_TEXT_DATE_REGEX.search(raw)
    if m_vn_text:
        day, month, year = int(m_vn_text.group(1)), int(m_vn_text.group(2)), int(m_vn_text.group(3))
        try:
            return datetime(year, month, day, tzinfo=VN_TZ)
        except ValueError:
            pass

    # 3. Vietnamese dd/mm/yyyy or dd.mm.yyyy or dd-mm-yyyy
    m_vn = _VN_DATE_REGEX.search(raw)
    if m_vn:
        day, month, year = int(m_vn.group(1)), int(m_vn.group(2)), int(m_vn.group(3))
        hour = int(m_vn.group(4)) if m_vn.group(4) else 0
        minute = int(m_vn.group(5)) if m_vn.group(5) else 0
        try:
            return datetime(year, month, day, hour, minute, tzinfo=VN_TZ)
        except ValueError:
            pass

    # 4. General RFC-2822 / natural date fallback
    try:
        parsed = date_parser.parse(raw, dayfirst=False)
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=VN_TZ)
        return parsed.astimezone(VN_TZ)
    except (ValueError, OverflowError, TypeError):
        return None
