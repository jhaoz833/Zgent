from __future__ import annotations

import json
import threading
from pathlib import Path
from urllib.request import Request, urlopen

from zgent.config import Config
from zgent.server import ZgentServer


def _start(tmp_path: Path) -> tuple[ZgentServer, str]:
    config = Config(workspace=tmp_path, provider="mock")
    server = ZgentServer(("127.0.0.1", 0), config)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def _post_json(base: str, path: str, payload: dict) -> dict:
    request = Request(
        base + path,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=20) as response:
        return json.loads(response.read())


def _get_json(base: str, path: str) -> dict:
    with urlopen(base + path, timeout=20) as response:
        return json.loads(response.read())


def _sse_events(base: str, payload: dict) -> list[dict]:
    request = Request(
        base + "/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    events: list[dict] = []
    with urlopen(request, timeout=60) as response:
        for raw in response:
            line = raw.decode("utf-8").strip()
            if line.startswith("data:"):
                events.append(json.loads(line[5:].strip()))
    return events


def test_settings_persist_context_budget_and_usage_flag(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        saved = _post_json(base, "/api/settings", {
            "provider": "mock",
            "context_tokens": 9000,
            "include_usage": True,
        })
        assert saved["context_tokens"] == 9000
        assert saved["include_usage"] is True

        stored = json.loads((tmp_path / ".zgent" / "settings.json").read_text(encoding="utf-8"))
        assert stored["context_tokens"] == 9000
        assert stored["include_usage"] is True

        reloaded = _get_json(base, "/api/settings")
        assert reloaded["context_tokens"] == 9000
        assert reloaded["include_usage"] is True
    finally:
        server.shutdown()
        server.server_close()


def test_settings_reject_out_of_range_context_budget(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        try:
            _post_json(base, "/api/settings", {"provider": "mock", "context_tokens": 10})
        except Exception as exc:  # 400 -> HTTPError
            assert "400" in str(exc) or getattr(exc, "code", None) == 400
        else:
            raise AssertionError("过小的上下文预算应该被拒绝")
    finally:
        server.shutdown()
        server.server_close()


def test_chat_stream_reports_usage_and_bootstrap_sums_it(tmp_path: Path):
    server, base = _start(tmp_path)
    try:
        events = _sse_events(base, {"text": "现在几点？", "session": "main"})
        kinds = [event["type"] for event in events]
        assert "turn_end" in kinds
        usage_events = [event for event in events if event["type"] == "usage"]
        assert usage_events, "事件流里应该有 usage 事件"
        assert usage_events[-1]["data"]["total_tokens"] > 0

        turn_end = events[-1]
        assert turn_end["data"]["usage"]["total_tokens"] > 0

        bootstrap = _get_json(base, "/api/bootstrap")
        assert bootstrap["usage"] is not None
        assert bootstrap["usage"]["total_tokens"] > 0
    finally:
        server.shutdown()
        server.server_close()
