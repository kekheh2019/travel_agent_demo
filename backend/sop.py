"""SOP 需求本：按客户指定顺序记账、跳过、补缺口。"""

from __future__ import annotations

import re
from copy import deepcopy
from typing import Any

from backend.dates import normalize_notebook_dates, parse_days, today_date
from backend.places import province_only_capital

# 客户规定的收集顺序，不是 1 到 9 的编号顺序。
SOP_ORDER = ["1", "2", "5", "6", "7", "9", "3", "4", "8"]

SLOT_META = {
    "1": {
        "title": "出发时间、结束时间、行程天数",
        "ask_hint": "哪天出发、哪天结束、一共玩几天",
        "fields": ["start_date", "end_date", "days", "depart_time"],
    },
    "2": {
        "title": "出行人数、人群年龄",
        "ask_hint": "一共几位，有没有老人或小孩；有小孩再问孩子多大",
        "fields": ["people_count", "people_desc", "ages"],
    },
    "5": {
        "title": "想去的目的地及景点",
        "ask_hint": "想去哪个城市、哪些景点",
        "fields": ["destination", "attractions"],
    },
    "6": {
        "title": "旅行偏好",
        "ask_hint": "这次想轻松一点，还是想多看一些景点",
        "fields": ["preference"],
    },
    "7": {
        "title": "出发地、结束后的返程地",
        "ask_hint": "从哪出发、结束后回到哪里",
        "fields": ["origin", "return_place"],
    },
    "9": {
        "title": "往返大交通",
        "ask_hint": "打算怎么过去，飞机还是高铁",
        "fields": ["transport"],
    },
    "3": {
        "title": "酒店标准、房间数量",
        "ask_hint": "住宿有没有偏好，比如酒店或民宿；房间数等客人说了再记",
        "fields": ["hotel_standard", "room_count"],
    },
    "4": {
        "title": "用车要求",
        "ask_hint": "需要包车吗",
        "fields": ["car_need"],
    },
    "8": {
        "title": "导游或人文景区讲解",
        "ask_hint": "需不需要导游，人文景区要不要讲解",
        "fields": ["guide_need"],
    },
}


def empty_notebook() -> dict[str, Any]:
    """开一本空白需求本。"""
    items = {}
    for slot_id, meta in SLOT_META.items():
        items[slot_id] = {
            "id": slot_id,
            "title": meta["title"],
            "status": "empty",
            "source": "none",
            "fields": {field: None for field in meta["fields"]},
            "changed": False,
            "evidence": "",
        }
    return {
        "items": items,
        "notes": [],
        "pending_clarify": None,
    }


def _filled(value: Any) -> bool:
    if value is None:
        return False
    if isinstance(value, str) and not value.strip():
        return False
    if isinstance(value, list) and len(value) == 0:
        return False
    return True


def refresh_slot_status(slot: dict[str, Any], followup_required: bool = True) -> None:
    """根据已填字段，刷新一项的空/部分/已齐状态。"""
    slot_id = slot["id"]
    fields = slot["fields"]

    if slot_id == "1":
        has_start = _filled(fields.get("start_date"))
        has_end = _filled(fields.get("end_date"))
        has_days = _filled(fields.get("days"))
        if has_start and (has_end or has_days):
            slot["status"] = "filled"
        elif has_start or has_end or has_days:
            slot["status"] = "partial"
        else:
            slot["status"] = "empty"
        return

    if slot_id == "2":
        has_count = _filled(fields.get("people_count")) or _filled(fields.get("people_desc"))
        has_ages = _ages_ready(fields.get("ages"), fields.get("people_desc"))
        if not followup_required and _filled(fields.get("ages")):
            has_ages = True
        if has_count and has_ages:
            slot["status"] = "filled"
        elif has_count or has_ages:
            slot["status"] = "partial"
        else:
            slot["status"] = "empty"
        return

    if slot_id == "5":
        has_dest = _filled(fields.get("destination"))
        has_spots = _filled(fields.get("attractions"))
        if has_dest:
            slot["status"] = "filled"
        elif has_spots:
            slot["status"] = "partial"
        else:
            slot["status"] = "empty"
        return

    if slot_id == "7":
        has_origin = _filled(fields.get("origin"))
        has_return = _filled(fields.get("return_place"))
        origin_city_ready = has_origin and (not followup_required or not province_only_capital(str(fields.get("origin"))))
        return_city_ready = has_return and (not followup_required or not province_only_capital(str(fields.get("return_place"))))
        if origin_city_ready and return_city_ready:
            slot["status"] = "filled"
        elif has_origin or has_return:
            slot["status"] = "partial"
        else:
            slot["status"] = "empty"
        return

    if slot_id == "3":
        has_hotel = _filled(fields.get("hotel_standard"))
        has_rooms = _filled(fields.get("room_count"))
        if has_hotel and has_rooms:
            slot["status"] = "filled"
        elif has_hotel or has_rooms:
            slot["status"] = "partial"
        else:
            slot["status"] = "empty"
        return

    # 其余项：核心字段有值就算齐。
    values = [fields.get(name) for name in SLOT_META[slot_id]["fields"]]
    if all(_filled(v) for v in values):
        slot["status"] = "filled"
    elif any(_filled(v) for v in values):
        slot["status"] = "partial"
    else:
        slot["status"] = "empty"


