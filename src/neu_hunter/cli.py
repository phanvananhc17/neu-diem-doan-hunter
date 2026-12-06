"""Command-line interface for NEU Diem Doan Hunter."""

from __future__ import annotations

import argparse
import logging
import sys
import time
from pathlib import Path

from neu_hunter.config import AppSettings, load_sources_config
from neu_hunter.notifier.github_issue_notifier import GitHubIssueNotifier
from neu_hunter.notifier.gmail_notifier import (
    GmailNotifier,
    build_sample_test_event,
    render_html_email,
)
from neu_hunter.pipeline import DiemDoanHunterPipeline
from neu_hunter.utils.text import now_vn


def setup_logging(level: str = "INFO") -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)


def cmd_run(args: argparse.Namespace) -> int:
    settings = AppSettings()
    setup_logging(args.log_level or settings.log_level)
    config_path = args.config or settings.config_path
    sources = load_sources_config(config_path)

    preview_path = args.preview_html
    if args.dry_run and not preview_path:
        preview_path = "output/preview_email.html"

    pipeline = DiemDoanHunterPipeline(settings=settings, sources=sources)
    events, stats = pipeline.run(
        dry_run=args.dry_run,
        skip_facebook=args.skip_facebook,
        skip_web=args.skip_web,
        preview_html_path=preview_path,
    )

    print("\n" + "=" * 64)
    print("🎓 KẾT QUẢ QUÉT SỰ KIỆN ĐIỂM ĐOÀN NEU")
    print("=" * 64)
    print(f"• Facebook Fanpages : {stats.facebook_pages_fetched} bài")
    print(f"• Facebook Search   : {stats.facebook_search_fetched} bài")
    print(f"• Website / RSS NEU : {stats.web_fetched} bài")
    print(f"• Bỏ qua đã quét    : {stats.skipped_already_seen}")
    print(f"• Bỏ qua sơ bộ/cũ   : {stats.skipped_prefilter + stats.skipped_too_old}")
    print(f"• Gửi tới AI        : {stats.sent_to_gemini}")
    print(f"• Sự kiện mới đạt   : {len(events)} (trùng sự kiện: {stats.deduped_events})")
    print(f"• Đã gửi thông báo  : {stats.notified_events}")
    if stats.errors:
        print(f"• Cảnh báo / Lỗi    : {len(stats.errors)}")
        for err in stats.errors[:10]:
            print(f"   - {err}")

    if events:
        print("\n📌 DANH SÁCH SỰ KIỆN PHÁT HIỆN:")
        for i, ev in enumerate(events, 1):
            badge = "✅ CHẮC CHẮN" if ev.analysis.diem_doan_status == "confirmed" else "⭐ TIỀM NĂNG"
            pts = f" | {ev.analysis.points_info}" if ev.analysis.points_info else ""
            print(f"  {i}. [{badge}{pts}] {ev.analysis.event_title}")
            if ev.registration_url:
                print(f"     📝 Form đăng ký : {ev.registration_url}")
            print(f"     🔗 Nguồn gốc    : {ev.item.url}")
    else:
        print("\nℹ️ Không phát hiện sự kiện Điểm Đoàn mới nào trong lượt quét này.")

    notif_failed = any("Lỗi gửi Gmail" in e or "Lỗi gửi thông báo qua GitHub" in e for e in stats.errors)
    return 1 if notif_failed else 0


def cmd_test_email(args: argparse.Namespace) -> int:
    settings = AppSettings()
    setup_logging(args.log_level or settings.log_level)
    sample = [build_sample_test_event()]

    if args.preview_only:
        out_path = Path(args.preview_html or "output/test_email.html")
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(render_html_email(sample, is_test=True), encoding="utf-8")
        print(f"✅ Đã xuất file xem trước HTML tại: {out_path}")
        return 0

    if settings.has_gmail_credentials():
        notifier = GmailNotifier(
            gmail_user=settings.gmail_user,
            gmail_app_password=settings.gmail_app_password,
            recipients=settings.recipient_list(),
        )
        notifier.send_events(sample, is_test=True)
        print(f"✅ Đã gửi email kiểm thử qua Gmail SMTP tới: {', '.join(settings.recipient_list())}")
        return 0

    gh_notifier = GitHubIssueNotifier(
        github_token=settings.github_token,
        repository=settings.github_repository,
        owner_login=settings.github_repository_owner,
    )
    if gh_notifier.is_configured():
        issue_url = gh_notifier.send_events(sample, is_test=True)
        print(f"✅ Đã gửi thông báo kiểm thử Zero-Secret qua GitHub (gửi về email GitHub của bạn): {issue_url}")
        return 0

    raise RuntimeError("Cần cấu hình Gmail SMTP hoặc chạy trong GitHub Actions (có sẵn GITHUB_TOKEN).")


