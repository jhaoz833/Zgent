"""灵感实验室（Z·LAB）：参考浮岛 fudao 灵感实验室，为 Zgent 的娱乐 / 创作设计场景做的领域适配层。

两个落盘约定，都跟着工作区走（工作区即边界）：
- 灵感账本：<工作区>/.zgent/lab/inspirations.json —— 玩一局、随手记下的念头都入册在这里；
- 原型展台：<工作区>/lab/*.html —— Agent 按 creative-lab 技能包产出的单文件原型，
  实验室启动时扫描目录并解析 <title> / <meta name="description"> 自动上架。
"""

from __future__ import annotations

import html
import json
import re
import time
import uuid
from pathlib import Path
from typing import Any

LAB_SOURCES = {"note", "galaxy", "fishing", "meteor", "agent", "fudao"}
MAX_TEXT = 600
MAX_MODULE = 24
MAX_ITEMS = 200
MAX_PROTOTYPES = 24
MAX_PROTOTYPE_BYTES = 2 * 1024 * 1024
PROTOTYPE_DIR = "lab"

_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_DESC_RE = re.compile(
    r"<meta\s+[^>]*name=[\"']description[\"'][^>]*content=[\"']([^\"']*)[\"'][^>]*>",
    re.I | re.S,
)
_DESC_RE_REVERSED = re.compile(
    r"<meta\s+[^>]*content=[\"']([^\"']*)[\"'][^>]*name=[\"']description[\"'][^>]*>",
    re.I | re.S,
)


def lab_dir(workspace: Path) -> Path:
    return Path(workspace) / ".zgent" / "lab"


def inspirations_path(workspace: Path) -> Path:
    return lab_dir(workspace) / "inspirations.json"


def imports_path(workspace: Path) -> Path:
    """lab/<文件> → 改编来源（从浮岛导入时写入，导出上岛包时带出 remix_of）。"""
    return lab_dir(workspace) / "imports.json"