def ensure_notebook_shape(notebook: dict[str, Any]) -> None:
    """旧对话里可能没有新字段，打开时先补齐，避免记账或展示报错。"""
    items = notebook.setdefault("items", {})
    for slot_id, meta in SLOT_META.items():
        slot = items.setdefault(
            slot_id,
            {
                "id": slot_id,
                "title": meta["title"],
                "status": "empty",
                "source": "none",
                "fields": {},
                "changed": False,
                "evidence": "",
            },
        )
        slot.setdefault("evidence", "")
        fields = slot.setdefault("fields", {})
        for field_name in meta["fields"]:
            fields.setdefault(field_name, None)
    notebook.setdefault("notes", [])


def refresh_notebook(notebook: dict[str, Any], followup_required: bool = True) -> None:
    ensure_notebook_shape(notebook)
    normalize_notebook_values(notebook)
    normalize_undecided_duration(notebook)
    infer_solo_traveler(notebook)
    drop_misfiled_guide(notebook)
    infer_single_room(notebook)
    drop_unsaid_family_rooms(notebook)
    normalize_compact_child_ages(notebook)
    for slot in notebook["items"].values():
        refresh_slot_status(slot, followup_required=followup_required)


def _is_tentative_need(text: str) -> bool:
    """暂时不用、到了再定，不能直接收成死的不需要。"""
    return any(word in text for word in ("暂时", "到时候", "到了再", "先不", "看情况", "再说", "再联系", "回头"))


def normalize_need_text(value: Any) -> Any:
    """包车、导游这类是非题，统一记成需要或不需要，避免页面上出现 True。"""
    if value is None:
        return None
    if isinstance(value, bool):
        return "需要" if value else "不需要"
    text = str(value).strip()
    if not text:
        return None
    if _is_tentative_need(text):
        return text
    lowered = text.lower()
    if lowered in {"true", "yes", "y", "1", "需要", "要", "是", "需要的"}:
        return "需要"
    if lowered in {"false", "no", "n", "0", "不需要", "不用", "不要", "否", "没必要"}:
        return "不需要"
    if text in {"需要把", "需要吧", "可以把"}:
        return "需要"
    if any(word in text for word in ("不用", "不需要", "先不用")):
        return "不需要"
    if any(word in text for word in ("需要", "要的")):
        return "需要"
    return text


def normalize_transport(value: Any) -> Any:
    """高铁就记高铁，不要收成笼统的火车。"""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if "高铁" in text or "动车" in text:
        return "高铁"
    if "飞机" in text or "航班" in text:
        return "飞机"
    if "自驾" in text:
        return "自驾"
    if text in {"火车", "坐火车", "铁路"}:
        return "火车"
    return text


def normalize_notebook_values(notebook: dict[str, Any]) -> None:
    """把需求本里容易看不懂的值改成客人能看懂的说法。"""
    items = notebook.get("items") or {}
    for slot_id, field_name in (("4", "car_need"), ("8", "guide_need")):
        slot = items.get(slot_id)
        if not slot:
            continue
        slot["fields"][field_name] = normalize_need_text(slot["fields"].get(field_name))
    transport_slot = items.get("9")
    if transport_slot:
        transport_slot["fields"]["transport"] = normalize_transport(transport_slot["fields"].get("transport"))


def looks_like_one_family(notebook: dict[str, Any]) -> bool:
    """两大一小、带孩子这类，按一家人理解。朋友结伴不算。"""
    fields = ((notebook.get("items") or {}).get("2") or {}).get("fields") or {}
    raw = " ".join(
        str(fields.get(name) or "")
        for name in ("people_count", "people_desc", "ages")
    )
    # “没有小孩”里也有“小孩”，先去掉否定，再判断是不是一家人。
    text = _without_negations(raw)
    if "朋友" in text and not any(word in text for word in ("孩子", "小孩", "儿子", "女儿", "宝宝")):
        return False
    family_words = (
        "家庭",
        "一家",
        "带娃",
        "孩子",
        "小孩",
        "儿子",
        "女儿",
        "宝宝",
        "亲子",
        "女孩",
        "男孩",
        "两大一小",
        "两大两小",
    )
    if not any(word in text for word in family_words):
        return False
    count = _people_count_number(fields.get("people_count"))
    return count is None or count <= 4


