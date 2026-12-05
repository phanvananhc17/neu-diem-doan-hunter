"""Tests for NEU RSS and Faculty/Institute HTML web collector."""

import httpx

from neu_hunter.collectors.neu_web import NeuWebCollector
from neu_hunter.config import WebSiteTarget, WebSourcesConfig

SAMPLE_RSS = """<?xml version="1.0" encoding="UTF-8"?>
<rss version="2.0">
  <channel>
    <title>Khoa Toán Kinh Tế NEU</title>
    <item>
      <title>Mở đơn đăng ký Tọa đàm AI Agents &amp; Cộng 5 điểm Đoàn</title>
      <link>https://mfe.neu.edu.vn/toa-dam-ai-agents-2026/</link>
      <pubDate>Thu, 04 Dec 2026 08:00:00 +0700</pubDate>
      <description><![CDATA[<p>Đăng ký ngay tại <a href="https://forms.gle/MfeEvent2026">Form đăng ký</a></p>]]></description>
    </item>
  </channel>
</rss>
"""

SAMPLE_LISTING_HTML = """<!DOCTYPE html>
<html>
  <head><title>Đoàn Thanh niên NEU</title></head>
  <body>
    <main>
      <article>
        <h3><a href="/vi/su-kien-tuan-le-diem-doan-2026">Tuần lễ Điểm Đoàn NEU: Mở đơn nộp minh chứng và đăng ký tham gia</a></h3>
        <span class="date">04/12/2026</span>
      </article>
      <article>
        <a href="/lien-he">Liên hệ</a>
      </article>
    </main>
  </body>
</html>
"""

SAMPLE_DETAIL_HTML = """<!DOCTYPE html>
<html>
  <body>
    <article class="entry-content">
      <h1>Tuần lễ Điểm Đoàn NEU 2026</h1>
      <p>Đoàn Thanh niên NEU thông báo mở đơn đăng ký và nộp minh chứng cộng từ 5 đến 15 điểm Đoàn.</p>
      <p>Sinh viên điền thông tin tại: <a href="https://docs.google.com/forms/d/e/YouthDetailForm/viewform">Link Form đăng ký</a></p>
    </article>
  </body>
</html>
"""


def test_neu_web_collector_parses_rss_and_html_and_enriches_detail():
    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if url == "https://mfe.neu.edu.vn/feed/":
            return httpx.Response(200, text=SAMPLE_RSS)
        if url == "https://mfe.neu.edu.vn/toa-dam-ai-agents-2026/":
            return httpx.Response(200, text=SAMPLE_DETAIL_HTML)
        if url == "https://youth.neu.edu.vn/":
            return httpx.Response(200, text=SAMPLE_LISTING_HTML)
        if url == "https://youth.neu.edu.vn/vi/su-kien-tuan-le-diem-doan-2026":
            return httpx.Response(200, text=SAMPLE_DETAIL_HTML)
        return httpx.Response(404)

    cfg = WebSourcesConfig(
        enabled=True,
        max_workers=2,
        sites=[
            WebSiteTarget(
                name="Khoa Toán kinh tế",
                url="https://mfe.neu.edu.vn/",
                feed_url="https://mfe.neu.edu.vn/feed/",
                mode="auto",
                priority="normal",
            ),
            WebSiteTarget(
                name="Đoàn Thanh niên NEU",
                url="https://youth.neu.edu.vn/",
                mode="html",
                priority="high",
            ),
        ],
    )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        collector = NeuWebCollector(config=cfg, http_client=client)
        items, errors = collector.collect_all()

    assert errors == []
    assert len(items) == 2

    by_source = {it.source_name: it for it in items}
    rss_item = by_source["Khoa Toán kinh tế"]
    assert rss_item.source_type == "neu_rss"
    assert "https://forms.gle/MfeEvent2026" in rss_item.extracted_links

    html_item = by_source["Đoàn Thanh niên NEU"]
    assert html_item.source_type == "neu_web"
    assert "https://docs.google.com/forms/d/e/YouthDetailForm/viewform" in html_item.extracted_links
    assert "nộp minh chứng" in html_item.content
