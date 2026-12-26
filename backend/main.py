"""FastAPI 入口：提供会话接口，并托管前端页面。"""

from __future__ import annotations

import logging
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles

from backend.agent import build_response, handle_chat, start_session
from backend.config import ROOT_DIR, settings
from backend.db import OVERALL_SEQ, load_evaluations, save_evaluations, slot_eval_seq
from backend.memory import store
from backend.models import (
    ChatRequest,
    DeleteResponse,
    HistoryResponse,
    ReviewMessage,
    ReviewResponse,
    ReviewSaveRequest,
    ReviewSlot,
    SessionCreateRequest,
    SessionResponse,
)
from backend.sop import SOP_ORDER, has_prefill_content

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("travel_agent")

settings.validate()

app = FastAPI(title="旅游定制顾问小样", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

FRONTEND_DIR = ROOT_DIR / "frontend"


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok", "model": settings.llm_model}


@app.post("/api/sessions", response_model=SessionResponse)
def create_session(payload: SessionCreateRequest) -> SessionResponse:
    prefill_fields = payload.prefill_fields.model_dump() if payload.prefill_fields else {}
    if payload.mode == "prefill" and not has_prefill_content(prefill_fields, payload.prefill_text):
        raise HTTPException(status_code=400, detail="请至少填写一项前期已经了解到的需求。")
    session = store.create(payload.mode)
    try:
        result = start_session(session, payload.prefill_text.strip(), prefill_fields)
        store.save(session)
        return result
    except Exception as exc:
        logger.exception("创建会话失败")
        raise HTTPException(status_code=500, detail=f"创建会话失败：{exc}") from exc


@app.post("/api/sessions/{session_id}/chat", response_model=SessionResponse)
def chat(session_id: str, payload: ChatRequest) -> SessionResponse:
    session = store.get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="会话不存在，请重新开始。")
    try:
        result = handle_chat(session, payload.message)
        store.save(session)
        return result
    except Exception as exc:
        logger.exception("聊天处理失败")
        raise HTTPException(status_code=500, detail=f"聊天处理失败：{exc}") from exc


@app.get("/api/sessions", response_model=HistoryResponse)
def list_sessions() -> HistoryResponse:
    return HistoryResponse(items=store.list_history())


@app.get("/api/sessions/{session_id}", response_model=SessionResponse)
def get_session(session_id: str) -> SessionResponse:
    session = store.get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="会话不存在，请重新开始。")
    return build_response(session)


def _review_payload(session_id: str) -> ReviewResponse:
    session = store.get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="会话不存在，请重新开始。")
    comments = load_evaluations(session_id)
    messages = []
    for index, item in enumerate(session.messages):
        seq = int(item.get("seq", index))
        messages.append(
            ReviewMessage(
                seq=seq,
                role=item["role"],
                content=item["content"],
                comment=comments.get(seq, ""),
            )
        )
    notebook = build_response(session).notebook
    slots = []
    for slot in notebook.slots:
        slots.append(
            ReviewSlot(
                **slot.model_dump(),
                comment=comments.get(slot_eval_seq(slot.id), ""),
            )
        )
    notes = list((session.notebook or {}).get("notes") or [])
    return ReviewResponse(
        session_id=session.session_id,
        title=session.history_title(),
        overall=comments.get(OVERALL_SEQ, ""),
        messages=messages,
        notebook=notebook,
        slots=slots,
        notes=notes,
    )


def _export_text(review: ReviewResponse) -> str:
    """把对话、需求收集和评语收成一份方便以后对照的 TXT。"""
    lines = [
        f"对话：{review.title}",
        f"编号：{review.session_id}",
        "",
        "【对话】",
    ]
    speaker = {"guest": "客人", "assistant": "小满", "system": "系统"}
    for item in review.messages:
        lines.append(f"{speaker.get(item.role, item.role)}：{item.content}")
        if item.comment:
            lines.append(f"评语：{item.comment}")
        lines.append("")

    lines.append("【需求收集】")
    status_text = {"empty": "未收集", "partial": "待补全", "filled": "已记住"}
    slot_map = {slot.id: slot for slot in review.slots}
    # 按客户规定的收集顺序写出，方便以后对照 SOP。
    ordered_ids = [slot_id for slot_id in SOP_ORDER if slot_id in slot_map]
    if not ordered_ids:
        ordered_ids = [slot.id for slot in review.slots]
    for slot_id in ordered_ids:
        slot = slot_map[slot_id]
        display = slot.display or "还没问到"
        lines.append(
            f"{slot.order}. {slot.title}：{display}"
            f"（{status_text.get(slot.status, slot.status)}"
            f"{'，' + slot.source if slot.source else ''}）"
        )
        if slot.evidence:
            lines.append("依据：" + slot.evidence)
        if slot.missing_hint:
            lines.append(slot.missing_hint)
        if slot.comment:
            lines.append(f"评语：{slot.comment}")
        lines.append("")
    if review.notes:
        lines.append("补充备注：" + "；".join(review.notes))
        lines.append("")

    lines.append("【总评】")
    lines.append(review.overall or "暂无")
    lines.append("")
    return "\n".join(lines)


@app.get("/api/sessions/{session_id}/review", response_model=ReviewResponse)
def get_review(session_id: str) -> ReviewResponse:
    """打开评价页。评价时只看这段对话，不继续聊天。"""
    return _review_payload(session_id)


@app.put("/api/sessions/{session_id}/review", response_model=ReviewResponse)
def save_review(session_id: str, payload: ReviewSaveRequest) -> ReviewResponse:
    """保存整段总评，以及某一句的评语。"""
    if store.get(session_id) is None:
        raise HTTPException(status_code=404, detail="会话不存在，请重新开始。")
    comments = [item.model_dump() for item in payload.comments]
    for item in payload.slot_comments:
        comments.append({"seq": slot_eval_seq(item.id), "comment": item.comment})
    save_evaluations(session_id, payload.overall, comments)
    return _review_payload(session_id)


@app.get("/api/sessions/{session_id}/export")
def export_review(session_id: str) -> Response:
    """导出这段对话、需求收集和评语，TXT 格式。"""
    review = _review_payload(session_id)
    filename = f"chat-review-{session_id[:8]}.txt"
    return Response(
        content=_export_text(review).encode("utf-8"),
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.delete("/api/sessions/{session_id}", response_model=DeleteResponse)
def delete_session(session_id: str) -> DeleteResponse:
    """删除一段对话。删掉后左边历史里也不会再出现。"""
    deleted = store.delete(session_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="会话不存在，请重新开始。")
    return DeleteResponse(session_id=session_id)


@app.get("/")
def index() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "index.html")


if FRONTEND_DIR.exists():
    app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")
