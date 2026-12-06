from __future__ import annotations

import time
import uuid
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any


class TaskStatus(StrEnum):
    CREATED = "created"
    PLANNING = "planning"
    RUNNING = "running"
    VERIFYING = "verifying"
    REPAIRING = "repairing"
    WAITING_APPROVAL = "waiting_approval"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"


class StepStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    SKIPPED = "skipped"


def timestamp() -> float:
    return time.time()


def new_task_id() -> str:
    return time.strftime("%Y%m%d-%H%M%S") + "-" + uuid.uuid4().hex[:4]


@dataclass
class TaskSpec:
    """任务契约：什么叫完成，由这里定义，而不是由模型临场决定。"""

    goal: str
    constraints: list[str] = field(default_factory=list)
    allowed_tools: list[str] = field(default_factory=list)
    output_format: str = "markdown"
    acceptance: list[str] = field(default_factory=list)
    max_steps: int = 8
    max_seconds: float = 900.0
    max_repairs: int = 1
    min_sources: int = 3
    min_files: int = 0
    approved_tools: list[str] = field(default_factory=list)
    write_files: bool = False
    session_id: str = ""

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "TaskSpec":
        return cls(**data)


@dataclass
class Step:
    id: str
    goal: str
    kind: str = "tool"  # tool | think
    tool: str = ""
    args: dict[str, Any] = field(default_factory=dict)
    depends_on: list[str] = field(default_factory=list)
    expected: str = ""
    status: StepStatus = StepStatus.PENDING
    attempts: int = 0
    result: str = ""
    error: str = ""
    started_at: float | None = None
    finished_at: float | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Step":
        payload = dict(data)
        payload["status"] = StepStatus(payload.get("status", "pending"))
        return cls(**payload)


@dataclass
class Plan:
    steps: list[Step] = field(default_factory=list)
    rationale: str = ""
    created_at: float = field(default_factory=timestamp)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Plan":
        return cls(
            steps=[Step.from_dict(step) for step in data.get("steps", [])],
            rationale=data.get("rationale", ""),
            created_at=data.get("created_at", timestamp()),
        )


@dataclass
class Task:
    id: str
    spec: TaskSpec
    status: TaskStatus = TaskStatus.CREATED
    plan: Plan | None = None
    artifacts: list[str] = field(default_factory=list)
    sources: list[dict[str, str]] = field(default_factory=list)
    acceptance: list[dict[str, Any]] = field(default_factory=list)
    verification_history: list[dict[str, Any]] = field(default_factory=list)
    evidence: list[dict[str, Any]] = field(default_factory=list)
    investigation: list[dict[str, Any]] = field(default_factory=list)
    proposal: dict[str, Any] = field(default_factory=dict)
    intent: dict[str, Any] = field(default_factory=dict)
    execution: dict[str, Any] = field(default_factory=dict)
    repo: dict[str, Any] = field(default_factory=dict)
    error: str = ""
    created_at: float = field(default_factory=timestamp)
    updated_at: float = field(default_factory=timestamp)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Task":
        return cls(
            id=data["id"],
            spec=TaskSpec.from_dict(data["spec"]),
            status=TaskStatus(data.get("status", "created")),
            plan=Plan.from_dict(data["plan"]) if data.get("plan") else None,
            artifacts=list(data.get("artifacts", [])),
            sources=list(data.get("sources", [])),
            acceptance=list(data.get("acceptance", [])),
            verification_history=list(data.get("verification_history", [])),
            evidence=list(data.get("evidence", [])),
            investigation=list(data.get("investigation", [])),
            proposal=dict(data.get("proposal", {})),
            intent=dict(data.get("intent", {})),
            execution=dict(data.get("execution", {})),
            repo=dict(data.get("repo", {})),
            error=data.get("error", ""),
            created_at=data.get("created_at", timestamp()),
            updated_at=data.get("updated_at", timestamp()),
        )

    def steps_done(self) -> int:
        if not self.plan:
            return 0
        return sum(1 for step in self.plan.steps if step.status == StepStatus.SUCCEEDED)