UNKNOWN_DURATION_WORDS = (
    "没确定",
    "不确定",
    "不知道",
    "没想好",
    "还没定",
    "暂时不定",
    "先不定",
    "到时候再看",
    "到时再看",
    "到时候再说",
    "再说吧",
)
DURATION_TOPIC_WORDS = ("玩多久", "几天", "多少天", "玩几天", "待几天", "待多久", "多久", "行程天数")
DEFERRED_DAYS = "暂时不定"


def days_are_deferred(value: Any) -> bool:
    """客人已经说天数先不定时，后面不要再追问玩几天。"""
    if parse_days(value):
        return False
    text = str(value or "").strip()
    if not text:
        return False
    return text == DEFERRED_DAYS or any(word in text for word in UNKNOWN_DURATION_WORDS)


def normalize_undecided_duration(notebook: dict[str, Any]) -> None:
    """把“不知道、到时候再看”这类说法收成暂时不定。"""
    fields = ((notebook.get("items") or {}).get("1") or {}).get("fields")
    if not fields:
        return
    if parse_days(fields.get("days")) or _filled(fields.get("end_date")):
        return
    if days_are_deferred(fields.get("days")):
        fields["days"] = DEFERRED_DAYS


def infer_solo_traveler(notebook: dict[str, Any]) -> None:
    """客人说就自己一个人时，人数和有没有老人小孩都算问清了。"""
    slot = (notebook.get("items") or {}).get("2") or {}
    fields = slot.get("fields") or {}
    text = " ".join(
        str(fields.get(name) or "")
        for name in ("people_count", "people_desc", "ages")
    )
    count = _people_count_number(fields.get("people_count")) or _people_count_number(fields.get("people_desc"))
    solo = count == 1 or any(word in text for word in ("一个人", "我自己", "自己去", "独自", "就我一个", "就我自己"))
    if not solo:
        return
    if _has_child(text) or _has_elder(text):
        return
    if count is None:
        fields["people_count"] = 1
    if not _filled(fields.get("ages")):
        fields["ages"] = "没有老人和小孩"


def drop_misfiled_guide(notebook: dict[str, Any]) -> None:
    """玩多久暂时没确定，不是导游需求。没有谈到导游或讲解时，不要记进这一项。"""
    slot = (notebook.get("items") or {}).get("8") or {}
    fields = slot.get("fields") or {}
    text = str(fields.get("guide_need") or "").strip()
    if not text:
        return
    if any(word in text for word in ("导游", "讲解")) or text in {"需要", "不需要"}:
        return
    fields["guide_need"] = None
    slot["source"] = "none"
    slot["evidence"] = ""


def infer_single_room(notebook: dict[str, Any]) -> None:
    """只有一个人出行时，才默认 1 间。带孩子也不等于一定住一间。"""
    hotel = ((notebook.get("items") or {}).get("3") or {}).get("fields")
    if not hotel:
        return
    if _filled(hotel.get("room_count")):
        return
    count = _people_count_number(((notebook.get("items") or {}).get("2") or {}).get("fields", {}).get("people_count"))
    if count == 1:
        hotel["room_count"] = "1间"


def drop_unsaid_family_rooms(notebook: dict[str, Any]) -> None:
    """旧对话里如果因为带孩子被默认成 1 间，而客人其实没说房间数，就拿掉。"""
    slot = (notebook.get("items") or {}).get("3") or {}
    hotel = slot.get("fields") or {}
    room = str(hotel.get("room_count") or "").replace(" ", "")
    if room not in {"1间", "1间房", "一间"}:
        return
    count = _people_count_number(((notebook.get("items") or {}).get("2") or {}).get("fields", {}).get("people_count"))
    if count == 1:
        return
    if _filled(hotel.get("hotel_standard")):
        return
    evidence = str(slot.get("evidence") or "")
    if any(word in evidence for word in ("间", "房")):
        return
    hotel["room_count"] = None


def _people_count_number(value: Any) -> int | None:
    text = str(value or "")
    matched = re.search(r"\d+", text)
    if matched:
        return int(matched.group())
    for word, number in (("两位", 2), ("俩", 2), ("两个人", 2), ("三人", 3), ("一个人", 1), ("一位", 1)):
        if word in text:
            return number
    return None


def _same_slot_value(old_value: Any, new_value: Any) -> bool:
    return str(old_value or "").replace(" ", "") == str(new_value or "").replace(" ", "")


