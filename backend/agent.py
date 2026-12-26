"""对话大脑：提取、记账、决定下一步、生成回复、收尾画像。"""

from __future__ import annotations

import logging
from typing import Any

from backend.dates import format_ymd, parse_concrete_date, parse_days, resolve_travel_date, today_date
from backend.llm import chat_json, chat_text
from backend.memory import SessionMemory
from backend.models import ChatMessage, NotebookView, SessionResponse, SlotView
from backend.prompts import (
    EXTRACT_SYSTEM,
    GUARD_SYSTEM,
    PERSONA_SYSTEM,
    PREFILL_SYSTEM,
    REPLY_SYSTEM,
    SUMMARY_SYSTEM,
)
from backend.places import province_only_capital
from backend.sop import (
    SOP_ORDER,
    SLOT_META,
    checklist_text,
    fields_to_extracted,
    filled_slot_ids,
    missing_fields,
    merge_extracted,
    next_slot_id,
    normalize_extracted,
    notebook_for_prompt,
    refresh_notebook,
    slot_display,
    source_label,
    normalize_need_text,
    looks_like_one_family,
    _people_count_number,
)

logger = logging.getLogger("travel_agent")

YES_WORDS = ["对", "是的", "是哒", "没错", "没问题", "可以", "确认", "对的", "嗯", "好", "ok", "OK", "是"]


def start_session(
    session: SessionMemory,
    prefill_text: str = "",
    prefill_fields: dict[str, Any] | None = None,
) -> SessionResponse:
    """新客直接打招呼；前期有需求则先写入需求本并发送核对。"""
    if session.mode == "prefill":
        extra_text = ""
        structured = fields_to_extracted(prefill_fields) if prefill_fields else None
        if prefill_fields:
            extra_text = str(prefill_fields.get("extra_notes") or "").strip()
            merge_extracted(session.notebook, structured, source="prefill", evidence_text=extra_text)
        combined_text = prefill_text.strip() or extra_text
        if combined_text:
            extracted = _extract_prefill(combined_text)
            merge_extracted(session.notebook, extracted, source="prefill", evidence_text=combined_text)
        # 其它里的文字可能被模型误写成目的地。表单里已经选好的字段，最后再写回去，避免被覆盖。
        if structured:
            form_dest = ((prefill_fields or {}).get("destination") or "").strip()
            current_dest = str(session.notebook["items"]["5"]["fields"].get("destination") or "").strip()
            current_spots = session.notebook["items"]["5"]["fields"].get("attractions")
            if form_dest and current_dest and current_dest != form_dest and not current_spots:
                session.notebook["items"]["5"]["fields"]["attractions"] = current_dest
            merge_extracted(session.notebook, structured, source="prefill", evidence_text=extra_text)
        session.stage = "prefill_confirm"
        text = (
            "刚加上微信，我先把咱们前面聊过的需求核对一下哈：\n"
            + checklist_text(session.notebook, only_known=True)
            + "\n您看这些对吗？有要改的直接跟我说。"
        )
        session.add_message("assistant", text)
        logger.info("session %s started with prefill", session.session_id)
        return build_response(session)

    session.stage = "collecting"
    greet = "您好呀，我是定制顾问小满。您这次大概什么时候出发，玩几天呢？"
    session.add_message("assistant", greet)
    logger.info("session %s started as new guest", session.session_id)
    return build_response(session)


