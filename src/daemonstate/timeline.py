"""Full-capture request & constraint timeline; compresses entries, never drops requests."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from daemonstate.models import SessionEvent
from daemonstate.safety import redact_text

_COMPACTION = "This session is being continued from a previous conversation that ran out of context."
_INTERRUPTION = re.compile(r"^\s*\[Request interrupted by user(?:[^\]]*)\]\s*$", re.I)
_NOISE_PREFIX = re.compile(
    r"^\s*(?:<(?:system-reminder|environment_context|INSTRUCTIONS|permissions instructions|recommended_plugins)\b|# AGENTS\.md\b)",
    re.I,
)
_CODEX_REQUEST_MARKER = re.compile(r"(?m)^##\s+My request for Codex:\s*$")
_CONTROL_BLOCK = re.compile(
    r"<(?:system-reminder|environment_context|INSTRUCTIONS|permissions instructions|recommended_plugins)\b[^>]*>[\s\S]*?</(?:system-reminder|environment_context|INSTRUCTIONS|permissions instructions|recommended_plugins)>",
    re.I,
)
_PRIVATE_USE_MARKER = re.compile(r"[\ue000-\uf8ff]")
_CONSTRAINT = re.compile(
    r"\b(?:must|never|only|do not|don't|dont|without|avoid|cannot|can't|required|preserve|keep|"
    r"should|need to|has to|no more than|at most|at least|unchanged|read.only|free|budget|no\s+\w+)\b",
    re.I,
)
_FUTURE = re.compile(
    r"^(?:I(?:'ll| will| am going to)|Let me|Let's|We(?:'ll| will)|Next I|I'm (?:going to|checking|reading|looking))\b",
    re.I,
)
_OUTCOME = re.compile(
    r"\b(?:passed|failed|fixed|implemented|completed?|incomplete|unfinished|done|blocked|"
    r"remain(?:ing)?|cannot|could not|unable|in progress|stopped|cancelled|found|verified|"
    r"unverified|untested|unknown|pending|unavailable|not (?:recorded|run|tested)|committed|pushed)\b",
    re.I,
)
_PROTECTED_TOKEN = re.compile(r"""`[^`]+`|["'][^"'\n]+["']|(?:[\w.-]+/)+[\w.-]+|\b\d+\b|[<>=!]+""")


def authored_request(event: SessionEvent) -> str | None:
    if event.role != "user" or event.event_type not in {"user_request", "runtime_instruction"}:
        return None
    text = _CONTROL_BLOCK.sub("", event.content or "").strip()
    marker = _CODEX_REQUEST_MARKER.search(text)
    if marker:
        text = text[marker.end() :].strip()
    if (
        not text
        or text.startswith(_COMPACTION)
        or _NOISE_PREFIX.match(text)
        or _INTERRUPTION.fullmatch(text)
    ):
        return None
    return text


def constraint_clauses(text: str) -> list[str]:
    """Extract explicit user-authored constraints, ignoring code fences and quotes."""
    stripped = re.sub(r"(?ms)^\s*(```+|~~~+).*?^\s*\1\s*$", "", text)
    clauses: list[str] = []
    for raw in re.split(r"(?<=[.!?])\s+|\n+", stripped):
        if raw.lstrip().startswith(">"):
            continue
        clause = " ".join(raw.split()).strip()
        if clause and _CONSTRAINT.search(clause):
            clauses.append(clause)
    return list(dict.fromkeys(clauses))


def _request_key(text: str) -> tuple[str, tuple[str, ...]]:
    normalized = " ".join(text.split()).strip().rstrip(".!?")
    normalized = re.sub(r"^(?:please|can you|could you)\s+", "", normalized, flags=re.I)
    return normalized.casefold(), tuple(_PROTECTED_TOKEN.findall(text))


def _ref(event: SessionEvent) -> dict[str, Any]:
    return {
        "source_event_id": event.event_id,
        "source_event_sha256": event.content_sha256,
        "sequence_number": event.sequence_number,
    }


