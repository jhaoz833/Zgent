from __future__ import annotations

import asyncio
import json

from zgent.contracts import VerificationSpec
from zgent.providers.base import Chunk
from zgent.verification import ModelVerifier, RequirementsVerifier


def test_requirements_verifier_checks_sections_patterns_and_json():
    verifier = RequirementsVerifier(
        VerificationSpec(
            min_chars=10,
            required_sections=["## 结论"],
            forbidden_markers=["TODO"],
            required_patterns=[r"证据\d+"],
        )
    )
    checks = asyncio.run(verifier.verify("## 结论\n证据1支持该判断。", {}))
    assert all(check.passed for check in checks)

    checks = asyncio.run(verifier.verify("## 结论\nTODO 证据不足。", {}))
    assert any(check.name == "forbidden_markers" and not check.passed for check in checks)
    assert any(check.name == "pattern:1" and not check.passed for check in checks)


def test_requirements_verifier_can_require_json():
    verifier = RequirementsVerifier(VerificationSpec(require_json=True))
    assert asyncio.run(verifier.verify('{"ok": true}', {}))[0].passed is True
    assert asyncio.run(verifier.verify("not json", {}))[0].passed is False


class _VerifierProvider:
    name = "stub"

    async def stream(self, messages, tools):
        payload = {
            "checks": [
                {"name": "has_evidence", "passed": True, "detail": "包含证据"},
                {"name": "no_overclaim", "passed": False, "detail": "存在过度推断"},
            ]
        }
        yield Chunk(text=json.dumps(payload, ensure_ascii=False))
        yield Chunk(finish_reason="stop")


def test_model_verifier_parses_independent_review():
    verifier = ModelVerifier(_VerifierProvider(), ["有证据", "不过度推断"])
    checks = asyncio.run(verifier.verify("一个待验收答案", {"goal": "测试"}))
    assert [check.name for check in checks] == ["has_evidence", "no_overclaim"]
    assert [check.passed for check in checks] == [True, False]


class _BrokenProvider:
    name = "broken"

    async def stream(self, messages, tools):
        yield Chunk(text="not-json")
        yield Chunk(finish_reason="stop")


def test_model_verifier_fails_closed_on_bad_output():
    verifier = ModelVerifier(_BrokenProvider(), ["必须包含证据"])
    checks = asyncio.run(verifier.verify("答案", {}))
    assert checks[0].name == "model_verifier"
    assert checks[0].passed is False