def cmd_validate_config(args: argparse.Namespace) -> int:
    settings = AppSettings()
    config_path = args.config or settings.config_path
    sources = load_sources_config(config_path)

    ai_mode = (
        f"Google Gemini ({settings.gemini_model})"
        if settings.gemini_api_key
        else (
            f"GitHub Models Zero-Secret ({settings.github_models_model})"
            if settings.github_token
            else "Bộ lọc quy tắc tự động"
        )
    )
    notif_mode = (
        f"Gmail SMTP ({', '.join(settings.recipient_list())})"
        if settings.has_gmail_credentials()
        else (
            f"GitHub Email Notification -> @{settings.github_repository_owner or settings.github_repository}"
            if (settings.github_token and settings.github_repository)
            else "Chưa đặt (chỉ lưu local)"
        )
    )

    print(f"✅ File cấu hình hợp lệ: {config_path}")
    print(f"   - Facebook Fanpages : {len(sources.apify.pages_scraper.pages)}")
    print(f"   - Từ khóa FB Search : {len(sources.apify.search_scraper.keywords)}")
    print(f"   - Website / RSS NEU : {len(sources.web_sources.sites)}")
    print(f"   - Chế độ lọc AI     : {ai_mode}")
    print(f"   - Kênh nhận thông báo: {notif_mode}")
    print(f"   - APIFY_API_TOKEN   : {'Đã cấu hình' if settings.apify_api_token else 'Tạm bỏ qua (vẫn quét 34 trang NEU)'}")
    return 0


def cmd_daemon(args: argparse.Namespace) -> int:
    settings = AppSettings()
    setup_logging(args.log_level or settings.log_level)
    interval_minutes = args.interval_minutes
    interval_seconds = int(interval_minutes * 60)
    logger = logging.getLogger(__name__)
    logger.info(
        "Khởi chạy chế độ daemon — tự động săn sự kiện mỗi %.1f phút (%.2f giờ).",
        interval_minutes,
        interval_minutes / 60,
    )

    while True:
        logger.info("Bắt đầu lượt quét lúc %s", now_vn().strftime("%Y-%m-%d %H:%M:%S GMT+7"))
        try:
            cmd_run(args)
        except Exception as exc:
            logger.exception("Lỗi không mong muốn trong lượt quét daemon: %s", exc)
        logger.info("Ngủ %d giây trước lượt quét tiếp theo...", interval_seconds)
        time.sleep(interval_seconds)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="neu-hunter",
        description="Bộ công cụ tự động săn sự kiện Điểm Đoàn NEU mỗi 3.5 tiếng.",
    )
    parser.add_argument("--config", help="Đường dẫn tới file sources.yaml")
    parser.add_argument("--log-level", choices=["DEBUG", "INFO", "WARNING", "ERROR"], help="Mức log")

    sub = parser.add_subparsers(dest="command", required=True)

    p_run = sub.add_parser("run", help="Chạy 1 lượt quét đầy đủ")
    p_run.add_argument("--dry-run", action="store_true", help="Chạy thử: không gửi thông báo, không ghi state")
    p_run.add_argument("--skip-facebook", action="store_true", help="Bỏ qua quét Facebook qua Apify")
    p_run.add_argument("--skip-web", action="store_true", help="Bỏ qua quét Website/RSS Khoa/Viện NEU")
    p_run.add_argument("--preview-html", help="Đường dẫn lưu bản xem trước email HTML")
    p_run.set_defaults(func=cmd_run)

    p_test = sub.add_parser("test-email", help="Gửi thông báo mẫu kiểm tra Gmail / GitHub Email")
    p_test.add_argument("--preview-only", action="store_true", help="Chỉ xuất file HTML mẫu, không gửi")
    p_test.add_argument("--preview-html", help="Đường dẫn lưu file HTML mẫu")
    p_test.set_defaults(func=cmd_test_email)

    p_val = sub.add_parser("validate-config", help="Kiểm tra tính hợp lệ của config/sources.yaml và chế độ chạy")
    p_val.set_defaults(func=cmd_validate_config)

    p_daemon = sub.add_parser("daemon", help="Chạy lặp liên tục trên VPS/Docker (mặc định 210 phút = 3.5 tiếng)")
    p_daemon.add_argument(
        "--interval-minutes",
        type=float,
        default=210.0,
        help="Chu kỳ quét tính bằng phút (mặc định 210 = 3.5h)",
    )
    p_daemon.add_argument("--dry-run", action="store_true", help="Chạy thử không gửi thông báo")
    p_daemon.add_argument("--skip-facebook", action="store_true", help="Bỏ qua quét Facebook")
    p_daemon.add_argument("--skip-web", action="store_true", help="Bỏ qua quét Website/RSS")
    p_daemon.add_argument("--preview-html", help="Đường dẫn lưu bản xem trước email HTML")
    p_daemon.set_defaults(func=cmd_daemon)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
