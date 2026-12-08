"""联网搜索：多源解析、降级、缓存与熔断。"""

from __future__ import annotations

import asyncio
import json

import httpx
import pytest

from zgent.tools import net, search
from zgent.tools.base import ToolRegistry


@pytest.fixture(autouse=True)
def _clean_state():
    search._reset_state()
    search.configure_search({})
    yield
    search._reset_state()
    search.configure_search({})


BING_RSS = """<?xml version="1.0" encoding="utf-8" ?>
<rss version="2.0"><channel><title>必应</title>
<item><title>Alpha</title><link>https://example.com/a</link>
<description>First &amp; best</description></item>
<item><title>Beta</title><link>https://example.com/b</link>
<description>Second</description></item>
</channel></rss>"""

BING_HTML = """
<li class="b_algo" data-id iid=SERP.1>
  <h2><a href="https://example.com/bing">Bing Title</a></h2>
  <p>Bing snippet</p>
</li>
"""

BAIDU_HTML = """
<h3 class="t"><a href="https://www.baidu.com/baidu.php?url=ad123">广告结果</a></h3>
<div class="c-abstract">广告摘要</div>
<h3 class="t"><a href="https://www.baidu.com/link?url=abc">Baidu Title</a></h3>
<div class="c-abstract">Baidu snippet</div>
"""

DDG_HTML = """
<a class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fddg">
  DDG Title
</a>
<a class="result__snippet" href="#">DDG snippet</a>
"""


def test_parse_bing_rss():
    results = search._parse_bing_rss(BING_RSS, 5)
    assert [item["title"] for item in results] == ["Alpha", "Beta"]
    assert results[0]["url"] == "https://example.com/a"
    assert results[0]["snippet"] == "First & best"


def test_parse_bing_html():
    results = search._parse_bing_html(BING_HTML, 5)
    assert results[0]["title"] == "Bing Title"
    assert results[0]["url"] == "https://example.com/bing"
    assert results[0]["snippet"] == "Bing snippet"


def test_parse_baidu_filters_ads():
    results = search._parse_baidu(BAIDU_HTML, 5)
    assert len(results) == 1
    assert results[0]["title"] == "Baidu Title"
    assert results[0]["snippet"] == "Baidu snippet"


def test_parse_duckduckgo_decodes_redirect():
    results = search._parse_duckduckgo(DDG_HTML, 5)
    assert results[0]["title"] == "DDG Title"
    assert results[0]["url"] == "https://example.com/ddg"
    assert results[0]["snippet"] == "DDG snippet"


def test_resolve_baidu_link():
    async def run():
        transport = httpx.MockTransport(
            lambda request: httpx.Response(
                302, headers={"Location": "https://example.com/real"}
            )
        )
        async with httpx.AsyncClient(transport=transport) as client:
            return await net.resolve_baidu_link(
                client, "https://www.baidu.com/link?url=x"
            )

    assert asyncio.run(run()) == "https://example.com/real"


def test_provider_order_from_env(monkeypatch):
    monkeypatch.delenv("ZGENT_SEARCH_PROVIDER", raising=False)
    monkeypatch.setenv("ZGENT_SEARCH_PROVIDERS", "ddg,bing,unknown")
    assert search._provider_order() == ["duckduckgo", "bing"]

    monkeypatch.setenv("ZGENT_SEARCH_PROVIDER", "baidu")
    assert search._provider_order() == ["baidu"]

    monkeypatch.delenv("ZGENT_SEARCH_PROVIDER")
    monkeypatch.delenv("ZGENT_SEARCH_PROVIDERS")
    assert search._provider_order("AI market size") == list(search.DEFAULT_PROVIDERS)
    assert search._provider_order("人工智能 市场规模") == list(search.CJK_PROVIDERS)


def test_fallback_uses_next_provider():
    async def failing(client, query, limit):
        raise httpx.ConnectTimeout("blocked")

    async def working(client, query, limit):
        return [{"title": "ok", "url": "https://example.com", "snippet": ""}]

    results, errors = asyncio.run(
        search._search_with_fallback(
            None,
            "q",
            5,
            order=["bing", "baidu"],
            providers={"bing": failing, "baidu": working},
        )
    )
    assert results[0]["source"] == "baidu"
    assert errors and errors[0].startswith("bing")


