"""联网搜索：国内优先的多源自动降级。

顺序默认是 Bing（RSS → HTML）→ 百度 → DuckDuckGo。Bing RSS 体积小、
结构稳定，是首选；DuckDuckGo 放在最后，网络允许时仍然可用。

除了降级，这里还负责：

- 单源 10 秒、整体 22 秒的硬预算，避免被墙时一次卡 60 多秒；
- 成功结果缓存 5 分钟；
- 全部失败后熔断 60 秒，期间直接返回可行动的报错，不再反复等待。
"""

from __future__ import annotations

import asyncio
import base64
import html as html_lib
import json
import os
import re
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Awaitable, Callable
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from .base import ToolRegistry
from .net import build_client, resolve_baidu_link

SEARCH_BUDGET = 22.0
PROVIDER_TIMEOUT = 10.0
CACHE_TTL = 300.0
BREAKER_SECONDS = 60.0
MAX_CACHE_ENTRIES = 32
DEFAULT_PROVIDERS = ("bing", "baidu", "duckduckgo")
CJK_PROVIDERS = ("baidu", "bing", "duckduckgo")
_CJK = re.compile(r"[\u4e00-\u9fff]")
_ALIASES = {
    "bing": "bing",
    "bing-cn": "bing",
    "cnbing": "bing",
    "baidu": "baidu",
    "ddg": "duckduckgo",
    "duck": "duckduckgo",
    "duckduckgo": "duckduckgo",
}

_TAGS = re.compile(r"<[^>]+>")
_ANCHOR = re.compile(r"<a\b([^>]*)>(.*?)</a>", re.S)

SearchProvider = Callable[[httpx.AsyncClient, str, int], Awaitable[list[dict[str, str]]]]


class SearchUnavailable(RuntimeError):
    """所有搜索源都不可用；模型应停止继续重试。"""


def _clean(text: str) -> str:
    return html_lib.unescape(_TAGS.sub("", text or "")).strip()


def _attr(attrs: str, name: str) -> str:
    match = re.search(rf'\b{name}\s*=\s*"([^"]*)"', attrs or "")
    return match.group(1) if match else ""


def _real_url(href: str) -> str:
    href = html_lib.unescape(href or "").strip()
    if href.startswith("//"):
        href = "https:" + href
    parsed = urlparse(href)
    if "duckduckgo.com" in parsed.netloc and parsed.path.startswith("/l/"):
        target = parse_qs(parsed.query).get("uddg")
        if target:
            return unquote(target[0]).strip()
    if "bing.com" in parsed.netloc and parsed.path.startswith("/ck/a"):
        target = parse_qs(parsed.query).get("u", [""])[0]
        if target.startswith("a1"):
            encoded = target[2:]
            encoded += "=" * (-len(encoded) % 4)
            try:
                return base64.urlsafe_b64decode(encoded).decode("utf-8", "replace")
            except (ValueError, UnicodeDecodeError):
                pass
    return href


# ------------------------------------------------------------------ 解析器
def _parse_bing_rss(text: str, limit: int) -> list[dict[str, str]]:
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return []
    results: list[dict[str, str]] = []
    for item in root.iter("item"):
        title = _clean(item.findtext("title") or "")
        url = _real_url(item.findtext("link") or "")
        if not title or not url:
            continue
        results.append({
            "title": title,
            "url": url,
            "snippet": _clean(item.findtext("description") or ""),
        })
        if len(results) >= limit:
            break
    return results


_BING_ITEM = re.compile(r'<li[^>]+class="[^"]*\bb_algo\b[^"]*"[^>]*>(.*?)</li>', re.S)
_BING_LINK = re.compile(r'<h2[^>]*>.*?<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', re.S)
_BING_SNIPPET = re.compile(r"<p[^>]*>(.*?)</p>", re.S)


