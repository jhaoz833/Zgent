"""本地账户：邮箱 + 密码、会话令牌与改密。

当前阶段不依赖云端：账户文件放在应用级状态目录（桌面版是
``%LOCALAPPDATA%\\Zgent\\account.json``）。等云端账户服务上线后，
客户端只需要把登录请求换成云端接口，界面与会话模型保持不变。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SESSION_COOKIE = "zgent_session"
SESSION_TTL = 30 * 24 * 3600
PASSWORD_MIN = 8
PASSWORD_MAX = 128

# 同一邮箱连续失败 5 次后锁定 1 分钟，避免本地脚本暴力尝试。
MAX_FAILURES = 5
FAILURE_WINDOW = 300.0
LOCKOUT = 60.0
MAX_SESSIONS = 10

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
_SCRYPT_N = 2 ** 14
_SCRYPT_R = 8
_SCRYPT_P = 1


class AuthError(Exception):
    """带 HTTP 语义的认证错误，服务端直接映射成状态码。"""

    def __init__(self, message: str, status: int = 400, code: str = "bad_request") -> None:
        super().__init__(message)
        self.status = status
        self.code = code


def _now() -> float:
    return time.time()


def _iso(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, timezone.utc).isoformat(timespec="seconds")


def hash_password(password: str) -> str:
    """scrypt + 随机盐；格式自带参数，后续调参不会影响旧密码校验。"""
    salt = os.urandom(16)
    digest = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
        dklen=32,
    )
    return "$".join([
        "scrypt",
        str(_SCRYPT_N),
        str(_SCRYPT_R),
        str(_SCRYPT_P),
        base64.b64encode(salt).decode("ascii"),
        base64.b64encode(digest).decode("ascii"),
    ])


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt_b64, digest_b64 = stored.split("$")
        if scheme != "scrypt":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(digest_b64)
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def normalize_email(email: str) -> str:
    return str(email or "").strip().lower()


def validate_credentials(email: str, password: str) -> None:
    if not _EMAIL_RE.match(email):
        raise AuthError("请输入有效的邮箱地址", 400, "invalid_email")
    if len(password) < PASSWORD_MIN:
        raise AuthError(f"密码至少 {PASSWORD_MIN} 位", 400, "weak_password")
    if len(password) > PASSWORD_MAX:
        raise AuthError("密码太长", 400, "weak_password")


class LocalAccounts:
    """本机单账户存储。

    只保存一条账户记录和若干会话令牌；令牌落盘前先做 SHA-256，
    即使 account.json 被读到也拿不到可用的会话。
    """

    def __init__(self, app_dir: Path) -> None:
        self.path = Path(app_dir) / "account.json"
        self._lock = threading.Lock()
        self._failures: dict[str, list[float]] = {}
        self._data = self._read()

    # ---------------------------------------------------------------- 持久化
    def _read(self) -> dict[str, Any]:
        empty: dict[str, Any] = {"version": 1, "account": None, "sessions": []}
        if not self.path.is_file():
            return empty
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return empty
        if not isinstance(data, dict):
            return empty
        account = data.get("account")
        sessions = data.get("sessions")
        return {
            "version": 1,
            "account": account if isinstance(account, dict) else None,
            "sessions": sessions if isinstance(sessions, list) else [],
        }

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(
            json.dumps(self._data, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        os.replace(tmp, self.path)

    @staticmethod
    def _expires(item: dict[str, Any]) -> float:
        try:
            return float(item.get("expires_at") or 0)
        except (TypeError, ValueError):
            return 0.0

    def _prune(self) -> None:
        now = _now()
        sessions = [
            item for item in self._data["sessions"]
            if isinstance(item, dict) and self._expires(item) > now
        ]
        # 只保留最近的若干个会话，避免文件无限增长。
        sessions.sort(key=lambda item: float(item.get("created_at") or 0), reverse=True)
        self._data["sessions"] = sessions[:MAX_SESSIONS]

    # ------------------------------------------------------------------ 查询
    def has_account(self) -> bool:
        with self._lock:
            return isinstance(self._data.get("account"), dict)

    @staticmethod
    def _public_account(account: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": str(account.get("id") or ""),
            "email": str(account.get("email") or ""),
            "created_at": str(account.get("created_at") or ""),
            "last_login": str(account.get("last_login") or ""),
        }

    def account_for_token(self, token: str) -> dict[str, Any] | None:
        if not token:
            return None
        digest = _token_hash(token)
        now = _now()
        with self._lock:
            self._prune()
            account = self._data.get("account")
            if not isinstance(account, dict):
                return None
            for item in self._data["sessions"]:
                if item.get("token_hash") == digest and self._expires(item) > now:
                    return self._public_account(account)
        return None

    def status(self, token: str) -> dict[str, Any]:
        """给前端判断该显示首次设置、登录还是已登录。"""
        with self._lock:
            exists = isinstance(self._data.get("account"), dict)
        if not exists:
            return {"mode": "setup", "authenticated": False, "account": None}
        current = self.account_for_token(token)
        if current:
            return {"mode": "ready", "authenticated": True, "account": current}
        return {"mode": "login", "authenticated": False, "account": None}

    # -------------------------------------------------------- 注册 / 登录 / 登出
    def _new_session(self) -> str:
        token = secrets.token_urlsafe(32)
        now = _now()
        self._data["sessions"].append({
            "token_hash": _token_hash(token),
            "created_at": now,
            "expires_at": now + SESSION_TTL,
        })
        self._prune()
        return token

    def register(self, email: str, password: str) -> tuple[dict[str, Any], str]:
        email = normalize_email(email)
        validate_credentials(email, password)
        with self._lock:
            if isinstance(self._data.get("account"), dict):
                raise AuthError("本机已经有账户了，请直接登录", 409, "exists")
            now = _now()
            account = {
                "id": secrets.token_hex(8),
                "email": email,
                "password_hash": hash_password(password),
                "created_at": _iso(now),
                "last_login": _iso(now),
            }
            self._data["account"] = account
            self._data["sessions"] = []
            token = self._new_session()
            self._save()
            return self._public_account(account), token

    def login(self, email: str, password: str) -> tuple[dict[str, Any], str]:
        email = normalize_email(email)
        validate_credentials(email, password)
        now = _now()
        with self._lock:
            failures = [
                stamp for stamp in self._failures.get(email, [])
                if now - stamp < FAILURE_WINDOW
            ]
            self._failures[email] = failures
            if len(failures) >= MAX_FAILURES and now - failures[-1] < LOCKOUT:
                raise AuthError("尝试次数过多，请稍后再试", 429, "rate_limited")
            account = self._data.get("account")
            if not isinstance(account, dict) or account.get("email") != email:
                self._failures[email].append(now)
                raise AuthError("邮箱或密码不正确", 401, "invalid_credentials")
            if not verify_password(password, str(account.get("password_hash") or "")):
                self._failures[email].append(now)
                raise AuthError("邮箱或密码不正确", 401, "invalid_credentials")
            self._failures.pop(email, None)
            account["last_login"] = _iso(now)
            token = self._new_session()
            self._save()
            return self._public_account(account), token

    def logout(self, token: str) -> None:
        if not token:
            return
        digest = _token_hash(token)
        with self._lock:
            self._data["sessions"] = [
                item for item in self._data["sessions"]
                if item.get("token_hash") != digest
            ]
            self._save()

    def change_password(self, token: str, current: str, new: str) -> dict[str, Any]:
        if len(new) < PASSWORD_MIN:
            raise AuthError(f"新密码至少 {PASSWORD_MIN} 位", 400, "weak_password")
        if len(new) > PASSWORD_MAX:
            raise AuthError("新密码太长", 400, "weak_password")
        digest = _token_hash(token or "")
        with self._lock:
            account = self._data.get("account")
            if not isinstance(account, dict):
                raise AuthError("还没有账户", 400, "no_account")
            if not any(item.get("token_hash") == digest for item in self._data["sessions"]):
                raise AuthError("登录已失效，请重新登录", 401, "unauthorized")
            if not verify_password(current, str(account.get("password_hash") or "")):
                raise AuthError("当前密码不正确", 400, "invalid_password")
            account["password_hash"] = hash_password(new)
            # 改密后其他窗口 / 设备的会话全部失效，只保留当前会话。
            self._data["sessions"] = [
                item for item in self._data["sessions"]
                if item.get("token_hash") == digest
            ]
            self._save()
            return self._public_account(account)

    def reset(self) -> None:
        """忘记密码时的兜底：只清账户文件，不动工作区数据。"""
        with self._lock:
            self._data = {"version": 1, "account": None, "sessions": []}
            try:
                self.path.unlink()
            except FileNotFoundError:
                pass
            self._failures.clear()