def handle_chat(session: SessionMemory, guest_text: str) -> SessionResponse:
    """处理客人一句新消息。"""
    text = guest_text.strip()
    session.add_message("guest", text)
    _maybe_refresh_summary(session)

    extracted = _extract_from_guest(session, text)
    source = "corrected" if extracted.get("intent") == "correct" else "user"
    # 先对照旧需求本，判断客人是不是真的改了内容。确认“没有呢”时，模型可能把旧信息再填一遍。
    has_correction = _extracted_differs(session.notebook, extracted)
    old_return = str(session.notebook["items"]["7"]["fields"].get("return_place") or "").strip()
    merge_extracted(session.notebook, extracted, source=source, evidence_text=text)
    _confirm_province_city(session, text)
    _drop_assumed_return(session, text, old_return)
    refresh_notebook(session.notebook)

    if session.stage == "prefill_confirm":
        reply = _handle_prefill_confirm(session, text, extracted, has_correction)
    elif session.stage == "final_confirm":
        reply = _handle_final_confirm(session, text, extracted, has_correction)
    elif session.stage == "done":
        reply = _reply_after_done(session, text, extracted)
    else:
        reply = _continue_collecting(session, text, extracted)

    for bubble in _split_bubbles(reply):
        session.add_message("assistant", bubble)

    logger.info(
        "session %s stage=%s next=%s",
        session.session_id,
        session.stage,
        next_slot_id(session.notebook),
    )
    return build_response(session)


def build_response(session: SessionMemory) -> SessionResponse:
    return SessionResponse(
        session_id=session.session_id,
        messages=[
            ChatMessage(role=item["role"], content=item["content"], seq=index)
            for index, item in enumerate(session.messages)
        ],
        notebook=_notebook_view(session),
        saved_for_review=session.saved_for_review,
    )


def _extract_prefill(prefill_text: str) -> dict[str, Any]:
    messages = [
        {"role": "system", "content": PREFILL_SYSTEM},
        {
            "role": "user",
            "content": (
                f"【今天日期】\n{format_ymd(today_date())}\n\n"
                f"【前期需求文本】\n{prefill_text or '（没有提供前期需求文本）'}"
            ),
        },
    ]
    return normalize_extracted(chat_json(messages))


def _extract_from_guest(session: SessionMemory, text: str) -> dict[str, Any]:
    messages = [
        {"role": "system", "content": EXTRACT_SYSTEM},
        {
            "role": "user",
            "content": (
                f"【今天日期】\n{format_ymd(today_date())}\n\n"
                f"【当前需求本】\n{notebook_for_prompt(session.notebook)}\n\n"
                f"{session.prompt_memory_block(text)}\n\n"
                f"【客人最新一句】\n{text}"
            ),
        },
    ]
    data = normalize_extracted(chat_json(messages))
    if "slots" not in data:
        data["slots"] = {}
    return data


def _handle_prefill_confirm(
    session: SessionMemory,
    text: str,
    extracted: dict[str, Any],
    has_correction: bool,
) -> str:
    if _confirmed_without_real_change(text, extracted, has_correction):
        session.stage = "collecting"
        nxt = next_slot_id(session.notebook)
        if nxt is None:
            session.stage = "final_confirm"
            return "这些我都记下了。我把完整需求再跟您对一遍：\n" + checklist_text(session.notebook)
        return _generate_reply(
            session,
            text,
            extracted,
            task=_collect_task(session),
            extra="客人刚确认前期需求。已经核对过的不要再问，直接按顺序补下一项缺口。",
        )

    # 客人在改前期信息，改完继续核对或进入收集。
    if next_slot_id(session.notebook) is None:
        session.stage = "final_confirm"
    else:
        session.stage = "collecting"
    return _generate_reply(
        session,
        text,
        extracted,
        task="客人正在确认或修改前期需求。先接住修改，再视情况继续补缺口。",
        extra="如果关键前期信息被改了，用一句话确认改后的内容。不要把没改的项重新问一遍。",
    )


def _handle_final_confirm(
    session: SessionMemory,
    text: str,
    extracted: dict[str, Any],
    has_correction: bool,
) -> str:
    if _confirmed_without_real_change(text, extracted, has_correction):
        session.persona = _build_persona(session)
        session.stage = "done"
        return "好嘞，需求我都记下了。之后就按这个给您做方案，有想调整的随时喊我。"

    refresh_notebook(session.notebook)
    if next_slot_id(session.notebook) is not None:
        session.stage = "collecting"
        return _continue_collecting(session, text, extracted)

    return (
        "我按您刚说的改好了，再麻烦核对一次：\n"
        + checklist_text(session.notebook)
        + "\n这样可以吗？"
    )


