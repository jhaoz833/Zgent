#!/usr/bin/env python3
"""离线生成更新清单签名密钥（Ed25519），并把公钥写进客户端。

用法::

    python scripts/gen_update_key.py --install-public --key-id zgent-2026

私钥落在 ``.keys/<key_id>.private.pem``（口令加密，``*.pem`` 已被 .gitignore
忽略）。把脚本打印的 base64 整份 PEM 存成 GitHub Actions secret
``UPDATE_SIGNING_KEY``，口令存成 ``UPDATE_SIGNING_KEY_PASSPHRASE``。
私钥不要提交、不要上传到任何仓库或聊天工具。
"""

from __future__ import annotations

import argparse
import ast
import base64
import getpass
import hashlib
import os
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "zgent" / "update_keys.py"
MIN_PASSPHRASE = 12

TEMPLATE = '''"""更新清单验签公钥（由 scripts/gen_update_key.py 写入，可手工维护）。

``key_id`` -> base64 编码的 32 字节 Ed25519 裸公钥。私钥只存在于发布环境，
不在仓库里；客户端找不到匹配公钥时会拒绝整份更新清单。
"""

from __future__ import annotations

PUBLIC_KEYS: dict[str, str] = {{
{entries}}}
ACTIVE_KEY_ID = "{active}"
'''


def read_existing() -> dict[str, str]:
    """从现有模块里读出已配置的公钥，避免轮换时把旧 key 弄丢。"""
    if not MODULE.is_file():
        return {}
    try:
        tree = ast.parse(MODULE.read_text(encoding="utf-8"))
    except SyntaxError:
        return {}
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        names = [getattr(target, "id", "") for target in node.targets]
        if "PUBLIC_KEYS" not in names:
            continue
        try:
            value = ast.literal_eval(node.value)
        except (ValueError, SyntaxError):
            return {}
        if isinstance(value, dict):
            return {str(key): str(item) for key, item in value.items()}
    return {}


def install_public(keys: dict[str, str], active: str) -> None:
    entries = "".join(
        f'    "{key_id}": "{value}",\n' for key_id, value in sorted(keys.items())
    )
    MODULE.write_text(TEMPLATE.format(entries=entries, active=active), encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="生成 Zgent 更新清单签名密钥")
    parser.add_argument("--out-dir", default=str(ROOT / ".keys"), help="私钥输出目录")
    parser.add_argument("--key-id", default="", help="密钥标识，默认取公钥指纹前 16 位")
    parser.add_argument(
        "--passphrase-env",
        default="ZGENT_UPDATE_KEY_PASSPHRASE",
        help="从该环境变量读私钥口令",
    )
    parser.add_argument(
        "--install-public",
        action="store_true",
        help="把公钥写进 zgent/update_keys.py",
    )
    parser.add_argument("--force", action="store_true", help="key_id 已存在时覆盖")
    args = parser.parse_args(argv)

    passphrase = os.environ.get(args.passphrase_env, "")
    if not passphrase:
        if not sys.stdin.isatty():
            print(
                f"请用环境变量 {args.passphrase_env} 提供私钥口令（至少 {MIN_PASSPHRASE} 个字符）",
                file=sys.stderr,
            )
            return 2
        passphrase = getpass.getpass(f"私钥口令（至少 {MIN_PASSPHRASE} 个字符）：")
        if getpass.getpass("再输一次：") != passphrase:
            print("两次输入的口令不一致", file=sys.stderr)
            return 2
    if len(passphrase) < MIN_PASSPHRASE:
        print(f"私钥口令至少 {MIN_PASSPHRASE} 个字符", file=sys.stderr)
        return 2

    private = Ed25519PrivateKey.generate()
    public_raw = private.public_key().public_bytes(
        serialization.Encoding.Raw, serialization.PublicFormat.Raw
    )
    public_b64 = base64.b64encode(public_raw).decode("ascii")
    fingerprint = hashlib.sha256(public_raw).hexdigest()
    key_id = args.key_id.strip() or fingerprint[:16]

    existing = read_existing()
    if key_id in existing and not args.force:
        print(f"key_id {key_id} 已存在；确实要换密钥请加 --force", file=sys.stderr)
        return 2

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    key_path = out_dir / f"{key_id}.private.pem"
    pem = private.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.BestAvailableEncryption(passphrase.encode("utf-8")),
    )
    key_path.write_bytes(pem)
    try:
        os.chmod(key_path, 0o600)
    except OSError:
        pass

    print("已生成更新签名密钥：")
    print(f"  key_id   ：{key_id}")
    print(f"  公钥指纹 ：{fingerprint}")
    print(f"  私钥文件 ：{key_path}（已用口令加密，不要提交）")
    print()
    print("把下面这一行（base64 后的整份 PEM）存成 GitHub secret UPDATE_SIGNING_KEY：")
    print(base64.b64encode(pem).decode("ascii"))
    print()
    print("口令存成 GitHub secret UPDATE_SIGNING_KEY_PASSPHRASE。")

    if args.install_public:
        existing[key_id] = public_b64
        install_public(existing, key_id)
        print(f"\n公钥已写入 {MODULE}（ACTIVE_KEY_ID = {key_id}）。")
        print("提交 update_keys.py 后重新打包，客户端才会信任这个密钥。")
    else:
        print(f"\n公钥（base64 裸公钥，需要写进 zgent/update_keys.py）：{public_b64}")
        print("想自动写入：重新运行并加 --install-public。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