def _parse_bing_html(text: str, limit: int) -> list[dict[str, str]]:
    results: list[dict[str, str]] = []
    for block in _BING_ITEM.findall(text) or [text]:
        link = _BING_LINK.search(block)
        if not link:
            continue
        title = _clean(link.group(2))
        url = _real_url(link.group(1))
        if not title or not url:
            continue
        snippet = _BING_SNIPPET.search(block)
        results.append({
            "title": title,
            "url": url,
            "snippet": _clean(snippet.group(1)) if snippet else "",
        })
        if len(results) >= limit:
            break
    return results


_BAIDU_H3 = re.compile(r"<h3[^>]*>(.*?)</h3>", re.S)
_BAIDU_LINK = re.compile(r'<a[^>]+href="([^"]+)"[^>]*>(.*?)</a>', re.S)
_BAIDU_SNIPPET = re.compile(
    r'<(?:div|span)[^>]+class="[^"]*(?:c-abstract|content-right_|c-span-last)[^"]*"[^>]*>(.*?)</(?:div|span)>',
    re.S,
)


def _parse_baidu(text: str, limit: int) -> list[dict[str, str]]:
    results: list[dict[str, str]] = []
    for match in _BAIDU_H3.finditer(text):
        link = _BAIDU_LINK.search(match.group(1))
        if not link:
            continue
        title = _clean(link.group(2))
        url = _real_url(link.group(1))
        if not title or not url:
            continue
        # 百度广告通常走 baidu.php 跳转，过滤掉能明显提升结果质量。
        if "/baidu.php" in url:
            continue
        snippet = _BAIDU_SNIPPET.search(text[match.end(): match.end() + 2500])
        results.append({
            "title": title,
            "url": url,
            "snippet": _clean(snippet.group(1)) if snippet else "",
        })
        if len(results) >= limit:
            break
    return results


def _parse_duckduckgo(text: str, limit: int) -> list[dict[str, str]]:
    links: list[tuple[str, str]] = []
    snippets: list[str] = []
    for attrs, body in _ANCHOR.findall(text):
        classes = _attr(attrs, "class")
        if "result__a" in classes:
            links.append((_attr(attrs, "href"), body))
        elif "result__snippet" in classes:
            snippets.append(body)
    results: list[dict[str, str]] = []
    for index, (href, title) in enumerate(links[:limit]):
        url = _real_url(href)
        clean_title = _clean(title)
        if not url or not clean_title:
            continue
        results.append({
            "title": clean_title,
            "url": url,
            "snippet": _clean(snippets[index]) if index < len(snippets) else "",
        })
    return results


# ------------------------------------------------------------------ 搜索源
async def _search_bing(client: httpx.AsyncClient, query: str, limit: int) -> list[dict[str, str]]:
    # RSS 优先：几 KB、结构稳定、没有 JS 反爬。
    try:
        response = await client.get(
            "https://cn.bing.com/search",
            params={"q": query, "format": "rss"},
            timeout=httpx.Timeout(8.0, connect=4.0, read=6.0),
        )
        if response.status_code == 200:
            results = _parse_bing_rss(response.text, limit)
            if results:
                return results
    except httpx.HTTPError:
        pass
    response = await client.get("https://cn.bing.com/search", params={"q": query})
    response.raise_for_status()
    return _parse_bing_html(response.text, limit)


async def _search_baidu(client: httpx.AsyncClient, query: str, limit: int) -> list[dict[str, str]]:
    response = await client.get(
        "https://www.baidu.com/s",
        params={"wd": query, "ie": "utf-8"},
    )
    response.raise_for_status()
    results = _parse_baidu(response.text, limit)
    if not results:
        return []
    # 跳转链接换成真实 URL，后续 fetch 才能直接抓取和引用。
    resolved = await asyncio.gather(
        *[resolve_baidu_link(client, item["url"]) for item in results],
        return_exceptions=True,
    )
    for item, value in zip(results, resolved):
        if isinstance(value, str) and value.startswith("http"):
            item["url"] = value
    return results