def test_tool_caches_successful_results(monkeypatch):
    calls: list[str] = []

    async def fake(client, query, limit):
        calls.append(query)
        return [{"title": "T", "url": "https://example.com", "snippet": "S"}]

    monkeypatch.setitem(search._PROVIDERS, "bing", fake)
    monkeypatch.setattr(search, "_provider_order", lambda query="": ["bing"])
    registry = ToolRegistry()
    search.register_search(registry)

    first = asyncio.run(registry.execute("web_search", {"query": "cache me", "limit": 3}))
    second = asyncio.run(registry.execute("web_search", {"query": "cache me", "limit": 3}))
    assert json.loads(first)[0]["source"] == "bing"
    assert first == second
    assert calls == ["cache me"]


def test_all_fail_opens_breaker(monkeypatch):
    calls: list[str] = []

    async def failing(client, query, limit):
        calls.append(query)
        raise httpx.ConnectError("all failed")

    monkeypatch.setitem(search._PROVIDERS, "bing", failing)
    monkeypatch.setattr(search, "_provider_order", lambda query="": ["bing"])
    registry = ToolRegistry()
    search.register_search(registry)

    with pytest.raises(search.SearchUnavailable) as first:
        asyncio.run(registry.execute("web_search", {"query": "blocked"}))
    assert "联网搜索不可用" in str(first.value)
    assert "bing: ConnectError" in str(first.value)

    # 熔断期内第二次调用直接失败，不再真正请求搜索源。
    with pytest.raises(search.SearchUnavailable) as second:
        asyncio.run(registry.execute("web_search", {"query": "blocked-again"}))
    assert "秒后可重试" in str(second.value)
    assert calls == ["blocked"]


def test_proxy_env_precedence(monkeypatch):
    monkeypatch.setenv("ZGENT_SEARCH_PROXY", "http://127.0.0.1:7890")
    assert net.proxy_url() == "http://127.0.0.1:7890"


def test_search_settings_persist(tmp_path):
    settings = search.SearchSettings(tmp_path)
    assert settings.payload() == {"providers": [], "proxy": ""}

    saved = settings.save(["baidu", "bing"], "http://127.0.0.1:7890")
    assert saved["providers"] == ["baidu", "bing"]
    assert saved["proxy"] == "http://127.0.0.1:7890"
    assert search.SearchSettings(tmp_path).payload() == saved

    with pytest.raises(ValueError):
        settings.save(["unknown"], "")
    with pytest.raises(ValueError):
        settings.save(["baidu"], "127.0.0.1:7890")


def test_configure_search_controls_order():
    search.configure_search({"providers": ["bing"], "proxy": ""})
    assert search._provider_order("人工智能") == ["bing"]
    assert search.current_proxy() == ""

    search.configure_search({"providers": [], "proxy": "http://127.0.0.1:7890"})
    assert search._provider_order("人工智能") == list(search.CJK_PROVIDERS)
    assert search.current_proxy() == "http://127.0.0.1:7890"


def test_private_fetch_is_blocked(monkeypatch):
    monkeypatch.delenv("ZGENT_ALLOW_PRIVATE_FETCH", raising=False)
    with pytest.raises(PermissionError):
        net.assert_public_url("http://127.0.0.1:8765/api/bootstrap")
    with pytest.raises(PermissionError):
        net.assert_public_url("http://localhost/file")

    monkeypatch.setenv("ZGENT_ALLOW_PRIVATE_FETCH", "1")
    net.assert_public_url("http://127.0.0.1:8765/api/bootstrap")


def test_public_fetch_is_allowed(monkeypatch):
    monkeypatch.delenv("ZGENT_ALLOW_PRIVATE_FETCH", raising=False)

    def fake_getaddrinfo(host, port):
        return [(2, 1, 6, "", ("93.184.216.34", 0))]

    monkeypatch.setattr(net.socket, "getaddrinfo", fake_getaddrinfo)
    net.assert_public_url("https://example.com/page")