def _is_weaker_value(slot_id: str, field_name: str, old_value: Any, new_value: Any) -> bool:
    """旧值更具体时，不要被“成人”这种空泛复述盖掉。"""
    old_text = str(old_value or "").strip()
    new_text = str(new_value or "").strip()
    if not old_text or not new_text:
        return False
    if slot_id == "2" and field_name == "people_count":
        return bool(re.search(r"\d+|两|俩", old_text)) and not re.search(r"\d+|两|俩", new_text)
    if slot_id == "2" and field_name in {"people_desc", "ages"}:
        vague = {"成人", "大人", "成年人"}
        return old_text not in vague and new_text in vague
    if slot_id == "1" and field_name == "days":
        old_days = parse_days(old_text)
        new_days = parse_days(new_text)
        return bool(old_days and new_days and old_days == new_days and "天" in new_text and "天" not in old_text)
    return False


CHILD_WORDS = ("孩子", "小孩", "儿子", "女儿", "宝宝", "女孩", "男孩", "婴幼儿", "婴儿", "儿童", "两大一小", "两大两小", "一小", "两小")
ELDER_WORDS = ("老人", "爸妈", "父母", "爷爷", "奶奶", "外公", "外婆", "长辈")
CHILD_DETAIL_WORDS = ("岁", "个月", "婴儿", "婴幼儿", "太小", "很小", "幼儿")
ELDER_DETAIL_WORDS = ("岁", "年纪比较大", "年纪大", "高龄", "行动", "腿脚", "不太方便", "走不动")


def _people_text(ages: Any, people_desc: Any = None) -> str:
    ages_text = "、".join(ages) if isinstance(ages, list) else str(ages or "")
    return f"{people_desc or ''} {ages_text}"


def _without_negations(text: str) -> str:
    """先拿掉“没有老人小孩”这类否定，避免把没同行也当成有老人小孩。"""
    cleaned = text
    for phrase in (
        "没有老人和小孩",
        "没有小孩和老人",
        "没有老人小孩",
        "没有老人",
        "没有小孩",
        "没有孩子",
        "没有小朋友",
        "没老人",
        "没小孩",
        "无老人",
        "无小孩",
    ):
        cleaned = cleaned.replace(phrase, "")
    return cleaned


def _has_child(text: str) -> bool:
    return any(word in _without_negations(text) for word in CHILD_WORDS)


def _has_elder(text: str) -> bool:
    return any(word in _without_negations(text) for word in ELDER_WORDS)


def _child_detail_ready(text: str) -> bool:
    if re.search(r"\d+\s*岁", text) or re.search(r"\d+\s*个月", text):
        return True
    return any(word in text for word in CHILD_DETAIL_WORDS)


def _elder_detail_ready(text: str) -> bool:
    if re.search(r"\d+\s*岁", text) or re.search(r"\d+\s*多", text):
        return True
    return any(word in text for word in ELDER_DETAIL_WORDS)


def _ages_ready(ages: Any, people_desc: Any = None) -> bool:
    """3个小孩这种人数不算年龄。要问到孩子多大、老人情况怎么样。"""
    text = _people_text(ages, people_desc)
    if not text.strip():
        return False
    if _has_child(text) and not _child_detail_ready(text):
        return False
    if _has_elder(text) and not _elder_detail_ready(text):
        return False
    if _filled(ages):
        ages_text = "、".join(ages) if isinstance(ages, list) else str(ages)
        if _child_detail_ready(ages_text) or _elder_detail_ready(ages_text):
            return True
        if any(word in ages_text for word in ("成人", "大人", "没有老人", "没有小孩")):
            return True
        if any(word in text for word in ("成人", "都是大人", "没有老人", "没有小孩", "没有小朋友")):
            return True
        return False
    if any(word in text for word in ("一个人", "独自", "我自己", "就我一个")) and not _has_child(text) and not _has_elder(text):
        return True
    return False


