from __future__ import annotations

import inspect
import json
from dataclasses import dataclass
from typing import Any, Callable, get_type_hints

from ..types import ToolCall

_JSON_TYPES: dict[Any, str] = {
    str: "string",
    int: "integer",
    float: "number",
    bool: "boolean",
    list: "array",
    dict: "object",
}


@dataclass
class Tool:
    name: str
    description: str
    parameters: dict[str, Any]
    fn: Callable[..., Any]

    def schema(self) -> dict[str, Any]:
        return {
            "type": "function",
            "function": {
                "name": self.name,
                "description": self.description,
                "parameters": self.parameters,
            },
        }


def _json_type(annotation: Any) -> str:
    if annotation in _JSON_TYPES:
        return _JSON_TYPES[annotation]
    origin = getattr(annotation, "__origin__", None)
    if origin in (list, set, tuple):
        return "array"
    if origin is dict:
        return "object"
    return "string"


def _schema_from_signature(fn: Callable[..., Any]) -> dict[str, Any]:
    signature = inspect.signature(fn)
    try:
        hints = get_type_hints(fn)
    except Exception:
        hints = {}

    properties: dict[str, Any] = {}
    required: list[str] = []
    for name, parameter in signature.parameters.items():
        if name in {"self", "cls"}:
            continue
        properties[name] = {"type": _json_type(hints.get(name, str))}
        if parameter.default is inspect.Parameter.empty:
            required.append(name)

    return {"type": "object", "properties": properties, "required": required}


def _coerce(value: Any, expected: str | None) -> Any:
    if expected == "string":
        return value if isinstance(value, str) else str(value)
    if expected == "integer":
        if isinstance(value, bool):
            raise ValueError("需要整数")
        if isinstance(value, int):
            return value
        if isinstance(value, float) and value.is_integer():
            return int(value)
        if isinstance(value, str) and value.strip().lstrip("-").isdigit():
            return int(value)
        raise ValueError("需要整数")
    if expected == "number":
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            return value
        if isinstance(value, str):
            return float(value)
        raise ValueError("需要数字")
    if expected == "boolean":
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.lower() in {"true", "false"}:
            return value.lower() == "true"
        raise ValueError("需要布尔值")
    if expected == "array":
        if isinstance(value, list):
            return value
        raise ValueError("需要数组")
    if expected == "object":
        if isinstance(value, dict):
            return value
        raise ValueError("需要对象")
    return value


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, Tool] = {}

    def add(self, tool: Tool) -> None:
        self._tools[tool.name] = tool

    def tool(self, description: str, name: str | None = None) -> Callable[[Callable[..., Any]], Callable[..., Any]]:
        """把普通函数（同步或异步）注册成工具，参数表由类型注解自动生成。"""

        def decorator(fn: Callable[..., Any]) -> Callable[..., Any]:
            self.add(Tool(name or fn.__name__, description, _schema_from_signature(fn), fn))
            return fn

        return decorator

    def names(self) -> list[str]:
        return list(self._tools)

    def tools(self) -> list[Tool]:
        return list(self._tools.values())

    def get(self, name: str) -> Tool | None:
        return self._tools.get(name)

    def schemas(self) -> list[dict[str, Any]]:
        return [tool.schema() for tool in self._tools.values()]

    def normalize_arguments(self, name: str, arguments: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
        """按工具 schema 校验收敛参数：补类型、过滤未知字段、报告缺失必填项。

        返回 (规范化参数, 错误信息)。错误信息会回灌给模型，让它下一轮自己修正。
        """
        tool = self._tools.get(name)
        if tool is None:
            return {}, f"不存在工具 {name}"

        properties = tool.parameters.get("properties") or {}
        required = tool.parameters.get("required") or []

        missing = [
            key
            for key in required
            if key not in arguments or arguments[key] is None or arguments[key] == ""
        ]
        if missing:
            return {}, f"缺少必填参数：{', '.join(missing)}"

        normalized: dict[str, Any] = {}
        for key, value in arguments.items():
            if key not in properties:
                continue
            expected = (properties.get(key) or {}).get("type")
            try:
                normalized[key] = _coerce(value, expected)
            except (ValueError, TypeError) as exc:
                return {}, f"参数 {key} 类型错误：{exc}"
        return normalized, None

    async def execute(self, name: str, arguments: dict[str, Any]) -> Any:
        """执行工具并把异常抛给调用方，供任务网关做重试与状态记录。"""
        tool = self._tools.get(name)
        if tool is None:
            raise KeyError(f"不存在工具 {name}。可用工具：{', '.join(self._tools) or '无'}")
        if not isinstance(arguments, dict):
            raise ValueError("参数必须是 JSON 对象")
        result = tool.fn(**arguments)
        if inspect.isawaitable(result):
            result = await result
        return result

    async def invoke(self, call: ToolCall) -> str:
        tool = self._tools.get(call.name)
        if tool is None:
            return f"错误：不存在工具 {call.name}。可用工具：{', '.join(self._tools) or '无'}"

        try:
            arguments = json.loads(call.arguments or "{}")
            if not isinstance(arguments, dict):
                raise ValueError("参数必须是 JSON 对象")
        except Exception as exc:
            return f"错误：工具参数解析失败（{exc}）。请传入合法 JSON 对象。"

        try:
            result = await self.execute(call.name, arguments)
        except Exception as exc:
            return f"错误：{type(exc).__name__}: {exc}"

        text = result if isinstance(result, str) else json.dumps(result, ensure_ascii=False, default=str)
        if len(text) > 4000:
            text = text[:4000] + "\n...[输出已截断]"
        return text
