"""Tests for Zero-Secret Mode (built-in GitHub Models AI + GitHub Issue Email Notification)."""

import json
from datetime import datetime

import httpx

from neu_hunter.ai.gemini_filter import GeminiEventFilter
from neu_hunter.config import AppSettings, PrefilterConfig, SourcesConfig
from neu_hunter.models import EventAnalysis, RawItem
from neu_hunter.notifier.github_issue_notifier import (
    GitHubIssueNotifier,
    render_github_issue_markdown,
)
from neu_hunter.notifier.gmail_notifier import build_sample_test_event
from neu_hunter.pipeline import DiemDoanHunterPipeline
from neu_hunter.utils.text import VN_TZ


def test_github_models_zero_secret_inference():
    sample_response = EventAnalysis(
        is_neu_diem_doan_event=True,
        diem_doan_status="confirmed",
        confidence=0.91,
        event_title="Hội thảo Chuyển đổi số NEU 2026",
        organizer="Đoàn Thanh niên NEU",
        points_info="+5 điểm Đoàn",
        registration_url="https://forms.gle/NEUZeroSecretForm",
        summary="Sự kiện cộng 5 điểm Đoàn cho sinh viên NEU.",
    )

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://models.github.ai/inference/chat/completions"
        assert request.headers["Authorization"] == "Bearer ghs_builtin_token"
        body = json.loads(request.content.decode())
        assert body["model"] == "openai/gpt-4o-mini"
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": sample_response.model_dump_json()}}]},
        )

    item = RawItem(
        source_type="neu_web",
        source_name="Đoàn Thanh niên NEU",
        url="https://youth.neu.edu.vn/su-kien-cds",
        title="Hội thảo Chuyển đổi số NEU (+5 điểm Đoàn)",
        content="Đăng ký tại https://forms.gle/NEUZeroSecretForm",
        extracted_links=["https://forms.gle/NEUZeroSecretForm"],
    )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        ai = GeminiEventFilter(
            api_key="",
            github_token="ghs_builtin_token",
            http_client=client,
        )
        analysis, reg_url = ai.analyze(item)

    assert analysis.is_neu_diem_doan_event is True
    assert reg_url == "https://forms.gle/NEUZeroSecretForm"


def test_github_issue_notifier_mentions_owner_and_includes_form_cta():
    event = build_sample_test_event()
    md = render_github_issue_markdown([event], owner_login="phanvananhc17", is_test=True)
    assert "@phanvananhc17" in md
    assert "📝 MỞ FORM ĐĂNG KÝ NGAY →" in md
    assert event.registration_url in md

    captured: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == "https://api.github.com/repos/phanvananhc17/neu-diem-doan-hunter/issues"
        captured.append(json.loads(request.content.decode()))
        return httpx.Response(
            201,
            json={"html_url": "https://github.com/phanvananhc17/neu-diem-doan-hunter/issues/1"},
        )

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        notifier = GitHubIssueNotifier(
            github_token="ghs_builtin",
            repository="phanvananhc17/neu-diem-doan-hunter",
            owner_login="phanvananhc17",
            http_client=client,
        )
        url = notifier.send_events([event])

    assert url == "https://github.com/phanvananhc17/neu-diem-doan-hunter/issues/1"
    assert "@phanvananhc17" in captured[0]["body"]


def test_pipeline_runs_end_to_end_in_zero_secret_mode(tmp_path):
    now = datetime(2026, 12, 5, 18, 0, tzinfo=VN_TZ)
    settings = AppSettings(
        apify_api_token="",
        gemini_api_key="",
        gmail_user="",
        gmail_app_password="",
        github_token="ghs_builtin_token",
        github_repository="phanvananhc17/neu-diem-doan-hunter",
        github_repository_owner="phanvananhc17",
        state_path=str(tmp_path / "seen.json"),
    )
    sources = SourcesConfig(
        prefilter=PrefilterConfig(enabled=True, positive_keywords=["diem doan"])
    )

    from unittest.mock import MagicMock

    web = MagicMock()
    web.collect_all.return_value = (
        [
            RawItem(
                source_type="neu_web",
                source_name="Đoàn Thanh niên NEU",
                url="https://youth.neu.edu.vn/new-event",
                title="Mở đơn Ngày hội Điểm Đoàn NEU 2026",
                content="Cộng +5 điểm Đoàn, đăng ký: https://forms.gle/ZeroSecret123",
                published_at=now,
                extracted_links=["https://forms.gle/ZeroSecret123"],
            )
        ],
        [],
    )
    gh_notifier = MagicMock()
    gh_notifier.is_configured.return_value = True

    ai = GeminiEventFilter(api_key="", github_token="")  # uses heuristic fallback cleanly
    pipeline = DiemDoanHunterPipeline(
        settings=settings,
        sources=sources,
        web_collector=web,
        ai_filter=ai,
        github_notifier=gh_notifier,
    )
    events, stats = pipeline.run(skip_facebook=True, reference_time=now)
    assert len(events) == 1
    assert stats.notified_events == 1
    gh_notifier.send_events.assert_called_once()