def normalize_extracted(extracted: dict[str, Any]) -> dict[str, Any]:
    """兼容模型偶尔返回的中文字段名，统一转成 slots 结构。"""
    data = dict(extracted or {})
    slots = data.get("slots")
    if isinstance(slots, dict) and slots:
        data["slots"] = slots
        return data

    mapped = {
            "1": {
                "start_date": data.get("出发时间") or data.get("start_date"),
                "end_date": data.get("返回时间") or data.get("结束时间") or data.get("end_date"),
                "days": data.get("行程天数") or data.get("天数") or data.get("days"),
                "depart_time": data.get("出发时刻") or data.get("出发时段") or data.get("depart_time"),
            },
        "2": {
            "people_count": data.get("人数") or data.get("出行人数") or data.get("people_count"),
            "people_desc": data.get("人群") or data.get("people_desc"),
            "ages": data.get("年龄") or data.get("ages"),
        },
        "5": {
            "destination": data.get("目的地") or data.get("destination"),
            "attractions": data.get("景区") or data.get("景点") or data.get("attractions"),
        },
        "6": {"preference": data.get("旅行偏好") or data.get("偏好") or data.get("preference")},
        "7": {
            "origin": data.get("出发地") or data.get("origin"),
            "return_place": data.get("返程地") or data.get("return_place"),
        },
        "9": {"transport": data.get("出行方式") or data.get("大交通") or data.get("transport")},
        "3": {
            "hotel_standard": data.get("住宿偏好") or data.get("酒店标准") or data.get("hotel_standard"),
            "room_count": data.get("房间数量") or data.get("room_count"),
        },
        "4": {"car_need": data.get("是否需要包车") or data.get("用车要求") or data.get("car_need")},
        "8": {"guide_need": data.get("是否需要导游") or data.get("导游") or data.get("guide_need")},
    }
    data["slots"] = mapped
    notes = data.get("notes") or []
    extra = data.get("其他备注") or data.get("特殊需求")
    if extra:
        notes = list(notes) + [str(extra)]
    data["notes"] = notes
    return data


def fields_to_extracted(fields: dict[str, Any] | None) -> dict[str, Any]:
    """把前期需求单转成统一的 slots 结构。空值保持为空。"""
    data = fields or {}

    def clean(value: Any) -> Any:
        if value is None:
            return None
        text = str(value).strip()
        return text or None

    attractions = clean(data.get("attractions"))
    notes = []
    extra = clean(data.get("extra_notes"))
    if extra:
        notes.append(extra)

    return {
        "intent": "inform",
        "slots": {
            "1": {
                "start_date": clean(data.get("start_date")),
                "end_date": clean(data.get("end_date")),
                "days": clean(data.get("days")),
                "depart_time": clean(data.get("depart_time")),
            },
            "2": {
                "people_count": clean(data.get("people_count")),
                "people_desc": None,
                "ages": clean(data.get("ages")),
            },
            "5": {
                "destination": clean(data.get("destination")),
                "attractions": attractions,
            },
            "6": {"preference": clean(data.get("preference"))},
            "7": {
                "origin": clean(data.get("origin")),
                "return_place": clean(data.get("return_place")),
            },
            "9": {"transport": clean(data.get("transport"))},
            "3": {
                "hotel_standard": clean(data.get("hotel_standard")),
                "room_count": clean(data.get("room_count")),
            },
            "4": {"car_need": clean(data.get("car_need"))},
            "8": {"guide_need": clean(data.get("guide_need"))},
        },
        "notes": notes,
    }


def has_prefill_content(fields: dict[str, Any] | None, prefill_text: str = "") -> bool:
    if (prefill_text or "").strip():
        return True
    extracted = fields_to_extracted(fields)
    for payload in extracted["slots"].values():
        if any(payload.values()):
            return True
    return bool(extracted.get("notes"))


def merge_extracted(
    notebook: dict[str, Any],
    extracted: dict[str, Any],
    source: str,
    evidence_text: str = "",
) -> list[str]:
    """把本轮提取到的信息写入需求本。空值不会覆盖已有内容。"""
    ensure_notebook_shape(notebook)
    extracted = normalize_extracted(extracted)
    changed_ids: list[str] = []
    incoming_items = extracted.get("slots") or {}
    evidence = str(evidence_text or "").strip()

    for slot_id, payload in incoming_items.items():
        if slot_id not in notebook["items"] or not isinstance(payload, dict):
            continue
        slot = notebook["items"][slot_id]
        before = deepcopy(slot["fields"])
        for field_name in SLOT_META[slot_id]["fields"]:
            new_value = payload.get(field_name)
            if field_name in {"car_need", "guide_need"}:
                new_value = normalize_need_text(new_value)
            if field_name == "transport":
                new_value = normalize_transport(new_value)
            if not _filled(new_value):
                continue
            old_value = slot["fields"].get(field_name)
            if _filled(old_value) and _same_slot_value(old_value, new_value):
                continue
            if _filled(old_value) and _is_weaker_value(slot_id, field_name, old_value, new_value):
                continue
            if _filled(old_value) and str(old_value).strip() != str(new_value).strip():
                slot["changed"] = True
            slot["fields"][field_name] = new_value
        refresh_slot_status(slot)
        if slot["fields"] != before:
            # 只有客人明确改口，才把来源改成“后来改过”。
            # 确认“对的”时模型可能复述旧信息，不能因此改掉“前期已收集”。
            if slot["source"] == "none":
                slot["source"] = source
            elif source == "corrected":
                slot["source"] = "corrected"
            if evidence:
                slot["evidence"] = evidence[:80]
            changed_ids.append(slot_id)

    notes = extracted.get("notes") or []
    for note in notes:
        text = str(note).strip()
        if text and text not in notebook["notes"]:
            notebook["notes"].append(text)

    # 客人如果说“下周五”，记账时改成具体日期，后面核对才不会含糊。
    apply_guest_facts(notebook, evidence)
    normalize_notebook_dates(notebook, today_date())
    refresh_notebook(notebook)
    return changed_ids


