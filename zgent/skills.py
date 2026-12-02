from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass
class Skill:
    """体验包：一段人格/玩法指令 + 可选的工具约定。

    一个体验包就是一个目录下的 SKILL.md，新增玩法不需要改内核。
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
