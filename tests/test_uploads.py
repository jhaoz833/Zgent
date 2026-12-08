"""附件上传：大小上限、二进制放行、以及「读不了」的分型。

历史问题：上限 400 KB 且强制 UTF-8，图片一传就被拒（413 或 415）。
现在二进制也收，但必须如实标记类型——否则模型会假装读过图片内容。
"""

from __future__ import annotations

import base64
import json
import threading
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

from zgent.config import Config
from zgent.server import ZgentServer, classify_upload

PNG_BYTES = b"\x89PNG\r\n\x1a\n" + b"\x00" * 256


def _start(tmp_path: Path, **overrides) -> tuple[ZgentServer, str]:
    config = Config(workspace=tmp_path, provider="mock", **overrides)
    server = ZgentServer(("127.0.0.1", 0), config)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server, f"http://127.0.0.1:{server.server_address[1]}"


def _upload(base: str, name: str, data: bytes):
    payload = {
        "name": name,
        "content_base64": base64.b64encode(data).decode("ascii"),
    }
    request = Request(
        base + "/api/upload",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=30) as response:
            return response.status, json.loads(response.read())
    except HTTPError as exc:
        return exc.code, json.loads(exc.read())


# ----------------------------------------------------------------- 分型


def test_classify_text_image_and_binary():
    assert classify_upload("notes.md", "你好".encode()) == "text"
    assert classify_upload("动漫1.jpg", PNG_BYTES) == "image"
    assert classify_upload("model.bin", b"\xff\xfe\x00\x01") == "binary"


def test_classify_prefers_suffix_over_content():
    """名字叫 .png 就算图片，哪怕内容是纯文本——用它决定「能不能读」不看内容。"""
    assert classify_upload("diagram.png", b"not really a png") == "image"


# ------------------------------------------------------------- 上传接口


def test_text_upload_reports_line_count(tmp_path):
    server, base = _start(tmp_path)
    try:
        status, data = _upload(base, "notes.md", "第一行\n第二行\n".encode())
        assert status == 200
        assert data["kind"] == "text"
        assert data["lines"] == 3
        assert (tmp_path / data["path"]).exists()
    finally:
        server.shutdown()
        server.server_close()


def test_image_upload_is_accepted(tmp_path):
    server, base = _start(tmp_path)
    try:
        status, data = _upload(base, "动漫1.jpg", PNG_BYTES)
        assert status == 200, data
        assert data["kind"] == "image"
        assert data["size"] == len(PNG_BYTES)
        assert "lines" not in data, "二进制不该报行数"
        assert (tmp_path / data["path"]).read_bytes() == PNG_BYTES
    finally:
        server.shutdown()
        server.server_close()


def test_binary_without_known_suffix_is_accepted(tmp_path):
    server, base = _start(tmp_path)
    try:
        status, data = _upload(base, "weights.bin", b"\x00\x01\x02\xff" * 64)
        assert status == 200, data
        assert data["kind"] == "binary"
    finally:
        server.shutdown()
        server.server_close()


def test_oversized_upload_is_rejected(tmp_path):
    """上限按 MB 配置，默认 25；这里压到 1 MB 验证拦截。"""
    server, base = _start(tmp_path, upload_max_mb=1)
    try:
        status, data = _upload(base, "big.txt", b"x" * (1024 * 1024 + 1024))
        assert status == 413
        assert "1 MB" in data["error"]
    finally:
        server.shutdown()
        server.server_close()


def test_upload_limit_is_configurable(tmp_path):
    server, base = _start(tmp_path, upload_max_mb=4)
    try:
        blob = b"y" * (2 * 1024 * 1024)
        status, data = _upload(base, "two-mb.txt", blob)
        assert status == 200
        assert data["size"] == len(blob)
    finally:
        server.shutdown()
        server.server_close()


def test_empty_upload_is_rejected(tmp_path):
    server, base = _start(tmp_path)
    try:
        status, data = _upload(base, "empty.txt", b"")
        assert status == 400
    finally:
        server.shutdown()
        server.server_close()


# ------------------------------------------------------------- 设置接线


def test_upload_limit_appears_in_settings(tmp_path):
    server, base = _start(tmp_path, upload_max_mb=8)
    try:
        with urlopen(base + "/api/settings", timeout=20) as response:
            data = json.loads(response.read())
        assert data["upload_max_mb"] == 8
    finally:
        server.shutdown()
        server.server_close()


def test_settings_page_exposes_upload_limit():
    web = Path(__file__).resolve().parent.parent / "zgent" / "web"
    assert 'id="uploadMaxMb"' in (web / "settings.html").read_text(encoding="utf-8")
    assert "upload_max_mb: Number(" in (web / "settings.js").read_text(encoding="utf-8")
