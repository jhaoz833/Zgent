"""意图面板：读数结构、模型版分析、事件时序与降级、前端接线。

这里刻意不连真实模型：意图分析的价值在于「模型版失败时面板仍然诚实」，
所以用固定文本的 stub provider 把成功、坏输出、超时三条路径都钉住。
"""

from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import pytest

from zgent.config import Config
from zgent.intent import (
    IntentAnalysisError,
    LLMIntentAnalyzer,
    analyze_intent,
    reading_from_state,
)
from zgent.loop import Agent
from zgent.memory.session import Session
from zgent.providers.base import Chunk
from zgent.tools.base import ToolRegistry

WEB = Path(__file__).resolve().parent.parent / "zgent" / "web"

VALID_PAYLOAD = {
    "summary": "把下划线当分隔符转成连字符，而不是删掉",
    "confidence": 0.72,
    "dimensions": [
        {"name": "change_kind", "value": "修复缺陷", "confidence": 0.8},
        {"name": "target", "value": "src/utils/slugify.py", "confidence": 0.75},
        {"name": "change", "value": "下划线转为 -", "confidence": 0.6},
        {"name": "verification", "value": "未说明", "confidence": 0.2},
        {"name": "scope", "value": "单文件", "confidence": 0.7},
    ],
    "ambiguities": ["验证方式未说明"],
    "clarify": "下划线应该转成连字符还是保留？",
}
VALID_JSON = json.dumps(VALID_PAYLOAD, ensure_ascii=False)


class _TextProvider:
    """只回固定文本的 provider，把意图分析与主循环彻底解耦。"""

    name = "stub"

    def __init__(self, text: str = "收到。", delay: float = 0.0) -> None:
        self.text = text
        self.delay = delay
        self.calls = 0

    async def stream(self, messages, tools):
        self.calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        yield Chunk(text=self.text)
        yield Chunk(finish_reason="stop")


def _agent(tmp_path, provider, analyzer) -> Agent:
    return Agent(
        provider=provider,
        tools=ToolRegistry(),
        session=Session(id="intent-test", path=tmp_path / "session.jsonl"),
        system_prompt="test",
        max_steps=1,
        intent_analyzer=analyzer,
    )


def _events(agent, prompt: str = "slugify 遇到下划线就不对，修一下"):
    async def run():
        return [event async for event in agent.run(prompt)]

    return asyncio.run(run())


def _intent_events(events):
    return [event for event in events if event.type == "intent"]


def _reading(event) -> dict:
    return event.data.get("reading") or {}


# --------------------------------------------------------------- 读数结构


def test_rule_reading_has_readable_shape():
    reading = reading_from_state(analyze_intent("slugify 遇到下划线就不对，修一下"))
    data = reading.to_dict()

    assert data["source"] == "rule"
    assert data["summary"]
    names = [item["name"] for item in data["dimensions"]]
    assert names == ["change_kind", "target", "change", "verification", "scope"]


def test_confidence_means_settled_not_top_probability():
    """「未定位」不能配上 0.85 的置信度——那会让面板自相矛盾。"""
    data = reading_from_state(analyze_intent("slugify 遇到下划线就不对，修一下")).to_dict()
    by_name = {item["name"]: item for item in data["dimensions"]}

    target = by_name["target"]
    assert target["value"] == "未定位"
    assert target["unresolved"] > 0.5
    assert target["confidence"] < 0.5
    # 反过来，已定位时置信度必须高。
    assert abs(target["confidence"] - (1.0 - target["unresolved"])) < 1e-6


def test_chitchat_does_not_claim_a_task_intent():
    """规则版对任何输入都会给每个选项基础分，不能因此把「你好」说成修复缺陷。"""
    reading = reading_from_state(analyze_intent("你好"))
    assert reading.summary == "还没有识别出明确意图"


def test_narrative_tasks_are_distinguished():
    """两轮自然语言输入必须给出不同读数，否则面板看起来就是没更新。"""
    explore = reading_from_state(analyze_intent("了解这个项目"))
    learn = reading_from_state(analyze_intent("我想学习一下llm是怎么弄出来的？"))
    explain = reading_from_state(analyze_intent("解释一下这个报错"))

    assert explore.summary == "了解现状"
    assert learn.summary == "学习原理"
    assert explain.summary == "解释概念"
    assert len({explore.summary, learn.summary, explain.summary}) == 3


