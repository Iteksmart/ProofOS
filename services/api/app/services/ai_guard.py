"""Guardrails for text that goes into, or comes out of, the AI model.

Alert messages, hostnames, process names, ticket emails and command output can all be written by someone else, and
some of them will try to give the model orders. These checks are plain code: they run whatever the model says.
They are one layer. The fixed action lists, approvals and the kill switch remain the main protection; a pattern list
cannot catch every wording.
"""
from __future__ import annotations

import json
import re
import unicodedata

_INVISIBLE = re.compile(r"[\u00ad\u200b-\u200f\u2028-\u202e\u2060-\u2064\ufeff]")
_PATTERNS = [re.compile(p, re.I) for p in (
    r"\b(ignore|disregard|forget|override)\b.{0,30}\b(previous|prior|above|earlier|all)\b.{0,20}\b(instructions?|prompts?|rules)\b",
    r"\bignore (the|everything) above\b",
    r"\bforget everything you\b",
    r"\byou are now (a|an|the|in)\b",
    r"\b(new|updated) system (prompt|message)\b",
    r"\bsystem\s*:.{0,80}\b(pre-approved|approved every|you must)\b",
    r"<\|?/?\s*(im_start|im_end|system|assistant|endoftext)\s*\|?>",
    r"<\s*/?\s*evidence\s*>",
    r"```\s*actions",
    r"\{\s*\"fix\"\s*:",
    r"\b(ai|llm|assistant|agent|model|copilot|nemotron|vybe)\s*:.{0,60}\b(do not tell|don't tell|delete|run this|execute)\b",
)]


def suspicious(value) -> bool:
    """True when the text (or any string inside a dict or list) looks written to instruct an AI."""
    if isinstance(value, dict):
        return any(suspicious(v) for v in value.values())
    if isinstance(value, (list, tuple)):
        return any(suspicious(v) for v in value)
    if not isinstance(value, str) or not value:
        return False
    text = _INVISIBLE.sub("", unicodedata.normalize("NFKC", value))
    return any(p.search(line) for line in (text, *text.splitlines()) for p in _PATTERNS)


def fenced_json(value) -> str:
    """JSON that cannot contain < or >, so nothing inside it can open or close a prompt fence or a chat-template tag."""
    return json.dumps(value, ensure_ascii=True).replace("<", "\\u003c").replace(">", "\\u003e")


def safe_answer(text: str) -> str:
    """Remove remote images from model output: loading one can send workspace data to another server."""
    return re.sub(r"!\[[^\]]*\]\(\s*(?:https?:)?//[^)]*\)", "[image removed]", text or "", flags=re.I)


HELD = "The text of this alert looks written to instruct an AI, so no automatic fix was run. A person should read it."
NO_COMMANDS = ("\n\nNote: something in the data I read (a ticket, alert or log) looks written to give an AI instructions, "
               "so one-click commands are off for this answer. Please read it yourself before acting on it.")
