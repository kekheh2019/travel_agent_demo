"""用 SQLite 记录对话。聊天内容会自动写入，也可以按会话删除。"""

from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from backend.config import DATA_DIR, ROOT_DIR

logger = logging.getLogger("travel_agent")
DB_PATH = DATA_DIR / "travel_agent.db"
LEGACY_SESSION_DIR = DATA_DIR / "sessions"


def connect() -> sqlite3.Connection:
    """每次操作单独开连接，避免多请求互相抢同一条连接。"""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db() -> None:
    """建表，并把以前的 JSON 存档迁进来。"""
    with connect() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS sessions (
                session_id TEXT PRIMARY KEY,
                mode TEXT NOT NULL,
                stage TEXT NOT NULL,
                notebook_json TEXT NOT NULL,
                summary TEXT NOT NULL DEFAULT '',
                persona_json TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                saved_for_review INTEGER NOT NULL DEFAULT 0,
                saved_at TEXT
            );

            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id TEXT NOT NULL,
                seq INTEGER NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (session_id) REFERENCES sessions(session_id)
            );

            CREATE INDEX IF NOT EXISTS idx_messages_session
            ON messages(session_id, seq);

            CREATE TABLE IF NOT EXISTS evaluations (
                session_id TEXT NOT NULL,
                message_seq INTEGER NOT NULL,
                comment TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL,
                PRIMARY KEY (session_id, message_seq),
                FOREIGN KEY (session_id) REFERENCES sessions(session_id)
            );
            """
        )
        conn.commit()
    migrate_legacy_json()


def save_session_record(payload: dict[str, Any], saved_for_review: bool | None = None) -> None:
    """写入或更新一整段对话。"""
    session_id = payload["session_id"]
    now = payload.get("updated_at") or datetime.now().isoformat(timespec="seconds")
    with connect() as conn:
        current = conn.execute(
            "SELECT saved_for_review, saved_at FROM sessions WHERE session_id = ?",
            (session_id,),
        ).fetchone()
        keep_saved = int(current["saved_for_review"]) if current else 0
        keep_saved_at = current["saved_at"] if current else None
        if saved_for_review is True:
            keep_saved = 1
            keep_saved_at = now
        elif saved_for_review is False:
            keep_saved = 0
            keep_saved_at = None

        conn.execute(
            """
            INSERT INTO sessions (
                session_id, mode, stage, notebook_json, summary, persona_json,
                created_at, updated_at, saved_for_review, saved_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(session_id) DO UPDATE SET
                mode = excluded.mode,
                stage = excluded.stage,
                notebook_json = excluded.notebook_json,
                summary = excluded.summary,
                persona_json = excluded.persona_json,
                updated_at = excluded.updated_at,
                saved_for_review = excluded.saved_for_review,
                saved_at = excluded.saved_at
            """,
            (
                session_id,
                payload.get("mode") or "new",
                payload.get("stage") or "collecting",
                json.dumps(payload.get("notebook") or {}, ensure_ascii=False),
                payload.get("summary") or "",
                json.dumps(payload.get("persona"), ensure_ascii=False) if payload.get("persona") else None,
                payload.get("created_at") or now,
                now,
                keep_saved,
                keep_saved_at,
            ),
        )
        conn.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
        for index, item in enumerate(payload.get("messages") or []):
            conn.execute(
                """
                INSERT INTO messages (session_id, seq, role, content, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (
                    session_id,
                    index,
                    item.get("role") or "assistant",
                    item.get("content") or "",
                    now,
                ),
            )
        conn.commit()
    logger.info("sqlite saved session %s messages=%s", session_id, len(payload.get("messages") or []))


def load_session_record(session_id: str) -> dict[str, Any] | None:
    """按会话 ID 读出完整对话。"""
    with connect() as conn:
        row = conn.execute("SELECT * FROM sessions WHERE session_id = ?", (session_id,)).fetchone()
        if row is None:
            return None
        messages = conn.execute(
            "SELECT seq, role, content FROM messages WHERE session_id = ? ORDER BY seq ASC",
            (session_id,),
        ).fetchall()
    return _row_to_payload(row, messages)


def list_session_records() -> list[dict[str, Any]]:
    """列出全部对话，最近更新的在前。"""
    with connect() as conn:
        rows = conn.execute("SELECT * FROM sessions ORDER BY updated_at DESC").fetchall()
        result = []
        for row in rows:
            messages = conn.execute(
                "SELECT seq, role, content FROM messages WHERE session_id = ? ORDER BY seq ASC",
                (row["session_id"],),
            ).fetchall()
            result.append(_row_to_payload(row, messages))
    return result


def delete_session_record(session_id: str) -> bool:
    """删除一段对话和它的全部原话。旧 JSON 存档也一起去掉，避免下次启动又迁回来。"""
    with connect() as conn:
        conn.execute("DELETE FROM evaluations WHERE session_id = ?", (session_id,))
        conn.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
        cursor = conn.execute("DELETE FROM sessions WHERE session_id = ?", (session_id,))
        conn.commit()
        deleted = cursor.rowcount > 0
    legacy = LEGACY_SESSION_DIR / f"{session_id}.json"
    if legacy.exists():
        legacy.unlink()
        deleted = True
    if deleted:
        logger.info("sqlite deleted session %s", session_id)
    return deleted


def migrate_legacy_json() -> None:
    """把旧的 JSON 对话迁进 SQLite，避免以前的记录丢失。"""
    if not LEGACY_SESSION_DIR.exists():
        return
    for path in LEGACY_SESSION_DIR.glob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            session_id = str(data.get("session_id") or path.stem)
            if load_session_record(session_id) is None:
                data["session_id"] = session_id
                save_session_record(data)
                logger.info("migrated legacy session %s", session_id)
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            logger.exception("迁移旧对话失败：%s", path.name)


def _row_to_payload(row: sqlite3.Row, messages: list[sqlite3.Row]) -> dict[str, Any]:
    persona = None
    if row["persona_json"]:
        persona = json.loads(row["persona_json"])
    notebook = json.loads(row["notebook_json"] or "{}")
    return {
        "session_id": row["session_id"],
        "mode": row["mode"],
        "stage": row["stage"],
        "notebook": notebook,
        "summary": row["summary"] or "",
        "persona": persona,
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "saved_for_review": bool(row["saved_for_review"]),
        "saved_at": row["saved_at"],
        "messages": [
            {"seq": item["seq"], "role": item["role"], "content": item["content"]}
            for item in messages
        ],
    }


OVERALL_SEQ = -1
# 需求收集评语用负数编号，避免和对话句序号撞车。编号1对应 -101。
SLOT_SEQ_BASE = -100


def slot_eval_seq(slot_id: str) -> int:
    """把需求项编号转成评语存储用的序号。"""
    return SLOT_SEQ_BASE - int(slot_id)


def load_evaluations(session_id: str) -> dict[int, str]:
    """读出一段对话的全部评语。-1 表示整段总评。"""
    with connect() as conn:
        rows = conn.execute(
            "SELECT message_seq, comment FROM evaluations WHERE session_id = ?",
            (session_id,),
        ).fetchall()
    return {int(row["message_seq"]): str(row["comment"] or "") for row in rows}


def save_evaluations(session_id: str, overall: str, comments: list[dict[str, Any]]) -> None:
    """保存整段总评，以及针对某一句的评语。空内容会删掉旧评语。"""
    now = datetime.now().isoformat(timespec="seconds")
    items = [{"seq": OVERALL_SEQ, "comment": (overall or "").strip()}]
    for item in comments:
        items.append({"seq": int(item.get("seq")), "comment": str(item.get("comment") or "").strip()})
    with connect() as conn:
        for item in items:
            if item["comment"]:
                conn.execute(
                    """
                    INSERT INTO evaluations (session_id, message_seq, comment, updated_at)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(session_id, message_seq) DO UPDATE SET
                        comment = excluded.comment,
                        updated_at = excluded.updated_at
                    """,
                    (session_id, item["seq"], item["comment"], now),
                )
            else:
                conn.execute(
                    "DELETE FROM evaluations WHERE session_id = ? AND message_seq = ?",
                    (session_id, item["seq"]),
                )
        conn.commit()
    logger.info("sqlite saved evaluations session %s", session_id)


def session_has_evaluation(session_id: str) -> bool:
    with connect() as conn:
        row = conn.execute(
            "SELECT 1 FROM evaluations WHERE session_id = ? AND comment != '' LIMIT 1",
            (session_id,),
        ).fetchone()
    return row is not None