def test_narrative_tasks_drop_code_only_dimensions():
    """「学习原理」不该跟着「目标未定位 · 期望行为未说明」这种代码任务维度。"""
    reading = reading_from_state(analyze_intent("我想学习一下llm是怎么弄出来的？"))

    assert [item["name"] for item in reading.dimensions] == ["change_kind"]
    assert reading.dimensions[0]["label"] == "任务类型"
    assert reading.ambiguities == []
    assert reading.clarify == ""
    # 把握只由任务类型决定，不被不适用的维度压到 0.3。
    assert reading.confidence > 0.4


def test_code_task_still_reports_all_dimensions():
    reading = reading_from_state(analyze_intent("slugify 遇到下划线就不对，修一下"))
    assert len(reading.dimensions) == 5
    assert reading.ambiguities
    assert reading.clarify


def test_rule_reading_lists_unsettled_dimensions():
    data = reading_from_state(analyze_intent("修一下")).to_dict()
    assert data["ambiguities"]
    assert all(isinstance(item, str) for item in data["ambiguities"])


# ------------------------------------------------------------- 模型版分析


def test_llm_analyzer_parses_plain_json():
    analyzer = LLMIntentAnalyzer(_TextProvider(VALID_JSON), timeout=2.0)
    reading = asyncio.run(analyzer.analyze("把下划线改成连字符"))

    assert reading.source == "model"
    assert reading.summary.startswith("把下划线")
    assert reading.confidence == pytest.approx(0.72)
    assert [item["name"] for item in reading.dimensions][:2] == ["change_kind", "target"]
    assert reading.clarify.startswith("下划线")
    assert reading.ambiguities == ["验证方式未说明"]
    assert reading.latency_ms >= 0


def test_llm_analyzer_tolerates_fenced_output():
    analyzer = LLMIntentAnalyzer(_TextProvider(f"```json\n{VALID_JSON}\n```"), timeout=2.0)
    reading = asyncio.run(analyzer.analyze("x"))
    assert reading.summary.startswith("把下划线")


def test_llm_analyzer_rejects_non_json():
    analyzer = LLMIntentAnalyzer(_TextProvider("好的，我认为用户想修 bug。"), timeout=2.0)
    with pytest.raises(IntentAnalysisError):
        asyncio.run(analyzer.analyze("x"))


def test_llm_analyzer_times_out_into_analysis_error():
    analyzer = LLMIntentAnalyzer(_TextProvider(VALID_JSON, delay=1.0), timeout=0.05)
    with pytest.raises(IntentAnalysisError):
        asyncio.run(analyzer.analyze("x"))


def test_llm_analyzer_does_not_pass_tools():
    """意图分析不该拿到工具，否则它会去翻文件而不读这句话。"""
    seen: list[list] = []

    class _Spy(_TextProvider):
        async def stream(self, messages, tools):
            seen.append(list(tools))
            async for chunk in super().stream(messages, tools):
                yield chunk

    asyncio.run(LLMIntentAnalyzer(_Spy(VALID_JSON), timeout=2.0).analyze("x"))
    assert seen == [[]]


def test_llm_analyzer_accepts_compact_format():
    """本地模型太慢，输出压成一个 kind 也要能解析——这是默认路径。"""
    compact = json.dumps(
        {"summary": "了解这个项目的结构", "kind": "了解现状", "confidence": 0.8, "clarify": ""},
        ensure_ascii=False,
    )
    reading = asyncio.run(LLMIntentAnalyzer(_TextProvider(compact), timeout=2.0).analyze("x"))

    assert reading.source == "model"
    assert reading.summary == "了解这个项目的结构"
    assert reading.confidence == pytest.approx(0.8)
    assert len(reading.dimensions) == 1
    assert reading.dimensions[0]["label"] == "任务类型"
    assert reading.dimensions[0]["value"] == "了解现状"
    assert reading.clarify == ""


