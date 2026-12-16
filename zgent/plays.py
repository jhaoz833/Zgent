"""上岛包（fudao.play/1）：把工作区 lab/ 里的原型打成可以上架浮岛（fudao）的交付包。

三件事：
1. 上岛校验（确定性规则，全部通过才算 playable）：单文件、零外链、title、description、至少一个交互、体积上限；
2. manifest.json：作品元信息 + 来源（技能包 / 灵感）+ 校验回执 + 内容哈希；
3. 交付物：<slug>/entry.html + manifest.json + 自动生成的 cover.svg + README.md，打成一个 zip。

浮岛侧约定见 fudao/community-plays 与 scripts/build-community-plays.mjs（会独立复检一遍）。
"""

from __future__ import annotations

import hashlib
import html as html_lib
import io
import re
import time
import zipfile
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape as xml_escape

from . import __version__
from . import lab as lab_store

SCHEMA = "fudao.play/1"
MAX_BYTES = 300 * 1024
MAX_TITLE = 40
MAX_SUMMARY = 120
MAX_CONTROLS = 60
MAX_TAGS = 5
MAX_TAG = 12
MAX_AUTHOR = 24
MAX_SOURCE = 60
LICENSES = ("CC-BY-4.0", "CC-BY-NC-4.0", "MIT", "CC0-1.0")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,40}$")
GITHUB_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")

_TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
_DESC_RES = (
    re.compile(r"<meta\s+[^>]*name=[\"']description[\"'][^>]*content=[\"']([^\"']*)[\"'][^>]*>", re.I | re.S),
    re.compile(r"<meta\s+[^>]*content=[\"']([^\"']*)[\"'][^>]*name=[\"']description[\"'][^>]*>", re.I | re.S),
)
_EXTERNAL_RE = re.compile(r"https?://", re.I)
_PROTO_REL_RE = re.compile(r"(?:src|href|action)\s*=\s*[\"']\s*//", re.I)
_EXT_ASSET_RE = re.compile(
    r"<\s*script[^>]*\bsrc\s*=|<\s*link[^>]*\brel\s*=\s*[\"']?stylesheet|@import\s",
    re.I,
)
_INTERACTIVE_RE = re.compile(
    r"<\s*(?:input|button|select|textarea)\b"
    r"|addEventListener\s*\(\s*[\"'](?:click|pointer|mouse|touch|key|input|change|submit|wheel)"
    r"|\bon(?:click|pointerdown|pointermove|mousedown|touchstart|input|change|keydown|submit)\s*=",
    re.I,
)
_HEX_RE = re.compile(r"#([0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")


class PlayError(ValueError):
    """上岛包字段或路径不合法。"""


class PlayChecksFailed(PlayError):
    """六项上岛校验里有未通过项：拒绝导出并带回逐项结果。"""

    def __init__(self, checks: list[dict[str, Any]]) -> None:
        self.checks = checks
        self.failed = [item for item in checks if not item["ok"]]
        names = "、".join(item["label"] for item in self.failed)
        super().__init__(f"上岛校验未通过：{names}")


def _collapse(value: Any, limit: int) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:limit]


def html_meta(html_text: str) -> tuple[str, str]:
    """取 <title> 与 <meta name="description">（属性顺序不限）。"""
    title = ""
    match = _TITLE_RE.search(html_text)
    if match:
        title = html_lib.unescape(re.sub(r"\s+", " ", match.group(1))).strip()
    desc = ""
    for pattern in _DESC_RES:
        found = pattern.search(html_text)
        if found:
            desc = html_lib.unescape(found.group(1)).strip()
            break
    return title, desc


