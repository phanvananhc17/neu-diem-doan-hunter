"""Unit tests for Vietnamese text normalization and flexible date parsing."""

from neu_hunter.utils.text import parse_flexible_datetime, strip_vietnamese_accents


def test_strip_vietnamese_accents():
    assert strip_vietnamese_accents("Đoàn Thanh niên Đại học Kinh tế Quốc dân") == (
        "doan thanh nien dai hoc kinh te quoc dan"
    )


def test_parse_flexible_datetime_iso_never_swaps_month_day():
    dt = parse_flexible_datetime("2026-12-04T14:30:00+07:00")
    assert dt is not None
    assert (dt.year, dt.month, dt.day, dt.hour, dt.minute) == (2026, 12, 4, 14, 30)

    dt_utc = parse_flexible_datetime("2026-12-04T07:00:00Z")
    assert dt_utc is not None
    assert (dt_utc.year, dt_utc.month, dt_utc.day, dt_utc.hour) == (2026, 12, 4, 14)


def test_parse_flexible_datetime_vietnamese_and_rss_formats():
    dt1 = parse_flexible_datetime("04/12/2026 18:30")
    assert dt1 is not None
    assert (dt1.year, dt1.month, dt1.day, dt1.hour, dt1.minute) == (2026, 12, 4, 18, 30)

    dt2 = parse_flexible_datetime("26 tháng 11, 2026")
    assert dt2 is not None
    assert (dt2.year, dt2.month, dt2.day) == (2026, 11, 26)

    dt3 = parse_flexible_datetime("Thu, 04 Dec 2026 08:00:00 +0700")
    assert dt3 is not None
    assert (dt3.year, dt3.month, dt3.day, dt3.hour) == (2026, 12, 4, 8)