def test_llm_analyzer_stops_once_json_closes():
    """本地模型常在 JSON 后继续啰嗦；闭合就该收手，否则白白多等几秒。"""
    produced: list[str] = []

    class _Chatty:
        name = "chatty"

        async def stream(self, messages, tools):
            for part in (VALID_JSON, "希望这个回答对你有帮助。", "再多说两句。"):
                produced.append(part)
                yield Chunk(text=part)

    reading = asyncio.run(LLMIntentAnalyzer(_Chatty(), timeout=2.0).analyze("x"))
    assert reading.summary.startswith("把下划线")
    assert produced == [VALID_JSON], "JSON 闭合后不应再消费后续输出"


# --------------------------------------------------------------- 事件时序


def test_intent_is_emitted_before_and_after_model(tmp_path):
    provider = _TextProvider("收到。")
    analyzer = LLMIntentAnalyzer(_TextProvider(VALID_JSON), timeout=2.0)
    events = _events(_agent(tmp_path, provider, analyzer))
    intents = _intent_events(events)

    assert intents, "一轮里必须有意图事件"
    assert intents[0].data["status"] == "analyzing"
    assert _reading(intents[0])["source"] == "rule"
    assert intents[-1].data["status"] == "ready"
    assert _reading(intents[-1])["source"] == "model"


def test_intent_falls_back_to_rule_when_model_fails(tmp_path):
    provider = _TextProvider("收到。")
    analyzer = LLMIntentAnalyzer(_TextProvider("不是 JSON"), timeout=2.0)
    intents = _intent_events(_events(_agent(tmp_path, provider, analyzer)))

    final = intents[-1].data
    assert final["status"] == "ready"
    assert _reading(intents[-1])["source"] == "rule"
    assert "IntentAnalysisError" in _reading(intents[-1])["fallback"]


def test_intent_disabled_emits_single_rule_reading(tmp_path):
    """关掉面板时不该多花一次模型调用。"""
    intents = _intent_events(_events(_agent(tmp_path, _TextProvider("收到。"), None)))

    assert len(intents) == 1
    assert intents[0].data["status"] == "ready"
    assert _reading(intents[0])["source"] == "rule"


def test_intent_analysis_runs_once_per_turn(tmp_path):
    main = _TextProvider("收到。")
    analyzer_provider = _TextProvider(VALID_JSON)
    analyzer = LLMIntentAnalyzer(analyzer_provider, timeout=2.0)
    _events(_agent(tmp_path, main, analyzer))

    assert analyzer_provider.calls == 1
    assert main.calls == 1


# --------------------------------------------------------------- 配置接线


def test_intent_panel_defaults_on_and_is_saved(tmp_path):
    config = Config(workspace=tmp_path)
    assert config.intent_panel is True
    assert "intent_panel" in config.to_settings()


def test_intent_panel_can_be_disabled(tmp_path):
    (tmp_path / ".zgent").mkdir(parents=True, exist_ok=True)
    (tmp_path / ".zgent" / "settings.json").write_text(
        json.dumps({"intent_panel": False}), encoding="utf-8"
    )
    config = Config.from_env(workspace=tmp_path, app_dir=tmp_path / ".zgent")
    assert config.intent_panel is False


def test_settings_page_exposes_intent_controls():
    """设置页必须能改这两个值，否则只能靠改 .env。"""
    html = (WEB / "settings.html").read_text(encoding="utf-8")
    script = (WEB / "settings.js").read_text(encoding="utf-8")

    for name in ("intentPanel", "intentTimeout"):
        assert f'id="{name}"' in html, f"设置页缺少 {name}"
    assert "intent_panel: $(" in script
    assert "intent_timeout: Number(" in script
    assert 'data.intent_panel !== false' in script
    assert "data.intent_timeout ?? 15" in script


