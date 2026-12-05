"""Unit tests for accent-insensitive event prefilter."""

from neu_hunter.config import PrefilterConfig
from neu_hunter.filters.prefilter import EventPrefilter
from neu_hunter.models import RawItem


def _make_prefilter() -> EventPrefilter:
    return EventPrefilter(
        PrefilterConfig(
            enabled=True,
            positive_keywords=["diem doan", "hoi thao", "talkshow", "mo don", "hien mau"],
            negative_title_prefixes=["nhin lai", "tong ket", "lich thi", "thong bao tra bang"],
        )
    )


def test_prefilter_accepts_diem_doan_event():
    pf = _make_prefilter()
    item = RawItem(
        source_type="neu_web",
        source_name="Đoàn Thanh niên NEU",
        url="https://youth.neu.edu.vn/su-kien-1",
        title="Mở đơn đăng ký Talkshow Hướng nghiệp & Cộng Điểm Đoàn",
        content="Sinh viên tham gia được cộng +5 điểm Đoàn.",
    )
    assert pf.is_candidate(item) is True


def test_prefilter_rejects_recap_without_explicit_diem_doan():
    pf = _make_prefilter()
    item = RawItem(
        source_type="neu_rss",
        source_name="Khoa Toán kinh tế",
        url="https://mfe.neu.edu.vn/nhin-lai-hoi-thao",
        title="Nhìn lại Hội thảo Khoa học Quốc tế 2026 thành công rực rỡ",
        content="Sự kiện đã khép lại với nhiều ấn tượng đẹp.",
    )
    assert pf.is_candidate(item) is False


def test_prefilter_accepts_item_with_direct_google_form():
    pf = _make_prefilter()
    item = RawItem(
        source_type="facebook_page",
        source_name="NEU Youth",
        url="https://www.facebook.com/YouthNEU/posts/99",
        title="Thông báo chương trình mới dành cho K68",
        content="Điền link sau: https://forms.gle/abc123xyz",
        extracted_links=["https://forms.gle/abc123xyz"],
    )
    assert pf.is_candidate(item) is True


def test_prefilter_rejects_unrelated_admin_notice():
    pf = _make_prefilter()
    item = RawItem(
        source_type="neu_rss",
        source_name="Cổng thông tin NEU",
        url="https://neu.edu.vn/don-tiep-doan-khach",
        title="Lãnh đạo nhà trường tiếp đón đối tác quốc tế",
        content="Hai bên trao đổi hợp tác đào tạo trong năm tới.",
    )
    assert pf.is_candidate(item) is False
