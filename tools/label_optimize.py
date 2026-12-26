"""根据标记对话做优化准备。只读取、归类、给建议，不改现有对话代码。"""

from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

ROOT_DIR = Path(__file__).resolve().parent.parent
NOUSED_DIR = ROOT_DIR / "label_chat" / "noused"
USED_DIR = ROOT_DIR / "label_chat" / "used"
REPORT_DIR = ROOT_DIR / "label_chat" / "reports"

ISSUE_TYPES = [
    {
        "id": "tone",
        "name": "说话太像机器",
        "keywords": ("比如", "安排上", "真不错", "两位成人", "口头禅", "奇怪", "不像"),
        "files": ["backend/prompts/reply.md", "backend/agent.py"],
    },
    {
        "id": "dates",
        "name": "日期天数没算清",
        "keywords": ("一周天", "结束时间", "天数", "明天", "下周五"),
        "files": ["backend/dates.py", "backend/sop.py"],
    },
    {
        "id": "extract",
        "name": "提取记错或依据不对",
        "keywords": ("提取", "依据", "覆盖", "记成", "应该是"),
        "files": ["backend/prompts/extract.md", "backend/sop.py"],
    },
    {
        "id": "ages",
        "name": "老人小孩年龄没问清或记错",
        "keywords": ("岁", "小孩", "孩子", "老人", "婴幼儿"),
        "files": ["backend/prompts/extract.md", "backend/sop.py", "backend/prompts/reply.md"],
    },
    {
        "id": "origin",
        "name": "出发地返程没问清",
        "keywords": ("出发", "返程", "回程", "省会", "城市"),
        "files": ["backend/prompts/reply.md", "backend/agent.py"],
    },
    {
        "id": "hotel",
        "name": "住宿房间处理不当",
        "keywords": ("几间", "房间", "酒店", "民宿", "一间"),
        "files": ["backend/prompts/reply.md", "backend/sop.py"],
    },
    {
        "id": "stuck",
        "name": "答完额外问题后流程卡住",
        "keywords": ("卡住", "下一步", "没有往", "没往下"),
        "files": ["backend/agent.py", "backend/prompts/reply.md", "backend/prompts/guard.md"],
    },
    {
        "id": "repeat",
        "name": "重复追问或漏答",
        "keywords": ("重复", "再问", "没回答", "漏"),
        "files": ["backend/prompts/guard.md", "backend/prompts/reply.md"],
    },
]


def read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def parse_review(path: Path) -> dict[str, Any]:
    """从评价 TXT 里抽出对话评语、需求评语和总评。"""
    text = read_text(path)
    comments: list[dict[str, str]] = []
    current_role = ""
    section = "chat"
    slot_comments: list[dict[str, str]] = []
    overall = ""
    current_slot = ""
    for raw in text.splitlines():
        line = raw.rstrip()
        if line.startswith("【需求收集】"):
            section = "slots"
            continue
        if line.startswith("【总评】"):
            section = "overall"
            continue
        if section == "overall":
            if line.strip() and line.strip() != "暂无":
                overall = (overall + "\n" + line.strip()).strip()
            continue
        if line.startswith("评语："):
            comment = line.split("评语：", 1)[1].strip()
            if section == "slots" and current_slot:
                slot_comments.append({"slot": current_slot, "text": comment})
            else:
                comments.append({"where": current_role or "对话", "text": comment})
            continue
        if section == "slots" and re.match(r"^\d+\.", line.strip()):
            current_slot = line.strip()
            continue
        if line.startswith("小满：") or line.startswith("客人："):
            current_role = line[:2]
            continue
    title = ""
    session_id = ""
    for raw in text.splitlines():
        if raw.startswith("对话："):
            title = raw.split("：", 1)[1].strip()
        if raw.startswith("编号："):
            session_id = raw.split("：", 1)[1].strip()
    return {
        "file": path.name,
        "title": title,
        "session_id": session_id,
        "chat_comments": comments,
        "slot_comments": slot_comments,
        "overall": overall,
    }


def classify_comment(text: str) -> list[str]:
    hits = []
    for item in ISSUE_TYPES:
        if any(word in text for word in item["keywords"]):
            hits.append(item["id"])
    return hits or ["other"]


