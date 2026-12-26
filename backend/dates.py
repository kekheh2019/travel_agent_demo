"""把明天、下周五这类说法收成具体日期，方便记账和核对。"""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any

# 周一到周日。Python 里周一是 0。
WEEKDAY_MAP = {
    "一": 0,
    "1": 0,
    "二": 1,
    "2": 1,
    "三": 2,
    "3": 2,
    "四": 3,
    "4": 3,
    "五": 4,
    "5": 4,
    "六": 5,
    "6": 5,
    "日": 6,
    "天": 6,
    "七": 6,
    "7": 6,
}


def today_date() -> date:
    """当前日期。聊天时按这一天理解明天、下周五。"""
    return date.today()


def date_from_stamp(stamp: str) -> date:
    """从会话创建时间取出日期。旧对话里的“下周五”要按当时来算。"""
    try:
        return datetime.fromisoformat(str(stamp)).date()
    except (TypeError, ValueError):
        return today_date()


def format_ymd(value: date) -> str:
    """统一写成 2027/1/1，和前期需求单保持一致。"""
    return f"{value.year}/{value.month}/{value.day}"


def parse_concrete_date(text: str) -> date | None:
    """识别已经写明的日期，比如 2027/1/5、2027-01-05、2027年1月5日。"""
    raw = str(text or "").strip()
    if not raw:
        return None
    matched = re.search(r"(20\d{2})\s*[年/\-.]\s*(\d{1,2})\s*[月/\-.]\s*(\d{1,2})", raw)
    if matched:
        return _safe_date(int(matched.group(1)), int(matched.group(2)), int(matched.group(3)))
    return None


CN_NUM = {
    "一": 1,
    "两": 2,
    "二": 2,
    "三": 3,
    "四": 4,
    "五": 5,
    "六": 6,
    "七": 7,
    "八": 8,
    "九": 9,
    "十": 10,
}


def parse_days(value: Any) -> int | None:
    """从 5、5天、一周、两周 里取出天数。"""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        days = int(value)
        return days if days > 0 else None
    text = str(value).strip()
    week = re.search(r"([一两二三四五六七八九十\d]+)\s*(?:个)?(?:周|星期|礼拜)", text)
    if week:
        raw = week.group(1)
        weeks = int(raw) if raw.isdigit() else CN_NUM.get(raw)
        if weeks:
            return weeks * 7
    if "一周" in text or "一星期" in text or "一个星期" in text:
        return 7
    matched = re.search(r"(\d+)", text)
    if matched:
        days = int(matched.group(1))
        return days if days > 0 else None
    day_cn = re.search(r"([一两二三四五六七八九十]+)\s*天", text)
    if day_cn:
        days = CN_NUM.get(day_cn.group(1))
        if days:
            return days
    return None


def resolve_travel_date(value: Any, today: date | None = None) -> str | None:
    """能认出来就返回具体日期；认不出来就保留原文。"""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None

    base = today or today_date()
    concrete = parse_concrete_date(text)
    if concrete:
        return format_ymd(concrete)

    compact = re.sub(r"\s+", "", text)
    relative = _resolve_relative_day(compact, base)
    if relative:
        return format_ymd(relative)

    month_day = _resolve_month_day(compact, base)
    if month_day:
        return format_ymd(month_day)

    return text


def normalize_notebook_dates(notebook: dict[str, Any], today: date | None = None) -> None:
    """把需求本里的出发、结束日期收成具体日期，并尽量补齐天数。"""
    base = today or today_date()
    fields = notebook["items"]["1"]["fields"]

    start_text = resolve_travel_date(fields.get("start_date"), base)
    end_text = resolve_travel_date(fields.get("end_date"), base)
    if start_text:
        fields["start_date"] = start_text
    if end_text:
        fields["end_date"] = end_text

    start_day = parse_concrete_date(str(fields.get("start_date") or ""))
    end_day = parse_concrete_date(str(fields.get("end_date") or ""))
    days_num = parse_days(fields.get("days"))
    if days_num:
        fields["days"] = str(days_num)

    # 有出发日和天数、还没有结束日时，按“出发当天也算一天”补结束日。
    if start_day and days_num and not end_day:
        fields["end_date"] = format_ymd(start_day + timedelta(days=days_num - 1))
        end_day = parse_concrete_date(str(fields["end_date"]))

    if start_day and end_day and not days_num:
        span = (end_day - start_day).days + 1
        if span > 0:
            fields["days"] = str(span)


def _resolve_relative_day(compact: str, today: date) -> date | None:
    if "大后天" in compact:
        return today + timedelta(days=3)
    if "后天" in compact:
        return today + timedelta(days=2)
    if "明天" in compact or "明日" in compact:
        return today + timedelta(days=1)
    if "今天" in compact or "今日" in compact:
        return today

    matched = re.search(r"(下下|下|这|本|这个)?(?:周|星期|礼拜)([一二三四五六日天七1-7])", compact)
    if not matched:
        return None
    weekday = WEEKDAY_MAP.get(matched.group(2))
    if weekday is None:
        return None

    prefix = matched.group(1) or ""
    if prefix == "下下":
        return _weekday_in_week(today, weekday, 2)
    if prefix == "下":
        return _weekday_in_week(today, weekday, 1)
    if prefix in {"这", "本", "这个"}:
        target = _weekday_in_week(today, weekday, 0)
    else:
        # 只说“周五”时，取最近一个还没过去的周五；当天也算。
        delta = (weekday - today.weekday()) % 7
        target = today + timedelta(days=delta)

    # 出行日期如果已经过去，就改到下一周，避免记成昨天。
    if target < today:
        target += timedelta(days=7)
    return target


def _resolve_month_day(compact: str, today: date) -> date | None:
    matched = re.search(r"(\d{1,2})月(\d{1,2})[日号]?", compact)
    if not matched:
        return None
    month = int(matched.group(1))
    day = int(matched.group(2))
    candidate = _safe_date(today.year, month, day)
    if candidate is None:
        return None
    if candidate < today:
        return _safe_date(today.year + 1, month, day)
    return candidate


def _weekday_in_week(today: date, weekday: int, week_offset: int) -> date:
    monday = today - timedelta(days=today.weekday())
    return monday + timedelta(days=week_offset * 7 + weekday)


def _safe_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None