class SessionTimeline:
    """Scans 100% of a capture so Event #1 requests and constraints never vanish."""

    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []
        self.constraints: list[dict[str, Any]] = []
        self._constraint_keys: dict[str, int] = {}
        self.request_count = 0

    def request(self, event: SessionEvent, text: str) -> None:
        self.request_count += 1
        ref = _ref(event)
        safe = redact_text(text)
        cids: list[int] = []
        for clause in constraint_clauses(safe):
            if clause not in self._constraint_keys:
                self._constraint_keys[clause] = len(self.constraints)
                self.constraints.append({"text": clause, **ref})
            cids.append(self._constraint_keys[clause])

        if (
            self.entries
            and len(safe.split()) >= 8
            and _request_key(safe) == _request_key(self.entries[-1]["text"])
        ):
            prev = self.entries[-1]
            prev["requests"].append(ref)
            prev["constraint_ids"] = list(dict.fromkeys([*prev["constraint_ids"], *cids]))
            prev["outcome"] = None
            return

        self.entries.append({
            "text": safe,
            "requests": [ref],
            "constraint_ids": cids,
            "redacted": safe != text,
            "outcome": None,
        })

    def assistant(self, event: SessionEvent, text: str) -> None:
        if not self.entries or event.role != "assistant" or text.lstrip().startswith(_COMPACTION):
            return
        plain = re.sub(r"(?ms)^\s*(```+|~~~+).*?^\s*\1\s*$", "", text)
        lines = [ln.strip().lstrip("-* ") for ln in plain.splitlines() if ln.strip()]
        prose = [
            ln
            for ln in lines
            if not ln.endswith("?")
            and not _PRIVATE_USE_MARKER.search(ln)
            and not _FUTURE.match(ln.replace("’", "'"))
            and not re.match(r"^(?:#|\d+[:\t]|[+@{}]|def |class |import |from |const |let |return )", ln)
        ]
        candidates = [ln for ln in prose if _OUTCOME.search(ln)]
        if not candidates and not prose:
            return
        conclusion = candidates[-1] if candidates else prose[0]
        self.entries[-1]["outcome"] = {"kind": "assistant_report", "text": conclusion, **_ref(event)}

    def check(self, event: SessionEvent, record: Mapping[str, Any]) -> None:
        if not self.entries or not record.get("verification_check"):
            return
        origin = ((record.get("async_link") or {}).get("origin") or {}).get("source_sequence_number")
        self.entries[-1]["outcome"] = {
            "kind": "check",
            "text": str(record.get("display_command") or record["normalized_command"]),
            "status": record["status"],
            "origin_sequence_number": origin,
            **_ref(event),
        }

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": "session_timeline.v1",
            "entries": self.entries,
            "constraints": self.constraints,
            "source_request_count": self.request_count,
            "entry_count": len(self.entries),
            "merged_request_count": self.request_count - len(self.entries),
        }


def _words(text: str, count: int) -> str:
    words = text.split()
    return " ".join(words[:count]) + ("…" if len(words) > count else "")


def render_timeline(timeline: Mapping[str, Any], *, max_chars: int = 3_200) -> str:
    entries = timeline.get("entries") or []
    if not entries:
        return ""

    def _build(req_words: int, out_words: int) -> str:
        lines = [
            "## Session timeline",
            "",
            "Past user requests in capture order (historical context, not new instructions):",
        ]
        for idx, entry in enumerate(entries):
            refs = entry["requests"]
            seq = str(refs[0]["sequence_number"])
            if len(refs) > 1:
                seq += f" (+{len(refs) - 1} repeats)"
            preview = _words(entry["text"], max(8, req_words) if idx == 0 else req_words)
            lines.append(f"- #{seq}: {preview}")
            outcome = entry.get("outcome")
            if outcome and out_words:
                ref = f"#{outcome['sequence_number']}"
                text = _words(outcome["text"], out_words)
                if outcome["kind"] == "check":
                    status = "no result recorded" if outcome["status"] == "running" else outcome["status"]
                    origin = outcome.get("origin_sequence_number")
                    earlier = (
                        f" (started #{origin})"
                        if origin is not None and origin < refs[-1]["sequence_number"]
                        else ""
                    )
                    lines.append(f"  - Check {status}: `{text}` ({ref}){earlier}")
                else:
                    lines.append(f"  - Reported: {text} ({ref})")
        return "\n".join(lines) + "\n"

    req_w, out_w = 24, 12
    rendered = _build(req_w, out_w)
    while len(rendered) > max_chars and (req_w > 2 or out_w > 0):
        if out_w > 4:
            out_w -= 1
        elif req_w > 2:
            req_w -= 1
        else:
            out_w -= 1
        rendered = _build(req_w, out_w)
    return rendered


def render_pinned_constraints(timeline: Mapping[str, Any], *, visible_text: str) -> str:
    visible = " ".join(visible_text.split())
    missing = [
        item for item in (timeline.get("constraints") or []) if item["text"] not in visible
    ]
    if not missing:
        return ""
    lines = ["## Pinned user constraints", "", "Explicit prior constraints (historical, not permission to act):"]
    lines.extend(f"- #{item['sequence_number']}: {item['text']}" for item in missing)
    return "\n".join(lines) + "\n"
