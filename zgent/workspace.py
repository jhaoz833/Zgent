from __future__ import annotations

import difflib
import hashlib
import os
import re
import shutil
from dataclasses import dataclass
from fnmatch import fnmatch
from pathlib import Path

EXCLUDED_DIRS = {
    ".git",
    ".hg",
    ".svn",
    ".venv",
    "venv",
    "env",
    "__pycache__",
    ".mypy_cache",
    ".pytest_cache",
    ".ruff_cache",
    "node_modules",
    "dist",
    "build",
    ".zgent",
    ".idea",
    ".vscode",
}

MAX_FILE_BYTES = 512 * 1024


def _ignored(name: str) -> bool:
    return name in EXCLUDED_DIRS or name.endswith(".pyc")


@dataclass
class RepoSnapshot:
    source: str
    root: Path
    baseline: str
    files: int
    bytes: int


def _git_head(path: Path) -> str:
    head = path / ".git" / "HEAD"
    if not head.is_file():
        return "无 git 元数据"
    try:
        ref = head.read_text(encoding="utf-8").strip()
        if ref.startswith("ref: "):
            target = path / ".git" / ref[5:].strip()
            if target.is_file():
                return target.read_text(encoding="utf-8").strip()[:12]
        return ref[:12]
    except OSError:
        return "未知"


def create_snapshot(
    source: Path,
    dest: Path,
    max_files: int = 5000,
    max_bytes: int = 200 * 1024 * 1024,
) -> RepoSnapshot:
    source = source.resolve()
    if not source.is_dir():
        raise NotADirectoryError(f"仓库不存在或不是目录：{source}")

    files: list[Path] = []
    total = 0
    for root, dirs, names in os.walk(source):
        dirs[:] = [name for name in dirs if not _ignored(name)]
        for name in names:
            if _ignored(name):
                continue
            path = Path(root) / name
            try:
                total += path.stat().st_size
            except OSError:
                continue
            files.append(path)
            if len(files) > max_files or total > max_bytes:
                raise ValueError(
                    f"仓库超过快照上限（{max_files} 个文件 / {max_bytes // 1048576} MB）"
                )

    if dest.exists():
        shutil.rmtree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(
        source,
        dest,
        ignore=shutil.ignore_patterns(*EXCLUDED_DIRS, "*.pyc"),
        symlinks=True,
        ignore_dangling_symlinks=True,
    )
    return RepoSnapshot(
        source=str(source),
        root=dest.resolve(),
        baseline=_git_head(source),
        files=len(files),
        bytes=total,
    )


