"""更新清单验签公钥（由 scripts/gen_update_key.py 写入，可手工维护）。

``key_id`` -> base64 编码的 32 字节 Ed25519 裸公钥。私钥只存在于发布环境，
不在仓库里；客户端找不到匹配公钥时会拒绝整份更新清单。
"""

from __future__ import annotations

PUBLIC_KEYS: dict[str, str] = {
    "zgent-2026": "Zb79FN/mlc//XZ9y0mFdKrpBOZtO5aoHRCkOJM6QAjY=",
}
ACTIVE_KEY_ID = "zgent-2026"