def analyze_html(html_text: str, size: int) -> list[dict[str, Any]]:
    """六项确定性上岛校验，返回逐项 {id,label,ok,note}。"""
    title, desc = html_meta(html_text)
    has_ext_asset = bool(_EXT_ASSET_RE.search(html_text))
    has_ext_url = bool(_EXTERNAL_RE.search(html_text) or _PROTO_REL_RE.search(html_text))
    interactive = bool(_INTERACTIVE_RE.search(html_text))
    size_ok = size <= MAX_BYTES
    return [
        {
            "id": "single-file",
            "label": "单文件原型",
            "ok": not has_ext_asset,
            "note": "未引用外部脚本 / 样式表" if not has_ext_asset else "发现 script src / link stylesheet / @import",
        },
        {
            "id": "no-external-url",
            "label": "零外部依赖",
            "ok": not has_ext_url,
            "note": "没有出现 http(s) 外链" if not has_ext_url else "发现外链或协议相对地址，上岛要求完全自包含",
        },
        {
            "id": "has-title",
            "label": "已写 <title>",
            "ok": bool(title),
            "note": f"<title>{title[:24]}</title>" if title else "缺少 <title>",
        },
        {
            "id": "has-description",
            "label": "已写 description",
            "ok": bool(desc),
            "note": desc[:30] + ("…" if len(desc) > 30 else "") if desc else '缺少 <meta name="description">',
        },
        {
            "id": "interactive",
            "label": "至少一个交互",
            "ok": interactive,
            "note": "检测到输入控件或事件监听" if interactive else "没有 input/button 或事件监听：静态页面不算能玩",
        },
        {
            "id": "size-ok",
            "label": "体积合规",
            "ok": size_ok,
            "note": f"{size / 1024:.1f} KB / {MAX_BYTES // 1024} KB" if size_ok else f"{size / 1024:.0f} KB 超过 {MAX_BYTES // 1024} KB 上限",
        },
    ]


def _suggest_controls(html_text: str) -> str:
    if re.search(r"<input[^>]*type=[\"']?range", html_text, re.I):
        return "拖动滑块"
    if re.search(r"addEventListener\s*\(\s*[\"'](?:input|change)", html_text, re.I):
        return "拖动调节"
    if re.search(r"pointerdown|mousedown|touchstart|onclick", html_text, re.I):
        return "点击画面"
    return "按页面提示互动"


def _hex_to_rgb(hex_color: str) -> tuple[int, int, int]:
    raw = hex_color.lstrip("#")
    if len(raw) == 3:
        raw = "".join(ch * 2 for ch in raw)
    return int(raw[0:2], 16), int(raw[2:4], 16), int(raw[4:6], 16)


def _luma(rgb: tuple[int, int, int]) -> float:
    return (0.299 * rgb[0] + 0.587 * rgb[1] + 0.114 * rgb[2]) / 255.0


def _saturation(rgb: tuple[int, int, int]) -> float:
    high, low = max(rgb), min(rgb)
    return 0.0 if high == 0 else (high - low) / high


def extract_palette(
    html_text: str,
    fallback: tuple[str, str] = ("#0b1026", "#f5d9a0"),
) -> list[str]:
    """从原型里挑两个代表色：最常见的一枚夜间底色 + 一枚亮色强调色，给封面用。"""
    counts: dict[str, int] = {}
    for match in _HEX_RE.finditer(html_text):
        raw = match.group(1)
        if len(raw) == 3:
            raw = "".join(ch * 2 for ch in raw)
        key = "#" + raw.lower()
        counts[key] = counts.get(key, 0) + 1
    if not counts:
        return [fallback[0], fallback[1]]

    scored = []
    for color, count in counts.items():
        rgb = _hex_to_rgb(color)
        scored.append((color, count, _luma(rgb), _saturation(rgb)))
    out: list[str] = []
    dark = sorted((item for item in scored if item[2] < 0.34), key=lambda item: (-item[1], item[2]))
    if dark:
        out.append(dark[0][0])
    accent = sorted(
        (item for item in scored if item[2] >= 0.42 and item[3] >= 0.16),
        key=lambda item: (-item[1], -item[3]),
    )
    for item in accent:
        if len(out) >= 2:
            break
        if item[0] not in out:
            out.append(item[0])
    for item in sorted(scored, key=lambda it: -it[1]):
        if len(out) >= 2:
            break
        if item[0] not in out:
            out.append(item[0])
    if not out:
        out.append(fallback[0])
    if len(out) < 2:
        out.append(fallback[1] if fallback[1] != out[0] else "#ffffff")
    return out[:2]


def _clean_palette(value: Any, fallback: list[str]) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return list(fallback[:2])
    cleaned: list[str] = []
    for item in value:
        raw = str(item or "").strip()
        if re.fullmatch(r"#(?:[0-9a-fA-F]{3}|[0-9a-fA-F]{6})", raw):
            if len(raw) == 4:
                raw = "#" + "".join(ch * 2 for ch in raw[1:])
            color = raw.lower()
            if color not in cleaned:
                cleaned.append(color)
        if len(cleaned) >= 2:
            break
    if len(cleaned) < 2:
        for color in fallback:
            if len(cleaned) >= 2:
                break
            if color not in cleaned:
                cleaned.append(color)
    return cleaned[:2]