async def _search_duckduckgo(client: httpx.AsyncClient, query: str, limit: int) -> list[dict[str, str]]:
    response = await client.get(
        "https://html.duckduckgo.com/html/",
        params={"q": query},
    )
    response.raise_for_status()
    return _parse_duckduckgo(response.text, limit)


_PROVIDERS: dict[str, SearchProvider] = {
    "bing": _search_bing,
    "baidu": _search_baidu,
    "duckduckgo": _search_duckduckgo,
}

_SETTINGS_FILE = "search.json"
_settings: dict[str, Any] = {"providers": [], "proxy": ""}


def _normalize_settings(data: dict[str, Any]) -> dict[str, Any]:
    names: list[str] = []
    for item in data.get("providers") or []:
        name = _ALIASES.get(str(item).strip().lower())
        if name and name not in names:
            names.append(name)
    return {
        "providers": names,
        "proxy": str(data.get("proxy") or "").strip(),
    }


class SearchSettings:
    """应用级搜索偏好：搜索源顺序与代理，所有工作区共用。"""

    def __init__(self, app_dir: Path) -> None:
        self.path = Path(app_dir) / _SETTINGS_FILE
        self._lock = threading.Lock()
        self._data = self._read()

    def _read(self) -> dict[str, Any]:
        if not self.path.is_file():
            return _normalize_settings({})
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return _normalize_settings({})
        return _normalize_settings(data if isinstance(data, dict) else {})

    def payload(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._data)

    def save(self, providers=None, proxy: str | None = None) -> dict[str, Any]:
        names: list[str] = []
        for item in providers or []:
            name = _ALIASES.get(str(item).strip().lower())
            if not name:
                raise ValueError(f"未知搜索源：{item}")
            if name not in names:
                names.append(name)
        value = str(proxy or "").strip()
        if value and not re.match(r"^https?://", value, re.I):
            raise ValueError("代理地址必须以 http:// 或 https:// 开头")
        with self._lock:
            self._data = {"providers": names, "proxy": value}
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_name(self.path.name + ".tmp")
            tmp.write_text(
                json.dumps(self._data, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            os.replace(tmp, self.path)
            return dict(self._data)


def configure_search(data: dict[str, Any] | None) -> None:
    global _settings
    _settings = _normalize_settings(data or {})


def current_proxy() -> str:
    return str(_settings.get("proxy") or "")


def _provider_order(query: str = "") -> list[str]:
    if _settings.get("providers"):
        return list(_settings["providers"])
    single = os.environ.get("ZGENT_SEARCH_PROVIDER", "").strip().lower()
    if single:
        name = _ALIASES.get(single)
        if name:
            return [name]
    raw = os.environ.get("ZGENT_SEARCH_PROVIDERS", "").strip()
    names: list[str] = []
    for item in raw.split(","):
        name = _ALIASES.get(item.strip().lower())
        if name and name not in names:
            names.append(name)
    if names:
        return names
    # Bing 对中文长查询的相关性不稳定，中文优先用百度；英文优先 Bing。
    return list(CJK_PROVIDERS if _CJK.search(query) else DEFAULT_PROVIDERS)


# ------------------------------------------------------------------ 缓存 / 熔断
_cache: dict[str, tuple[float, str]] = {}
_cache_lock = threading.Lock()
_breaker_until = 0.0
_breaker_message = ""
_breaker_lock = threading.Lock()


def _cache_key(query: str, limit: int, order: list[str]) -> str:
    return f"{query.strip().lower()}|{limit}|{','.join(order)}"


def _cache_get(key: str) -> str:
    now = time.time()
    with _cache_lock:
        item = _cache.get(key)
        if item is None:
            return ""
        if item[0] <= now:
            _cache.pop(key, None)
            return ""
        return item[1]


def _cache_put(key: str, value: str) -> None:
    now = time.time()
    with _cache_lock:
        if len(_cache) >= MAX_CACHE_ENTRIES:
            for name in [name for name, (expires, _) in _cache.items() if expires <= now]:
                _cache.pop(name, None)
            if len(_cache) >= MAX_CACHE_ENTRIES:
                oldest = min(_cache, key=lambda name: _cache[name][0])
                _cache.pop(oldest, None)
        _cache[key] = (now + CACHE_TTL, value)


def _breaker_active() -> str:
    with _breaker_lock:
        remaining = _breaker_until - time.time()
        if remaining <= 0:
            return ""
        return f"{_breaker_message}（{int(remaining) + 1} 秒后可重试）"


def _open_breaker(message: str) -> None:
    global _breaker_until, _breaker_message
    with _breaker_lock:
        _breaker_until = time.time() + BREAKER_SECONDS
        _breaker_message = message


def _reset_state() -> None:
    """清缓存与熔断状态，测试和手动恢复用。"""
    global _breaker_until, _breaker_message
    with _cache_lock:
        _cache.clear()
    with _breaker_lock:
        _breaker_until = 0.0
        _breaker_message = ""


# ------------------------------------------------------------------ 降级
async def _search_with_fallback(
    client: httpx.AsyncClient,
    query: str,
    limit: int,
    order: list[str] | None = None,
    providers: dict[str, SearchProvider] | None = None,
) -> tuple[list[dict[str, str]], list[str]]:
    table = providers or _PROVIDERS
    names = order or _provider_order(query)
    errors: list[str] = []
    deadline = time.monotonic() + SEARCH_BUDGET
    for name in names:
        provider = table.get(name)
        if provider is None:
            continue
        remaining = deadline - time.monotonic()
        if remaining <= 1.0:
            errors.append(f"{name}: 超出总预算")
            break
        try:
            results = await asyncio.wait_for(
                provider(client, query, limit),
                timeout=min(PROVIDER_TIMEOUT, remaining),
            )
        except asyncio.TimeoutError:
            errors.append(f"{name}: 超时")
            continue
        except Exception as exc:
            errors.append(f"{name}: {type(exc).__name__}")
            continue
        if results:
            for item in results:
                item.setdefault("source", name)
            return results, errors
        errors.append(f"{name}: 无结果")
    return [], errors


def _failure_message(errors: list[str]) -> str:
    detail = "；".join(errors[:4])
    if errors and all("无结果" in item for item in errors):
        text = (
            "联网搜索没有返回结果：搜索源可能触发了反爬或页面结构变化。"
            "请更换关键词，或设置 HTTPS_PROXY 后重试。"
        )
    else:
        text = (
            "联网搜索不可用：所有搜索源都失败。"
            "请检查网络或代理（可设置 HTTPS_PROXY / ZGENT_SEARCH_PROXY），稍后再试。"
        )
    return f"{text}（{detail}）" if detail else text


async def run_search(query: str, limit: int = 5) -> str:
    text = str(query or "").strip()
    if not text:
        raise ValueError("query 不能为空")
    try:
        count = int(limit)
    except (TypeError, ValueError):
        count = 5
    count = max(1, min(count, 10))

    order = _provider_order(text)
    key = _cache_key(text, count, order)
    cached = _cache_get(key)
    if cached:
        return cached

    blocked = _breaker_active()
    if blocked:
        raise SearchUnavailable(blocked)

    async with build_client(
        total=SEARCH_BUDGET,
        connect=4.0,
        read=8.0,
        proxy=current_proxy(),
    ) as client:
        results, errors = await _search_with_fallback(client, text, count, order)

    if not results:
        message = _failure_message(errors)
        _open_breaker(message)
        raise SearchUnavailable(message)

    payload = json.dumps(results, ensure_ascii=False)
    _cache_put(key, payload)
    return payload


def register_search(registry: ToolRegistry) -> None:
    @registry.tool("联网搜索，返回 title / url / snippet 的 JSON 列表；自动在 Bing、百度、DuckDuckGo 之间降级")
    async def web_search(query: str, limit: int = 5) -> str:
        return await run_search(query, limit)