def collect_issues(parsed_list: list[dict[str, Any]]) -> list[dict[str, Any]]:
    grouped: dict[str, dict[str, Any]] = {}
    for parsed in parsed_list:
        rows = []
        for item in parsed["chat_comments"]:
            rows.append(item["text"])
        for item in parsed["slot_comments"]:
            rows.append(item["text"])
        if parsed.get("overall"):
            rows.append(parsed["overall"])
        for comment in rows:
            for issue_id in classify_comment(comment):
                bucket = grouped.setdefault(
                    issue_id,
                    {"id": issue_id, "count": 0, "examples": [], "files": []},
                )
                bucket["count"] += 1
                if comment not in bucket["examples"]:
                    bucket["examples"].append(comment)
                meta = next((item for item in ISSUE_TYPES if item["id"] == issue_id), None)
                if meta:
                    bucket["name"] = meta["name"]
                    bucket["files"] = meta["files"]
                else:
                    bucket["name"] = "其他共性问题"
                    bucket["files"] = ["先人工判断改提示词还是记账逻辑"]
    return sorted(grouped.values(), key=lambda item: (-item["count"], item["id"]))


def build_suggestions(issues: list[dict[str, Any]]) -> list[str]:
    suggestions = []
    for issue in issues:
        files = "、".join(issue.get("files") or [])
        suggestions.append(
            f"- {issue.get('name')}：出现 {issue['count']} 次。建议改通用规则，优先看 {files}。"
            "不要把评语原句写进提示词，也不要只记住这一段聊天里的地名。"
        )
    if not suggestions:
        suggestions.append("- 这次没有抽出评语。先确认 TXT 里有没有“评语：”。")
    return suggestions


def write_report(parsed_list: list[dict[str, Any]], issues: list[dict[str, Any]]) -> Path:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = REPORT_DIR / f"optimize-{stamp}.md"
    lines = [
        "# 标记优化建议",
        "",
        "这份报告只整理共性问题，不会改现有对话代码，也不会自动移动标记文件。",
        "",
        f"生成时间：{datetime.now().isoformat(timespec='seconds')}",
        f"读取文件：{len(parsed_list)} 个",
        "",
        "## 读到的标记",
        "",
    ]
    for parsed in parsed_list:
        lines.append(f"- {parsed['file']}：{parsed['title'] or '未写标题'}")
    lines.extend(["", "## 共性问题", ""])
    if not issues:
        lines.append("没有抽出评语。")
    for issue in issues:
        lines.append(f"### {issue.get('name')}")
        lines.append(f"- 次数：{issue['count']}")
        lines.append(f"- 建议查看：{'、'.join(issue.get('files') or [])}")
        for example in issue.get("examples") or []:
            lines.append(f"- 评语摘要：{example}")
        lines.append("")
    lines.extend(["## 修改建议", ""])
    lines.extend(build_suggestions(issues))
    lines.extend(
        [
            "",
            "## 接下来人工做什么",
            "",
            "1. 先看上面的共性问题，确认不是只针对某一句台词。",
            "2. 人工改提示词或记账逻辑。",
            "3. 用一段新对话把同类情况再走一遍。",
            "4. 确认没问题后，再执行：`python tools/label_optimize.py --mark-used`",
            "",
        ]
    )
    path.write_text("\n".join(lines), encoding="utf-8")
    json_path = REPORT_DIR / f"optimize-{stamp}.json"
    json_path.write_text(
        json.dumps({"files": parsed_list, "issues": issues}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return path


def mark_used() -> list[str]:
    USED_DIR.mkdir(parents=True, exist_ok=True)
    moved = []
    for path in sorted(NOUSED_DIR.glob("*.txt")):
        target = USED_DIR / path.name
        shutil.move(str(path), str(target))
        moved.append(path.name)
    return moved


def main() -> int:
    parser = argparse.ArgumentParser(description="读取标记对话，生成通用优化建议。默认不改现有代码。")
    parser.add_argument("--mark-used", action="store_true", help="人工确认优化完成后，把 noused 里的 TXT 移到 used")
    args = parser.parse_args()

    if args.mark_used:
        moved = mark_used()
        if not moved:
            print("noused 里没有可移动的 TXT。")
            return 0
        print("已移动到 used：")
        for name in moved:
            print("-", name)
        return 0

    files = sorted(NOUSED_DIR.glob("*.txt"))
    if not files:
        print("label_chat/noused 里还没有新的标记 TXT。")
        return 0
    parsed_list = [parse_review(path) for path in files]
    issues = collect_issues(parsed_list)
    report = write_report(parsed_list, issues)
    print(f"已读取 {len(files)} 个标记文件。")
    print(f"建议报告：{report}")
    print("这次没有修改现有对话代码。请先看报告，再决定要不要改。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
