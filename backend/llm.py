"""百炼千问调用。走 OpenAI 兼容接口。"""

from __future__ import annotations

import json
import logging
from typing import Any

from openai import OpenAI

from backend.config import settings

logger = logging.getLogger("travel_agent")

_client: OpenAI | None = None


def get_client() -> OpenAI:
    global _client
    if _client is None:
        settings.validate()
        _client = OpenAI(api_key=settings.llm_api_key, base_url=settings.llm_base_url)
    return _client


def chat_text(messages: list[dict[str, str]], temperature: float = 0.6) -> str:
    """普通对话，返回文本。"""
    try:
        result = get_client().chat.completions.create(
            model=settings.llm_model,
            messages=messages,
            temperature=temperature,
        )
        content = result.choices[0].message.content or ""
        return content.strip()
    except Exception:
        logger.exception("调用千问文本接口失败")
        raise


def chat_json(messages: list[dict[str, str]], temperature: float = 0.1) -> dict[str, Any]:
    """要求模型返回 JSON。解析失败时尽量从文本里抠出对象。"""
    try:
        result = get_client().chat.completions.create(
            model=settings.llm_model,
            messages=messages,
            temperature=temperature,
            response_format={"type": "json_object"},
        )
        content = result.choices[0].message.content or "{}"
        return _parse_json(content)
    except Exception:
        logger.exception("调用千问 JSON 接口失败，尝试不带格式约束再请求一次")
        text = chat_text(messages, temperature=temperature)
        return _parse_json(text)


def _parse_json(text: str) -> dict[str, Any]:
    raw = (text or "").strip()
    if raw.startswith("```"):
        raw = raw.strip("`")
        raw = raw.replace("json", "", 1).strip()
    try:
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except json.JSONDecodeError:
        start = raw.find("{")
        end = raw.rfind("}")
        if start >= 0 and end > start:
            try:
                data = json.loads(raw[start : end + 1])
                return data if isinstance(data, dict) else {}
            except json.JSONDecodeError:
                logger.warning("JSON 解析失败：%s", raw[:300])
                return {}
        logger.warning("JSON 解析失败：%s", raw[:300])
        return {}