def slug_from_name(filename: str) -> str:
    stem = Path(filename).stem.lower()
    slug = re.sub(r"[^a-z0-9]+", "-", stem).strip("-")
    if SLUG_RE.match(slug[:41]):
        return slug[:41].rstrip("-")
    # 中文/非 ASCII 文件名：不猜拼音，用稳定短哈希兜底，用户可在上架弹窗里改成英文 slug。
    return "play-" + hashlib.sha256(stem.encode("utf-8")).hexdigest()[:6]


def resolve_prototype(workspace: Path, rel_path: str) -> tuple[str, Path]:
    """只允许导出 <workspace>/lab/<name>.html；目录外和 .zgent 一律拒绝。"""
    root = Path(workspace).resolve()
    lab_dir = (root / "lab").resolve()
    raw = str(rel_path or "").strip().replace("\\", "/")
    if raw.startswith("./"):
        raw = raw[2:]
    if not raw or raw.startswith("/") or ".." in raw.split("/"):
        raise PlayError("原型路径不合法")
    target = (root / raw).resolve()
    if target.parent != lab_dir or target.suffix.lower() != ".html":
        raise PlayError("只能从工作区 lab/ 目录导出 .html 原型")
    if not target.is_file():
        raise PlayError("原型不存在：请确认文件在 lab/ 目录下")
    return f"lab/{target.name}", target


def draft_payload(workspace: Path, rel_path: str) -> dict[str, Any]:
    """上架弹窗的草稿：自动提取标题/描述/配色/校验项，人只补署名和标签。"""
    rel, target = resolve_prototype(workspace, rel_path)
    data = target.read_bytes()
    text = data.decode("utf-8", errors="replace")
    checks = analyze_html(text, len(data))
    title, desc = html_meta(text)
    origin = lab_store.load_imports(workspace).get(target.name) or {}
    return {
        "path": rel,
        "filename": target.name,
        "slug": slug_from_name(target.name),
        "title": (title or target.stem)[:MAX_TITLE],
        "summary": desc[:MAX_SUMMARY],
        "controls": _suggest_controls(text)[:MAX_CONTROLS],
        "tags": [],
        "license": LICENSES[0],
        "palette": extract_palette(text),
        "remix_of": origin.get("remix_of") or "",
        "origin": {
            "slug": origin.get("slug") or "",
            "title": origin.get("title") or "",
            "author": origin.get("author") or "",
        } if origin else None,
        "checks": checks,
        "playable": all(item["ok"] for item in checks),
        "size": len(data),
    }


def _parse_tags(value: Any) -> list[str]:
    if isinstance(value, (list, tuple)):
        parts = list(value)
    else:
        parts = re.split(r"[,，、;；\s]+", str(value or ""))
    out: list[str] = []
    for part in parts:
        tag = _collapse(part, MAX_TAG).lstrip("#")
        if tag and tag not in out:
            out.append(tag)
        if len(out) >= MAX_TAGS:
            break
    return out


def _clean_source(value: Any) -> dict[str, str]:
    if not isinstance(value, dict):
        return {}
    out: dict[str, str] = {}
    for key in ("skill", "module", "inspiration"):
        text = _collapse(value.get(key), MAX_SOURCE)
        if text:
            out[key] = text
    return out


