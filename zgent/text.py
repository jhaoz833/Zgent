from __future__ import annotations

import re

_WORD = re.compile(r"[A-Za-z0-9_]+")
_CJK = re.compile(r"[\u3400-\u9fff]+")


def tokenize(text: str) -> list[str]:
    """轻量中英文分词：英文按词，中文按连续串与二元组。"""
    tokens: list[str] = []
    for match in _WORD.finditer(text.lower()):
        value = match.group(0)
        if len(value) >= 2:
            tokens.append(value)
    for match in _CJK.finditer(text):
        value = match.group(0)
        if len(value) <= 4:
            tokens.append(value)
        tokens.extend(value[index : index + 2] for index in range(len(value) - 1))
    return list(dict.fromkeys(tokens))


def clip(text: str, limit: int) -> str:
    if len(text) <= limit:
        return text
    return text[: max(0, limit - 1)] + "…"
