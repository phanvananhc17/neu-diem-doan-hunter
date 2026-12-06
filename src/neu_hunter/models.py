"""Core domain data models for NEU Diem Doan Hunter."""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

SourceType = Literal["facebook_page", "facebook_search", "neu_rss", "neu_web"]
PriorityLevel = Literal["high", "normal"]
DiemDoanStatus = Literal["confirmed", "likely", "unlikely"]


class RawItem(BaseModel):
    """Normalized raw post or article fetched from Facebook (Apify) or NEU websites/RSS."""

    source_type: SourceType
    source_name: str
    url: str
    title: str = ""
    content: str = ""
    author: str = ""
    published_at: datetime | None = None
    extracted_links: list[str] = Field(default_factory=list)
    priority: PriorityLevel = "normal"
    external_id: str | None = None

    def combined_text(self) -> str:
        """Return combined title and content text for filtering and AI analysis."""
        parts = [p.strip() for p in (self.title, self.content) if p and p.strip()]
        return "\n\n".join(parts)


class EventAnalysis(BaseModel):
    """Structured output returned by Gemini AI for a candidate post/article."""

    is_neu_diem_doan_event: bool = Field(
        description=(
            "True nếu đây là sự kiện/hoạt động/tuần lễ minh chứng dành cho sinh viên NEU "
            "(hoặc sinh viên NEU tham gia được) sắp diễn ra / đang mở đăng ký và có cộng hoặc "
            "nhiều khả năng cộng Điểm Đoàn / Điểm hoạt động Đoàn."
        )
    )
    diem_doan_status: DiemDoanStatus = Field(
        description=(
            "'confirmed' nếu bài viết ghi rõ có cộng điểm Đoàn / điểm hoạt động Đoàn / quy đổi điểm Đoàn; "
            "'likely' nếu là sự kiện chính thức của Đoàn/Hội/LCĐ/CLB/Khoa/Viện NEU đang mở đơn tham gia; "
            "'unlikely' nếu không liên quan hoặc đã kết thúc / chỉ là tin tổng kết."
        )
    )
    confidence: float = Field(
        ge=0.0,
        le=1.0,
        description="Độ tin cậy từ 0.0 đến 1.0.",
    )
    event_title: str = Field(
        description="Tên sự kiện ngắn gọn, rõ ràng bằng tiếng Việt."
    )
    organizer: str = Field(
        default="",
        description="Đơn vị tổ chức (VD: Đoàn Thanh niên NEU, LCĐ Khoa CNTT, CLB YEC...).",
    )
    points_info: str | None = Field(
        default=None,
        description="Thông tin số điểm Đoàn nếu có nêu (VD: '+5 điểm Đoàn', '5-15 điểm quy đổi').",
    )
    event_time: str | None = Field(
        default=None,
        description="Thời gian diễn ra sự kiện (VD: '18h00 thứ Năm, 10/12/2026').",
    )
    registration_deadline: str | None = Field(
        default=None,
        description="Hạn chót mở/đóng đơn đăng ký nếu có nêu.",
    )
    location: str | None = Field(
        default=None,
        description="Địa điểm hoặc hình thức tổ chức (VD: 'Hội trường A2 NEU', 'Online qua Zoom').",
    )
    registration_url: str | None = Field(
        default=None,
        description=(
            "Link Form đăng ký trực tiếp (Google Forms, Microsoft Forms, link rút gọn tới form...) "
            "CHỈ chọn từ các đường dẫn có thật trong bài viết/danh sách link đính kèm. "
            "Không tự bịa link; nếu không có link form thì trả về null."
        ),
    )
    has_penalty_risk: bool = Field(
        default=False,
        description=(
            "True nếu bài viết nêu quy định phạt/trừ điểm Đoàn, trừ điểm rèn luyện, "
            "cấm/hạn chế đăng ký (blacklist) khi đăng ký mà vắng mặt, hoặc có thu phí/đặt cọc."
        ),
    )
    penalty_note: str | None = Field(
        default=None,
        description="Chi tiết quy định điểm phạt / trừ điểm / thu phí nếu có.",
    )
    summary: str = Field(
        default="",
        description="Tóm tắt 2-3 câu ngắn gọn nội dung sự kiện và quyền lợi cho sinh viên NEU.",
    )
    reason: str = Field(
        default="",
        description="Giải thích ngắn lý do chấp nhận hoặc loại bỏ bài viết.",
    )


class DiscoveredEvent(BaseModel):
    """Final verified event ready for notification and deduplication storage."""

    event_key: str
    item: RawItem
    analysis: EventAnalysis
    registration_url: str | None = None
    discovered_at: datetime
    auto_reg_status: str = "disabled"
    auto_reg_reason: str = ""
    auto_reg_fields: dict[str, str] = Field(default_factory=dict)


class RunStats(BaseModel):
    """Execution telemetry for a single hunting run."""

    facebook_pages_fetched: int = 0
    facebook_search_fetched: int = 0
    web_fetched: int = 0
    skipped_already_seen: int = 0
    skipped_too_old: int = 0
    skipped_prefilter: int = 0
    sent_to_gemini: int = 0
    gemini_accepted: int = 0
    deduped_events: int = 0
    auto_registered_events: int = 0
    blocked_penalty_events: int = 0
    notified_events: int = 0
    errors: list[str] = Field(default_factory=list)
