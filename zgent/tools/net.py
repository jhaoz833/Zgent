"""工具层共享 HTTP 客户端：统一浏览器 UA、超时与代理。

搜索和抓网页都走这里，避免每个工具各自维护一套网络参数。代理优先级：
``ZGENT_SEARCH_PROXY`` → 标准 ``HTTPS_PROXY`` 环境变量 → Windows 系统代理。
"""

from __future__ import annotations

import ipaddress
import os
import socket
from urllib.parse import urlparse

import httpx

BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
)

DEFAULT_HEADERS = {
    "User-Agent": BROWSER_UA,
    "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
}


def _private_url_allowed() -> bool:
    return os.environ.get("ZGENT_ALLOW_PRIVATE_FETCH", "").strip().lower() in {
        "1", "true", "yes", "on",
    }


def _host_is_private(host: str) -> bool:
    name = (host or "").strip().lower()
    if not name:
        return True
    if name == "localhost" or name.endswith(".localhost") or name.endswith(".local"):
        return True
    try:
        ip = ipaddress.ip_address(name.split("%")[0])
        return not ip.is_global
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(name, None)
    except OSError:
        return False  # 解析失败交给请求本身报错
    addresses = {info[4][0] for info in infos if info[4]}
    if not addresses:
        return False
    for address in addresses:
        try:
            ip = ipaddress.ip_address(address.split("%")[0])
        except ValueError:
            continue
        if not ip.is_global:
            return True
    return False


def assert_public_url(url: str) -> None:
    """拒绝抓取本机/内网/链路本地地址，避免 SSRF；可用环境变量显式放行。"""
    if _private_url_allowed():
        return
    parsed = urlparse(str(url or ""))
    if parsed.scheme not in {"http", "https"}:
        raise PermissionError("只允许抓取 http:// 或 https:// 地址")
    if _host_is_private(parsed.hostname or ""):
        raise PermissionError(
            "出于安全考虑，拒绝抓取本机或内网地址；确需访问可设置 ZGENT_ALLOW_PRIVATE_FETCH=1"
        )


def _windows_proxy() -> str:
    """读 Windows「Internet 选项」里的系统代理；PAC 自动配置不在范围内。"""
    if os.name != "nt":
        return ""
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Internet Settings",
        ) as key:
            enabled = winreg.QueryValueEx(key, "ProxyEnable")[0]
            server = winreg.QueryValueEx(key, "ProxyServer")[0]
    except (OSError, ImportError):
        return ""
    if not enabled or not server:
        return ""
    server = str(server).strip()
    if "=" in server:
        entries: dict[str, str] = {}
        for item in server.split(";"):
            name, _, value = item.partition("=")
            if name.strip() and value.strip():
                entries[name.strip().lower()] = value.strip()
        server = entries.get("https") or entries.get("http") or ""
    if not server:
        return ""
    if "://" not in server:
        server = "http://" + server
    return server


def proxy_url() -> str:
    for name in (
        "ZGENT_SEARCH_PROXY",
        "HTTPS_PROXY",
        "https_proxy",
        "HTTP_PROXY",
        "http_proxy",
    ):
        value = os.environ.get(name, "").strip()
        if value:
            return value
    use_system = os.environ.get("ZGENT_SEARCH_USE_SYSTEM_PROXY", "1").strip().lower()
    if use_system in {"0", "false", "no", "off"}:
        return ""
    return _windows_proxy()


async def resolve_baidu_link(client: httpx.AsyncClient, url: str) -> str:
    """百度搜索结果通常是 link?url=... 跳转；先取 302 的 Location 换成真实地址。"""
    if "baidu.com/link" not in url:
        return url
    try:
        response = await client.get(
            url,
            follow_redirects=False,
            headers={"Referer": "https://www.baidu.com/s"},
            timeout=httpx.Timeout(6.0, connect=3.0, read=4.0),
        )
        location = response.headers.get("location") or ""
        if location.startswith("http"):
            return location
    except httpx.HTTPError:
        pass
    return url


def build_client(
    *,
    total: float = 20.0,
    connect: float = 4.0,
    read: float = 10.0,
    headers: dict[str, str] | None = None,
    proxy: str = "",
) -> httpx.AsyncClient:
    options: dict = {
        "follow_redirects": True,
        "trust_env": True,
        "timeout": httpx.Timeout(
            total,
            connect=connect,
            read=read,
            write=read,
            pool=connect,
        ),
        "headers": {**DEFAULT_HEADERS, **(headers or {})},
    }
    value = str(proxy or "").strip() or proxy_url()
    if value:
        options["proxy"] = value
    return httpx.AsyncClient(**options)
