from __future__ import annotations

import ast
import operator
import re
from datetime import datetime
from html import unescape

import httpx

from .base import ToolRegistry

_BIN_OPS = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
    ast.Pow: operator.pow,
}
_UNARY_OPS = {ast.UAdd: operator.pos, ast.USub: operator.neg}


def _eval_node(node: ast.AST) -> float:
    if isinstance(node, ast.Expression):
        return _eval_node(node.body)
    if isinstance(node, ast.Constant) and isinstance(node.value, (int, float)):
        return node.value
    if isinstance(node, ast.BinOp) and type(node.op) in _BIN_OPS:
        return _BIN_OPS[type(node.op)](_eval_node(node.left), _eval_node(node.right))
    if isinstance(node, ast.UnaryOp) and type(node.op) in _UNARY_OPS:
        return _UNARY_OPS[type(node.op)](_eval_node(node.operand))
    raise ValueError("表达式包含不支持的语法")


def _html_to_text(html: str) -> str:
    html = re.sub(r"(?is)<(script|style|noscript|svg)[^>]*>.*?</\1>", " ", html)
    html = re.sub(r"(?s)<!--.*?-->", " ", html)
    html = re.sub(r"(?i)<br\s*/?>|</p>|</div>|</li>|</h[1-6]>", "\n", html)
    text = re.sub(r"(?s)<[^>]+>", " ", html)
    text = unescape(text)
    lines = [re.sub(r"[ \t\u00a0]+", " ", line).strip() for line in text.splitlines()]
    return "\n".join(line for line in lines if line)


def build_tools() -> ToolRegistry:
    """内置工具保持最少：一个算、一个看时间、一个读网页。其余能力走插件。"""

    registry = ToolRegistry()

    @registry.tool("计算数学表达式，例如 (12+3)*4**2")
    def calc(expression: str) -> str:
        value = _eval_node(ast.parse(expression, mode="eval"))
        return f"{expression} = {value:g}"

    @registry.tool("获取当前本地日期与时间")
    def now() -> str:
        return datetime.now().astimezone().strftime("%Y-%m-%d %H:%M:%S %Z (%A)")

    @registry.tool("抓取网页并返回去掉标签后的正文，用于探索和查资料")
    async def fetch(url: str, max_chars: int = 6000) -> str:
        if not url.startswith(("http://", "https://")):
            return "错误：url 必须以 http:// 或 https:// 开头"
        async with httpx.AsyncClient(follow_redirects=True, timeout=20.0) as client:
            response = await client.get(url, headers={"User-Agent": "Zgent/0.1"})
            response.raise_for_status()
        return _html_to_text(response.text)[:max_chars]

    return registry
