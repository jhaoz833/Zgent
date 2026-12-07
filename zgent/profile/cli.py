from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

from ..config import Config, default_app_dir
from .model import infer
from .store import ProfileStore

KIND_LABELS = {
    "evidence": "证据",
    "hypothesis": "假设",
    "confirmation": "确认",
    "rejection": "否决",
    "clarification": "澄清",
}


def _stamp(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%m-%d %H:%M")


def _show(store: ProfileStore, limit: int) -> None:
    signals = store.signals(limit=max(limit, 1))
    total = store.count_signals()
    beliefs = store.beliefs()

    print(f"画像目录：{store.root}")
    print(f"信号：{total} 条" + (f"（展示最近 {len(signals)} 条）" if total else ""))
    if signals:
        counts: dict[str, int] = {}
        for signal in signals:
            counts[signal.get("kind", "?")] = counts.get(signal.get("kind", "?"), 0) + 1
        summary = " / ".join(f"{KIND_LABELS.get(k, k)} {v}" for k, v in sorted(counts.items()))
        print(f"构成：{summary}")
    else:
        print("构成：暂无")

    print(f"\n假设：{len(beliefs)} 条")
    for node in beliefs:
        mark = node.status if node.status == "active" else f"{node.status}（不参与推断）"
        source = "用户明说" if node.source == "stated" else "系统推断"
        print(
            f"  [{mark}] {node.id} {node.scope} · {node.type} "
            f"({source} {node.confidence:.2f}) {node.text}"
        )

    if signals:
        print("\n最近信号：")
        for signal in signals:
            scope = signal.get("scope") or "global"
            task = signal.get("task") or "-"
            print(
                f"  {_stamp(float(signal.get('ts') or 0))} "
                f"{KIND_LABELS.get(signal.get('kind', ''), signal.get('kind', ''))} "
                f"{signal.get('name', '')}  [{scope} · {task}]"
            )


def main(argv: list[str] | None = None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except Exception:
            pass

    parser = argparse.ArgumentParser(prog="zgent profile", description="查看与清理用户模型")
    parser.add_argument("--show", action="store_true", help="展示画像摘要（默认行为）")
    parser.add_argument("--signals", type=int, default=10, help="展示最近 N 条信号")
    parser.add_argument("--infer", action="store_true", help="从信号流推断假设并落盘")
    parser.add_argument("--rm", help="推翻指定假设 ID")
    parser.add_argument("--reset", action="store_true", help="清空全部信号与假设")
    args = parser.parse_args(argv)

    config = Config.from_env(Path.cwd(), default_app_dir())
    store = ProfileStore(config.state_dir)

    if args.reset:
        store.reset()
        print("已清空画像数据。")
        return 0
    if args.rm:
        if store.reject(args.rm):
            print(f"已推翻假设 {args.rm}。")
            return 0
        print(f"没有找到假设 {args.rm}。")
        return 2

    if args.infer:
        refreshed = infer(store)
        print(f"已刷新 {len(refreshed)} 条推断假设（source=inferred），见下方列表。\n")

    _show(store, args.signals)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
