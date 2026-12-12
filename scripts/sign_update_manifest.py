#!/usr/bin/env python3
"""给 latest.json 签名，产出 latest.json.sig。

签名对象是清单文件的原始字节（不是解析后重新序列化的 JSON），客户端逐字节
验签，因此发布后不能再对 latest.json 做格式化或改动。

用法::

    python scripts/sign_update_manifest.py dist/latest.json --key-file .keys/zgent-2026.private.pem
    UPDATE_SIGNING_KEY_PASSPHRASE=... python scripts/sign_update_manifest.py dist/latest.json --key-file key.pem

签名完成后会用 ``zgent/update_keys.py`` 里的公钥做一次自检：公钥没配置或与
私钥不匹配都会失败，避免发出客户端根本不认的清单。
"""

from __future__ import annotations

import argparse
import base64
import getpass
import hashlib
import json
import os
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from zgent import update_keys  # noqa: E402


def _passphrase(env_name: str) -> str:
    value = os.environ.get(env_name, "")
    if value:
        return value
    if not sys.stdin.isatty():
        raise SystemExit(f"请通过环境变量 {env_name} 提供私钥口令")
    return getpass.getpass("私钥口令：")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="签名 Zgent 更新清单")
    parser.add_argument("manifest", help="latest.json 路径")
    parser.add_argument("--key-file", required=True, help="口令加密的 Ed25519 私钥 PEM")
    parser.add_argument("--out", default="", help="签名输出路径，默认 <manifest>.sig")
    parser.add_argument(
        "--key-id",
        default="",
        help="签名密钥 ID，默认取 update_keys.ACTIVE_KEY_ID，再退回公钥指纹前 16 位",
    )
    parser.add_argument("--passphrase-env", default="ZGENT_UPDATE_KEY_PASSPHRASE")
    args = parser.parse_args(argv)

    manifest = Path(args.manifest)
    if not manifest.is_file():
        print(f"找不到清单：{manifest}", file=sys.stderr)
        return 2
    raw = manifest.read_bytes()
    try:
        data = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        print("清单不是有效的 JSON", file=sys.stderr)
        return 2
    if not isinstance(data, dict):
        print("清单格式不正确", file=sys.stderr)
        return 2

    key_path = Path(args.key_file)
    if not key_path.is_file():
        print(f"找不到私钥：{key_path}", file=sys.stderr)
        return 2
    try:
        private = serialization.load_pem_private_key(
            key_path.read_bytes(),
            password=_passphrase(args.passphrase_env).encode("utf-8"),
        )
    except (TypeError, ValueError) as exc:
        print(f"无法读取私钥（口令错误或文件格式不对）：{exc}", file=sys.stderr)
        return 2
    if not isinstance(private, Ed25519PrivateKey):
        print("私钥不是 Ed25519 类型", file=sys.stderr)
        return 2

    public_raw = private.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )
    public_b64 = base64.b64encode(public_raw).decode("ascii")
    fingerprint = hashlib.sha256(public_raw).hexdigest()
    key_id = args.key_id.strip() or str(update_keys.ACTIVE_KEY_ID or "").strip() or fingerprint[:16]
    declared = str(data.get("key_id") or "").strip()
    if declared and declared != key_id:
        print(
            f"清单声明的 key_id（{declared}）与签名密钥（{key_id}）不一致；"
            "请用同一把密钥重新构建清单",
            file=sys.stderr,
        )
        return 2

    signature = base64.b64encode(private.sign(raw)).decode("ascii")
    document = {
        "schema": 1,
        "key_id": key_id,
        "alg": "ed25519",
        "signature": signature,
    }
    out = Path(args.out) if args.out else manifest.with_name(manifest.name + ".sig")
    out.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    expected = update_keys.PUBLIC_KEYS.get(key_id)
    if not expected:
        out.unlink(missing_ok=True)
        print(
            f"客户端公钥里没有 {key_id}：请先运行 python scripts/gen_update_key.py "
            "--install-public（或检查 ACTIVE_KEY_ID 是否指向这把密钥）",
            file=sys.stderr,
        )
        return 2
    if expected != public_b64:
        out.unlink(missing_ok=True)
        print(f"客户端公钥与签名私钥不匹配（key_id={key_id}），拒绝产出签名", file=sys.stderr)
        return 2

    print(f"已签名：{out}")
    print(f"  key_id：{key_id}")
    print(f"  指纹  ：{fingerprint}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