def _reply_after_done(session: SessionMemory, text: str, extracted: dict[str, Any]) -> str:
    return _generate_reply(
        session,
        text,
        extracted,
        task="需求已经确认完成。像真人顾问一样回答客人后续问题，不要重新收集一遍 SOP。",
        extra="如果客人又改了某项需求，先确认改动。",
        allow_confirm_style=True,
    )


def _continue_collecting(session: SessionMemory, text: str, extracted: dict[str, Any]) -> str:
    # 客人在问价格、行不行时，这一轮先回答，不要急着追下一项。
    if _guest_is_asking(text, extracted):
        return _generate_reply(
            session,
            text,
            extracted,
            task="客人正在提问。本轮先把问题答清楚，不要追问下一项需求，也不要发核对清单。",
            extra="回答要像真人发微信，一两句即可。问价格时不要报死数字，也不要装没听见。答完就停，等客人下一句。",
        )
    nxt = next_slot_id(session.notebook)
    if nxt is None:
        session.stage = "final_confirm"
        return "我这边需求差不多齐了，跟您核对一下：\n" + checklist_text(session.notebook) + "\n您看有没有要改的？"
    extra = ""
    if _last_turn_answered_guest_question(session):
        extra = "上一轮已经回答过客人的额外问题。这一轮先简短接住客人刚补充的内容，然后必须问本轮还缺的需求。不要继续深挖骑马、吃饭这类额外话题，以免流程卡住。"
    return _generate_reply(session, text, extracted, task=_collect_task(session), extra=extra)


def _collect_task(session: SessionMemory) -> str:
    slot_id = next_slot_id(session.notebook)
    if slot_id is None:
        return "九项都已齐全，准备核对。"
    slot = session.notebook["items"][slot_id]
    miss = missing_fields(slot)
    known = slot_display(slot)
    known_text = f"目前已知：{known}。" if known else "这项还是空白。"
    return (
        f"按顺序现在补编号{slot_id}「{slot['title']}」。"
        f"{known_text}只补这些缺口：{'、'.join(miss) or SLOT_META[slot_id]['ask_hint']}。"
        f"不要整项重问已经知道的部分。"
        f"{_task_style_hint(session, slot_id)}"
    )