def build_manifest(
    html_text: str,
    size: int,
    entry_sha: str,
    fields: dict[str, Any],
    draft: dict[str, Any],
) -> dict[str, Any]:
    checks = draft["checks"]
    if not all(item["ok"] for item in checks):
        raise PlayChecksFailed(checks)
    title = _collapse(fields["title"] if "title" in fields else draft["title"], MAX_TITLE)
    summary = _collapse(fields["summary"] if "summary" in fields else draft["summary"], MAX_SUMMARY)
    if not title:
        raise PlayError("作品名不能为空")
    if not summary:
        raise PlayError("还差一句玩法说明（浮岛卡片会显示它）")
    slug = str(fields.get("slug") or draft["slug"]).strip().lower()
    if not SLUG_RE.match(slug):
        raise PlayError("slug 需为 2–41 位小写字母 / 数字 / 短横线，例如 rain-island")
    github = str(fields.get("author_github") or "").strip().lstrip("@")
    if github and not GITHUB_RE.match(github):
        raise PlayError("GitHub 用户名格式不正确")
    display = _collapse(fields.get("author_display") or "", MAX_AUTHOR) or (github or "匿名岛民")
    license_name = str(fields.get("license") or LICENSES[0]).strip().upper()
    if license_name not in LICENSES:
        raise PlayError("许可只能是 " + " / ".join(LICENSES))
    remix_value = fields.get("remix_of") if "remix_of" in fields else draft.get("remix_of")
    remix_of = str(remix_value or "").strip().lower() or None
    if remix_of is not None and not SLUG_RE.match(remix_of):
        raise PlayError("remix_of 必须是原作品的 slug")
    return {
        "schema": SCHEMA,
        "slug": slug,
        "title": title,
        "summary": summary,
        "author": {"github": github, "display": display},
        "entry": "entry.html",
        "sha256": entry_sha,
        "size": size,
        "tags": _parse_tags(fields.get("tags")),
        "board": "play",
        "controls": _collapse(fields.get("controls") or draft["controls"], MAX_CONTROLS),
        "palette": _clean_palette(fields.get("palette"), draft["palette"]),
        "license": license_name,
        "source": _clean_source(fields.get("source")),
        "remix_of": remix_of,
        "created_with": f"Zgent {__version__}",
        "verify": {
            "playable": True,
            "checks": [{"id": item["id"], "ok": item["ok"], "note": item["note"]} for item in checks],
            "failed": [],
            "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
        },
    }


def _wrap_title(title: str, per_line: int = 10) -> list[str]:
    title = title.strip()
    if len(title) <= per_line:
        return [title]
    first = title[:per_line]
    rest = title[per_line:]
    if len(rest) > per_line:
        rest = rest[: per_line - 1] + "…"
    return [first, rest]


def build_cover_svg(manifest: dict[str, Any]) -> str:
    """1200×675 的自动封面：渐变底 + 星点 + 大标题，不依赖位图/截图。"""
    c0, c1 = manifest["palette"][0], manifest["palette"][1]
    lines = _wrap_title(manifest["title"])
    title_size = 68 if len(lines) == 1 and len(lines[0]) <= 7 else 56 if len(lines) == 1 else 50
    title_svg = []
    y = 502
    for line in lines:
        title_svg.append(
            f'<text x="72" y="{y}" font-family="\'Noto Serif SC\',\'Songti SC\',\'SimSun\',serif" '
            f'font-size="{title_size}" font-weight="900" fill="#f3f5ff" letter-spacing="4">{xml_escape(line)}</text>'
        )
        y += int(title_size * 1.18)
    summary = manifest["summary"]
    if len(summary) > 40:
        summary = summary[:39] + "…"
    author = ("@" + manifest["author"]["github"]) if manifest["author"].get("github") else manifest["author"]["display"]

    state = int(hashlib.sha256(manifest["slug"].encode("utf-8")).hexdigest()[:8], 16) or 1
    stars = []
    for _ in range(26):
        state = (state * 1103515245 + 12345) & 0x7FFFFFFF
        x = state % 1200
        state = (state * 1103515245 + 12345) & 0x7FFFFFFF
        yy = state % 675
        state = (state * 1103515245 + 12345) & 0x7FFFFFFF
        r = 0.8 + (state % 18) / 10.0
        state = (state * 1103515245 + 12345) & 0x7FFFFFFF
        op = 0.22 + (state % 46) / 100.0
        stars.append(f'<circle cx="{x}" cy="{yy}" r="{r:.1f}" fill="#ffffff" opacity="{op:.2f}"/>')

    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="675" viewBox="0 0 1200 675">'
        "<defs>"
        f'<linearGradient id="bg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{c0}"/>'
        '<stop offset="1" stop-color="#04050d"/></linearGradient>'
        f'<radialGradient id="glow" cx="78%" cy="18%" r="70%"><stop offset="0" stop-color="{c1}" stop-opacity=".55"/>'
        f'<stop offset=".55" stop-color="{c1}" stop-opacity=".08"/><stop offset="1" stop-color="{c1}" stop-opacity="0"/></radialGradient>'
        "</defs>"
        '<rect width="1200" height="675" fill="url(#bg)"/>'
        '<rect width="1200" height="675" fill="url(#glow)"/>'
        + "".join(stars)
        + f'<circle cx="965" cy="172" r="122" fill="{c1}" opacity=".14"/>'
        f'<circle cx="965" cy="172" r="78" fill="{c1}" opacity=".28"/>'
        f'<circle cx="936" cy="146" r="48" fill="#ffffff" opacity=".1"/>'
        '<rect x="72" y="452" width="108" height="1" fill="#ffffff" opacity=".28"/>'
        '<text x="72" y="78" font-family="\'Inter\',\'PingFang SC\',\'Microsoft YaHei\',sans-serif" font-size="18" '
        f'font-weight="700" fill="{c1}" letter-spacing="7">FUDAO · ZGENT PLAY</text>'
        + "".join(title_svg)
        + f'<text x="72" y="{y + 14}" font-family="\'PingFang SC\',\'Microsoft YaHei\',sans-serif" font-size="24" '
        f'fill="#c7cde6">{xml_escape(summary)}</text>'
        '<text x="72" y="640" font-family="\'PingFang SC\',\'Microsoft YaHei\',sans-serif" font-size="20" fill="#9aa3c7">'
        f'{xml_escape(author)} · {xml_escape(manifest["license"])} · 经 Zgent 验收 ✓</text>'
        "</svg>"
    )


