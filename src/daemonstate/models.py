"""Pure data models for DaemonState v2."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class SessionEvent:
    """Single normalized event from any coding-agent transcript."""

    event_id: str
    sequence_number: int
    event_type: str  # user_request, runtime_instruction, assistant_update, command_call, command_result, tool_call, tool_result, compaction_boundary
    role: str  # user, assistant, tool, system, developer
    content: str = ""
    occurred_at: str | None = None
    payload: dict[str, Any] = field(default_factory=dict)
    content_sha256: str = ""

    def __post_init__(self) -> None:
        if not self.content_sha256:
            object.__setattr__(self, "content_sha256", sha256_text(self.content or ""))


@dataclass(frozen=True)
class SessionTranscript:
    """Normalized local coding-agent session ready for deterministic compilation."""

    provider: str  # claude, codex, opencode
    session_id: str
    cwd: str | None
    events: tuple[SessionEvent, ...]
    source_path: str | None = None
    branch: str | None = None
    model: str | None = None
    updated_at: str | None = None
    title: str | None = None

    @property
    def boundary_sequence(self) -> int:
        return max((e.sequence_number for e in self.events), default=0)


@dataclass(frozen=True)
class HandoffPack:
    """Compiled, budget-enforced handoff artifact with verifiable provenance."""

    schema_version: str
    provider: str
    session_id: str
    boundary_sequence: int
    token_budget: int
    estimated_tokens: int
    markdown: str
    markdown_sha256: str
    latency_ms: float
    latest_checks: list[dict[str, Any]]
    timeline: dict[str, Any]
    spans: list[dict[str, Any]]
    repo_map: dict[str, Any] | None
    stats: dict[str, Any]
    limitations: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "provider": self.provider,
            "session_id": self.session_id,
            "boundary_sequence": self.boundary_sequence,
            "token_budget": self.token_budget,
            "estimated_tokens": self.estimated_tokens,
            "markdown_sha256": self.markdown_sha256,
            "latency_ms": self.latency_ms,
            "latest_checks": self.latest_checks,
            "timeline": self.timeline,
            "spans": self.spans,
            "repo_map": self.repo_map,
            "stats": self.stats,
            "limitations": self.limitations,
            "markdown": self.markdown,
        }
