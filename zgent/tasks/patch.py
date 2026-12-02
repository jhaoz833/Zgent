from __future__ import annotations

import difflib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..workspace import Workspace

MAX_PATCH_BYTES = 1024 * 1024


class PatchError(ValueError):
    pass


@dataclass
class Edit:
    file: str
    old: str
    new: str


SEARCH_MARK = "<<<<<<< SEARCH"
DIVIDER = "======="
REPLACE_MARK = ">>>>>>> REPLACE"


PLACEHOLDER_PATHS = {
    "relative/path.py",
    "path/to/file.py",
    "your/file.py",
    "<file>",
    "<path>",
}


def _normalize_file(path: str) -> str:
    value = str(path or "").strip().strip("`'\"")
    value = re.sub(r"^(相对路径|文件路径|文件|path|file)\s*[：:]\s*", "", value, flags=re.IGNORECASE)
    value = value.replace("\\", "/")
    while value.startswith("./"):
        value = value[2:]
    return value.strip()


def _looks_like_path(line: str) -> bool:
    text = line.strip()
    if not text or " " in text or text.startswith("#"):
        return False
    return "/" in text or "." in text


def parse_search_replace(text: str, default_file: str = "") -> list[Edit]:
    """解析 SEARCH/REPLACE 文本块，避免让模型在 JSON 字符串里转义代码。

    格式：
        relative/path.py
        <<<<<<< SEARCH
        原文
        =======
        新文
        >>>>>>> REPLACE

    default_file 只在「计划里只有一个可改文件」时由调用方传入：
    模型经常漏掉块前的路径行，此时唯一候选不存在歧义。
    """
    lines = str(text or "").splitlines()
    edits: list[Edit] = []
    current_file = ""
    fallback = _normalize_file(default_file)
    index = 0

    while index < len(lines):
        line = lines[index]
        stripped = line.strip()

        if stripped.startswith("```"):
            index += 1
            continue

        if stripped == SEARCH_MARK:
            if not current_file:
                if not fallback:
                    raise PatchError("SEARCH 块前缺少文件相对路径")
                current_file = fallback
            if current_file in PLACEHOLDER_PATHS or "<" in current_file or ">" in current_file:
                raise PatchError(
                    f"不要照抄示例路径：{current_file}。请写允许修改的真实文件路径。"
                )
            index += 1
            old_lines: list[str] = []
            while index < len(lines) and lines[index].strip() != DIVIDER:
                old_lines.append(lines[index])
                index += 1
            if index >= len(lines):
                raise PatchError("SEARCH 块缺少 ======= 分隔线")
            index += 1
            new_lines: list[str] = []
            while index < len(lines) and lines[index].strip() != REPLACE_MARK:
                new_lines.append(lines[index])
                index += 1
            if index >= len(lines):
                raise PatchError("REPLACE 块缺少 >>>>>>> REPLACE 结束标记")

            old = "\n".join(old_lines)
            if not old.strip():
                raise PatchError("SEARCH 内容为空")
            edits.append(Edit(file=current_file, old=old, new="\n".join(new_lines)))
            index += 1
            continue

        if _looks_like_path(stripped):
            current_file = _normalize_file(stripped)
        index += 1

    if not edits:
        raise PatchError("没有找到 SEARCH/REPLACE 块")
    return edits


def parse_edits(payload: Any) -> list[Edit]:
    """从模型输出里取出 edits，并做基本结构校验。"""
    raw = payload.get("edits") if isinstance(payload, dict) else None
    if not isinstance(raw, list) or not raw:
        raise PatchError("edits 为空：需要提供至少一条精确替换")

    edits: list[Edit] = []
    for index, item in enumerate(raw, 1):
        if not isinstance(item, dict):
            raise PatchError(f"第 {index} 条编辑不是 JSON 对象")
        file = str(item.get("file") or item.get("path") or "").strip().replace("\\", "/")
        while file.startswith("./"):
            file = file[2:]
        old = item.get("old", item.get("search", item.get("before")))
        new = item.get("new", item.get("replace", item.get("after")))
        if not file:
            raise PatchError(f"第 {index} 条编辑缺少 file")
        if new is None:
            raise PatchError(f"第 {index} 条编辑缺少 new")
        if old is None or not str(old):
            raise PatchError(f"第 {index} 条编辑缺少 old（要替换的原文），不支持整文件覆盖")
        edits.append(Edit(file=file, old=str(old), new=str(new)))
    return edits


