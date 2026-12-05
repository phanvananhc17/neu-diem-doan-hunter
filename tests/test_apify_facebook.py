"""Tests for Apify Facebook Fanpages & Keyword Search collectors using httpx MockTransport."""

import json

import httpx

from neu_hunter.collectors.apify_facebook import ApifyFacebookCollector, normalize_actor_id
from neu_hunter.config import ApifyConfig, ApifyPagesConfig, ApifySearchConfig, FacebookPageTarget


def test_normalize_actor_id():
    assert normalize_actor_id("apify/facebook-posts-scraper") == "apify~facebook-posts-scraper"


def test_collect_fanpages_extracts_top_comment_form_link():
    captured_payloads: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v2/acts/apify~facebook-posts-scraper/runs":
            captured_payloads.append(json.loads(request.content.decode()))
            return httpx.Response(
                200,
                json={"data": {"id": "run_1", "status": "SUCCEEDED", "defaultDatasetId": "ds_1"}},
            )
        if request.url.path == "/v2/datasets/ds_1/items":
            return httpx.Response(
                200,
                json=[
                    {
                        "postId": "p_1001",
                        "url": "https://www.facebook.com/YouthNEU/posts/p_1001",
                        "facebookUrl": "https://www.facebook.com/YouthNEU/",
                        "pageName": "Đoàn Thanh niên NEU",
                        "text": "🔥 MỞ ĐƠN ĐĂNG KÝ HỘI THẢO CHUYỂN ĐỔI SỐ (+5 điểm Đoàn). Link ở comment!",
                        "time": "2026-12-04T08:00:00.000Z",
                        "topComments": [
                            {"text": "Link form đăng ký tại đây nhé các bạn: https://forms.gle/NEUForm1001"}
                        ],
                    }
                ],
            )
        return httpx.Response(404)

    config = ApifyConfig(
        enabled=True,
        pages_scraper=ApifyPagesConfig(
            enabled=True,
            pages=[
                FacebookPageTarget(
                    name="Đoàn Thanh niên Đại học Kinh tế Quốc dân",
                    url="https://www.facebook.com/YouthNEU/",
                    priority="high",
                )
            ],
            results_limit_per_page=5,
            only_posts_newer_than="2 days",
        ),
    )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        collector = ApifyFacebookCollector(api_token="apify_test_token", config=config, http_client=client)
        items = collector.collect_fanpages()

    assert len(items) == 1
    assert captured_payloads[0]["startUrls"] == [{"url": "https://www.facebook.com/YouthNEU/"}]
    assert items[0].source_name == "Đoàn Thanh niên Đại học Kinh tế Quốc dân"
    assert items[0].priority == "high"
    assert "https://forms.gle/NEUForm1001" in items[0].extracted_links
    assert "Bình luận nổi bật" in items[0].content


def test_collect_keyword_search_official_schema():
    captured_payloads: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v2/acts/apify~facebook-search-scraper/runs":
            captured_payloads.append(json.loads(request.content.decode()))
            return httpx.Response(
                200,
                json={"data": {"id": "run_2", "status": "SUCCEEDED", "defaultDatasetId": "ds_2"}},
            )
        if request.url.path == "/v2/datasets/ds_2/items":
            return httpx.Response(
                200,
                json=[
                    {
                        "id": "srch_1",
                        "url": "https://www.facebook.com/clb.yec.neu/posts/999",
                        "author": {"name": "CLB Nhà Kinh tế trẻ - YEC NEU"},
                        "text": "Workshop Tư duy Tài chính — Cộng +3 điểm Đoàn! Đăng ký: https://docs.google.com/forms/d/e/YEC123/viewform",
                        "timestamp": 1796360400,
                    }
                ],
            )
        return httpx.Response(404)

    config = ApifyConfig(
        enabled=True,
        search_scraper=ApifySearchConfig(
            enabled=True,
            keywords=["điểm đoàn NEU", "talkshow NEU điểm đoàn"],
            locations=["Hanoi"],
            results_limit=20,
        ),
    )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        collector = ApifyFacebookCollector(api_token="apify_test_token", config=config, http_client=client)
        items = collector.collect_keyword_search()

    assert len(items) == 1
    assert captured_payloads[0]["categories"] == ["điểm đoàn NEU", "talkshow NEU điểm đoàn"]
    assert captured_payloads[0]["searchType"] == "posts"
    assert items[0].source_type == "facebook_search"
    assert "https://docs.google.com/forms/d/e/YEC123/viewform" in items[0].extracted_links


def test_apify_skips_gracefully_without_token():
    config = ApifyConfig(
        enabled=True,
        pages_scraper=ApifyPagesConfig(
            pages=[FacebookPageTarget(name="YouthNEU", url="https://www.facebook.com/YouthNEU/")]
        ),
        search_scraper=ApifySearchConfig(keywords=["điểm đoàn NEU"]),
    )
    collector = ApifyFacebookCollector(api_token="", config=config)
    assert collector.collect_fanpages() == []
    assert collector.collect_keyword_search() == []