def _coerce_text(value: Any) -> str:
    text = str(value or "").strip()
    # 折叠换行以外的连续空白，长度超限直接截断：账本是碎片集合，不是文档仓库。
    text = re.sub(r"[ \t\u3000]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text[:MAX_TEXT]


def load_inspirations(workspace: Path) -> list[dict[str, Any]]:
    path = inspirations_path(workspace)
    if not path.is_file():
        return []
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return []
    items = raw.get("inspirations") if isinstance(raw, dict) else raw
    if not isinstance(items, list):
        return []
    cleaned: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        text = _coerce_text(item.get("text"))
        if not text:
            continue
        meta = item.get("meta") if isinstance(item.get("meta"), dict) else {}
        cleaned.append({
            "id": str(item.get("id") or uuid.uuid4().hex[:10]),
            "text": text,
            "source": str(item.get("source") or "note") if str(item.get("source") or "") in LAB_SOURCES else "note",
            "module": str(item.get("module") or "")[:MAX_MODULE],
            "at": str(item.get("at") or ""),
            "meta": meta,
        })
    return cleaned[:MAX_ITEMS]


def _save_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp.replace(path)


def _save(workspace: Path, items: list[dict[str, Any]]) -> None:
    _save_json(inspirations_path(workspace), {"version": 1, "inspirations": items[:MAX_ITEMS]})


def _clean_import(key: Any, value: Any) -> dict[str, Any] | None:
    if not isinstance(value, dict):
        return None
    name = str(key or "")
    slug = str(value.get("slug") or "")
    if not name.endswith(".html") or "/" in name or "\\" in name or ".." in name:
        return None
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{1,40}", slug):
        return None
    return {
        "slug": slug,
        "title": str(value.get("title") or slug)[:60],
        "author": str(value.get("author") or "岛民")[:39],
        "author_display": str(value.get("author_display") or value.get("author") or "岛民")[:24],
        "remix_of": str(value.get("remix_of") or slug)[:41],
        "sha256": str(value.get("sha256") or "")[:64],
        "imported_at": str(value.get("imported_at") or "")[:20],
    }


def load_imports(workspace: Path) -> dict[str, dict[str, Any]]:
    path = imports_path(workspace)
    if not path.is_file():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    items = raw.get("imports") if isinstance(raw, dict) else raw
    if not isinstance(items, dict):
        return {}
    cleaned: dict[str, dict[str, Any]] = {}
    for key, value in list(items.items())[:MAX_ITEMS]:
        entry = _clean_import(key, value)
        if entry:
            cleaned[str(key)] = entry
    return cleaned


def record_import(workspace: Path, filename: str, meta: dict[str, Any]) -> dict[str, Any]:
    """记下 lab/<filename> 改编自浮岛哪件作品（同名覆盖写入，后导入的为准）。"""
    entry = _clean_import(filename, meta)
    if entry is None:
        raise ValueError("导入记录不合法")
    imports = load_imports(workspace)
    imports[str(filename)] = entry
    _save_json(imports_path(workspace), {"version": 1, "imports": imports})
    return entry


def add_inspiration(
    workspace: Path,
    text: str,
    source: str = "note",
    module: str = "",
    meta: dict[str, Any] | None = None,
) -> dict[str, Any]:
    cleaned = _coerce_text(text)
    if not cleaned:
        raise ValueError("灵感不能为空")
    clean_meta: dict[str, Any] = {}
    for key, value in (meta or {}).items():
        if isinstance(value, (str, int, float, bool)):
            clean_meta[str(key)[:24]] = value if not isinstance(value, str) else value[:80]
    record = {
        "id": uuid.uuid4().hex[:10],
        "text": cleaned,
        "source": source if source in LAB_SOURCES else "note",
        "module": str(module or "").strip()[:MAX_MODULE],
        "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "meta": clean_meta,
    }
    items = load_inspirations(workspace)
    items.insert(0, record)
    _save(workspace, items)
    return record


def delete_inspiration(workspace: Path, item_id: str) -> bool:
    items = load_inspirations(workspace)
    kept = [item for item in items if item.get("id") != item_id]
    if len(kept) == len(items):
        return False
    _save(workspace, kept)
    return True


def _meta_content(html_text: str) -> str:
    for pattern in (_DESC_RE, _DESC_RE_REVERSED):
        match = pattern.search(html_text)
        if match:
            return html.unescape(match.group(1)).strip()[:160]
    return ""


def list_prototypes(workspace: Path) -> list[dict[str, Any]]:
    """扫描工作区 lab/*.html：Agent 产出的原型不注册也能自动上架。"""
    folder = Path(workspace) / PROTOTYPE_DIR
    if not folder.is_dir():
        return []
    rows: list[dict[str, Any]] = []
    imports = load_imports(workspace)
    for path in sorted(folder.glob("*.html")):
        if not path.is_file() or path.name.startswith("."):
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        if stat.st_size > MAX_PROTOTYPE_BYTES:
            continue
        title = path.stem
        desc = ""
        try:
            # 只读头部即可拿到 title / meta，避免把一个几 MB 的原型整份读进内存。
            head = path.read_bytes()[:8192].decode("utf-8", errors="replace")
            match = _TITLE_RE.search(head)
            if match:
                parsed = html.unescape(re.sub(r"\s+", " ", match.group(1))).strip()
                if parsed:
                    title = parsed[:60]
            desc = _meta_content(head)
        except OSError:
            continue
        row = {
            "name": path.name,
            "path": f"{PROTOTYPE_DIR}/{path.name}",
            "title": title,
            "desc": desc,
            "size": stat.st_size,
            "updated_at": time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(stat.st_mtime)),
        }
        origin = imports.get(path.name)
        if origin:
            row["origin"] = {
                "slug": origin["slug"],
                "title": origin["title"],
                "author": origin["author"],
                "remix_of": origin["remix_of"],
            }
        rows.append(row)
    rows.sort(key=lambda row: row["updated_at"], reverse=True)
    return rows[:MAX_PROTOTYPES]


def state_payload(state: Any) -> dict[str, Any]:
    """给 /api/lab/state 的载荷；没有工作区时返回空账本而不是报错，实验室照常能玩。"""
    if state.project is None:
        return {
            "needs_workspace": True,
            "workspace": None,
            "inspirations": [],
            "prototypes": [],
        }
    workspace = Path(state.config.workspace)
    return {
        "needs_workspace": False,
        "workspace": {
            "id": state.project.id,
            "name": state.project.name,
            "path": str(workspace),
        },
        "inspirations": load_inspirations(workspace),
        "prototypes": list_prototypes(workspace),
    }