def _task_style_hint(session: SessionMemory, slot_id: str) -> str:
    """给本轮提问补上更像真人的问法，避免照着字段名发问。"""
    dest = str(session.notebook["items"]["5"]["fields"].get("destination") or "").strip()
    origin = str(session.notebook["items"]["7"]["fields"].get("origin") or "").strip()
    capital = province_only_capital(origin)
    if slot_id == "1":
        start = str(session.notebook["items"]["1"]["fields"].get("start_date") or "").strip()
        days = session.notebook["items"]["1"]["fields"].get("days")
        end = str(session.notebook["items"]["1"]["fields"].get("end_date") or "").strip()
        if start and not parse_days(days) and not end:
            return "出发日已经知道了。只问大概玩几天。不要举例3天、4天。客人如果说不确定、不知道、到时候再看，就先记下，不要再追问玩几天或哪天回来。"
        return "直接问哪天出发。不要说“比如2027年1月几号”，人不会这样问具体日期。"
    if slot_id == "2":
        miss = missing_fields(session.notebook["items"]["2"])
        if any("孩子" in item or "老人" in item for item in miss):
            return "客人已经提到老人或小孩。先问孩子多大、有没有婴幼儿、老人年纪大不大、行动方不方便。先把这件事问清楚，不要急着问偏好。"
        return "只问一共几位、有没有老人或小孩。先不要问孩子多大、老人方不方便。等客人说了有老人或小孩，再追问。"
    if slot_id == "6":
        return "偏好只问一句好懂的话，这次想轻松一点，还是想多看一些。不要一次抛出很多类型。"
    if slot_id == "7":
        if capital:
            return f"客人只说到了省，还没说城市。直接问是从{capital}来的吗。不要先说从该省出发。返程如果还没说，先把出发城市问清。"
        return_place = str(session.notebook["items"]["7"]["fields"].get("return_place") or "").strip()
        if origin and not return_place:
            return f"出发地已经知道了。只确认一句：回来也是回{origin}吗。不要默认客人没说过的返程地。"
        if dest:
            return f"只问从哪到{dest}。不要再加“返程是直接回出发地，还是另有安排”这种长句。"
        return "问从哪出发。客人只说到省时，再确认具体城市。"
    if slot_id == "9":
        return "直接问打算怎么过去，飞机还是高铁。不要说“安排下交通”。客人说了高铁就记高铁。"
    if slot_id == "3":
        count = _people_count_number(session.notebook["items"]["2"]["fields"].get("people_count"))
        if count == 1:
            return "一个人出行，住宿问酒店还是民宿即可，默认一间，不要追问房间数。先不问预算。"
        if count == 2:
            return "两位同行时，住宿先问酒店还是民宿。如果房间还没说，再问一间就够还是要两间。不要生硬地问需要几间房。不要问特别要求、地段、安静这类额外事项。先不问预算。"
        if looks_like_one_family(session.notebook):
            return "客人带了孩子，但还没说房间怎么住。住宿先问酒店还是民宿。如果房间还没说，再自然问一句：住一起一间方便，还是想分开两间。不要默认一间，也不要生硬地问需要几间房。不要问特别要求。先不问预算。"
        return "住宿问得简单一点，让人容易回答。先不问预算。客人没说房间数时，再问大概需要几间。不要问特别要求。客人如果问价位，先回答，不要跳过。"
    if slot_id == "4":
        return "直接问需不需要包车，不要绕着说用车要求。"
    if slot_id == "8":
        return "直接问需不需要导游或讲解。客人问价格时，不要编具体行情。客人说暂时不用、到了再定，按原意记下，不要收成死的不需要。"
    if slot_id == "5":
        return "客人如果先说了目的地，自然接一句就行，不要说“某地真不错”。"
    return ""


def _generate_reply(
    session: SessionMemory,
    text: str,
    extracted: dict[str, Any],
    task: str,
    extra: str = "",
    allow_confirm_style: bool = False,
) -> str:
    forbid = []
    for slot_id in filled_slot_ids(session.notebook):
        slot = session.notebook["items"][slot_id]
        forbid.append(f"编号{slot_id} {slot['title']}：{slot_display(slot)}")
    questions = extracted.get("guest_questions") or []
    question_text = "；".join(questions) if questions else "无"

    user_prompt = f"""【今天日期】
{format_ymd(today_date())}

【需求本】
{notebook_for_prompt(session.notebook)}

【禁止再问】
{chr(10).join(forbid) if forbid else "暂无"}

【本轮任务】
{task}

【客人是否在提问】
{question_text}

【补充要求】
{extra or "无"}

{session.prompt_memory_block(text)}

【客人最新一句】
{text}
"""
    reply = chat_text(
        [
            {"role": "system", "content": REPLY_SYSTEM},
            {"role": "user", "content": user_prompt},
        ],
        temperature=0.7,
    )
    reply = _soften_reply(reply)
    if not allow_confirm_style and _reply_may_repeat_ask(reply):
        reply = _guard_reply(session, reply, user_prompt)
    if session.stage == "collecting":
        reply = _focus_collect_reply(session, reply)
    return reply or "我在呢，您刚才说的我再确认一下哈。"


def _guard_reply(session: SessionMemory, reply: str, user_prompt: str) -> str:
    """防止模型又问已经知道的信息。失败时最多重说一次。"""
    filled = []
    for slot_id in filled_slot_ids(session.notebook):
        slot = session.notebook["items"][slot_id]
        filled.append(f"{slot['title']}={slot_display(slot)}")
    if not filled:
        return reply

    result = chat_json(
        [
            {"role": "system", "content": GUARD_SYSTEM},
            {
                "role": "user",
                "content": (
                    "已确认信息：\n"
                    + "\n".join(filled)
                    + "\n\n顾问回复：\n"
                    + reply
                ),
            },
        ]
    )
    if result.get("ok", True):
        return reply

    logger.info("reply guard triggered: %s", result.get("reason"))
    retry = chat_text(
        [
            {"role": "system", "content": REPLY_SYSTEM},
            {
                "role": "user",
                "content": user_prompt
                + "\n\n上一句不合格，因为又问了已经知道的信息。请重说，不要再问【禁止再问】里的内容。",
            },
        ],
        temperature=0.5,
    )
    return _soften_reply(retry or reply)


