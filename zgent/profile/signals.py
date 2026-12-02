from __future__ import annotations

from pathlib import Path
from typing import Any

from .store import BeliefNode, ProfileStore


def project_scope(repo: str | Path | None) -> str:
    """把仓库路径收敛成稳定的作用域名，避免不同机器路径分裂画像。"""
    if not repo:
        return "global"
    name = Path(str(repo)).name.strip()
    return f"project:{name}" if name else "global"


def record_clarification(
    store: ProfileStore,
    dimension: str,
    question: str,
    reason: str,
    scope: str,
    goal: str,
    session: str = "",
) -> dict:
    return store.emit(
        "clarification",
        dimension,
        scope=scope,
        session=session,
        payload={"question": question, "reason": reason, "goal": goal},
    )


def record_answer(
    store: ProfileStore,
    dimension: str,
    question: str,
    answer: str,
    scope: str,
    session: str = "",
    ttl_days: float = 365.0,
) -> BeliefNode | None:
    """用户明确给出的答复直接成为 stated 假设，置信度最高且不衰减（有有效期）。"""
    signal = store.emit(
        "evidence",
        f"answered:{dimension}",
        scope=scope,
        session=session,
        payload={"question": question, "answer": answer},
    )
    text = f"验证命令：{answer}" if dimension == "verification" else answer
    existing = store.find(scope, "constraint", text)
    if existing is not None:
        existing.evidence_ids.append(signal["id"])
        existing.source = "stated"
        existing.confidence = 0.9
        return store.upsert(existing)
    node = BeliefNode.create(
        scope,
        "constraint",
        text,
        source="stated",
        evidence_ids=[signal["id"]],
        ttl_days=ttl_days,
    )
    return store.upsert(node)


def record_spec_confirmed(
    store: ProfileStore,
    scope: str,
    goal: str,
    test_command: str,
    write_files: bool,
    session: str = "",
) -> dict:
    return store.emit(
        "confirmation",
        "spec_confirmed",
        scope=scope,
        session=session,
        payload={"goal": goal, "test_command": test_command, "write_files": write_files},
    )


def _status_value(task: Any) -> str:
    """只读 status 的值，避免 profile 层反向依赖 tasks.models。"""
    status = getattr(task, "status", "")
    return str(getattr(status, "value", status))


def record_task_evidence(
    store: ProfileStore,
    task: Any,
    session: str = "",
) -> list[dict]:
    """把任务结果转成证据：验收失败的检查项、重试次数、未决问题、最终结论。"""
    scope = project_scope(task.repo.get("source"))
    emitted: list[dict] = []

    for check in task.acceptance:
        if check.get("passed"):
            continue
        emitted.append(
            store.emit(
                "evidence",
                f"failed:{check.get('name')}",
                scope=scope,
                task=task.id,
                session=session,
                payload={"detail": str(check.get("detail") or "")[:200]},
            )
        )

    execution = task.execution or {}
    attempts = int(execution.get("attempts") or 0)
    if attempts > 1:
        emitted.append(
            store.emit(
                "evidence",
                "needed_retry",
                scope=scope,
                task=task.id,
                session=session,
                payload={"attempts": attempts, "test_ok": bool(execution.get("test_ok"))},
            )
        )

    questions = [str(item) for item in (task.proposal or {}).get("open_questions") or []][:5]
    if questions:
        emitted.append(
            store.emit(
                "evidence",
                "open_question",
                scope=scope,
                task=task.id,
                session=session,
                payload={"questions": questions},
            )
        )

    if _status_value(task) == "succeeded":
        emitted.append(
            store.emit(
                "confirmation",
                "task_passed",
                scope=scope,
                task=task.id,
                session=session,
                payload={"changed_files": execution.get("changed_files") or []},
            )
        )
    elif _status_value(task) in {"failed", "cancelled"}:
        emitted.append(
            store.emit(
                "rejection",
                "task_failed",
                scope=scope,
                task=task.id,
                session=session,
                payload={"error": task.error[:300]},
            )
        )
    return emitted
