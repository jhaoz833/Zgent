from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from .text import tokenize


@dataclass
class Skill:
    """能力包：一段领域工作方式指令 + 可选的工具约定。

    一个能力包就是一个目录下的 SKILL.md，新增能力不需要改内核。
    """

    name: str
    description: str
    body: str
    path: Path


def _parse_front_matter(text: str) -> tuple[dict[str, str], str]:
    if not text.startswith("---"):
        return {}, text
    parts = text.split("---", 2)
    if len(parts) < 3:
        return {}, text

    meta: dict[str, str] = {}
    for line in parts[1].splitlines():
        if ":" in line:
            key, _, value = line.partition(":")
            meta[key.strip()] = value.strip().strip('"').strip("'")
    return meta, parts[2].lstrip("\n")


def load_skills(root: Path) -> dict[str, Skill]:
    skills: dict[str, Skill] = {}
    if not root.exists():
        return skills

    for path in sorted(root.glob("*/SKILL.md")):
        meta, body = _parse_front_matter(path.read_text(encoding="utf-8"))
        name = meta.get("name") or path.parent.name
        skills[name] = Skill(
            name=name,
            description=meta.get("description", ""),
            body=body,
            path=path,
        )
    return skills


@dataclass
class SkillSelection:
    skill: Skill
    score: float
    matched_terms: list[str]


def select_skill(
    skills: dict[str, Skill],
    text: str,
    threshold: float = 0.12,
) -> SkillSelection | None:
    """按名称、描述和正文的词面重叠选择能力包；低置信度时返回 None。"""
    query_tokens = set(tokenize(text))
    if not query_tokens:
        return None
    best: SkillSelection | None = None
    for skill in skills.values():
        core_tokens = set(tokenize(f"{skill.name} {skill.description}"))
        body_tokens = set(tokenize(skill.body))
        matched = sorted(query_tokens & (core_tokens | body_tokens))
        if not matched:
            continue
        weighted_hits = sum(2 if token in core_tokens else 1 for token in matched)
        score = weighted_hits / max(1, 2 * len(query_tokens))
        if best is None or score > best.score:
            best = SkillSelection(skill=skill, score=round(score, 4), matched_terms=matched)
    if best is None or best.score < threshold:
        return None
    return best