def _read_text(target: Path) -> tuple[str, str]:
    """返回 (统一为 LF 的文本, 原文件换行风格)。"""
    if target.stat().st_size > MAX_PATCH_BYTES:
        raise PatchError(f"文件过大，拒绝改写（上限 {MAX_PATCH_BYTES // 1024} KB）：{target.name}")
    data = target.read_bytes()
    if b"\x00" in data:
        raise PatchError(f"目标疑似二进制文件，拒绝改写：{target.name}")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise PatchError(f"文件不是 UTF-8 文本，拒绝改写：{target.name}（{exc}）") from None
    style = "\r\n" if "\r\n" in text else "\n"
    return text.replace("\r\n", "\n"), style


def apply_edits(
    workspace: Workspace,
    edits: list[Edit],
    allowed: set[str],
) -> list[tuple[str, str, str]]:
    """应用精确替换补丁：先整体校验再落盘，任何一条不合法都不写入。

    返回 [(相对路径, 原文, 新文), ...]，供生成 diff 使用。
    """
    originals: dict[str, str] = {}
    current: dict[str, str] = {}
    styles: dict[str, str] = {}

    for index, edit in enumerate(edits, 1):
        if edit.file not in allowed:
            raise PatchError(f"第 {index} 条编辑超出已批准的计划文件范围：{edit.file}")
        try:
            target = workspace._safe(edit.file)
        except PermissionError as exc:
            raise PatchError(f"第 {index} 条编辑路径越界：{exc}") from None
        if target == workspace.root or not target.exists():
            raise PatchError(f"第 {index} 条编辑的目标文件不存在：{edit.file}")
        if target.is_symlink():
            raise PatchError(f"第 {index} 条编辑的目标是符号链接，拒绝写入：{edit.file}")
        if not target.is_file():
            raise PatchError(f"第 {index} 条编辑的目标不是普通文件：{edit.file}")

        if edit.file not in current:
            originals[edit.file], styles[edit.file] = _read_text(target)
            current[edit.file] = originals[edit.file]

        text = current[edit.file]
        occurrences = text.count(edit.old)
        if occurrences == 0:
            excerpt = edit.old.strip().splitlines()[0][:60] if edit.old.strip() else "(空)"
            raise PatchError(
                f"第 {index} 条编辑在 {edit.file} 中找不到要替换的原文：{excerpt!r}"
            )
        if occurrences > 1:
            raise PatchError(
                f"第 {index} 条编辑的原文在 {edit.file} 中出现 {occurrences} 次，不唯一，"
                "请扩大上下文使其唯一"
            )
        current[edit.file] = text.replace(edit.old, edit.new, 1)

    applied: list[tuple[str, str, str]] = []
    for file, text in current.items():
        if text == originals[file]:
            continue
        payload = text if styles[file] == "\n" else text.replace("\n", styles[file])
        workspace.write_file(file, payload)
        applied.append((file, originals[file], text))
    if not applied:
        raise PatchError("补丁应用后文件内容没有变化（new 与 old 相同？）")
    return applied


def changed_paths(before: dict[str, str], after: dict[str, str]) -> list[str]:
    keys = set(before) | set(after)
    return sorted(key for key in keys if before.get(key) != after.get(key))


def render_unified_diff(
    originals: dict[str, str], current: dict[str, str], context: int = 3
) -> str:
    chunks: list[str] = []
    for path in sorted(originals):
        old = originals[path].splitlines(keepends=True)
        new = (current.get(path) or originals[path]).splitlines(keepends=True)
        if old == new:
            continue
        body = list(
            difflib.unified_diff(
                old,
                new,
                fromfile=f"a/{path}",
                tofile=f"b/{path}",
                n=context,
                lineterm="\n",
            )
        )
        if body and not body[-1].endswith("\n"):
            body[-1] += "\n"
        chunks.append("".join(body))
    return "".join(chunks)
