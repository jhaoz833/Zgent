from __future__ import annotations

import base64
import json
import threading
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

import pytest

from zgent.config import Config
from zgent.eval.web import list_runs, run_detail
from zgent.server import ZgentServer


def _write_run(root: Path, run_id: str = "v3-demo") -> Path:
    run_dir = root / run_id
    task_dir = run_dir / "tasks" / "task-1"
    task_dir.mkdir(parents=True)
    rows = [
        {
            "task_id": "dual-a",
            "goal": "修一下",
            "category": "双意图",
            "seed": 1,
            "strategy": "adaptive",
            "status": "succeeded",
            "succeeded": True,
            "attempts": 1,
            "clarify_rounds": 1,
            "clarify_dimension": "change",
            "clarify_question": "改成什么？",
            "clarify_answer": "A",
            "duration": 12.5,
            "changed_files": ["a.py"],
            "hit_expected": True,
            "condition": "ambiguous",
            "dual_id": "dual-a",
            "expected_intent": "A",
            "hidden_a_ok": True,
            "hidden_b_ok": False,
            "intent_outcome": "correct",
            "intent_correct": True,
            "task_dir": str(task_dir),
        },
        {
            "task_id": "dual-a",
            "goal": "修一下",
            "category": "双意图",
            "seed": 2,
            "strategy": "adaptive",
            "status": "failed",
            "succeeded": False,
            "attempts": 3,
            "clarify_rounds": 0,
            "duration": 20.0,
            "changed_files": [],
            "hit_expected": False,
            "condition": "ambiguous",
            "dual_id": "dual-a",
            "expected_intent": "A",
            "hidden_a_ok": False,
            "hidden_b_ok": True,
            "intent_outcome": "wrong_intent",
            "intent_correct": False,
            "error": "猜错意图",
            "task_dir": str(task_dir),
        },
    ]
    (run_dir / "results.jsonl").write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
        encoding="utf-8",
    )
    (run_dir / "summary.md").write_text(
        "# 报告\n\n- 策略：`adaptive`\n- 模型：`test-model`\n",
        encoding="utf-8",
    )
    (task_dir / "task.json").write_text(
        json.dumps(
            {
                "intent": {"state": {"dimensions": {"change": {"top": "unspecified", "unresolved": 0.8}}}},
                "investigation": [{"tool": "read_file", "args": {"path": "a.py"}, "ok": True}],
                "execution": {"test_detail": "1 passed"},
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return run_dir


def test_list_runs_computes_stats_and_validity_warning(tmp_path: Path):
    runs_root = tmp_path / "runs"
    _write_run(runs_root)

    data = list_runs(runs_root)

    assert len(data["runs"]) == 1
    run = data["runs"][0]
    assert run["model"] == "test-model"
    assert run["total_runs"] == 2
    assert run["success_rate"] == 0.5
    assert run["ask_rate"] == 0.5
    assert run["dual_runs"] == 2
    assert any("标签不均衡" in warning for warning in run["warnings"])


def test_run_detail_enriches_task_state_and_rejects_bad_id(tmp_path: Path):
    runs_root = tmp_path / "runs"
    _write_run(runs_root)

    detail = run_detail(runs_root, "v3-demo")

    assert detail is not None
    assert detail["results"][0]["task"]["intent"]["state"]["dimensions"]["change"]["unresolved"] == 0.8
    assert detail["results"][0]["task"]["investigation"][0]["path"] == "a.py"
    assert len(detail["dual_groups"]) == 1
    assert run_detail(runs_root, "../escape") is None
    assert run_detail(runs_root, "missing") is None


def test_web_server_retires_research_pages_and_serves_workbench_apis(tmp_path: Path):
    config = Config(workspace=tmp_path, provider="mock")
    server = ZgentServer(("127.0.0.1", 0), config)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        for retired in ("/kernel", "/eval", "/api/eval/runs"):
            with pytest.raises(HTTPError) as caught:
                urlopen(base + retired)
            assert caught.value.code == 404

        with urlopen(base + "/api/tools") as response:
            tools = json.loads(response.read().decode("utf-8"))["tools"]
        names = {tool["name"] for tool in tools}
        assert {"todo_write", "read_file", "write_file", "run_command", "web_search"} <= names
        assert next(tool for tool in tools if tool["name"] == "run_command")["requires_approval"] is True

        (server.state.work_root / "note.md").write_text("hello", encoding="utf-8")
        with urlopen(base + "/api/files") as response:
            entries = json.loads(response.read().decode("utf-8"))["entries"]
        assert any(entry["path"] == "note.md" and entry["type"] == "file" for entry in entries)

        with urlopen(base + "/api/file?path=note.md") as response:
            preview = json.loads(response.read().decode("utf-8"))
        assert preview["content"] == "hello"
        assert preview["kind"] == "text"
        assert preview["language"] == "md"
        assert preview["size"] == 5

        # 图片走 data URL 预览，二进制文件返回明确提示而不是 415。
        png = base64.b64decode(
            "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
        )
        (server.state.work_root / "pixel.png").write_bytes(png)
        with urlopen(base + "/api/file?path=pixel.png") as response:
            image = json.loads(response.read().decode("utf-8"))
        assert image["kind"] == "image"
        assert image["mime"] == "image/png"
        assert image["data_url"].startswith("data:image/png;base64,")

        (server.state.work_root / "doc.pdf").write_bytes(b"%PDF-1.4\n% test\n")
        with urlopen(base + "/api/file?path=doc.pdf") as response:
            pdf = json.loads(response.read().decode("utf-8"))
        assert pdf["kind"] == "pdf"
        assert pdf["mime"] == "application/pdf"
        assert pdf["data_url"].startswith("data:application/pdf;base64,")

        (server.state.work_root / "blob.bin").write_bytes(b"\x00\x01\x02")
        with urlopen(base + "/api/file?path=blob.bin") as response:
            blob = json.loads(response.read().decode("utf-8"))
        assert blob["kind"] == "binary"
        assert "二进制" in blob["message"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
