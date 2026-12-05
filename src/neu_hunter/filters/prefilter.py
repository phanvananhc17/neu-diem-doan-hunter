"""Fast accent-insensitive pre-filter before sending candidates to Gemini AI."""

from __future__ import annotations

from neu_hunter.config import PrefilterConfig
from neu_hunter.models import RawItem
from neu_hunter.utils.links import rank_registration_links
from neu_hunter.utils.text import strip_vietnamese_accents


class EventPrefilter:
    """Filters out obviously unrelated news posts before invoking Gemini AI."""

    def __init__(self, config: PrefilterConfig) -> None:
        self.config = config
        self._positive = [strip_vietnamese_accents(k) for k in config.positive_keywords if k.strip()]
        self._negative_prefixes = [
            strip_vietnamese_accents(k) for k in config.negative_title_prefixes if k.strip()
        ]

    def is_candidate(self, item: RawItem) -> bool:
        """Return True if the item is worth evaluating with Gemini AI."""
        if not self.config.enabled:
            return True

        norm_title = strip_vietnamese_accents(item.title)
        norm_full = strip_vietnamese_accents(item.combined_text())

        if not norm_full:
            return False

        # Reject obvious past recaps or pure admin notices unless explicitly mentioning điểm Đoàn
        explicit_diem_doan = any(
            kw in norm_full for kw in ("diem doan", "diem hoat dong doan", "tuan le diem doan", "quy doi diem")
        )
        if not explicit_diem_doan:
            for neg in self._negative_prefixes:
                if norm_title.startswith(neg):
                    return False

        # Always keep posts with explicit registration Form links (Google Forms / MS Forms / shorteners)
        ranked_forms = rank_registration_links(
            item.extracted_links,
            text=item.combined_text(),
            source_url=item.url,
        )
        if ranked_forms and ranked_forms[0].score >= 80:
            return True

        # Always keep explicit keyword matches
        if any(kw in norm_full for kw in self._positive):
            return True

        # High-priority Facebook Search items already matched a Diem Doan keyword on Facebook
        if item.source_type == "facebook_search":
            return True

        return False