class Workspace:
    """快照工作区。所有读写都必须经过路径守卫，为后续 Docker 执行层保留同一接口。"""

    def __init__(self, root: Path, write_blocklist: tuple[str, ...] = ()) -> None:
        self.root = root.resolve()
        # 写保护的顶层目录名：在项目里工作时把 ".zgent" 加进来，
        # 状态目录（会话/记忆/配置）只读不写，防止 Agent 改坏自己的运行时。
        self.write_blocklist = tuple(write_blocklist)

    def _safe(self, relative: str) -> Path:
        cleaned = str(relative or ".").replace("\\", "/")
        target = (self.root / cleaned).resolve()
        if target != self.root and self.root not in target.parents:
            raise PermissionError(f"路径越界，拒绝访问：{relative}")
        return target

    def resolve(self, relative: str) -> Path:
        """公开的路径守卫入口：返回工作区内的绝对路径，越界直接抛 PermissionError。"""
        return self._safe(relative)

    def _assert_writable(self, target: Path) -> None:
        """拒绝写入写保护目录（如项目工作模式下的 .zgent/）。"""
        if not self.write_blocklist:
            return
        try:
            parts = target.relative_to(self.root).parts
        except ValueError:
            return  # 越界路径已被 _safe 拦截
        for blocked in self.write_blocklist:
            if blocked in parts:
                raise PermissionError(f"受保护目录，拒绝写入：{'/'.join(parts)}")

    def relative(self, path: Path) -> str:
        return path.relative_to(self.root).as_posix()

    def list_dir(self, path: str = ".", limit: int = 200) -> str:
        target = self._safe(path)
        if not target.exists():
            raise FileNotFoundError(f"目录不存在：{path}")
        if target.is_file():
            return self.read_file(path)
        lines: list[str] = []
        for entry in sorted(target.iterdir(), key=lambda item: (not item.is_dir(), item.name.lower())):
            if _ignored(entry.name):
                continue
            if entry.is_symlink():
                lines.append(f"{self.relative(entry)} -> 符号链接（不跟随）")
            elif entry.is_dir():
                lines.append(f"{self.relative(entry)}/")
            else:
                lines.append(f"{self.relative(entry)}  ({entry.stat().st_size} B)")
            if len(lines) >= limit:
                lines.append("...（已截断）")
                break
        return "\n".join(lines) or "（空目录）"

    def read_file(self, path: str, start: int = 1, limit: int = 200) -> str:
        target = self._safe(path)
        if not target.exists():
            raise FileNotFoundError(f"文件不存在：{path}")
        if not target.is_file():
            raise IsADirectoryError(f"不是文件：{path}")
        if target.stat().st_size > MAX_FILE_BYTES:
            raise ValueError(f"文件超过读取上限（{MAX_FILE_BYTES // 1024} KB）：{path}")

        text = target.read_text(encoding="utf-8", errors="replace")
        if text.startswith("\ufeff"):
            text = text[1:]
        lines = text.splitlines()
        begin = max(1, start)
        chunk = lines[begin - 1 : begin - 1 + max(1, min(limit, 400))]
        body = "\n".join(f"{number:>4} | {line}" for number, line in enumerate(chunk, begin))
        return f"# {self.relative(target)}（共 {len(lines)} 行）\n{body}"

    def create_directory(self, path: str) -> str:
        """创建（多级）目录；同样经过路径守卫与写保护，返回相对路径。"""
        target = self._safe(path)
        if target == self.root:
            raise PermissionError(f"拒绝创建工作区根目录：{path}")
        self._assert_writable(target)
        if target.exists():
            if target.is_dir():
                return self.relative(target)
            raise IsADirectoryError(f"目标已存在且不是目录：{path}")
        target.mkdir(parents=True, exist_ok=True)
        return self.relative(target)

    def write_file(self, path: str, content: str) -> str:
        """受守卫的写入：只允许落在快照内、拒绝符号链接与二进制目标。"""
        target = self._safe(path)
        if target == self.root:
            raise PermissionError(f"拒绝写入仓库根目录：{path}")
        self._assert_writable(target)
        if target.is_symlink():
            raise PermissionError(f"目标是符号链接，拒绝写入：{path}")
        if target.exists() and not target.is_file():
            raise IsADirectoryError(f"目标不是普通文件：{path}")
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", encoding="utf-8", newline="") as handle:
            handle.write(content)
        return self.relative(target)

    def edit_file(self, path: str, old: str, new: str) -> tuple[str, str]:
        """按原文精确替换：old 必须唯一命中，返回 (相对路径, 简短 diff)。

        整文件覆盖容易误伤，通用任务优先走这里；唯一性校验放在写入之前。
        """
        target = self._safe(path)
        if not target.is_file():
            raise FileNotFoundError(f"文件不存在：{path}")
        if target.is_symlink():
            raise PermissionError(f"目标是符号链接，拒绝写入：{path}")
        text = target.read_text(encoding="utf-8")
        occurrences = text.count(old)
        if occurrences == 0:
            raise ValueError("找不到要替换的原文：请先 read_file 确认内容与缩进")
        if occurrences > 1:
            raise ValueError(f"原文出现 {occurrences} 次，不唯一：请扩大上下文使其唯一")
        updated = text.replace(old, new, 1)
        if updated == text:
            raise ValueError("替换后内容没有变化")
        relative = self.write_file(path, updated)
        diff = "\n".join(
            list(
                difflib.unified_diff(
                    text.splitlines(),
                    updated.splitlines(),
                    fromfile=f"a/{relative}",
                    tofile=f"b/{relative}",
                    lineterm="",
                    n=2,
                )
            )[:24]
        )
        return relative, diff

    def digests(self) -> dict[str, str]:
        """返回 {相对路径: 内容 sha256}，用于写入范围校验。"""
        result: dict[str, str] = {}
        for root, dirs, names in os.walk(self.root):
            dirs[:] = sorted(name for name in dirs if not _ignored(name))
            for name in sorted(names):
                if _ignored(name):
                    continue
                path = Path(root) / name
                relative = self.relative(path)
                if path.is_symlink():
                    result[relative] = "link:" + os.readlink(path)
                    continue
                try:
                    digest = hashlib.sha256(path.read_bytes()).hexdigest()
                except OSError:
                    digest = "unreadable"
                result[relative] = digest
        return result

    def search_code(self, query: str, glob: str = "*.py", limit: int = 40) -> str:
        try:
            pattern = re.compile(query)
        except re.error:
            pattern = re.compile(re.escape(query))

        results: list[str] = []
        for root, dirs, names in os.walk(self.root):
            dirs[:] = sorted(name for name in dirs if not _ignored(name))
            for name in sorted(names):
                if _ignored(name):
                    continue
                path = Path(root) / name
                relative = self.relative(path)
                if glob and glob not in {"*", "*.*"} and not fnmatch(relative, glob) and not fnmatch(name, glob):
                    continue
                try:
                    if path.stat().st_size > MAX_FILE_BYTES:
                        continue
                    text = path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                for number, line in enumerate(text.splitlines(), 1):
                    if pattern.search(line):
                        results.append(f"{relative}:{number}: {line.strip()[:200]}")
                        if len(results) >= limit:
                            return "\n".join(results) + "\n...（已截断）"
        return "\n".join(results) or f"未找到匹配：{query}"

    def tree(self, max_entries: int = 200) -> str:
        entries: list[str] = []
        for root, dirs, names in os.walk(self.root):
            dirs[:] = sorted(name for name in dirs if not _ignored(name))
            for name in sorted(names):
                if _ignored(name):
                    continue
                path = Path(root) / name
                entries.append(f"{self.relative(path)}  ({path.stat().st_size} B)")
                if len(entries) >= max_entries:
                    entries.append("...（已截断）")
                    return "\n".join(entries)
        return "\n".join(entries) or "（空仓库）"

    def fingerprint(self) -> str:
        digest = hashlib.sha256()
        for root, dirs, names in os.walk(self.root):
            dirs[:] = sorted(name for name in dirs if not _ignored(name))
            for name in sorted(names):
                if _ignored(name):
                    continue
                path = Path(root) / name
                relative = self.relative(path)
                if path.is_symlink():
                    digest.update(f"{relative}:link:{os.readlink(path)}".encode("utf-8"))
                    continue
                digest.update(relative.encode("utf-8"))
                try:
                    with path.open("rb") as handle:
                        for block in iter(lambda: handle.read(65536), b""):
                            digest.update(block)
                except OSError:
                    digest.update(f"{relative}:unreadable".encode("utf-8"))
        return digest.hexdigest()


def build_repo_map(workspace: Workspace, max_entries: int = 200, preview_chars: int = 1500) -> str:
    parts = [workspace.tree(max_entries)]
    for name in ("README.md", "pyproject.toml", "setup.py", "setup.cfg", "requirements.txt", "pytest.ini", "tox.ini"):
        target = workspace.root / name
        if target.is_file():
            text = target.read_text(encoding="utf-8", errors="replace")[:preview_chars]
            parts.append(f"\n--- {name} ---\n{text}")
    return "\n".join(parts)
