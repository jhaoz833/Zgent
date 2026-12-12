"""桌面版自动更新：检查清单、下载校验、退出后替换程序目录。

更新清单（``latest.json``）放在 GitHub Releases 资产或任意 HTTPS 静态位置：

```json
{
  "schema": 2,
  "key_id": "zgent-2026",
  "version": "0.4.1",
  "url": "可选；留空时使用 latest.json 同目录的 Zgent-<版本>-win-x64.zip",
  "sha256": "zip 的 SHA256",
  "notes": "这一版改了什么",
  "min_version": "0.4.0",
  "channel": "stable",
  "published_at": "2026-12-07T12:00:00+00:00",
  "size": 12345678
}
```

清单旁边必须有一份同名 ``latest.json.sig``，用 Ed25519 对 latest.json 的
**原始字节**签名（发布后不能再改清单，哪怕只是重新格式化）：

```json
{"schema": 1, "key_id": "zgent-2026", "alg": "ed25519", "signature": "base64"}
```

公钥内置在 ``zgent/update_keys.py``。打包后的客户端缺少签名、签名不对或
签名密钥未知时一律拒绝更新（失败关闭）；只有源码运行并显式设置
``ZGENT_UPDATE_ALLOW_UNSIGNED=1`` 才允许跳过验签。

客户端只替换程序目录，不触碰 ``%LOCALAPPDATA%\\Zgent`` 下的账户、会话和
工作区数据。安装版（``unins000.*``）在替换时会把卸载程序搬进新目录，旧目录在
新版本启动成功后删除，启动失败则回滚。
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path
from typing import Any

from . import __version__, update_keys

UPDATE_FILE = "update.json"
UPDATES_DIR = "updates"
DEFAULT_CHANNEL = "stable"
CHANNELS = {"stable", "beta"}
REQUEST_TIMEOUT = 20.0
MAX_MANIFEST_BYTES = 256 * 1024
MAX_SIGNATURE_BYTES = 8 * 1024
MAX_ARCHIVE_BYTES = 300 * 1024 * 1024
MAX_EXTRACTED_BYTES = 800 * 1024 * 1024
SIGNATURE_SUFFIX = ".sig"
UNSIGNED_ENV = "ZGENT_UPDATE_ALLOW_UNSIGNED"


class UpdateError(Exception):
    """更新过程中可以直接展示给用户的错误。"""


def _version_tuple(value: str) -> tuple[int, ...]:
    parts = [int(item) for item in re.findall(r"\d+", str(value))[:4]]
    return tuple(parts + [0] * (4 - len(parts)))


def is_newer(remote: str, current: str = __version__) -> bool:
    return _version_tuple(remote) > _version_tuple(current)


def _allowed_url(url: str) -> bool:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme == "https":
        return bool(parsed.netloc)
    # 本机地址允许 http，方便本地联调和内网镜像。
    if parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost", "::1"}:
        return bool(parsed.netloc)
    return False


def signature_url(manifest_url: str) -> str:
    """``latest.json`` → ``latest.json.sig``；带查询串时后缀插在路径末尾。"""
    parts = urllib.parse.urlsplit(manifest_url)
    return urllib.parse.urlunsplit(parts._replace(path=parts.path + SIGNATURE_SUFFIX))


def unsigned_allowed() -> bool:
    """只有源码运行 + 显式开关才接受无签名清单；打包后的客户端永远要求签名。"""
    if getattr(sys, "frozen", False):
        return False
    return os.environ.get(UNSIGNED_ENV, "").strip() == "1"


def verify_manifest_signature(
    raw: bytes,
    signature: dict[str, Any] | None,
    keys: dict[str, str] | None = None,
) -> dict[str, Any]:
    """用内置公钥校验清单原始字节；任何异常路径都抛 ``UpdateError``（失败关闭）。"""
    if signature is None:
        raise UpdateError("更新清单缺少签名文件，已拒绝更新")
    if not isinstance(signature, dict):
        raise UpdateError("更新清单签名文件格式不正确")
    if str(signature.get("alg") or "").strip().lower() != "ed25519":
        raise UpdateError("更新清单签名算法不受支持")
    key_id = str(signature.get("key_id") or "").strip()
    if not key_id:
        raise UpdateError("更新清单签名缺少 key_id")
    keys = update_keys.PUBLIC_KEYS if keys is None else keys
    if not keys:
        raise UpdateError("客户端没有内置更新公钥，已拒绝更新")
    encoded = keys.get(key_id)
    if not encoded:
        raise UpdateError(f"更新清单使用了未知签名密钥（{key_id}），请升级客户端")
    signature_b64 = str(signature.get("signature") or "").strip()
    if not signature_b64:
        raise UpdateError("更新清单签名缺少 signature 字段")
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError as exc:  # 依赖缺失时同样不能放行
        raise UpdateError("客户端缺少签名校验组件 cryptography，已拒绝更新") from exc
    try:
        public = Ed25519PublicKey.from_public_bytes(base64.b64decode(encoded, validate=True))
        signature_bytes = base64.b64decode(signature_b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise UpdateError("更新清单签名格式不正确") from exc
    try:
        public.verify(signature_bytes, raw)
    except InvalidSignature as exc:
        raise UpdateError("更新清单签名校验失败，清单可能已被篡改") from exc
    return {
        "verified": True,
        "key_id": key_id,
        "verified_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def app_root() -> Path:
    return Path(sys.executable).resolve().parent


def is_onedir_build(root: Path | None = None) -> bool:
    """自动更新只支持 onedir：替换整个程序目录，而不是单个 exe。"""
    root = root or app_root()
    return (root / "_internal").is_dir()


def cleanup_old_versions(root: Path | None = None, min_age: float = 300.0) -> list[str]:
    """清掉上次更新留下的 ``Zgent.old-*``；刚生成不久的先留着，避免和更新脚本抢。"""
    root = (root or app_root()).resolve()
    parent = root.parent
    removed: list[str] = []
    for path in parent.glob(root.name + ".old-*"):
        try:
            if time.time() - path.stat().st_mtime < min_age:
                continue
            shutil.rmtree(path, ignore_errors=True)
            removed.append(path.name)
        except OSError:
            continue
    return removed


class Updater:
    def __init__(self, app_dir: Path) -> None:
        self.app_dir = Path(app_dir)
        self.config_path = self.app_dir / UPDATE_FILE
        self.updates_dir = self.app_dir / UPDATES_DIR
        self._lock = threading.Lock()
        self._config = self._read_config()
        self._manifest: dict[str, Any] | None = None
        self._staged_source: Path | None = None
        self._status: dict[str, Any] = {
            "phase": "idle",
            "message": "",
            "progress": 0,
            "available": None,
            "checked_at": "",
            "signature_verified": False,
            "key_id": "",
            "verified_at": "",
        }

    # ------------------------------------------------------------------ 配置
    def _read_config(self) -> dict[str, str]:
        data = {
            "manifest_url": os.environ.get("ZGENT_UPDATE_URL", "").strip(),
            "channel": DEFAULT_CHANNEL,
        }
        if not self.config_path.is_file():
            return data
        try:
            stored = json.loads(self.config_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return data
        if not isinstance(stored, dict):
            return data
        url = str(stored.get("manifest_url") or "").strip()
        channel = str(stored.get("channel") or DEFAULT_CHANNEL).strip().lower()
        if url and _allowed_url(url):
            data["manifest_url"] = url
        if channel in CHANNELS:
            data["channel"] = channel
        return data

    def _save_config(self) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(self._config, ensure_ascii=False, indent=2) + "\n"
        tmp = self.config_path.with_name(self.config_path.name + ".tmp")
        tmp.write_text(payload, encoding="utf-8")
        os.replace(tmp, self.config_path)

    def configured(self) -> bool:
        return bool(self._config.get("manifest_url"))

    def save_config(self, manifest_url: str | None = None, channel: str | None = None) -> dict[str, str]:
        with self._lock:
            if manifest_url is not None:
                url = str(manifest_url).strip()
                if url and not _allowed_url(url):
                    raise UpdateError("更新源必须是 HTTPS 地址（本机地址可用 HTTP）")
                if url != self._config.get("manifest_url"):
                    self._manifest = None
                    self._staged_source = None
                    self._status.update({
                        "phase": "idle",
                        "message": "",
                        "progress": 0,
                        "available": None,
                        "signature_verified": False,
                        "key_id": "",
                        "verified_at": "",
                    })
                self._config["manifest_url"] = url
            if channel is not None:
                value = str(channel).strip().lower()
                if value not in CHANNELS:
                    raise UpdateError("未知的更新渠道")
                self._config["channel"] = value
            self._save_config()
            return dict(self._config)

    # ------------------------------------------------------------------ 状态
    @property
    def supported(self) -> bool:
        if os.name != "nt" or not getattr(sys, "frozen", False):
            return False
        return is_onedir_build()

    def payload(self) -> dict[str, Any]:
        with self._lock:
            return {
                "supported": self.supported,
                "current": __version__,
                "config": dict(self._config),
                "state": {
                    **self._status,
                    "available": dict(self._status["available"]) if self._status.get("available") else None,
                },
            }

    def _set(self, **values: Any) -> None:
        with self._lock:
            self._status.update(values)

    # ------------------------------------------------------------------ 检查
    def start_check(self, manifest_url: str | None = None, channel: str | None = None) -> dict[str, Any]:
        if manifest_url is not None or channel is not None:
            self.save_config(manifest_url, channel)
        with self._lock:
            if self._status["phase"] in {"checking", "downloading", "applying"}:
                return self.payload_locked()
            self._status.update({
                "phase": "checking",
                "message": "正在检查更新…",
                "progress": 0,
                "available": None,
                "signature_verified": False,
                "key_id": "",
                "verified_at": "",
            })
        threading.Thread(target=self._check_worker, name="zgent-update-check", daemon=True).start()
        return self.payload()

    def payload_locked(self) -> dict[str, Any]:
        """调用方已持锁时用的快照，避免 threading.Lock 重入死锁。"""
        return {
            "supported": self.supported,
            "current": __version__,
            "config": dict(self._config),
            "state": {
                **self._status,
                "available": dict(self._status["available"]) if self._status.get("available") else None,
            },
        }

    def check(self) -> dict[str, Any]:
        """同步检查，测试与命令行使用。"""
        self._set(
            phase="checking",
            message="正在检查更新…",
            progress=0,
            available=None,
            signature_verified=False,
            key_id="",
            verified_at="",
        )
        return self._check_worker()

    def _check_worker(self) -> dict[str, Any]:
        try:
            manifest = self._fetch_manifest()
            available = self._manifest_available(manifest)
            signature = dict(manifest.get("_signature") or {})
            with self._lock:
                self._manifest = manifest if available else None
                self._staged_source = None
                self._status.update({
                    "phase": "available" if available else "idle",
                    "message": (
                        f"发现新版本 {available['version']}"
                        if available else "已经是最新版本"
                    ),
                    "progress": 0,
                    "available": available,
                    "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "signature_verified": bool(signature.get("verified")),
                    "key_id": str(signature.get("key_id") or ""),
                    "verified_at": str(signature.get("verified_at") or ""),
                })
        except UpdateError as exc:
            with self._lock:
                self._manifest = None
                self._status.update({
                    "phase": "error",
                    "message": str(exc),
                    "progress": 0,
                    "available": None,
                    "signature_verified": False,
                    "key_id": "",
                    "verified_at": "",
                })
        except Exception as exc:  # 网络栈的异常类型很多，统一兜底
            with self._lock:
                self._manifest = None
                self._status.update({
                    "phase": "error",
                    "message": f"检查更新失败：{exc}",
                    "progress": 0,
                    "available": None,
                    "signature_verified": False,
                    "key_id": "",
                    "verified_at": "",
                })
        return self.payload()

    def _fetch_manifest(self) -> dict[str, Any]:
        url = str(self._config.get("manifest_url") or "").strip()
        if not url:
            raise UpdateError("还没有配置更新源")
        if not _allowed_url(url):
            raise UpdateError("更新源必须是 HTTPS 地址")
        raw = self._read_url(url, MAX_MANIFEST_BYTES, "更新清单")
        if raw is None:  # missing_ok=False 时不会出现，留个兜底
            raise UpdateError("无法读取更新清单")
        # 先验签再解析：签名覆盖的是原始字节，校验通过后才信任清单内容。
        signature = self._fetch_signature(url)
        verification = (
            self._unsigned_verification()
            if signature is None
            else verify_manifest_signature(raw, signature)
        )
        try:
            data = json.loads(raw.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise UpdateError("更新清单不是有效的 JSON") from exc
        if not isinstance(data, dict):
            raise UpdateError("更新清单格式不正确")
        declared = str(data.get("key_id") or "").strip()
        if verification["verified"] and declared and declared != verification["key_id"]:
            raise UpdateError("更新清单声明的签名密钥与签名文件不一致")
        for key in ("version", "sha256"):
            if not str(data.get(key) or "").strip():
                raise UpdateError(f"更新清单缺少 {key}")
        # url 可以不填：默认取 latest.json 同目录下的同名 zip。
        # 这样 GitHub Release 只要把 latest.json 和 zip 放在一起就能用。
        download_url = str(data.get("url") or "").strip()
        if not download_url:
            base = url.rsplit("/", 1)[0]
            download_url = f"{base}/Zgent-{str(data['version']).strip()}-win-x64.zip"
        if not _allowed_url(download_url):
            raise UpdateError("更新包地址必须是 HTTPS")
        data["url"] = download_url
        data["_signature"] = verification
        return data

    def _fetch_signature(self, manifest_url: str) -> dict[str, Any] | None:
        raw = self._read_url(
            signature_url(manifest_url),
            MAX_SIGNATURE_BYTES,
            "更新清单签名",
            missing_ok=True,
        )
        if raw is None:
            if not unsigned_allowed():
                raise UpdateError("更新清单缺少签名文件，已拒绝更新")
            return None
        try:
            data = json.loads(raw.decode("utf-8-sig"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise UpdateError("更新清单签名文件不是有效的 JSON") from exc
        if not isinstance(data, dict):
            raise UpdateError("更新清单签名文件格式不正确")
        return data

    def _unsigned_verification(self) -> dict[str, Any]:
        if not unsigned_allowed():
            raise UpdateError("更新清单缺少签名文件，已拒绝更新")
        return {
            "verified": False,
            "key_id": "",
            "verified_at": "",
            "note": "开发模式：未校验更新清单签名",
        }

    def _read_url(
        self,
        url: str,
        limit: int,
        label: str,
        missing_ok: bool = False,
    ) -> bytes | None:
        request = urllib.request.Request(
            url,
            headers={"User-Agent": f"Zgent/{__version__} (Windows)"},
        )
        try:
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response:
                raw = response.read(limit + 1)
        except urllib.error.HTTPError as exc:
            if missing_ok and exc.code == 404:
                return None
            raise UpdateError(f"无法读取{label}：{exc}") from exc
        except Exception as exc:
            raise UpdateError(f"无法读取{label}：{exc}") from exc
        if len(raw) > limit:
            raise UpdateError(f"{label}太大")
        return raw

    def _manifest_available(self, manifest: dict[str, Any]) -> dict[str, Any] | None:
        channel = str(self._config.get("channel") or DEFAULT_CHANNEL)
        manifest_channel = str(manifest.get("channel") or DEFAULT_CHANNEL).strip().lower()
        if channel == "stable" and manifest_channel != "stable":
            raise UpdateError("当前是稳定版渠道，更新源提供的是测试版")
        version = str(manifest.get("version") or "").strip()
        if not is_newer(version):
            return None
        minimum = str(manifest.get("min_version") or "").strip()
        required = bool(minimum) and _version_tuple(__version__) < _version_tuple(minimum)
        size = 0
        try:
            size = int(manifest.get("size") or 0)
        except (TypeError, ValueError):
            size = 0
        return {
            "version": version,
            "notes": str(manifest.get("notes") or ""),
            "channel": manifest_channel,
            "published_at": str(manifest.get("published_at") or ""),
            "required": required,
            "size": size,
        }

    # ------------------------------------------------------------------ 下载
    def start_download(self) -> dict[str, Any]:
        with self._lock:
            if self._status["phase"] in {"checking", "downloading", "applying"}:
                return self.payload_locked()
            if not self._status.get("available") or not self._manifest:
                self._status.update({
                    "phase": "error",
                    "message": "没有可下载的更新，请先检查更新",
                    "progress": 0,
                })
                return self.payload_locked()
        threading.Thread(target=self._download_worker, name="zgent-update-download", daemon=True).start()
        return self.payload()

    def download(self) -> dict[str, Any]:
        """同步下载，测试使用。调用前需要先完成检查。"""
        return self._download_worker()

    def _download_worker(self) -> dict[str, Any]:
        with self._lock:
            available = self._status.get("available")
            manifest = self._manifest
        if not available or not manifest:
            self._set(phase="error", message="没有可下载的更新，请先检查更新", progress=0)
            return self.payload()
        version = str(available["version"])
        target_dir = self.updates_dir / f"v{version}"
        archive = target_dir / f"Zgent-{version}-win-x64.zip"
        staging = target_dir / "staging"
        try:
            shutil.rmtree(target_dir, ignore_errors=True)
            target_dir.mkdir(parents=True, exist_ok=True)
            self._set(phase="downloading", message=f"正在下载 {version}…", progress=0)
            self._download_file(
                str(manifest["url"]),
                archive,
                str(manifest["sha256"]),
            )
            self._set(message="正在校验并解压…", progress=100)
            source = self._extract(archive, staging)
            with self._lock:
                self._staged_source = source
                self._status.update({
                    "phase": "ready",
                    "message": "新版本已下载，重启后完成更新。",
                    "progress": 100,
                })
            self._cleanup_stale_downloads(target_dir)
        except UpdateError as exc:
            self._set(phase="error", message=str(exc), progress=0)
        except Exception as exc:
            self._set(phase="error", message=f"下载更新失败：{exc}", progress=0)
        return self.payload()

    def _download_file(self, url: str, dest: Path, expected_sha: str) -> None:
        if not _allowed_url(url):
            raise UpdateError("更新包地址必须是 HTTPS")
        dest.parent.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256()
        done = 0
        request = urllib.request.Request(
            url,
            headers={"User-Agent": f"Zgent/{__version__} (Windows)"},
        )
        try:
            with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT) as response, dest.open("wb") as handle:
                total = int(response.headers.get("Content-Length") or 0)
                if total > MAX_ARCHIVE_BYTES:
                    raise UpdateError("更新包太大")
                last_percent = -1
                while True:
                    chunk = response.read(1024 * 256)
                    if not chunk:
                        break
                    done += len(chunk)
                    if done > MAX_ARCHIVE_BYTES:
                        raise UpdateError("更新包太大")
                    digest.update(chunk)
                    handle.write(chunk)
                    percent = int(done * 100 / total) if total else 0
                    if percent != last_percent:
                        last_percent = percent
                        self._set(progress=min(percent, 99))
        except UpdateError:
            dest.unlink(missing_ok=True)
            raise
        except Exception as exc:
            dest.unlink(missing_ok=True)
            raise UpdateError(f"下载更新包失败：{exc}") from exc
        actual = digest.hexdigest()
        if actual.lower() != expected_sha.strip().lower():
            dest.unlink(missing_ok=True)
            raise UpdateError("更新包校验失败，文件可能不完整或被篡改")

    def _extract(self, archive: Path, staging: Path) -> Path:
        shutil.rmtree(staging, ignore_errors=True)
        staging.mkdir(parents=True, exist_ok=True)
        root = staging.resolve()
        try:
            with zipfile.ZipFile(archive) as handle:
                total = sum(item.file_size for item in handle.infolist())
                if total > MAX_EXTRACTED_BYTES:
                    raise UpdateError("更新包解压后太大")
                for item in handle.infolist():
                    target = (staging / item.filename).resolve()
                    if target != root and root not in target.parents:
                        raise UpdateError("更新包包含非法路径")
                handle.extractall(staging)
        except zipfile.BadZipFile as exc:
            raise UpdateError("更新包不是有效的 zip") from exc
        for candidate in (staging / "Zgent", staging):
            if (
                (candidate / "Zgent.exe").is_file()
                and (candidate / "_internal").is_dir()
            ):
                return candidate.resolve()
        for exe in staging.rglob("Zgent.exe"):
            if (exe.parent / "_internal").is_dir():
                return exe.parent.resolve()
        raise UpdateError("更新包里没有完整的 Zgent 程序目录")

    def _cleanup_stale_downloads(self, keep: Path) -> None:
        try:
            for child in self.updates_dir.iterdir():
                if child.is_dir() and child.name.startswith("v") and child != keep:
                    shutil.rmtree(child, ignore_errors=True)
        except OSError:
            pass

    # ------------------------------------------------------------------ 安装
    def apply(self) -> None:
        if not self.supported:
            raise UpdateError("当前不是桌面安装版，不能自动替换程序")
        with self._lock:
            if self._status["phase"] != "ready" or self._staged_source is None:
                raise UpdateError("更新还没有准备好")
            source = self._staged_source
            self._status.update({"phase": "applying", "message": "正在重启并更新…"})
        target = app_root()
        probe = target / ".zgent-update-probe"
        try:
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
        except OSError as exc:
            raise UpdateError(f"安装目录不可写，请把 Zgent 安装到用户目录：{exc}") from exc
        if not source.is_dir():
            raise UpdateError("更新文件已丢失，请重新下载")
        self.updates_dir.mkdir(parents=True, exist_ok=True)
        script = self.updates_dir / "apply-update.ps1"
        script.write_text(APPLY_SCRIPT, encoding="utf-8-sig")
        log = self.updates_dir / "update.log"
        command = [
            "powershell",
            "-NoProfile",
            "-ExecutionPolicy", "Bypass",
            "-File", str(script),
            "-ProcessId", str(os.getpid()),
            "-Source", str(source),
            "-Target", str(target),
            "-Exe", str(target / "Zgent.exe"),
            "-Log", str(log),
        ]
        flags = 0
        if os.name == "nt":
            flags = (
                getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
                | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
                | getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            )
        try:
            subprocess.Popen(command, close_fds=True, creationflags=flags)
        except OSError as exc:
            raise UpdateError(f"无法启动更新程序：{exc}") from exc
        # 给 HTTP 响应留出时间，然后退出让更新脚本替换目录。
        threading.Timer(0.8, lambda: os._exit(0)).start()


APPLY_SCRIPT = r"""param(
  [int]$ProcessId,
  [string]$Source,
  [string]$Target,
  [string]$Exe,
  [string]$Log
)
$ErrorActionPreference = "Stop"
function Write-Log([string]$Text) {
  $stamp = Get-Date -Format "yyyy-MM-dd HH:mm:ss"
  Add-Content -LiteralPath $Log -Value "$stamp $Text" -Encoding UTF8
}
$old = ""
try {
  Write-Log "waiting for process $ProcessId"
  try { Wait-Process -Id $ProcessId -Timeout 120 -ErrorAction Stop } catch { }
  if (Get-Process -Id $ProcessId -ErrorAction SilentlyContinue) {
    throw "old process is still running"
  }
  Start-Sleep -Milliseconds 800
  # 上次更新成功时应该已经删掉旧目录；这里清一遍历史遗留的回滚目录。
  $targetLeaf = Split-Path -Leaf $Target
  Get-ChildItem -LiteralPath (Split-Path -Parent $Target) -Filter "${targetLeaf}.old-*" -Directory -ErrorAction SilentlyContinue | ForEach-Object {
    Remove-Item -LiteralPath $_.FullName -Recurse -Force -ErrorAction SilentlyContinue
  }
  if (Test-Path -LiteralPath $Target) {
    $old = "$Target.old-$(Get-Date -Format 'yyyyMMddHHmmss')"
    Rename-Item -LiteralPath $Target -NewName (Split-Path -Leaf $old)
  }
  Move-Item -LiteralPath $Source -Destination $Target
  # 安装版的控制面板卸载项指向 unins000.exe，它跟着旧目录被换走了；
  # 不搬回来的话「卸载 Zgent」会失效。
  if ($old) {
    Get-ChildItem -LiteralPath $old -Filter "unins*" -File -ErrorAction SilentlyContinue | ForEach-Object {
      Copy-Item -LiteralPath $_.FullName -Destination (Join-Path $Target $_.Name) -Force
    }
  }
  Write-Log "replaced, starting $Exe"
  $new = Start-Process -FilePath $Exe -WorkingDirectory $Target -PassThru
  Write-Log "started pid $($new.Id), verifying"
  Start-Sleep -Seconds 12
  if ($new.HasExited) {
    throw "new version exited shortly after start"
  }
  if ($old -and (Test-Path -LiteralPath $old)) {
    try {
      Remove-Item -LiteralPath $old -Recurse -Force -ErrorAction Stop
      Write-Log "removed previous version dir"
    } catch {
      Write-Log "kept previous version dir: $($_.Exception.Message)"
    }
  }
  Write-Log "done"
} catch {
  Write-Log "failed: $($_.Exception.Message)"
  if ($old -and (Test-Path -LiteralPath $old)) {
    if (Test-Path -LiteralPath $Target) {
      Remove-Item -LiteralPath $Target -Recurse -Force -ErrorAction SilentlyContinue
    }
    Rename-Item -LiteralPath $old -NewName (Split-Path -Leaf $Target)
    Start-Process -FilePath (Join-Path $Target "Zgent.exe") -WorkingDirectory $Target
    Write-Log "restored previous version"
  }
}
"""