def _soften_reply(text: str) -> str:
    """去掉反复出现的机器口头禅，不改客人能看懂的意思。"""
    cleaned = (text or "").replace("安排上～", "记下了。").replace("安排上~", "记下了。").replace("安排上", "记下了")
    cleaned = cleaned.replace("真不错～", "可以。").replace("真不错~", "可以。").replace("真不错", "可以")
    cleaned = cleaned.replace("两位成人", "两位").replace("两个人成人", "两位")
    return cleaned.strip()


def _focus_collect_reply(session: SessionMemory, reply: str) -> str:
    """本轮还没问清的事，不要顺带把后面的问题也问出来。"""
    text = (reply or "").strip()
    if not text:
        return text
    nxt = next_slot_id(session.notebook)
    origin = str(session.notebook["items"]["7"]["fields"].get("origin") or "").strip()
    capital = province_only_capital(origin)
    if nxt == "7" and capital and any(word in text for word in ("返程", "回来", "回去")):
        return f"是从{capital}来的吗？"
    days = session.notebook["items"]["1"]["fields"].get("days")
    if str(days or "") == "暂时不定" and nxt != "1":
        kept = []
        for chunk in text.replace("？", "？\n").replace("?", "?\n").splitlines():
            piece = chunk.strip()
            if not piece:
                continue
            if any(word in piece for word in ("玩几天", "玩多久", "哪天回来", "待几天", "多少天")):
                continue
            kept.append(piece)
        if kept:
            text = "\n".join(kept)
    if nxt == "3":
        kept = []
        for chunk in text.replace("？", "？\n").replace("?", "?\n").splitlines():
            piece = chunk.strip()
            if not piece:
                continue
            if any(word in piece for word in ("特别要求", "比如", "地段", "安静", "干净", "近地铁")):
                continue
            kept.append(piece)
        if kept:
            text = "\n".join(kept)
        hotel = session.notebook["items"]["3"]["fields"]
        count = _people_count_number(session.notebook["items"]["2"]["fields"].get("people_count"))
        hotel_known = str(hotel.get("hotel_standard") or "").strip()
        rooms_known = str(hotel.get("room_count") or "").strip()
        if count != 1 and hotel_known and not rooms_known and "间" not in text and "分开" not in text:
            if count == 2:
                text = (text + "\n一间就够，还是要两间？").strip()
            else:
                text = (text + "\n房间怎么安排比较方便，住一起还是分开？").strip()
    return text.strip()


def _build_persona(session: SessionMemory) -> dict[str, Any]:
    data = chat_json(
        [
            {"role": "system", "content": PERSONA_SYSTEM},
            {
                "role": "user",
                "content": (
                    f"【需求本】\n{notebook_for_prompt(session.notebook)}\n\n"
                    f"【摘要】\n{session.summary or '无'}\n\n"
                    f"【最近对话】\n{session.prompt_memory_block()}"
                ),
            },
        ]
    )
    return data or {
        "travel_type": "还不明确",
        "focus": [],
        "pace": "还不明确",
        "budget_feel": "还不明确",
        "special_notes": [],
        "evidence": [],
        "sales_tip": "可继续确认客人更在意的点。",
    }


def _maybe_refresh_summary(session: SessionMemory) -> None:
    if not session.needs_summary():
        return
    archive = session.archive_messages()
    if not archive:
        return
    history = "\n".join(
        f"{'客人' if m['role']=='guest' else '顾问'}：{m['content']}" for m in archive
    )
    summary = chat_text(
        [
            {"role": "system", "content": SUMMARY_SYSTEM},
            {
                "role": "user",
                "content": f"旧摘要：{session.summary or '无'}\n\n需要并入摘要的旧对话：\n{history}",
            },
        ],
        temperature=0.2,
    )
    if summary:
        session.summary = summary[:220]