TIME_PHRASE = re.compile(
    r"((?:凌晨|早上|早晨|上午|中午|下午|傍晚|晚上|夜里)\s*)?"
    r"((?:\d{1,2}|[零一二两三四五六七八九十]+)\s*点(?:半|钟)?(?:\d{1,2}\s*分)?)"
)
PERIOD_ONLY = re.compile(r"(凌晨|早上|早晨|上午|中午|下午|傍晚|晚上|夜里)")


def normalize_compact_child_ages(notebook: dict[str, Any], guest_text: str = "") -> None:
    """把孩子的“89岁”收成 8岁、9岁。多个孩子时，连写数字常常是漏了顿号。"""
    fields = notebook["items"]["2"]["fields"]
    people_text = _people_text(fields.get("ages"), fields.get("people_desc")) + " " + str(guest_text or "")
    if not _has_child(people_text):
        return
    source = str(fields.get("ages") or "") or str(guest_text or "")
    expanded = expand_compact_child_ages(source)
    if expanded:
        fields["ages"] = expanded


def expand_compact_child_ages(text: str) -> str | None:
    """识别“都是89岁的孩子”这种写法，避免记成八九十岁。"""
    raw = str(text or "")
    matched = re.search(r"(\d{2,3})\s*岁", raw)
    if not matched:
        return None
    digits = matched.group(1)
    whole = int(digits)
    if whole <= 17:
        return None
    ages = [int(ch) for ch in digits]
    if any(age < 1 or age > 17 for age in ages):
        return None
    return "、".join(f"{age}岁" for age in ages)


def capture_time_phrase(text: str) -> str | None:
    """从“大后天早上九点坐高铁”里取出早上九点这种出发时刻。"""
    raw = str(text or "")
    matched = TIME_PHRASE.search(raw)
    if matched:
        return re.sub(r"\s+", "", matched.group(0))
    period = PERIOD_ONLY.search(raw)
    if period and any(word in raw for word in ("出发", "走", "飞", "坐", "回来", "明天", "后天", "今天")):
        return period.group(1)
    return None


def apply_guest_facts(notebook: dict[str, Any], guest_text: str) -> None:
    """模型漏记时，用客人原话把出发时刻、高铁、暂定需求补回来。"""
    text = str(guest_text or "").strip()
    if not text:
        return
    ensure_notebook_shape(notebook)
    slot1 = notebook["items"]["1"]["fields"]
    if not _filled(slot1.get("depart_time")):
        phrase = capture_time_phrase(text)
        if phrase:
            slot1["depart_time"] = phrase
    if "高铁" in text or "动车" in text:
        notebook["items"]["9"]["fields"]["transport"] = "高铁"
    hotel = notebook["items"]["3"]["fields"]
    if not _filled(hotel.get("hotel_standard")):
        if "民宿" in text:
            hotel["hotel_standard"] = "民宿"
        elif "酒店" in text:
            hotel["hotel_standard"] = "酒店"
    if not _filled(hotel.get("room_count")):
        room = re.search(r"(\d+)\s*间", text)
        if room:
            hotel["room_count"] = f"{room.group(1)}间"
        elif any(word in text for word in ("一间", "1间")):
            hotel["room_count"] = "1间"
    if not _filled(slot1.get("days")) and any(word in text for word in ("天", "周", "星期", "礼拜")):
        days_num = parse_days(text)
        if days_num:
            slot1["days"] = str(days_num)
    capture_undecided_duration(notebook, text)
    normalize_compact_child_ages(notebook, text)
    infer_solo_from_text(notebook, text)
    guide = notebook["items"]["8"]["fields"]
    current_guide = str(guide.get("guide_need") or "")
    if any(word in text for word in ("导游", "讲解")) and _is_tentative_need(text):
        if not current_guide or current_guide in {"不需要", "不用", "不要"}:
            guide["guide_need"] = text[:40]