def _bundle_readme(manifest: dict[str, Any]) -> str:
    author = ("@" + manifest["author"]["github"]) if manifest["author"].get("github") else manifest["author"]["display"]
    return (
        f"# 上岛包 · {manifest['title']}\n\n"
        f"- slug: `{manifest['slug']}`\n"
        f"- 作者: {author}\n"
        f"- 许可: {manifest['license']}\n"
        f"- 上岛校验: ✓ {len(manifest['verify']['checks'])}/{len(manifest['verify']['checks'])} 通过"
        "（单文件 / 无外链 / title / description / 可交互 / 体积）\n"
        f"- entry.html sha256: `{manifest['sha256']}`\n"
        + (f"- 改编自: `{manifest['remix_of']}`（上岛后会署名原作者并出现在原作页面）\n" if manifest.get("remix_of") else "")
        + "\n## 怎么上线\n\n"
        f"1. 解压后把整个 `{manifest['slug']}/` 文件夹放到浮岛仓库的 `community-plays/` 目录下；\n"
        "2. 本地可在浮岛仓库执行 `npm run plays:build`（独立复检 manifest 与 entry.html）再 `npm run build` 预览；\n"
        f"3. 提交 PR：CI 会自动复检所有上岛包，合入并部署后访问 `https://jhaoz833.github.io/lab/plays/{manifest['slug']}`。\n\n"
        "> 上岛包只包含单文件原型、清单、封面与验收回执；浮岛会把原型放进不带同源权限的沙箱 iframe 里运行，"
        "不暴露为同源页面。二创请保留 `remix_of`，原作页面会列出改编作品。\n"
    )


def export_bundle(
    workspace: Path,
    rel_path: str,
    fields: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], dict[str, bytes], bytes]:
    """校验并打上岛包。返回 (manifest, files, zip_bytes)；校验不过时抛 PlayChecksFailed/PlayError。"""
    fields = dict(fields or {})
    rel, target = resolve_prototype(workspace, rel_path)
    draft = draft_payload(workspace, rel)
    data = target.read_bytes()
    text = data.decode("utf-8", errors="replace")
    checks = draft["checks"]
    if not draft["playable"]:
        raise PlayChecksFailed(checks)
    sha = hashlib.sha256(data).hexdigest()
    manifest = build_manifest(text, len(data), sha, fields, draft)
    slug = manifest["slug"]
    cover = build_cover_svg(manifest).encode("utf-8")
    files = {
        "manifest.json": (json_dumps(manifest)).encode("utf-8"),
        "entry.html": data,
        "cover.svg": cover,
        "README.md": _bundle_readme(manifest).encode("utf-8"),
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, content in files.items():
            archive.writestr(f"{slug}/{name}", content)
    return manifest, files, buffer.getvalue()


def json_dumps(data: Any) -> str:
    import json

    return json.dumps(data, ensure_ascii=False, indent=2) + "\n"