def _confirmed_without_real_change(text: str, extracted: dict[str, Any], has_correction: bool) -> bool:
    """核对时的短确认优先。客人只说“没有呢”时，不因为模型复述旧字段就当成改口。"""
    if not _looks_confirmed(text, extracted):
        return False
    compact = text.replace(" ", "").replace("，", "").replace("。", "")
    if len(compact) <= 10:
        return True
    return not has_correction


def _reply_may_repeat_ask(reply: str) -> bool:
    """只有顾问在提问时，才做重复追问检查，少等一轮模型。"""
    text = str(reply or "")
    return any(word in text for word in ("吗", "呢", "？", "?", "哪", "几"))


def _guest_is_asking(text: str, extracted: dict[str, Any]) -> bool:
    """客人在问价格、行不行这类问题时，这一轮先回答。"""
    if extracted.get("guest_questions"):
        return True
    compact = str(text or "")
    ask_words = ("吗", "？", "?", "怎么", "什么样", "多少钱", "价格", "价位", "行情", "可不可以", "能不能")
    return any(word in compact for word in ask_words)


def _last_turn_answered_guest_question(session: SessionMemory) -> bool:
    """上一轮如果客人在提问，这一轮要回到 SOP，不要停在额外话题里。"""
    guest_texts = [str(item.get("content") or "") for item in session.messages if item.get("role") == "guest"]
    if len(guest_texts) < 2:
        return False
    previous = guest_texts[-2]
    return _guest_is_asking(previous, {})


def _last_assistant_text(session: SessionMemory) -> str:
    for item in reversed(session.messages):
        if item.get("role") == "assistant":
            return str(item.get("content") or "")
    return ""


def _confirm_province_city(session: SessionMemory, guest_text: str) -> None:
    """上一句在确认省会时，客人说是的，就把出发地落到具体城市。"""
    last = _last_assistant_text(session)
    fields = session.notebook["items"]["7"]["fields"]
    compact = (
        guest_text.replace(" ", "")
        .replace("，", "")
        .replace("。", "")
        .replace("呢", "")
        .replace("呀", "")
    )
    confirmed = compact in {"是", "是的", "对", "对的", "嗯", "好", "可以", "没错"} or compact.startswith("是")
    for key in ("origin", "return_place"):
        capital = province_only_capital(str(fields.get(key) or ""))
        if not capital:
            continue
        asked = capital in last or "省会" in last or "哪个城市" in last
        if capital in guest_text or (confirmed and asked):
            fields[key] = capital
            session.notebook["items"]["7"]["evidence"] = guest_text[:80]
    origin = str(fields.get("origin") or "").strip()
    asking_city = "出发吗" in last or "来的吗" in last or "哪个城市" in last
    if origin and not asking_city and not str(fields.get("return_place") or "").strip():
        asked_return = "回来" in last or "返程" in last
        if asked_return and (confirmed or origin in guest_text or "也是" in guest_text):
            fields["return_place"] = origin
            session.notebook["items"]["7"]["evidence"] = guest_text[:80]


def _drop_assumed_return(session: SessionMemory, guest_text: str, old_return: str) -> None:
    """客人没说返程时，不能因为确认了出发城市，就默认回去程地。"""
    if old_return:
        return
    last = _last_assistant_text(session)
    asking_city = "出发吗" in last or "来的吗" in last or "哪个城市" in last
    asking_return = ("回来" in last or "返程" in last) and not asking_city
    if asking_return:
        return
    if any(word in guest_text for word in ("回", "返程", "回来", "返回")):
        return
    session.notebook["items"]["7"]["fields"]["return_place"] = None


