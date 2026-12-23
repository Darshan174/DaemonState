"""Deterministic request history; compress entries, never select away requests."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from app.models import SessionEvent
from app.services.checkpoints import _redacted_historical_text
from app.services.session_summary import extract_user_authored_request, is_session_instruction_noise


_COMPACTION = "This session is being continued from a previous conversation that ran out of context."
_INTERRUPTION = re.compile(r"^\s*\[Request interrupted by user(?:[^\]]*)\]\s*$", re.I)
_CONSTRAINT = re.compile(
    r"\b(?:must|never|only|do not|don't|dont|without|avoid|cannot|can't|required|preserve|keep|"
    r"should|need to|has to|no more than|at most|at least|unchanged|read.only|free|budget|no\s+\w+)\b", re.I,
)
_FUTURE = re.compile(r"^(?:I(?:'ll| will| am going to)|Let me|Let's|We(?:'ll| will)|Next I|I'm (?:going to|checking|reading|looking))\b", re.I)
_OUTCOME = re.compile(r"\b(?:passed|failed|fixed|implemented|completed?|incomplete|unfinished|done|blocked|remain(?:ing)?|cannot|could not|unable|in progress|stopped|cancelled|found|verified|unverified|untested|unknown|pending|unavailable|not (?:recorded|run|tested)|committed|pushed)\b", re.I)
_PROTECTED_TOKEN = re.compile(r'''`[^`]+`|["'][^"'\n]+["']|(?:[\w.-]+/)+[\w.-]+|\b\d+\b|[<>=!]+''')


def authored_request(event: SessionEvent) -> str | None:
    if event.role != "user" or event.event_type not in {"user_request", "runtime_instruction"}:
        return None
    text = extract_user_authored_request(event.content) or ""
    if not text or text.lstrip().startswith(_COMPACTION) or is_session_instruction_noise(text) or _INTERRUPTION.fullmatch(text):
        return None
    return text.strip()


def constraint_clauses(text: str) -> list[str]:
    """Preserve explicit constraint wording, including clauses beyond a preview.

    These are historical user quotes, not newly granted instructions. Code
    fences and quoted source blocks are not treated as user-authored constraints.
    """
    text = re.sub(r"(?ms)^\s*(```+|~~~+).*?^\s*\1\s*$", "", text)
    clauses = []
    for raw in re.split(r"(?<=[.!?])\s+|\n+", text):
        if raw.lstrip().startswith(">"):
            continue
        clause = " ".join(raw.split()).strip()
        if clause and _CONSTRAINT.search(clause):
            clauses.append(clause)
    return list(dict.fromkeys(clauses))


def _request_key(text: str):
    # Adjacent re-pastes differing in casing, whitespace, terminal punctuation
    # or a polite preamble can merge. Changed paths, numbers, operators and
    # substantive words (including negation) must remain separate requests.
    normalized = " ".join(text.split()).strip().rstrip(".!?")
    normalized = re.sub(r"^(?:please|can you|could you)\s+", "", normalized, flags=re.I)
    return normalized.casefold(), tuple(_PROTECTED_TOKEN.findall(text))


def _ref(event: SessionEvent) -> dict[str, Any]:
    return {"source_event_id": str(event.id), "source_document_id": str(event.source_document_id),
            "source_event_sha256": event.content_sha256, "sequence_number": event.sequence_number}


class SessionTimeline:
    def __init__(self):
        self.entries: list[dict[str, Any]] = []
        self.constraints: list[dict[str, Any]] = []
        self.constraint_keys: dict[str, int] = {}
        self.request_count = 0

    def request(self, event: SessionEvent, text: str) -> None:
        self.request_count += 1
        reference = _ref(event)
        # Redaction occurs before any full request text enters public metadata.
        safe = _redacted_historical_text(text)
        constraint_ids = []
        for clause in constraint_clauses(safe):
            if clause not in self.constraint_keys:
                self.constraint_keys[clause] = len(self.constraints)
                self.constraints.append({"text": clause, **reference})
            constraint_ids.append(self.constraint_keys[clause])
        if self.entries and len(safe.split()) >= 8 and _request_key(safe) == _request_key(self.entries[-1]["text"]):
            previous = self.entries[-1]
            previous["requests"].append(reference)
            previous["constraint_ids"] = list(dict.fromkeys([*previous["constraint_ids"], *constraint_ids]))
            # A repeated request starts a new interval. Its eventual result must
            # not inherit an earlier conclusion if the retry was interrupted.
            previous["outcome"] = None
            return
        self.entries.append({"text": safe, "requests": [reference], "constraint_ids": constraint_ids,
                             "redacted": safe != text, "outcome": None})

    def assistant(self, event: SessionEvent, text: str) -> None:
        if not self.entries or event.role != "assistant" or text.lstrip().startswith(_COMPACTION):
            return
        plain = re.sub(r"(?ms)^\s*(```+|~~~+).*?^\s*\1\s*$", "", text)
        lines = [line.strip().lstrip("-* ") for line in plain.splitlines() if line.strip()]
        prose = [line for line in lines if not line.endswith("?") and not _FUTURE.match(line.replace("’", "'"))
                 and not re.match(r"^(?:#|\d+[:\t]|[+@{}]|def |class |import |from |const |let |return )", line)]
        candidates = [line for line in prose if _OUTCOME.search(line)]
        if not candidates and not prose:
            return
        conclusion = candidates[-1] if candidates else prose[0]
        self.entries[-1]["outcome"] = {"kind": "assistant_report", "text": conclusion, **_ref(event)}

    def check(self, event: SessionEvent, record: Mapping[str, Any]) -> None:
        if not self.entries or not record.get("verification_check"):
            return
        origin = ((record.get("async_link") or {}).get("origin") or {}).get("source_sequence_number")
        self.entries[-1]["outcome"] = {
            "kind": "check", "text": str(record.get("display_command") or record["normalized_command"]),
            "status": record["status"], "origin_sequence_number": origin, **_ref(event),
        }

    def context(self) -> dict[str, Any]:
        return {"schema_version": "session_timeline.v1", "entries": self.entries, "constraints": self.constraints,
                "source_request_count": self.request_count, "entry_count": len(self.entries),
                "merged_request_count": self.request_count - len(self.entries)}


def _words(text: str, count: int) -> str:
    words = text.split()
    return " ".join(words[:count]) + ("…" if len(words) > count else "")


def render_user_constraints(context: Mapping[str, Any], *, visible_text: str) -> str:
    """Retain complete constraint wording outside compressed request previews."""
    visible = " ".join(visible_text.split())
    missing = [item for item in (context.get("timeline") or {}).get("constraints") or []
               if item["text"] not in visible]
    if not missing:
        return ""
    lines = ["## Historical user constraints", "", "Prior user wording, not permission to act:"]
    lines.extend(f"- #{item['sequence_number']}: {item['text']}" for item in missing)
    return "\n".join(lines) + "\n"


def session_timeline_view(context: Mapping[str, Any], token_budget: int | None = None) -> dict[str, Any]:
    timeline = context.get("timeline") or {}
    entries = timeline.get("entries") or []
    budget = int(token_budget or context.get("token_budget") or 4_000)
    target_chars = (budget // 4) * 4
    if not entries:
        return {"content": "", "estimated_tokens": 0, "target_tokens": target_chars // 4,
                "entry_count": 0, "constraint_count": 0, "within_target": True}
    constraints = timeline.get("constraints") or []

    def render(request_words, outcome_words):
        lines = ["## Session timeline", "", "Past user requests in order; outcomes are reports or captured checks, not current instructions."]
        for entry_index, entry in enumerate(entries):
            references = entry["requests"]
            sequence = str(references[0]["sequence_number"])
            if len(references) > 1:
                sequence += f" (+{len(references) - 1} repeats)"
            preview = _words(entry["text"], max(8, request_words) if entry_index == 0 else request_words)
            lines.append(f"- #{sequence}: {preview}")
            outcome = entry.get("outcome")
            if outcome and outcome_words:
                ref = f"#{outcome['sequence_number']}"
                text = _words(outcome["text"], outcome_words)
                if outcome["kind"] == "check":
                    status = "no result recorded" if outcome["status"] == "running" else outcome["status"]
                    origin = outcome.get("origin_sequence_number")
                    earlier = f" (started #{origin})" if origin is not None and origin < references[-1]["sequence_number"] else ""
                    lines.append(f"  - Check {status}: {text} ({ref}){earlier}")
                else:
                    lines.append(f"  - Reported: {text} ({ref})")
        return "\n".join(lines) + "\n"

    request_words, outcome_words = 25, 12
    content = render(request_words, outcome_words)
    while len(content.rstrip()) + 2 > target_chars and (request_words > 1 or outcome_words > 0):
        if outcome_words > 4:
            outcome_words -= 1
        elif request_words > 1:
            request_words -= 1
        else:
            outcome_words -= 1
        content = render(request_words, outcome_words)
    chars = len(content.rstrip()) + 2
    return {
        "content": content, "estimated_tokens": (chars + 3) // 4, "target_tokens": target_chars // 4,
        "entry_count": len(entries), "constraint_count": len(constraints),
        "request_preview_words": request_words, "outcome_preview_words": outcome_words,
        "within_target": chars <= target_chars, "all_requests_indexed": True,
        "all_constraints_indexed": True,
    }