def test_settings_api_saves_intent_values(tmp_path):
    """保存接口是白名单式的：漏一个字段，前端改了也存不进去。"""
    from urllib.request import Request, urlopen

    from zgent.server import ZgentServer

    import threading

    server = ZgentServer(("127.0.0.1", 0), Config(workspace=tmp_path, provider="mock"))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        payload = {
            "provider": "mock",
            "intent_panel": False,
            "intent_timeout": 3.5,
        }
        request = Request(
            base + "/api/settings",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen(request, timeout=20) as response:
            assert response.status == 200

        with urlopen(base + "/api/settings", timeout=20) as response:
            saved = json.loads(response.read())
        assert saved["intent_panel"] is False
        assert saved["intent_timeout"] == pytest.approx(3.5)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


# --------------------------------------------------------------- 前端接线


def test_intent_pane_is_wired_in_frontend():
    html = (WEB / "index.html").read_text(encoding="utf-8")
    assert 'data-tab="intent"' in html
    assert 'data-pane="intent"' in html
    for name in (
        "intentMeta",
        "intentLine",
        "intentConfFill",
        "intentConfValue",
        "intentDims",
        "intentGapsBlock",
        "intentAskBlock",
        "intentNote",
    ):
        assert f'id="{name}"' in html, f"面板缺少 {name}"

    bench = (WEB / "app-bench.js").read_text(encoding="utf-8")
    assert "function renderIntent(" in bench
    assert "function resetIntent(" in bench

    composer = (WEB / "app-composer.js").read_text(encoding="utf-8")
    assert 'event.type === "intent"' in composer


def test_every_tab_has_a_matching_pane():
    """tab 与 pane 必须一一对应；少一个，点进去就是空白。"""
    html = (WEB / "index.html").read_text(encoding="utf-8")
    tabs = re.findall(r'data-tab="(\w+)"', html)
    panes = re.findall(r'data-pane="(\w+)"', html)
    assert tabs == panes
    assert tabs[0] == "intent"


# --------------------------------------------------- 超时自适应（开源场景）


def test_effective_timeout_shrinks_after_repeated_timeouts():
    """连续超时说明服务跟不上，自动收紧上限，别让每轮都等满。"""
    health = {"timeouts": 0}
    analyzer = LLMIntentAnalyzer(_TextProvider("x"), timeout=15.0, health=health)

    assert analyzer._effective_timeout() == 15.0
    health["timeouts"] = 1
    assert analyzer._effective_timeout() == 8.0
    health["timeouts"] = 3
    assert analyzer._effective_timeout() == 4.0


def test_success_resets_timeout_health():
    health = {"timeouts": 3}
    analyzer = LLMIntentAnalyzer(_TextProvider(VALID_JSON), timeout=15.0, health=health)
    asyncio.run(analyzer.analyze("x"))
    assert health["timeouts"] == 0


def test_timeout_increments_health():
    health = {"timeouts": 0}
    analyzer = LLMIntentAnalyzer(_TextProvider(VALID_JSON, delay=0.6), timeout=0.05, health=health)
    with pytest.raises(IntentAnalysisError):
        asyncio.run(analyzer.analyze("x"))
    assert health["timeouts"] == 1


def test_partial_save_keeps_existing_values(tmp_path):
    """只保存改动的键：一次保存不该把其它字段的当时默认值固化进文件。"""
    state = tmp_path / ".zgent"
    state.mkdir(parents=True)
    (state / "settings.json").write_text(
        json.dumps({"intent_timeout": 10, "context_tokens": 12000}), encoding="utf-8"
    )

    config = Config.from_env(workspace=tmp_path, app_dir=state)
    assert config.intent_timeout == 10

    config.context_tokens = 24000
    config.save_settings(only={"context_tokens"})

    saved = json.loads((state / "settings.json").read_text(encoding="utf-8"))
    assert saved["context_tokens"] == 24000
    assert saved["intent_timeout"] == 10, "未提交的键应沿用文件里的旧值"


# --------------------------------------------------- 超时自适应（开源场景）


def test_effective_timeout_shrinks_after_repeated_timeouts():
    """连续超时说明服务跟不上，自动收紧上限，别让每轮都等满。"""
    health = {"timeouts": 0}
    analyzer = LLMIntentAnalyzer(_TextProvider("x"), timeout=15.0, health=health)

    assert analyzer._effective_timeout() == 15.0
    health["timeouts"] = 1
    assert analyzer._effective_timeout() == 8.0
    health["timeouts"] = 3
    assert analyzer._effective_timeout() == 4.0


def test_success_resets_timeout_health():
    health = {"timeouts": 3}
    analyzer = LLMIntentAnalyzer(_TextProvider(VALID_JSON), timeout=15.0, health=health)
    asyncio.run(analyzer.analyze("x"))
    assert health["timeouts"] == 0


def test_timeout_increments_health():
    health = {"timeouts": 0}
    analyzer = LLMIntentAnalyzer(_TextProvider(VALID_JSON, delay=0.6), timeout=0.05, health=health)
    with pytest.raises(IntentAnalysisError):
        asyncio.run(analyzer.analyze("x"))
    assert health["timeouts"] == 1


def test_partial_save_keeps_existing_values(tmp_path):
    """只保存改动的键：一次保存不该把其它字段的当时默认值固化进文件。"""
    state = tmp_path / ".zgent"
    state.mkdir(parents=True)
    (state / "settings.json").write_text(
        json.dumps({"intent_timeout": 10, "context_tokens": 12000}), encoding="utf-8"
    )

    config = Config.from_env(workspace=tmp_path, app_dir=state)
    assert config.intent_timeout == 10

    config.context_tokens = 24000
    config.save_settings(only={"context_tokens"})

    saved = json.loads((state / "settings.json").read_text(encoding="utf-8"))
    assert saved["context_tokens"] == 24000
    assert saved["intent_timeout"] == 10, "未提交的键应沿用文件里的旧值"


def test_llm_analyzer_uses_gaps_as_ambiguity():
    """模型只给一句「还缺什么」也要落到面板的「还没定下来」里。"""
    payload = json.dumps(
        {"summary": "了解项目结构", "kind": "了解现状", "gaps": "没说要了解哪一部分", "confidence": 0.6},
        ensure_ascii=False,
    )
    reading = asyncio.run(LLMIntentAnalyzer(_TextProvider(payload), timeout=2.0).analyze("x"))
    assert reading.ambiguities == ["没说要了解哪一部分"]


def test_model_reading_does_not_inherit_rule_clarify(tmp_path):
    """规则版把话判成代码任务时会去要验证命令；那个追问与模型版结论无关，不该接上去。"""
    payload = json.dumps(
        {"summary": "问验证命令", "kind": "了解现状", "confidence": 0.6}, ensure_ascii=False
    )
    analyzer = LLMIntentAnalyzer(_TextProvider(payload), timeout=2.0)
    events = _events(_agent(tmp_path, _TextProvider("收到。"), analyzer))
    final = _reading(_intent_events(events)[-1])

    assert final["source"] == "model"
    assert final["clarify"] == "", "模型版没给 ask 就不该显示追问"
    assert final["clarify_reason"] == ""


def test_model_ask_becomes_clarify(tmp_path):
    payload = json.dumps(
        {
            "summary": "问验证命令",
            "kind": "了解现状",
            "gaps": "没说是哪个项目",
            "ask": "你指的是哪个仓库的测试命令？",
            "confidence": 0.6,
        },
        ensure_ascii=False,
    )
    analyzer = LLMIntentAnalyzer(_TextProvider(payload), timeout=2.0)
    events = _events(_agent(tmp_path, _TextProvider("收到。"), analyzer))
    final = _reading(_intent_events(events)[-1])

    assert final["clarify"] == "你指的是哪个仓库的测试命令？"


def test_llm_analyzer_uses_gaps_as_ambiguity():
    """模型只给一句「还缺什么」也要落到面板的「还没定下来」里。"""
    payload = json.dumps(
        {"summary": "了解项目结构", "kind": "了解现状", "gaps": "没说要了解哪一部分", "confidence": 0.6},
        ensure_ascii=False,
    )
    reading = asyncio.run(LLMIntentAnalyzer(_TextProvider(payload), timeout=2.0).analyze("x"))
    assert reading.ambiguities == ["没说要了解哪一部分"]


def test_model_reading_does_not_inherit_rule_clarify(tmp_path):
    """规则版把话判成代码任务时会去要验证命令；那个追问与模型版结论无关，不该接上去。"""
    payload = json.dumps(
        {"summary": "问验证命令", "kind": "了解现状", "confidence": 0.6}, ensure_ascii=False
    )
    analyzer = LLMIntentAnalyzer(_TextProvider(payload), timeout=2.0)
    events = _events(_agent(tmp_path, _TextProvider("收到。"), analyzer))
    final = _reading(_intent_events(events)[-1])

    assert final["source"] == "model"
    assert final["clarify"] == "", "模型版没给 ask 就不该显示追问"
    assert final["clarify_reason"] == ""


def test_model_ask_becomes_clarify(tmp_path):
    payload = json.dumps(
        {
            "summary": "问验证命令",
            "kind": "了解现状",
            "gaps": "没说是哪个项目",
            "ask": "你指的是哪个仓库的测试命令？",
            "confidence": 0.6,
        },
        ensure_ascii=False,
    )
    analyzer = LLMIntentAnalyzer(_TextProvider(payload), timeout=2.0)
    events = _events(_agent(tmp_path, _TextProvider("收到。"), analyzer))
    final = _reading(_intent_events(events)[-1])

    assert final["clarify"] == "你指的是哪个仓库的测试命令？"


# ------------------------------------------------------------- 会话主线


def test_model_thread_flows_into_reading_and_event(tmp_path):
    payload = json.dumps(
        {
            "summary": "想了解后端概念",
            "kind": "解释概念",
            "gaps": "",
            "thread": "搞懂后端与上线流程",
            "confidence": 0.9,
        },
        ensure_ascii=False,
    )
    analyzer = LLMIntentAnalyzer(_TextProvider(payload), timeout=2.0)
    agent = _agent(tmp_path, _TextProvider("收到。"), analyzer)
    agent.intent_thread = "搞懂后端与上线流程"
    agent.intent_turns = 3

    reading = _reading(_intent_events(_events(agent))[-1])
    assert reading["thread"] == "搞懂后端与上线流程"
    assert reading["thread_turns"] == 4


def test_missing_thread_falls_back_to_previous_one(tmp_path):
    """模型没给主线时沿用上一轮，而不是拿本轮短句顶替——否则主线每轮被覆盖。"""
    payload = json.dumps(
        {"summary": "问技术栈", "kind": "了解现状", "confidence": 0.6}, ensure_ascii=False
    )
    analyzer = LLMIntentAnalyzer(_TextProvider(payload), timeout=2.0)
    agent = _agent(tmp_path, _TextProvider("收到。"), analyzer)
    agent.intent_thread = "搞懂后端与上线流程"
    agent.intent_turns = 1

    reading = _reading(_intent_events(_events(agent))[-1])
    assert reading["thread"] == "搞懂后端与上线流程"
    assert reading["thread_turns"] == 2


def test_rule_only_reading_still_carries_thread(tmp_path):
    agent = _agent(tmp_path, _TextProvider("收到。"), None)
    agent.intent_thread = "搞懂后端与上线流程"
    agent.intent_turns = 2

    reading = _reading(_intent_events(_events(agent))[0])
    assert reading["thread"] == "搞懂后端与上线流程"
    assert reading["thread_turns"] == 3


def test_intent_thread_is_persisted(tmp_path):
    """每轮追加一行：既恢复主线，也是「意图演化」的原始样本。"""
    from zgent.server import AppState

    config = Config(workspace=tmp_path, provider="mock")
    state = AppState(config)
    session = Session(id="s1", path=tmp_path / "s1.jsonl")
    reading = {
        "summary": "想了解后端概念",
        "thread": "搞懂后端与上线流程",
        "thread_turns": 2,
        "confidence": 0.9,
        "source": "model",
        "dimensions": [{"name": "change_kind", "value": "解释概念"}],
    }

    state.remember_intent(session, reading)

    assert state.intent_thread("s1") == {"thread": "搞懂后端与上线流程", "turns": 2}
    log = (config.state_dir / "intent" / "s1.jsonl").read_text(encoding="utf-8").splitlines()
    record = json.loads(log[-1])
    assert record["thread"] == "搞懂后端与上线流程"
    assert record["kind"] == "解释概念"
    assert record["turns"] == 2


def test_frontend_shows_thread_and_keeps_trail():
    web = Path(__file__).resolve().parent.parent / "zgent" / "web"
    html = (web / "index.html").read_text(encoding="utf-8")
    assert 'id="intentThreadBlock"' in html
    assert 'id="intentThreadLine"' in html

    bench = (web / "app-bench.js").read_text(encoding="utf-8")
    assert "reading.thread" in bench

    composer = (web / "app-composer.js").read_text(encoding="utf-8")
    assert "\n  resetTrail();\n" not in composer, "发送时不该清空轨迹"


# ------------------------------------------------------------- 会话主线


def test_model_thread_flows_into_reading_and_event(tmp_path):
    payload = json.dumps(
        {
            "summary": "想了解后端概念",
            "kind": "解释概念",
            "gaps": "",
            "thread": "搞懂后端与上线流程",
            "confidence": 0.9,
        },
        ensure_ascii=False,
    )
    analyzer = LLMIntentAnalyzer(_TextProvider(payload), timeout=2.0)
    agent = _agent(tmp_path, _TextProvider("收到。"), analyzer)
    agent.intent_thread = "搞懂后端与上线流程"
    agent.intent_turns = 3

    reading = _reading(_intent_events(_events(agent))[-1])
    assert reading["thread"] == "搞懂后端与上线流程"
    assert reading["thread_turns"] == 4


def test_missing_thread_falls_back_to_previous_one(tmp_path):
    """模型没给主线时沿用上一轮，而不是拿本轮短句顶替——否则主线每轮被覆盖。"""
    payload = json.dumps(
        {"summary": "问技术栈", "kind": "了解现状", "confidence": 0.6}, ensure_ascii=False
    )
    analyzer = LLMIntentAnalyzer(_TextProvider(payload), timeout=2.0)
    agent = _agent(tmp_path, _TextProvider("收到。"), analyzer)
    agent.intent_thread = "搞懂后端与上线流程"
    agent.intent_turns = 1

    reading = _reading(_intent_events(_events(agent))[-1])
    assert reading["thread"] == "搞懂后端与上线流程"
    assert reading["thread_turns"] == 2


def test_rule_only_reading_still_carries_thread(tmp_path):
    agent = _agent(tmp_path, _TextProvider("收到。"), None)
    agent.intent_thread = "搞懂后端与上线流程"
    agent.intent_turns = 2

    reading = _reading(_intent_events(_events(agent))[0])
    assert reading["thread"] == "搞懂后端与上线流程"
    assert reading["thread_turns"] == 3


def test_intent_thread_is_persisted(tmp_path):
    """每轮追加一行：既恢复主线，也是「意图演化」的原始样本。"""
    from zgent.server import AppState

    config = Config(workspace=tmp_path, provider="mock")
    state = AppState(config)
    session = Session(id="s1", path=tmp_path / "s1.jsonl")
    reading = {
        "summary": "想了解后端概念",
        "thread": "搞懂后端与上线流程",
        "thread_turns": 2,
        "confidence": 0.9,
        "source": "model",
        "dimensions": [{"name": "change_kind", "value": "解释概念"}],
    }

    state.remember_intent(session, reading)

    assert state.intent_thread("s1") == {"thread": "搞懂后端与上线流程", "turns": 2}
    log = (config.state_dir / "intent" / "s1.jsonl").read_text(encoding="utf-8").splitlines()
    record = json.loads(log[-1])
    assert record["thread"] == "搞懂后端与上线流程"
    assert record["kind"] == "解释概念"
    assert record["turns"] == 2


def test_frontend_shows_thread_and_keeps_trail():
    web = Path(__file__).resolve().parent.parent / "zgent" / "web"
    html = (web / "index.html").read_text(encoding="utf-8")
    assert 'id="intentThreadBlock"' in html
    assert 'id="intentThreadLine"' in html

    bench = (web / "app-bench.js").read_text(encoding="utf-8")
    assert "reading.thread" in bench

    composer = (web / "app-composer.js").read_text(encoding="utf-8")
    assert "\n  resetTrail();\n" not in composer, "发送时不该清空轨迹"


def test_model_options_are_parsed(tmp_path):
    """澄清选项：把「这句话可能是什么意思」列成几条，供用户点选。"""
    payload = json.dumps(
        {
            "summary": "问验证命令",
            "kind": "了解现状",
            "unclear": "不确定是问项目测试套件还是本次改动范围",
            "ask": "你想知道的是哪种？",
            "options": ["这个项目该跑哪套测试", "这次改动该重点验哪些点"],
            "confidence": 0.55,
        },
        ensure_ascii=False,
    )
    analyzer = LLMIntentAnalyzer(_TextProvider(payload), timeout=2.0)
    events = _events(_agent(tmp_path, _TextProvider("收到。"), analyzer))
    final = _reading(_intent_events(events)[-1])

    assert final["clarify"] == "你想知道的是哪种？"
    assert final["options"] == ["这个项目该跑哪套测试", "这次改动该重点验哪些点"]
    assert final["ambiguities"] == ["不确定是问项目测试套件还是本次改动范围"]


def test_options_are_capped(tmp_path):
    payload = json.dumps(
        {
            "summary": "问验证命令",
            "kind": "了解现状",
            "ask": "你想知道的是哪种？",
            "options": ["a", "b", "c", "d", "e", "f"],
            "confidence": 0.5,
        },
        ensure_ascii=False,
    )
    analyzer = LLMIntentAnalyzer(_TextProvider(payload), timeout=2.0)
    events = _events(_agent(tmp_path, _TextProvider("收到。"), analyzer))
    assert len(_reading(_intent_events(events)[-1])["options"]) == 4


def test_frontend_renders_clarify_options():
    web = Path(__file__).resolve().parent.parent / "zgent" / "web"
    html = (web / "index.html").read_text(encoding="utf-8")
    assert 'id="intentOptions"' in html
    assert "澄清歧义" in html

    bench = (web / "app-bench.js").read_text(encoding="utf-8")
    assert "data-intent-option" in bench

    boot = (web / "app-boot.js").read_text(encoding="utf-8")
    assert '$("intentOptions").addEventListener' in boot


def test_model_options_are_parsed(tmp_path):
    """澄清选项：把「这句话可能是什么意思」列成几条，供用户点选。"""
    payload = json.dumps(
        {
            "summary": "问验证命令",
            "kind": "了解现状",
            "unclear": "不确定是问项目测试套件还是本次改动范围",
            "ask": "你想知道的是哪种？",
            "options": ["这个项目该跑哪套测试", "这次改动该重点验哪些点"],
            "confidence": 0.55,
        },
        ensure_ascii=False,
    )
    analyzer = LLMIntentAnalyzer(_TextProvider(payload), timeout=2.0)
    events = _events(_agent(tmp_path, _TextProvider("收到。"), analyzer))
    final = _reading(_intent_events(events)[-1])

    assert final["clarify"] == "你想知道的是哪种？"
    assert final["options"] == ["这个项目该跑哪套测试", "这次改动该重点验哪些点"]
    assert final["ambiguities"] == ["不确定是问项目测试套件还是本次改动范围"]


def test_options_are_capped(tmp_path):
    payload = json.dumps(
        {
            "summary": "问验证命令",
            "kind": "了解现状",
            "ask": "你想知道的是哪种？",
            "options": ["a", "b", "c", "d", "e", "f"],
            "confidence": 0.5,
        },
        ensure_ascii=False,
    )
    analyzer = LLMIntentAnalyzer(_TextProvider(payload), timeout=2.0)
    events = _events(_agent(tmp_path, _TextProvider("收到。"), analyzer))
    assert len(_reading(_intent_events(events)[-1])["options"]) == 4


def test_frontend_renders_clarify_options():
    web = Path(__file__).resolve().parent.parent / "zgent" / "web"
    html = (web / "index.html").read_text(encoding="utf-8")
    assert 'id="intentOptions"' in html
    assert "澄清歧义" in html

    bench = (web / "app-bench.js").read_text(encoding="utf-8")
    assert "data-intent-option" in bench

    boot = (web / "app-boot.js").read_text(encoding="utf-8")
    assert '$("intentOptions").addEventListener' in boot
