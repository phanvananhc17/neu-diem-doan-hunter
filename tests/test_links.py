"""Unit tests for URL normalization and registration Form link extraction."""

from neu_hunter.utils.links import (
    clean_extracted_url,
    extract_urls_from_text,
    is_safe_http_url,
    normalize_url,
    pick_best_registration_url,
    rank_registration_links,
)


def test_normalize_url_strips_tracking_params():
    raw = "https://www.facebook.com/YouthNEU/posts/12345/?fbclid=IwAR999&utm_source=fb&__tn__=abc"
    assert normalize_url(raw) == "https://www.facebook.com/YouthNEU/posts/12345"


def test_extract_urls_from_text_cleans_punctuation():
    text = (
        "Đăng ký ngay tại: https://forms.gle/AbCdEf123456! "
        "Xem thêm ở (www.youth.neu.edu.vn/su-kien)."
    )
    urls = extract_urls_from_text(text)
    assert urls == [
        "https://forms.gle/AbCdEf123456",
        "https://www.youth.neu.edu.vn/su-kien",
    ]


def test_rank_registration_links_prefers_google_forms_over_social():
    links = [
        "https://www.facebook.com/YouthNEU/",
        "https://neu.edu.vn/image.jpg",
        "https://bit.ly/neu-talkshow-2026",
        "https://docs.google.com/forms/d/e/1FAIpQLSeXYZ/viewform",
    ]
    text = "Link đăng ký tham gia sự kiện cộng điểm Đoàn: https://docs.google.com/forms/d/e/1FAIpQLSeXYZ/viewform"
    ranked = rank_registration_links(links, text=text, source_url="https://www.facebook.com/YouthNEU/posts/1")
    assert ranked[0].url == "https://docs.google.com/forms/d/e/1FAIpQLSeXYZ/viewform"
    assert ranked[0].score >= 100
    assert all("facebook.com" not in r.url for r in ranked)
    assert all(not r.url.endswith(".jpg") for r in ranked)


def test_pick_best_registration_url_rejects_ai_hallucinated_link():
    candidates = ["https://forms.gle/RealFormNEU2026"]
    picked = pick_best_registration_url(
        ai_url="https://docs.google.com/forms/d/e/FAKE_HALLUCINATED/viewform",
        candidate_links=candidates,
        text="Link đăng ký: https://forms.gle/RealFormNEU2026",
        source_url="https://youth.neu.edu.vn/bai-viet-1",
    )
    assert picked == "https://forms.gle/RealFormNEU2026"


def test_is_safe_http_url_rejects_javascript():
    assert is_safe_http_url("https://forms.gle/abc") is True
    assert is_safe_http_url("javascript:alert(1)") is False
    assert clean_extracted_url("mailto:doanthanhnien@neu.edu.vn", base_url="https://youth.neu.edu.vn/") is None
