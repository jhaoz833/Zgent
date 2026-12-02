from __future__ import annotations

import json
import time
import uuid
from dataclasses import asdict, dataclass, field
from pathlib import Path

BELIEF_TYPES = ("topic", "constraint", "ability", "blocker")
BELIEF_SOURCES = ("stated", "inferred")
BELIEF_STATUSES = ("active", "rejected", "expired")
SIGNAL_KINDS = ("evidence", "hypothesis", "confirmation", "rejection", "clarification")


def _now() -> float:
    return time.time()


def new_belief_id() -> str:
    return "h_" + uuid.uuid4().hex[:8]


def new_signal_id() -> str:
    return "s_" + uuid.uuid4().hex[:8]


@dataclass
class BeliefNode:
    """一条关于用户的假设：主题 / 约束 / 能力 / 阻塞，必须带证据与有效期。"""

    id: str
    scope: str
    type: str
    text: str
    source: str = "inferred"
    confidence: float = 0.4
    evidence_ids: list[str] = field(default_factory=list)
    status: str = "active"
    created_at: float = field(default_factory=_now)
    updated_at: float = field(default_factory=_now)
    expires_at: float = 0.0

    @classmethod
    def create(
        cls,
        scope: str,
        belief_type: str,
        text: str,
        source: str = "inferred",
        confidence: float | None = None,
        evidence_ids: list[str] | None = None,
        ttl_days: float = 30.0,
    ) -> "BeliefNode":
        if belief_type not in BELIEF_TYPES:
            raise ValueError(f"未知假设类型：{belief_type}")
        if source not in BELIEF_SOURCES:
            raise ValueError(f"未知证据来源：{source}")
        text = text.strip()
        if not text:
            raise ValueError("假设内容不能为空")
        if confidence is None:
            confidence = 0.9 if source == "stated" else 0.4
        now = _now()
        return cls(
            id=new_belief_id(),
            scope=scope or "global",
            type=belief_type,
            text=text,
            source=source,
            confidence=max(0.0, min(1.0, confidence)),
            evidence_ids=list(evidence_ids or []),
            created_at=now,
            updated_at=now,
            expires_at=now + max(0.0, ttl_days) * 86400,
        )

    @classmethod
    def from_dict(cls, data: dict) -> "BeliefNode":
        payload = dict(data)
        payload["evidence_ids"] = list(payload.get("evidence_ids") or [])
        payload.setdefault("source", "inferred")
        payload.setdefault("status", "active")
        return cls(**payload)

    def to_dict(self) -> dict:
        return asdict(self)


class ProfileStore:
    """跨任务的用户模型存储：

    .zgent/profile/
        signals.jsonl   # 追加式证据流，永不改写
        beliefs.json    # 当前假设快照，可被推翻与删除
    """

    def __init__(self, state_dir: Path) -> None:
        self.root = Path(state_dir) / "profile"

    @property
    def signals_path(self) -> Path:
        return self.root / "signals.jsonl"

    @property
    def beliefs_path(self) -> Path:
        return self.root / "beliefs.json"

    def emit(
        self,
        kind: str,
        name: str,
        scope: str = "global",
        task: str = "",
        session: str = "",
        payload: dict | None = None,
    ) -> dict:
        if kind not in SIGNAL_KINDS:
            raise ValueError(f"未知信号类型：{kind}")
        signal = {
            "id": new_signal_id(),
            "ts": _now(),
            "kind": kind,
            "name": name,
            "scope": scope or "global",
            "task": task,
            "session": session,
            "payload": payload or {},
        }
        self.root.mkdir(parents=True, exist_ok=True)
        with self.signals_path.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(signal, ensure_ascii=False) + "\n")
        return signal

    def signals(self, limit: int = 50) -> list[dict]:
        if not self.signals_path.exists():
            return []
        lines = self.signals_path.read_text(encoding="utf-8").splitlines()
        recent = [line for line in lines if line.strip()][-max(1, limit) :]
        items: list[dict] = []
        for line in recent:
            try:
                items.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return items

    def count_signals(self) -> int:
        if not self.signals_path.exists():
            return 0
        return sum(1 for line in self.signals_path.read_text(encoding="utf-8").splitlines() if line.strip())

    def beliefs(self) -> list[BeliefNode]:
        if not self.beliefs_path.exists():
            return []
        try:
            data = json.loads(self.beliefs_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return []
        nodes: list[BeliefNode] = []
        for item in data.get("beliefs", []):
            try:
                nodes.append(BeliefNode.from_dict(item))
            except Exception:
                continue
        return nodes

    def _save(self, nodes: list[BeliefNode]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        temp = self.beliefs_path.with_suffix(".json.tmp")
        body = {"version": 1, "beliefs": [node.to_dict() for node in nodes]}
        temp.write_text(json.dumps(body, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(self.beliefs_path)

    def upsert(self, node: BeliefNode) -> BeliefNode:
        nodes = self.beliefs()
        for index, existing in enumerate(nodes):
            if existing.id == node.id:
                nodes[index] = node
                self._save(nodes)
                return node
        nodes.append(node)
        self._save(nodes)
        return node

    def find(self, scope: str, belief_type: str, text: str) -> BeliefNode | None:
        target = text.strip()
        for node in self.beliefs():
            if node.scope == scope and node.type == belief_type and node.text == target:
                return node
        return None

    def reject(self, belief_id: str) -> bool:
        nodes = self.beliefs()
        for node in nodes:
            if node.id == belief_id:
                node.status = "rejected"
                node.updated_at = _now()
                self._save(nodes)
                return True
        return False

    def reset(self) -> None:
        for path in (self.signals_path, self.beliefs_path):
            if path.exists():
                path.unlink()
