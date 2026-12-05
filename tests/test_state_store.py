"""Unit tests for JSON persistent deduplication state store."""

from datetime import datetime, timedelta

from neu_hunter.models import DiscoveredEvent, EventAnalysis, RawItem
from neu_hunter.storage.state_store import SeenStateStore, make_event_fingerprint
from neu_hunter.utils.text import VN_TZ


def test_state_store_roundtrip_and_dedup(tmp_path):
    state_file = tmp_path / "seen_events.json"
    store = SeenStateStore(path=state_file, retention_days=30)
    store.load()

    now = datetime(2026, 12, 4, 14, 0, tzinfo=VN_TZ)
    item = RawItem(
        source_type="facebook_page",
        source_name="NEU Youth",
        url="https://www.facebook.com/YouthNEU/posts/101?fbclid=xyz",
        title="Hội thảo AI NEU",
        content="Đăng ký ngay",
    )
    analysis = EventAnalysis(
        is_neu_diem_doan_event=True,
        diem_doan_status="confirmed",
        confidence=0.95,
        event_title="Hội thảo AI NEU 2026",
        registration_url="https://forms.gle/neuAI2026",
    )
    event_key = make_event_fingerprint(analysis.event_title, analysis.registration_url, None)
    event = DiscoveredEvent(
        event_key=event_key,
        item=item,
        analysis=analysis,
        registration_url=analysis.registration_url,
        discovered_at=now,
    )

    store.mark_item_seen(item, status="notified", timestamp=now)
    store.mark_event_notified(event, timestamp=now)
    store.save(reference_time=now)

    reloaded = SeenStateStore(path=state_file, retention_days=30)
    reloaded.load()

    # Same URL with different tracking param should be recognized as seen
    same_url_item = item.model_copy(update={"url": "https://www.facebook.com/YouthNEU/posts/101?utm_medium=social"})
    assert reloaded.is_item_seen(same_url_item) is True
    assert reloaded.is_event_seen(event_key) is True

    # Same form URL from a different website generates the identical event fingerprint
    cross_source_key = make_event_fingerprint("Tên hơi khác một chút", "https://forms.gle/neuAI2026?utm_source=web")
    assert cross_source_key == event_key


def test_state_store_prunes_old_entries(tmp_path):
    state_file = tmp_path / "seen_events.json"
    store = SeenStateStore(path=state_file, retention_days=30)
    old_time = datetime(2026, 9, 1, 10, 0, tzinfo=VN_TZ)
    recent_time = datetime(2026, 12, 4, 10, 0, tzinfo=VN_TZ)

    old_item = RawItem(source_type="neu_web", source_name="NEU", url="https://neu.edu.vn/old", title="Old")
    new_item = RawItem(source_type="neu_web", source_name="NEU", url="https://neu.edu.vn/new", title="New")

    store.mark_item_seen(old_item, status="ai_rejected", timestamp=old_time)
    store.mark_item_seen(new_item, status="ai_rejected", timestamp=recent_time)

    removed = store.prune(reference_time=recent_time + timedelta(hours=1))
    assert removed == 1
    assert store.is_item_seen(old_item) is False
    assert store.is_item_seen(new_item) is True
