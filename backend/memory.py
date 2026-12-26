"""会话记忆：需求本全量保留，近轮原文滑动保留，更早内容做摘要。"""

from __future__ import annotations

import logging
from datetime import datetime
from typing import Any
from uuid import uuid4

from backend.db import (
    delete_session_record,
    init_db,
    list_session_records,
    load_session_record,
    save_session_record,
    session_has_evaluation,
)
from backend.dates import date_from_stamp, normalize_notebook_dates
from backend.sop import empty_notebook, refresh_notebook

# 最近保留的原话条数。10 轮大约 20 条。
RECENT_MESSAGE_LIMIT = 20
# 超过这个条数就开始做摘要，避免把全部历史塞给模型。
SUMMARY_TRIGGER = 24

logger = logging.getLogger("travel_agent")


class SessionMemory:
    """一次演示会话的全部记忆。"""

    def __init__(self, mode: str) -> None:
        now = datetime.now().isoformat(timespec="seconds")
        self.session_id = uuid4().hex
        self.mode = mode
        self.stage = "collecting"
        self.notebook = empty_notebook()
        self.messages: list[dict[str, str]] = []
        self.summary = ""
        self.persona: dict[str, Any] | None = None
        self.created_at = now
        self.updated_at = now
        self.saved_for_review = False
        self.saved_at: str | None = None

    def add_message(self, role: str, content: str) -> None:
        self.messages.append({"role": role, "content": content})
        self.touch()

    def touch(self) -> None:
        self.updated_at = datetime.now().isoformat(timespec="seconds")

    def to_dict(self) -> dict[str, Any]:
        """把整段对话写成可保存的字典。"""
        return {
            "session_id": self.session_id,
            "mode": self.mode,
            "stage": self.stage,
            "notebook": self.notebook,
            "messages": self.messages,
            "summary": self.summary,
            "persona": self.persona,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "saved_for_review": self.saved_for_review,
            "saved_at": self.saved_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SessionMemory":
        """从存档恢复一次会话。"""
        session = cls(str(data.get("mode") or "new"))
        session.session_id = str(data.get("session_id") or session.session_id)
        session.stage = str(data.get("stage") or "collecting")
        session.notebook = data.get("notebook") or empty_notebook()
        session.messages = list(data.get("messages") or [])
        session.summary = str(data.get("summary") or "")
        session.persona = data.get("persona")
        session.created_at = str(data.get("created_at") or session.created_at)
        session.updated_at = str(data.get("updated_at") or session.updated_at)
        session.saved_for_review = bool(data.get("saved_for_review"))
        session.saved_at = data.get("saved_at")
        # 旧记录里如果还写着“下周五”，打开时按当时日期改成具体日子。
        normalize_notebook_dates(session.notebook, date_from_stamp(session.created_at))
        refresh_notebook(session.notebook, followup_required=session.stage == "collecting")
        return session

    def history_title(self) -> str:
        """给历史列表起一个好认的名字。"""
        refresh_notebook(self.notebook, followup_required=self.stage == "collecting")
        dest = str(self.notebook["items"]["5"]["fields"].get("destination") or "").strip()
        mode_label = "前期核对" if self.mode == "prefill" else "新客咨询"
        if dest:
            return f"{dest} · {mode_label}"
        for item in self.messages:
            if item.get("role") == "guest" and item.get("content"):
                text = item["content"].replace("\n", " ").strip()
                return text[:18] + ("…" if len(text) > 18 else "")
        return mode_label

    def history_preview(self) -> str:
        if not self.messages:
            return "还没有聊天内容"
        text = str(self.messages[-1].get("content") or "").replace("\n", " ").strip()
        return text[:36] + ("…" if len(text) > 36 else "")

    def recent_messages(self, limit: int = RECENT_MESSAGE_LIMIT) -> list[dict[str, str]]:
        return self.messages[-limit:]

    def archive_messages(self) -> list[dict[str, str]]:
        if len(self.messages) <= RECENT_MESSAGE_LIMIT:
            return []
        return self.messages[:-RECENT_MESSAGE_LIMIT]

    def needs_summary(self) -> bool:
        return len(self.messages) >= SUMMARY_TRIGGER

    def find_archive_snippets(self, query: str, limit: int = 4) -> list[str]:
        """客人提到很早以前的事时，从存档里把相关旧句子取回来。"""
        text = (query or "").strip()
        if not text:
            return []
        keys = [word for word in ["之前", "说过", "刚才", "记得", "改"] if word in text]
        snippets: list[str] = []
        for item in self.archive_messages():
            content = item["content"]
            hit = any(token in content for token in text.split() if len(token) >= 2)
            if keys or hit:
                speaker = "客人" if item["role"] == "guest" else "顾问"
                snippets.append(f"{speaker}：{content}")
            if len(snippets) >= limit:
                break
        return snippets

    def prompt_memory_block(self, latest_guest_text: str = "") -> str:
        """拼出本轮允许送给模型的记忆，长度保持稳定。"""
        recent_limit = RECENT_MESSAGE_LIMIT
        # 粗略按字数收缩，防止极端长句顶满上下文。
        recent = self.recent_messages(recent_limit)
        total_chars = sum(len(m["content"]) for m in recent) + len(self.summary)
        if total_chars > 6000:
            recent = self.recent_messages(12)
        if total_chars > 9000:
            recent = self.recent_messages(6)

        lines = ["【前情摘要】", self.summary or "暂无"]
        snippets = self.find_archive_snippets(latest_guest_text)
        if snippets:
            lines.append("【相关旧对话】")
            lines.extend(snippets)
        lines.append("【最近对话】")
        if not recent:
            lines.append("暂无")
        for item in recent:
            speaker = {"guest": "客人", "assistant": "顾问", "system": "系统"}.get(item["role"], item["role"])
            lines.append(f"{speaker}：{item['content']}")
        return "\n".join(lines)


class SessionStore:
    """会话先放内存，同时写入 SQLite，方便查看历史和后续点评。"""

    def __init__(self) -> None:
        self._sessions: dict[str, SessionMemory] = {}
        init_db()
        self._load_all()

    def create(self, mode: str) -> SessionMemory:
        session = SessionMemory(mode)
        self._sessions[session.session_id] = session
        return session

    def get(self, session_id: str) -> SessionMemory | None:
        session = self._sessions.get(session_id)
        if session:
            return session
        loaded = self._load_one(session_id)
        if loaded:
            self._sessions[session_id] = loaded
        return loaded

    def save(self, session: SessionMemory, saved_for_review: bool | None = None) -> None:
        """把当前对话写入 SQLite。失败时记日志，不打断聊天。"""
        session.touch()
        if saved_for_review is True:
            session.saved_for_review = True
            session.saved_at = session.updated_at
        try:
            save_session_record(session.to_dict(), saved_for_review=saved_for_review)
        except Exception:
            logger.exception("写入对话失败：%s", session.session_id)

    def delete(self, session_id: str) -> bool:
        """从内存和 SQLite 里删掉一段对话。"""
        existed = session_id in self._sessions or load_session_record(session_id) is not None
        self._sessions.pop(session_id, None)
        deleted = delete_session_record(session_id)
        return existed or deleted

    def list_history(self) -> list[dict[str, Any]]:
        """按最近更新时间列出历史对话。"""
        items = []
        for payload in list_session_records():
            session = self._sessions.get(payload["session_id"]) or SessionMemory.from_dict(payload)
            session.saved_for_review = bool(payload.get("saved_for_review"))
            session.saved_at = payload.get("saved_at")
            self._sessions[session.session_id] = session
            refresh_notebook(session.notebook, followup_required=session.stage == "collecting")
            known = sum(1 for slot in session.notebook["items"].values() if slot.get("status") == "filled")
            items.append(
                {
                    "session_id": session.session_id,
                    "title": session.history_title(),
                    "preview": session.history_preview(),
                    "mode": session.mode,
                    "updated_at": session.updated_at,
                    "message_count": len(session.messages),
                    "known_count": known,
                    "saved_for_review": session.saved_for_review,
                    "has_evaluation": session_has_evaluation(session.session_id),
                }
            )
        return items

    def _load_all(self) -> None:
        for payload in list_session_records():
            session = SessionMemory.from_dict(payload)
            self._sessions[session.session_id] = session

    def _load_one(self, session_id: str) -> SessionMemory | None:
        payload = load_session_record(session_id)
        if payload is None:
            return None
        try:
            return SessionMemory.from_dict(payload)
        except (TypeError, ValueError):
            logger.exception("读取对话存档失败：%s", session_id)
            return None


store = SessionStore()