def _looks_confirmed(text: str, extracted: dict[str, Any]) -> bool:
    if extracted.get("intent") == "confirm":
        return True
    compact = (
        text.replace(" ", "")
        .replace("，", "")
        .replace("。", "")
        .replace(",", "")
        .replace("呢", "")
        .replace("呀", "")
        .replace("啊", "")
    )
    # 核对时客人说“没有”，意思是没有要改的，不是否认整份需求。
    no_change = ["没有", "没了", "不用改", "没有要改", "无需修改", "就这样", "可以了", "没问题"]
    if compact in no_change or (len(compact) <= 8 and compact.startswith("没有")):
        return True
    confirm_phrases = YES_WORDS + ["都没问题", "这些都对", "没问题", "都对", "可以的", "对的", "没有呢"]
    if len(compact) <= 16 and any(word.replace("呢", "") in compact for word in confirm_phrases):
        return True
    return compact in YES_WORDS


def _extracted_differs(notebook: dict[str, Any], extracted: dict[str, Any]) -> bool:
    """只有提取结果和当前需求本不一样，才算客人改口。"""
    slots = extracted.get("slots") or {}
    items = notebook.get("items") or {}
    for slot_id, payload in slots.items():
        if slot_id not in items or not isinstance(payload, dict):
            continue
        current = items[slot_id].get("fields") or {}
        for field_name, new_value in payload.items():
            if new_value in (None, "", []):
                continue
            if not _same_field_value(field_name, current.get(field_name), new_value):
                return True
    return False


def _same_field_value(field_name: str, old_value: Any, new_value: Any) -> bool:
    """比较时忽略“3天”和“3”、True 和“需要”这类写法差别。"""
    if field_name in {"car_need", "guide_need"}:
        return normalize_need_text(old_value) == normalize_need_text(new_value)
    if field_name == "days":
        old_days = parse_days(old_value)
        new_days = parse_days(new_value)
        if old_days and new_days:
            return old_days == new_days
    if field_name in {"start_date", "end_date"}:
        old_date = parse_concrete_date(str(old_value or ""))
        new_date = parse_concrete_date(str(resolve_travel_date(new_value) or ""))
        if old_date and new_date:
            return old_date == new_date
    if field_name in {"people_count", "room_count"}:
        old_num = "".join(ch for ch in str(old_value or "") if ch.isdigit())
        new_num = "".join(ch for ch in str(new_value or "") if ch.isdigit())
        if old_num and new_num:
            return old_num == new_num
    return _normalize_compare_text(old_value) == _normalize_compare_text(new_value)


def _normalize_compare_text(value: Any) -> str:
    if isinstance(value, list):
        return "、".join(str(item).strip() for item in value if str(item).strip())
    return str(value or "").replace(" ", "").strip()


def _split_bubbles(text: str) -> list[str]:
    parts = [p.strip() for p in (text or "").split("\n\n") if p.strip()]
    return parts or [text.strip() or "我在呢。"]


def _notebook_view(session: SessionMemory) -> NotebookView:
    refresh_notebook(session.notebook, followup_required=session.stage == "collecting")
    current = next_slot_id(session.notebook) if session.stage == "collecting" else None
    slots: list[SlotView] = []
    known = 0
    for order, slot_id in enumerate(SOP_ORDER, start=1):
        slot = session.notebook["items"][slot_id]
        if slot["status"] == "filled":
            known += 1
        miss = missing_fields(slot)
        slots.append(
            SlotView(
                id=slot_id,
                order=order,
                title=slot["title"],
                status=slot["status"],
                source=source_label(slot["source"]),
                evidence=str(slot.get("evidence") or ""),
                display=slot_display(slot),
                missing_hint=("还缺：" + "、".join(miss)) if miss and slot["status"] == "partial" else "",
                current=slot_id == current,
            )
        )

    stage_label = {
        "collecting": "正在收集需求",
        "prefill_confirm": "正在核对前期需求",
        "final_confirm": "正在核对完整需求",
        "done": "需求已确认",
    }.get(session.stage, session.stage)

    return NotebookView(
        stage=session.stage,
        stage_label=stage_label,
        next_slot_id=current,
        slots=slots,
        known_count=known,
        summary=session.summary,
        persona=session.persona,
    )