def capture_undecided_duration(notebook: dict[str, Any], guest_text: str) -> None:
    """客人已经说天数不确定时，记成暂时不定，后面不要再追着问。"""
    text = str(guest_text or "").strip()
    if not text:
        return
    fields = notebook["items"]["1"]["fields"]
    if parse_days(fields.get("days")) or _filled(fields.get("end_date")):
        return
    if parse_days(text):
        return
    if not any(word in text for word in UNKNOWN_DURATION_WORDS):
        return
    duration_talk = any(word in text for word in DURATION_TOPIC_WORDS)
    other_topic = any(word in text for word in ("去哪", "哪里", "目的地", "景点", "出发地", "酒店", "高铁"))
    compact = re.sub(r"\s+", "", text)
    start_known = _filled(fields.get("start_date")) or any(word in text for word in ("明天", "后天", "出发", "就走"))
    if duration_talk or (start_known and len(compact) <= 16 and not other_topic):
        fields["days"] = DEFERRED_DAYS


def infer_solo_from_text(notebook: dict[str, Any], guest_text: str) -> None:
    """客人这句说自己一个人时，先把人数补上。"""
    text = str(guest_text or "")
    if not any(word in text for word in ("一个人", "我自己", "自己去", "独自", "就我一个", "就我自己", "就我一人")):
        return
    fields = notebook["items"]["2"]["fields"]
    if not _filled(fields.get("people_count")):
        fields["people_count"] = 1
    if not _filled(fields.get("people_desc")):
        fields["people_desc"] = "一个人"


def missing_fields(slot: dict[str, Any]) -> list[str]:
    """返回这一项还缺哪些字段，用于只补缺口。"""
    slot_id = slot["id"]
    fields = slot["fields"]
    missing: list[str] = []

    if slot_id == "1":
        if not _filled(fields.get("start_date")):
            missing.append("出发时间")
        if not _filled(fields.get("end_date")) and not _filled(fields.get("days")):
            missing.append("结束时间或行程天数")
        return missing

    if slot_id == "2":
        if not _filled(fields.get("people_count")) and not _filled(fields.get("people_desc")):
            missing.append("出行人数")
        text = _people_text(fields.get("ages"), fields.get("people_desc"))
        if not _ages_ready(fields.get("ages"), fields.get("people_desc")):
            if _has_child(text) and not _child_detail_ready(text):
                missing.append("孩子多大，有没有婴幼儿")
            if _has_elder(text) and not _elder_detail_ready(text):
                missing.append("老人年纪大不大，行动方不方便")
            if not _has_child(text) and not _has_elder(text):
                missing.append("有没有老人或小孩")
        return missing

    if slot_id == "5":
        if not _filled(fields.get("destination")):
            missing.append("目的地")
        return missing

    if slot_id == "7":
        origin_capital = province_only_capital(str(fields.get("origin") or ""))
        return_capital = province_only_capital(str(fields.get("return_place") or ""))
        if not _filled(fields.get("origin")):
            missing.append("出发地")
        elif origin_capital:
            missing.append(f"是不是从{origin_capital}出发")
        if not _filled(fields.get("return_place")):
            missing.append("返程地")
        elif return_capital:
            missing.append(f"返程是不是回{return_capital}")
        return missing

    if slot_id == "3":
        if not _filled(fields.get("hotel_standard")):
            missing.append("酒店标准")
        if not _filled(fields.get("room_count")):
            missing.append("房间数量")
        return missing

    labels = {
        "preference": "旅行偏好",
        "transport": "往返大交通",
        "car_need": "用车要求",
        "guide_need": "导游或讲解需求",
        "attractions": "景点",
    }
    for field_name in SLOT_META[slot_id]["fields"]:
        if not _filled(fields.get(field_name)):
            missing.append(labels.get(field_name, field_name))
    return missing


def next_slot_id(notebook: dict[str, Any]) -> str | None:
    """按 1-2-5-6-7-9-3-4-8 找到第一项还没齐的。"""
    refresh_notebook(notebook)
    for slot_id in SOP_ORDER:
        if notebook["items"][slot_id]["status"] != "filled":
            return slot_id
    return None


def filled_slot_ids(notebook: dict[str, Any]) -> list[str]:
    refresh_notebook(notebook)
    return [slot_id for slot_id in SOP_ORDER if notebook["items"][slot_id]["status"] == "filled"]


