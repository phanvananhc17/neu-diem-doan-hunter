"""JSON-backed deduplication state store for raw URLs and discovered NEU events."""

from __future__ import annotations

import hashlib
import json
import logging
import re
from datetime import datetime, timedelta
from pathlib import Path

from neu_hunter.models import DiscoveredEvent, RawItem
from neu_hunter.utils.links import normalize_url
from neu_hunter.utils.text import now_vn, parse_flexible_datetime, strip_vietnamese_accents

logger = logging.getLogger(__name__)


def make_item_url_key(item: RawItem) -> str:
    """Compute canonical deduplication key for a raw post or article."""
    norm_url = normalize_url(item.url)
    return norm_url


def make_event_fingerprint(
    event_title: str,
    registration_url: str | None = None,
    event_time: str | None = None,
) -> str:
    """Compute cross-source event fingerprint so reposts on FB & Website merge cleanly."""
    if registration_url:
        norm_reg = normalize_url(registration_url)
        digest = hashlib.sha256(f"reg:{norm_reg}".encode()).hexdigest()[:16]
        return f"reg_{digest}"

    norm_title = re.sub(r"[^a-z0-9]+", " ", strip_vietnamese_accents(event_title)).strip()
    norm_time = re.sub(r"[^a-z0-9]+", " ", strip_vietnamese_accents(event_time or "")).strip()
    raw = f"title:{norm_title}|time:{norm_time[:40]}"
    digest = hashlib.sha256(raw.encode()).hexdigest()[:16]
    return f"evt_{digest}"


class SeenStateStore:
    """Persists seen item URLs and notified event keys in JSON with automatic TTL pruning."""

    def __init__(self, path: str | Path, retention_days: int = 90) -> None:
        self.path = Path(path)
        self.retention_days = retention_days
        self.seen_urls: dict[str, dict] = {}
        self.seen_events: dict[str, dict] = {}

    def load(self) -> None:
        """Load state from disk if the JSON file exists."""
        if not self.path.exists():
            self.seen_urls = {}
            self.seen_events = {}
            return
        try:
            with self.path.open("r", encoding="utf-8") as f:
                payload = json.load(f)
            self.seen_urls = dict(payload.get("seen_urls", {}))
            self.seen_events = dict(payload.get("seen_events", {}))
        except (json.JSONDecodeError, OSError) as exc:
            logger.warning("Không thể đọc file state %s (%s) — khởi tạo mới.", self.path, exc)
            self.seen_urls = {}
            self.seen_events = {}

    def all_seen_urls(self) -> set[str]:
        return set(self.seen_urls.keys())

    def is_item_seen(self, item: RawItem) -> bool:
        return make_item_url_key(item) in self.seen_urls

    def is_event_seen(self, event_key: str) -> bool:
        return event_key in self.seen_events

    def mark_item_seen(
        self,
        item: RawItem,
        status: str,
        timestamp: datetime | None = None,
    ) -> None:
        ts = (timestamp or now_vn()).isoformat()
        key = make_item_url_key(item)
        self.seen_urls[key] = {
            "first_seen": ts,
            "source_type": item.source_type,
            "source_name": item.source_name,
            "title": item.title[:160],
            "status": status,
        }

    def mark_event_notified(
        self,
        event: DiscoveredEvent,
        timestamp: datetime | None = None,
    ) -> None:
        ts = (timestamp or now_vn()).isoformat()
        existing = self.seen_events.get(event.event_key, {})
        self.seen_events[event.event_key] = {
            **existing,
            "notified_at": ts,
            "event_title": event.analysis.event_title,
            "registration_url": event.registration_url,
            "source_url": event.item.url,
            "diem_doan_status": event.analysis.diem_doan_status,
            "auto_reg_status": event.auto_reg_status,
            "event_time": event.analysis.event_time,
            "location": event.analysis.location,
            "summary": event.analysis.summary,
        }

    def prune(self, reference_time: datetime | None = None) -> int:
        """Drop entries older than retention_days to keep state file lightweight."""
        ref = reference_time or now_vn()
        cutoff = ref - timedelta(days=self.retention_days)
        removed = 0

        for store, date_key in ((self.seen_urls, "first_seen"), (self.seen_events, "notified_at")):
            expired_keys: list[str] = []
            for k, meta in store.items():
                parsed = parse_flexible_datetime(meta.get(date_key))
                if parsed and parsed < cutoff:
                    expired_keys.append(k)
            for k in expired_keys:
                del store[k]
                removed += 1
        return removed

    def save(self, reference_time: datetime | None = None) -> None:
        """Prune expired entries and write state atomically to JSON."""
        self.prune(reference_time=reference_time)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "version": 1,
            "updated_at": (reference_time or now_vn()).isoformat(),
            "seen_urls": self.seen_urls,
            "seen_events": self.seen_events,
        }
        tmp_path = self.path.with_suffix(".tmp")
        with tmp_path.open("w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2, sort_keys=True)
            f.write("\n")
        tmp_path.replace(self.path)
