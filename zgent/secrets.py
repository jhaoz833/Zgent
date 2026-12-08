"""敏感字段落盘加密。

Windows 上用 DPAPI（当前登录用户绑定）；其它平台没有系统级等价物，
保持原样并在 UI 上仍只返回脱敏摘要。设置文件里的值统一带 ``dpapi:v1:``
前缀，读到旧明文时按原值使用，下次保存自动升级。
"""

from __future__ import annotations

import base64
import os

PREFIX = "dpapi:v1:"


def protect(value: str) -> str:
    text = str(value or "")
    if not text or text.startswith(PREFIX):
        return text
    if os.name != "nt":
        return text
    try:
        import win32crypt

        blob = win32crypt.CryptProtectData(
            text.encode("utf-8"),
            "Zgent",
            None,
            None,
            None,
            0,
        )
        return PREFIX + base64.b64encode(blob).decode("ascii")
    except Exception:
        return text


def unprotect(value: str) -> str:
    text = str(value or "")
    if not text.startswith(PREFIX):
        return text
    if os.name != "nt":
        return ""
    try:
        import win32crypt

        blob = base64.b64decode(text[len(PREFIX):])
        _description, data = win32crypt.CryptUnprotectData(blob, None, None, None, 0)
        return data.decode("utf-8")
    except Exception:
        # 换了用户或机器后旧密钥无法解密：当作未配置，让用户重新填写。
        return ""
