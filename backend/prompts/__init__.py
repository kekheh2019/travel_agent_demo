"""给千问的提示词。每个提示词单独一个文件，方便以后按评价结果修改。"""

from pathlib import Path
import sys

from backend.config import ROOT_DIR, settings

if getattr(sys, "frozen", False):
    PROMPT_DIR = ROOT_DIR / "backend" / "prompts"
else:
    PROMPT_DIR = Path(__file__).resolve().parent
PROMPT_MARK = "---PROMPT---"


def _read_prompt(filename: str) -> str:
    """读取提示词文件。只把标记下面的正文送给模型。"""
    path = PROMPT_DIR / filename
    raw = path.read_text(encoding="utf-8")
    if PROMPT_MARK in raw:
        raw = raw.split(PROMPT_MARK, 1)[1]
    text = raw.strip()
    if not text:
        raise RuntimeError(f"提示词文件是空的：{path}")
    return text.replace("{advisor}", settings.advisor_name)


EXTRACT_SYSTEM = _read_prompt("extract.md")
PREFILL_SYSTEM = _read_prompt("prefill.md")
REPLY_SYSTEM = _read_prompt("reply.md")
PERSONA_SYSTEM = _read_prompt("persona.md")
SUMMARY_SYSTEM = _read_prompt("summary.md")
GUARD_SYSTEM = _read_prompt("guard.md")
