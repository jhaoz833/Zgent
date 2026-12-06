from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass
from typing import Any, Protocol

from .contracts import VerificationSpec
from .providers.base import Provider
from .text import clip


@dataclass
class CheckResult:
    name: str
    passed: bool
    detail: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {"name": self.name, "passed": self.passed, "detail": self.detail}


class Verifier(Protocol):
    async def verify(self, text: str, context: dict[str, Any]) -> list[CheckResult]: ...


class CompositeVerifier:
    def __init__(self, verifiers: list[Verifier]) -> None:
        self.verifiers = verifiers

    async def verify(self, text: str, context: dict[str, Any]) -> list[CheckResult]:
        checks: list[CheckResult] = []
        for verifier in self.verifiers:
            checks.extend(await verifier.verify(text, context))
        return checks


class RequirementsVerifier:
    """确定性验收：长度、章节、禁用占位、正则与 JSON 结构。"""

    def __init__(self, spec: VerificationSpec) -> None:
        self.spec = spec
        self._patterns = [re.compile(pattern) for pattern in spec.required_patterns]

    async def verify(self, text: str, context: dict[str, Any]) -> list[CheckResult]:
        checks: list[CheckResult] = []
        if self.spec.min_chars:
            checks.append(
                CheckResult(
                    "min_chars",
                    len(text.strip()) >= self.spec.min_chars,
                    f"{len(text.strip())} 字符（要求 {self.spec.min_chars}）",
                )
            )
        for section in self.spec.required_sections:
            checks.append(
                CheckResult(
                    f"section:{section}",
                    section in text,
                    "存在" if section in text else "缺失",
                )
            )
        if self.spec.forbidden_markers:
            found = [marker for marker in self.spec.forbidden_markers if marker in text]
            checks.append(
                CheckResult(
                    "forbidden_markers",
                    not found,
                    "无禁用内容" if not found else f"发现：{', '.join(found)}",
                )
            )
        for index, pattern in enumerate(self._patterns, 1):
            matched = pattern.search(text) is not None
            checks.append(
                CheckResult(
                    f"pattern:{index}",
                    matched,
                    f"{pattern.pattern}：" + ("命中" if matched else "未命中"),
                )
            )
        if self.spec.require_json:
            try:
                json.loads(text)
                valid = True
                detail = "合法 JSON"
            except json.JSONDecodeError as exc:
                valid = False
                detail = f"JSON 解析失败：{exc.msg}"
            checks.append(CheckResult("json_output", valid, detail))
        return checks


class ModelVerifier:
    """独立 Reviewer 提示词，用一个没有工具上下文的调用检查自然语言验收项。"""

    SYSTEM = """[ZGENT:VERIFIER]
你是独立验收员。只根据任务目标、验收标准和待验收内容判断，不执行工具，不补充事实。
只输出一个 JSON 对象，不要代码块围栏：
{"checks":[{"name":"简短名称","passed":true,"detail":"具体依据"}]}
每个验收项都要检查；不确定时判为失败并说明原因。"""

    def __init__(
        self,
        provider: Provider,
        acceptance: list[str],
        timeout: float = 60.0,
        max_checks: int = 12,
    ) -> None:
        self.provider = provider
        self.acceptance = [item.strip() for item in acceptance if item.strip()]
        self.timeout = timeout
        self.max_checks = max_checks

    async def verify(self, text: str, context: dict[str, Any]) -> list[CheckResult]:
        if not self.acceptance:
            return []
        payload = {
            "任务目标": context.get("goal", ""),
            "约束": context.get("constraints", []),
            "验收标准": self.acceptance,
            "待验收内容": clip(text, 16000),
        }

        async def consume() -> str:
            from .types import Message

            messages = [
                Message(role="system", content=self.SYSTEM),
                Message(role="user", content=json.dumps(payload, ensure_ascii=False)),
            ]
            parts: list[str] = []
            async for chunk in self.provider.stream(messages, []):
                if chunk.text:
                    parts.append(chunk.text)
            return "".join(parts).strip()

        try:
            raw = await asyncio.wait_for(consume(), timeout=self.timeout)
            data = _parse_object(raw)
            rows = data.get("checks")
            if not isinstance(rows, list) or not rows:
                raise ValueError("验收器未返回非空 checks 数组")
            checks: list[CheckResult] = []
            for row in rows[: self.max_checks]:
                if not isinstance(row, dict) or not isinstance(row.get("passed"), bool):
                    raise ValueError("checks 中存在无效条目")
                checks.append(
                    CheckResult(
                        str(row.get("name") or "model_check"),
                        row["passed"],
                        str(row.get("detail") or ""),
                    )
                )
            return checks
        except Exception as exc:
            return [CheckResult("model_verifier", False, f"验收调用失败：{type(exc).__name__}: {exc}")]


def _parse_object(text: str) -> dict[str, Any]:
    start = text.find("{")
    end = text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("输出不是 JSON 对象")
    data = json.loads(text[start : end + 1])
    if not isinstance(data, dict):
        raise ValueError("输出不是 JSON 对象")
    return data


def failed_checks(checks: list[CheckResult]) -> list[CheckResult]:
    return [check for check in checks if not check.passed]


def feedback_text(checks: list[CheckResult]) -> str:
    lines = ["上一轮交付未通过验收，请修正后重新输出完整答案："]
    lines.extend(f"- {check.name}：{check.detail}" for check in failed_checks(checks))
    return "\n".join(lines)