def slot_display(slot: dict[str, Any]) -> str:
    """把一项内容整理成右侧栏能看懂的句子。"""
    fields = slot["fields"]
    slot_id = slot["id"]
    parts: list[str] = []

    if slot_id == "1":
        if _filled(fields.get("start_date")):
            start_text = f"出发 {fields['start_date']}"
            if _filled(fields.get("depart_time")):
                start_text += f" {fields['depart_time']}"
            parts.append(start_text)
        if _filled(fields.get("end_date")):
            parts.append(f"结束 {fields['end_date']}")
        if _filled(fields.get("days")):
            days_num = parse_days(fields.get("days"))
            if days_num:
                parts.append(f"共 {days_num} 天")
            elif days_are_deferred(fields.get("days")):
                parts.append("天数暂时不定")
            else:
                parts.append(str(fields["days"]))
    elif slot_id == "2":
        parts.extend(_people_display_parts(fields))
    elif slot_id == "5":
        if _filled(fields.get("destination")):
            parts.append(str(fields["destination"]))
        if _filled(fields.get("attractions")):
            spots = fields["attractions"]
            parts.append("景点 " + ("、".join(spots) if isinstance(spots, list) else str(spots)))
    elif slot_id == "6":
        if _filled(fields.get("preference")):
            parts.append(str(fields["preference"]))
    elif slot_id == "7":
        if _filled(fields.get("origin")):
            parts.append(f"从 {fields['origin']} 出发")
        if _filled(fields.get("return_place")):
            parts.append(f"结束后回 {fields['return_place']}")
    elif slot_id == "9":
        if _filled(fields.get("transport")):
            parts.append(str(fields["transport"]))
    elif slot_id == "3":
        if _filled(fields.get("hotel_standard")):
            parts.append(str(fields["hotel_standard"]))
        if _filled(fields.get("room_count")):
            room_text = str(fields["room_count"])
            parts.append(room_text if "间" in room_text else f"{room_text} 间房")
    elif slot_id == "4":
        if _filled(fields.get("car_need")):
            parts.append(str(fields["car_need"]))
    elif slot_id == "8":
        if _filled(fields.get("guide_need")):
            parts.append(str(fields["guide_need"]))

    return "，".join(parts)


def _people_display_parts(fields: dict[str, Any]) -> list[str]:
    """人数展示去掉“10人”和“10口人”这种重复。"""
    parts: list[str] = []
    desc = str(fields.get("people_desc") or "").strip()
    count = str(fields.get("people_count") or "").strip()
    ages = fields.get("ages")
    ages_text = "、".join(str(item) for item in ages) if isinstance(ages, list) else str(ages or "").strip()
    count_num = "".join(ch for ch in count if ch.isdigit())
    desc_has_count = bool(count_num) and count_num in desc and any(word in desc for word in ("人", "口"))

    count_in_desc = bool(desc) and (
        (count and count in desc) or (count_num and count_num in desc and any(word in desc for word in ("人", "口", "位")))
    )
    if desc and desc not in {"成人", "大人"} and (count_in_desc or not count):
        parts.append(desc)
    elif count:
        parts.append(count if ("人" in count or "口" in count or "位" in count) else f"{count} 人")
        if desc and desc not in {"成人", "大人"} and desc not in "".join(parts):
            parts.append(desc)

    if ages_text and ages_text not in {"成人", "大人"} and ages_text not in desc and ages_text not in "".join(parts):
        parts.append(ages_text if any(word in ages_text for word in ("岁", "老人", "小孩")) else f"年龄 {ages_text}")
    return parts


def checklist_text(notebook: dict[str, Any], only_known: bool = False) -> str:
    """生成需求核对清单。"""
    refresh_notebook(notebook)
    lines = ["初步需求核对" if only_known else "需求核对"]
    for slot_id in SOP_ORDER:
        slot = notebook["items"][slot_id]
        display = slot_display(slot)
        if only_known and slot["status"] == "empty":
            continue
        if display:
            lines.append(f"{slot['title']}：{display}")
        elif not only_known:
            lines.append(f"{slot['title']}：待确认")
    return "\n".join(lines)


def notebook_for_prompt(notebook: dict[str, Any]) -> str:
    """给大模型看的需求本全文，始终全量带上。"""
    refresh_notebook(notebook)
    lines = []
    for order, slot_id in enumerate(SOP_ORDER, start=1):
        slot = notebook["items"][slot_id]
        display = slot_display(slot) or "尚未收集"
        miss = missing_fields(slot)
        miss_text = "、".join(miss) if miss else "无"
        lines.append(
            f"{order}. 编号{slot_id} {slot['title']} | 状态:{slot['status']} | "
            f"来源:{slot['source']} | 内容:{display} | 缺口:{miss_text}"
        )
    if notebook.get("notes"):
        lines.append("补充备注：" + "；".join(notebook["notes"]))
    return "\n".join(lines)


def source_label(source: str) -> str:
    mapping = {
        "none": "",
        "user": "客人说过",
        "prefill": "前期已收集",
        "corrected": "后来改过",
    }
    return mapping.get(source, source)
