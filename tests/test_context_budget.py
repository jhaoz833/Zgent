from __future__ import annotations

import asyncio

from zgent.context import (
    ContextBudget,
    ContextManager,
    ModelSummarizer,
    deterministic_summary,
    estimate_tokens,
    looks_like_context_error,
    messages_tokens,
    split_turns,
)
from zgent.types import Message, ToolCall


def _turn(index: int, size: int = 200) -> list[Message]:
    return [
        Message(role="user", content=f"问题{index} " + "字" * size),
        Message(role="assistant", content=f"回答{index} " + "答" * size),
    ]


def test_estimate_tokens_scales_and_handles_empty():
    assert estimate_tokens("") == 0
    assert estimate_tokens("abcd") >= 1
    assert estimate_tokens("中文字符测试") > estimate_tokens("abcd")


def test_split_turns_keeps_tool_pairs_inside_one_turn():
    history = [
        Message(role="user", content="a"),
        Message(role="assistant", content="", tool_calls=[ToolCall(id="1", name="now")]),
        Message(role="tool", content="r", tool_call_id="1"),
        Message(role="assistant", content="done"),
        Message(role="user", content="b"),
    ]
    turns = split_turns(history)
    assert len(turns) == 2
    assert [message.role for message in turns[0]] == ["user", "assistant", "tool", "assistant"]
    assert turns[1][0].content == "b"


def test_fit_drops_oldest_turns_and_keeps_the_latest():
    async def run():
        manager = ContextManager(ContextBudget(max_tokens=700, keep_recent_turns=1))
        history: list[Message] = []
        for index in range(8):
            history.extend(_turn(index))
        fit = await manager.fit([Message(role="system", content="SYS"), *history])
        return fit

    fit = asyncio.run(run())
    assert fit.dropped_messages > 0
    assert fit.messages[0].content == "SYS"
    assert any(message.content.startswith("问题7") for message in fit.messages)
    assert not any(message.content.startswith("问题0") for message in fit.messages)


def test_fit_never_splits_tool_call_pairs():
    async def run():
        manager = ContextManager(ContextBudget(max_tokens=400, keep_recent_turns=1))
        history = [Message(role="user", content="u" + "x" * 100)]
        for index in range(6):
            history.append(
                Message(role="assistant", content="", tool_calls=[ToolCall(id=f"c{index}", name="now")])
            )
            history.append(
                Message(role="tool", content="t" + "y" * 200, tool_call_id=f"c{index}")
            )
        return await manager.fit([Message(role="system", content="S"), *history])

    fit = asyncio.run(run())
    answered = {
        call.id for message in fit.messages if message.role == "assistant" for call in message.tool_calls
    }
    answered_ids = {message.tool_call_id for message in fit.messages if message.role == "tool"}
    assert answered_ids, "至少要留下一条工具结果"
    assert answered_ids <= answered, "工具结果不能和它的调用分开"


def test_fit_truncates_old_tool_outputs():
    async def run():
        manager = ContextManager(
            ContextBudget(max_tokens=4000, keep_recent_turns=4, tool_output_limit=200)
        )
        history = [Message(role="user", content="u")]
        for index in range(3):
            history.append(
                Message(role="assistant", content="", tool_calls=[ToolCall(id=f"c{index}", name="now")])
            )
            history.append(
                Message(role="tool", content="z" * 5000, tool_call_id=f"c{index}")
            )
        return await manager.fit([Message(role="system", content="S"), *history])

    fit = asyncio.run(run())
    assert fit.truncated_outputs > 0
    for message in fit.messages:
        if message.role == "tool":
            assert len(message.content) < 5000


def test_summary_falls_back_to_deterministic_digest():
    async def run():
        manager = ContextManager(ContextBudget(max_tokens=400, keep_recent_turns=1))
        history: list[Message] = []
        for index in range(8):
            history.extend(_turn(index))
        return await manager.fit([Message(role="system", content="SYS"), *history])

    fit = asyncio.run(run())
    assert fit.summary
    assert "用户要求" in fit.summary


def test_broken_summarizer_still_produces_a_summary():
    class Broken:
        async def summarize(self, messages):
            raise RuntimeError("boom")

    async def run():
        manager = ContextManager(
            ContextBudget(max_tokens=400, keep_recent_turns=1), summarizer=Broken()
        )
        history: list[Message] = []
        for index in range(8):
            history.extend(_turn(index))
        return await manager.fit([Message(role="system", content="SYS"), *history])

    fit = asyncio.run(run())
    assert fit.summary
    assert "用户要求" in fit.summary


def test_summary_is_incremental_not_recomputed():
    class Counting:
        def __init__(self):
            self.calls = 0

        async def summarize(self, messages):
            self.calls += 1
            return f"摘要{self.calls}"

    async def run():
        counting = Counting()
        manager = ContextManager(
            ContextBudget(max_tokens=400, keep_recent_turns=1), summarizer=counting
        )
        history: list[Message] = []
        for index in range(6):
            history.extend(_turn(index))
        first = await manager.fit([Message(role="system", content="SYS"), *history])
        # 第二轮历史变长，已经摘要过的前缀不应再摘要一次
        history.extend(_turn(99))
        second = await manager.fit([Message(role="system", content="SYS"), *history])
        return counting, first, second

    counting, first, second = asyncio.run(run())
    assert counting.calls >= 1
    assert second.summary.startswith(first.summary.splitlines()[0])


def test_squeeze_shrinks_the_budget():
    manager = ContextManager(ContextBudget(max_tokens=8000, tool_output_limit=1000))
    manager.squeeze()
    assert manager.budget.max_tokens == 4000
    assert manager.budget.tool_output_limit == 500


def test_deterministic_summary_handles_empty():
    assert deterministic_summary([]) == ""


def test_model_summarizer_uses_provider_and_handles_failure():
    from zgent.providers.base import Chunk

    class Provider:
        name = "stub"

        async def stream(self, messages, tools):
            yield Chunk(text="- 目标：写文档")

    async def run():
        summarizer = ModelSummarizer(Provider())
        return await summarizer.summarize([Message(role="user", content="写文档")])

    assert "写文档" in asyncio.run(run())


def test_messages_tokens_counts_tool_calls():
    message = Message(
        role="assistant",
        content="",
        tool_calls=[ToolCall(id="1", name="run_command", arguments='{"command":"ls -la"}')],
    )
    assert messages_tokens([message]) > messages_tokens([Message(role="assistant", content="")])


def test_context_error_detection():
    assert looks_like_context_error("HTTP 400: maximum context length is 8192 tokens")
    assert looks_like_context_error("context_length_exceeded")
    assert not looks_like_context_error("connection refused")
