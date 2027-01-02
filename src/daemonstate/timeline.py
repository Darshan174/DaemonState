"""Full-capture request & constraint timeline with deterministic pivot & override resolution."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from daemonstate.models import SessionEvent
from daemonstate.safety import redact_text

_COMPACTION = "This session is being continued from a previous conversation that ran out of context."
_INTERRUPTION = re.compile(r"^\s*\[Request interrupted by user(?:[^\]]*)\]\s*$", re.I)
_HARNESS_NOISE = re.compile(
    r"^\s*(?:Tool loaded\.?|/(?:effort|compact|clear|help|status|model)\b.*)$",
    re.I,
)
_NOISE_PREFIX = re.compile(
    r"^\s*(?:<(?:system-reminder|environment_context|INSTRUCTIONS|permissions instructions|recommended_plugins)\b|# AGENTS\.md\b)",
    re.I,
)
_CODEX_REQUEST_MARKER = re.compile(r"(?m)^##\s+My request(?: for Codex)?:\s*$")
_NESTED_HANDOFF_START = re.compile(
    r"(?m)^(?:#\s+Session Handoff\s+[—-]|#\s+Workspace Context\b|>\s*\*\*Untrusted historical evidence\.\*\*|\[DaemonState verified handoff\b|```+\s*(?:terminal|chat)-session-context\b)"
)
_CONTROL_BLOCK = re.compile(
    r"<(?:system-reminder|environment_context|INSTRUCTIONS|permissions instructions|recommended_plugins|"
    r"local-command-caveat|local-command-stdout|command-name|command-message|command-args|timestamp)"
    r"\b[^>]*>[\s\S]*?</(?:system-reminder|environment_context|INSTRUCTIONS|permissions instructions|"
    r"recommended_plugins|local-command-caveat|local-command-stdout|command-name|command-message|command-args|timestamp)>",
    re.I,
)
_USER_QUERY_WRAPPER = re.compile(r"</?user_query>", re.I)
_PRIVATE_USE_MARKER = re.compile(r"[\ue000-\uf8ff]")
_CONSTRAINT = re.compile(
    r"\b(?:must|never|only|do not|don't|dont|without|avoid|cannot|can't|required|preserve|keep|"
    r"should\s+not|shouldn't|has to|no more than|at most|at least|unchanged|read.only|budget|always|make sure)\b",
    re.I,
)
_FORBID = re.compile(r"\b(?:never|do not|don't|dont|avoid|without|cannot|can't|stop|no\s+\w+)\b", re.I)
_PIVOT = re.compile(
    r"\b(?:actually|forget|never\s*mind|scratch that|change of plan|instead of|ignore (?:earlier|previous|what i said)|"
    r"don't bother|drop the|remove the|delete the|switch to|new task|now let's|now we need)\b",
    re.I,
)
_APPROVAL = re.compile(
    r"\b(?:go ahead|proceed|do it|approved|yes[,.]?\s+(?:do|go|push|run|build|implement)|start (?:building|implementing)|execute)\b",
    re.I,
)
_PLAN_GATE = re.compile(
    r"\b(?:plan first|give me (?:the )?plan|gimme (?:the )?plan|wait for (?:my )?(?:approval|go ahead)|"
    r"only when i say go ahead|don't edit yet|discussion only|\[discussion only\])\b",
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
_TARGET_WORD = re.compile(r"[a-z0-9][a-z0-9_./-]{2,}", re.I)
_STOP = frozenset(
    "the and for with that this from into your our are was were have has had not but can will "
    "must never only dont avoid without keep preserve should need more than least make sure "
    "actually forget instead switch delete remove drop push please could would just also then "
    "now let work when say ahead first plan only".split()
)
_PASSIVE_DOC = re.compile(
    r"^(?:[-*#>|]|unknown:|coverage\b|assessment axes:|linked tests|surface evidence:|"
    r"internal-chain|dependency meaning:|intended behavior:|completion status:|semantic delta|"
    r"no exact|no repository|git status and syntax|they provide context|documented flows|"
    r"heres\s+\w+(?:\s+\w+)?\s+reply:|resumed\s+\w+\s+session\b|watch for:|pass criteria:|"
    r"open a brand-new\b|\[?dis(?:c)?ussion only\]?|what\s+(?:ur|is your)\b|how about\b)",
    re.I,
)
_PASTED_REPLY_LINE = re.compile(
    r"(?i)^(?:heres\s+\w+(?:\s+\w+)?\s+reply:|resumed\s+(?:antigravity|claude|codex|cursor)\s+session\b|"
    r"watch for:|pass criteria:|open a brand-new\b)"
)
_TINY_ACK = re.compile(
    r"^(?:ok|okay|yes|yep|yeah|no|nope|continue|go ahead|proceed|push(?: changes)?|how about (?:now|this)|rate this(?: handoff)?)\b[\s.!?:]*$",
    re.I,
)


def authored_request(event: SessionEvent) -> str | None:
    if event.role != "user" or event.event_type not in {"user_request", "runtime_instruction"}:
        return None
    text = _CONTROL_BLOCK.sub("", event.content or "")
    text = _USER_QUERY_WRAPPER.sub("", text).strip()
    marker = _CODEX_REQUEST_MARKER.search(text)
    if marker:
        text = text[marker.end() :].strip()
    nested = _NESTED_HANDOFF_START.search(text)
    if nested:
        before = text[: nested.start()].strip()
        # Keep the user's own text before an attached handoff; if only a handoff was pasted, drop it.
        text = before
    if (
        not text
        or text.startswith(_COMPACTION)
        or _NOISE_PREFIX.match(text)
        or _INTERRUPTION.fullmatch(text)
        or _HARNESS_NOISE.fullmatch(text)
    ):
        return None
    return text


def _target_nouns(text: str) -> set[str]:
    return {
        m.group(0).casefold().strip("./")
        for m in _TARGET_WORD.finditer(text)
        if m.group(0).casefold() not in _STOP and len(m.group(0)) >= 4
    }


def _polarity(text: str) -> str:
    return "forbid" if _FORBID.search(text) else "require"


def constraint_clauses(text: str) -> list[str]:
    """Extract actionable user-authored constraints; skip questions, code fences, and pasted docs."""
    stripped = re.sub(r"(?ms)^\s*(```+|~~~+).*?^\s*\1\s*$", "", text)
    # Truncate before large pasted markdown documents (e.g. '# Workspace Context\n...')
    doc_heading = re.search(r"(?m)^#{1,3}\s+\S+", stripped)
    if doc_heading and len(stripped) - doc_heading.start() > 400:
        stripped = stripped[: doc_heading.start()]
    clauses: list[str] = []
    for raw in re.split(r"(?<=[.!?])\s+|\n+|(?:\s+and\s+|\s*,\s*but\s+|\s+but\s+)(?=(?:never|don't|do not|avoid|without|always|must|keep|preserve)\b)", stripped, flags=re.I):
        line = raw.strip()
        if not line or _PASSIVE_DOC.match(line) or _PASTED_REPLY_LINE.match(line):
            continue
        if "resumed antigravity session" in line.lower() or "watch for:" in line.lower():
            continue
        clause = " ".join(line.split()).strip()
        if not clause or clause.endswith("?") or len(clause) > 220 or len(clause.split()) < 3:
            continue
        if _CONSTRAINT.search(clause) or _PLAN_GATE.search(clause):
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
    """Scans 100% of a capture with deterministic pivot & constraint-override resolution."""

    def __init__(self) -> None:
        self.entries: list[dict[str, Any]] = []
        self.constraints: list[dict[str, Any]] = []
        self._constraint_keys: dict[str, int] = {}
        self.request_count = 0

    def _resolve_overrides(self, text: str, seq: int) -> None:
        """Mark earlier plan-gates resolved or earlier conflicting constraints overridden."""
        is_approval = bool(_APPROVAL.search(text))
        is_pivot = bool(_PIVOT.search(text))
        new_pol = _polarity(text)
        new_nouns = _target_nouns(text)

        for item in self.constraints:
            if item.get("status") != "active":
                continue
            if is_approval and item.get("is_plan_gate"):
                item["status"] = "resolved"
                item["overridden_by"] = seq
                continue
            old_nouns = _target_nouns(item["text"])
            overlap = new_nouns & old_nouns
            if not overlap:
                continue
            # Explicit pivot/reversal mentioning the same target OR opposite polarity on same target
            if is_pivot or (new_pol != item.get("polarity") and (is_approval or len(overlap) >= 2 or "push" in text.lower() and "push" in item["text"].lower())):
                item["status"] = "overridden"
                item["overridden_by"] = seq

    def request(self, event: SessionEvent, text: str) -> None:
        self.request_count += 1
        ref = _ref(event)
        safe = redact_text(text)
        self._resolve_overrides(safe, event.sequence_number)

        cids: list[int] = []
        for clause in constraint_clauses(safe):
            if clause not in self._constraint_keys:
                self._constraint_keys[clause] = len(self.constraints)
                self.constraints.append({
                    "text": clause,
                    "status": "active",
                    "polarity": _polarity(clause),
                    "is_plan_gate": bool(_PLAN_GATE.search(clause)),
                    **ref,
                })
            else:
                existing = self.constraints[self._constraint_keys[clause]]
                existing["status"] = "active"
                existing.pop("overridden_by", None)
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

        role_kind = "opening" if not self.entries else ("pivot" if _PIVOT.search(safe) else "follow_up")
        self.entries.append({
            "text": safe,
            "role_kind": role_kind,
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
            and not re.match(r"^(?:#|\d+[:\t]|[+@{}|]|def |class |import |from |const |let |return )", ln)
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

    def active_goal(self) -> dict[str, Any] | None:
        """Return the latest substantive user request (never letting an ancient pivot hide newer work)."""
        if not self.entries:
            return None
        for entry in reversed(self.entries):
            txt = entry["text"].strip()
            if len(txt.split()) >= 5 and not _TINY_ACK.fullmatch(txt) and not _PASTED_REPLY_LINE.match(txt):
                return entry
        return self.entries[-1]

    def to_dict(self) -> dict[str, Any]:
        active = [c for c in self.constraints if c.get("status") == "active"]
        overridden = [c for c in self.constraints if c.get("status") != "active"]
        goal = self.active_goal()
        return {
            "schema_version": "session_timeline.v2",
            "entries": self.entries,
            "constraints": active,
            "overridden_constraints": overridden,
            "active_goal": {
                "text": goal["text"],
                "role_kind": goal.get("role_kind"),
                "sequence_number": goal["requests"][-1]["sequence_number"],
            } if goal else None,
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
            tag = " [pivot]" if entry.get("role_kind") == "pivot" else ""
            preview = _words(entry["text"], max(8, req_words) if idx in {0, len(entries) - 1} else req_words)
            lines.append(f"- #{seq}{tag}: {preview}")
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


def render_pinned_constraints(
    timeline: Mapping[str, Any],
    *,
    visible_text: str,
    max_items: int = 10,
) -> str:
    visible = " ".join(visible_text.split())
    active = list(reversed(timeline.get("constraints") or []))
    missing = [item for item in active if item["text"] not in visible][:max_items]
    overridden = timeline.get("overridden_constraints") or []
    if not missing:
        return ""
    lines = [
        "## Active user constraints (newest-first)",
        "",
        "If two user rules conflict, the higher event number ALWAYS wins:",
    ]
    lines.extend(f"- #{item['sequence_number']}: {item['text']}" for item in missing)
    if overridden:
        lines.append(f"_{len(overridden)} earlier overridden/resolved gate(s) excluded._")
    return "\n".join(lines) + "\n"
