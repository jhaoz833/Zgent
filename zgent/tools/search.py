from __future__ import annotations

import html as html_lib
import json
import re
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from .base import ToolRegistry

_TAGS = re.compile(r"<[^>]+>")
_RESULT_LINK = re.compile(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>', re.S)
_RESULT_SNIPPET = re.compile(r'class="result__snippet"[^>]*>(.*?)</a>', re.S)


def _clean(text: str) -> str:
    return html_lib.unescape(_TAGS.sub("", text)).strip()


def _real_url(href: str) -> str:
    href = html_lib.unescape(href)
    if href.startswith("//"):
        href = "https:" + href
    parsed = urlparse(href)
    if "duckduckgo.com" in parsed.netloc and parsed.path.startswith("/l/"):
        target = parse_qs(parsed.query).get("uddg")
        if target:
            return unquote(target[0])
    return href


def register_search(registry: ToolRegistry) -> None:
    @registry.tool("联网搜索，返回包含 title / url / snippet 的 JSON 列表")
    async def web_search(query: str, limit: int = 5) -> str:
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Zgent/0.1"}
        async with httpx.AsyncClient(follow_redirects=True, timeout=25.0) as client:
            response = await client.get(
                "https://html.duckduckgo.com/html/",
                params={"q": query},
                headers=headers,
            )
            response.raise_for_status()
            page = response.text

        links = _RESULT_LINK.findall(page)
        snippets = _RESULT_SNIPPET.findall(page)
        results = []
        for index, (href, title) in enumerate(links[:limit]):
            results.append(
                {
                    "title": _clean(title),
                    "url": _real_url(href),
                    "snippet": _clean(snippets[index]) if index < len(snippets) else "",
                }
            )
        if not results:
            raise RuntimeError("搜索无结果，可能是网络受限或页面结构变化")
        return json.dumps(results, ensure_ascii=False)
