"""前后端约定的数据结构。"""

from typing import Any, Literal, Optional

from pydantic import BaseModel, Field


class PrefillFields(BaseModel):
    """销售在其他渠道已经了解到的初步需求。没问到的可以留空。"""

    start_date: str = ""
    end_date: str = ""
    days: str = ""
    people_count: str = ""
    ages: str = ""
    destination: str = ""
    attractions: str = ""
    preference: str = ""
    origin: str = ""
    return_place: str = ""
    transport: str = ""
    hotel_standard: str = ""
    room_count: str = ""
    car_need: str = ""
    guide_need: str = ""
    extra_notes: str = ""


class SessionCreateRequest(BaseModel):
    """开始一次新会话。"""

    mode: Literal["new", "prefill"] = "new"
    prefill_text: str = ""
    prefill_fields: PrefillFields | None = None


class ChatRequest(BaseModel):
    """客人发来的一句话。"""

    message: str = Field(min_length=1)


class ChatMessage(BaseModel):
    """一条聊天记录。"""

    role: Literal["assistant", "guest", "system"]
    content: str
    seq: int = 0


class SlotView(BaseModel):
    """右侧栏里的一项 SOP。"""

    id: str
    order: int
    title: str
    status: Literal["empty", "partial", "filled"]
    source: str
    evidence: str = ""
    display: str
    missing_hint: str
    current: bool = False


class NotebookView(BaseModel):
    """右侧记忆栏需要的全部信息。"""

    stage: str
    stage_label: str
    next_slot_id: Optional[str] = None
    slots: list[SlotView]
    known_count: int
    total_count: int = 9
    summary: str = ""
    persona: Optional[dict[str, Any]] = None


class SessionResponse(BaseModel):
    """创建会话或继续聊天后的统一返回。"""

    session_id: str
    messages: list[ChatMessage]
    notebook: NotebookView
    saved_for_review: bool = False


class HistoryItem(BaseModel):
    """历史列表里的一条对话。"""

    session_id: str
    title: str
    preview: str
    mode: str
    updated_at: str
    message_count: int
    known_count: int
    saved_for_review: bool = False
    has_evaluation: bool = False


class HistoryResponse(BaseModel):
    """历史对话列表。"""

    items: list[HistoryItem]


class DeleteResponse(BaseModel):
    """删除对话后的返回。"""

    ok: bool = True
    session_id: str


class ReviewComment(BaseModel):
    """针对某一句的评语。"""

    seq: int
    comment: str = ""


class ReviewSlotComment(BaseModel):
    """针对需求收集某一项的评语。"""

    id: str
    comment: str = ""


class ReviewSaveRequest(BaseModel):
    """保存一段对话的评价。"""

    overall: str = ""
    comments: list[ReviewComment] = []
    slot_comments: list[ReviewSlotComment] = []


class ReviewMessage(BaseModel):
    """评价页里的一句对话。"""

    seq: int
    role: Literal["assistant", "guest", "system"]
    content: str
    comment: str = ""


class ReviewSlot(SlotView):
    """评价页里的一项需求收集结果。"""

    comment: str = ""


class ReviewResponse(BaseModel):
    """打开评价页时需要的内容。"""

    session_id: str
    title: str
    overall: str = ""
    messages: list[ReviewMessage]
    notebook: NotebookView | None = None
    slots: list[ReviewSlot] = []
    notes: list[str] = []
