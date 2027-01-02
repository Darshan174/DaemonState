"""Chronological event analysis: async linking, check state, supersession, and span extraction."""

from __future__ import annotations

import json
import re
from collections import defaultdict, deque
from collections.abc import Iterable, Mapping
from typing import Any

from daemonstate.async_linker import AsyncResultLinker
from daemonstate.check_identity import covers_check, parse_check_command
from daemonstate.check_outcomes import verification_outcome
from daemonstate.models import SessionEvent, sha256_text
from daemonstate.safety import (
    INJECTION_RISK_LIMIT,
    has_structured_secret,
    prompt_injection_risk,
    redact_text,
)
from daemonstate.timeline import SessionTimeline, authored_request

MAX_RECENT_EVENTS = 5_000
MAX_SPAN_CHARS = 1_400

_SIGNALS = (
    ("reasoning", 5, re.compile(r"\b(because|instead|root cause|reason|trade.?off|diagnos\w*|means that)\b", re.I)),
    ("constraint", 4, re.compile(r"\b(must|never|only|do not|don't|cannot|can't|scope|boundary|reject\w*)\b", re.I)),
    ("failure", 4, re.compile(r"\b(fail\w*|error|blocked|broken|bug|wrong|regress\w*|timed out|timeout|missing|still)\b", re.I)),
    ("outcome", 3, re.compile(r"\b(pass(?:ed)?|verif\w*|confirm\w*|work(?:s|ed|ing)|succeed\w*|fixed|completed)\b", re.I)),
    ("decision", 3, re.compile(r"\b(decid\w*|chose|chosen|replace\w*|remov\w*|keep|preserv\w*|changed|repair\w*|avoid)\b", re.I)),
)
_OBS_CMD = re.compile(
    r"\b(pytest|vitest|jest|ruff|tsc|cargo|go test|swift test|npm .*build|git (?:branch|status|diff))\b",
    re.I,
)
_CODE_LINE = re.compile(r"^\s*(?:\d+[:\t]|[+\-@]|def |class |import |from |const |let |return |[{}])")
_CONTROL_BLOCK = re.compile(
    r"<(system-reminder|environment_context|INSTRUCTIONS|permissions instructions)\b[^>]*>[\s\S]*?</\1>",
    re.I,
)
_COMPACTION = "This session is being continued from a previous conversation that ran out of context."


def _extract_fields(event: SessionEvent):
    text = event.content or ""
    if event.role in {"system", "developer"} or text.lstrip().startswith(_COMPACTION):
        return
    if event.event_type == "user_request" and event.role == "user":
        clean = authored_request(event)
        if clean:
            offset = text.find(clean)
            if offset >= 0:
                yield "content", clean, offset
        return
    if event.event_type == "assistant_update" and event.role == "assistant":
        yield "content", text, 0
        return
    if event.event_type not in {"tool_result", "command_result"}:
        return
    try:
        decoded = json.loads(text)
    except (ValueError, TypeError, RecursionError):
        decoded = None
    if isinstance(decoded, (dict, list)):
        found = False

        def visit(value: Any, path: list[Any], depth: int = 0):
            if depth > 8:
                return
            if isinstance(value, dict):
                for key, item in value.items():
                    loc = [*path, key]
                    if isinstance(item, str) and key in {
                        "text", "output", "stdout", "stderr", "completed", "result", "message"
                    }:
                        yield "content.json:" + json.dumps(loc, separators=(",", ":")), item, 0
                    elif isinstance(item, (dict, list)):
                        yield from visit(item, loc, depth + 1)
            elif isinstance(value, list):
                for idx, item in enumerate(value):
                    yield from visit(item, [*path, idx], depth + 1)

        for field in visit(decoded, []):
            found = True
            yield field
        if found:
            return
    start = 0
    for ctrl in _CONTROL_BLOCK.finditer(text):
        yield "content", text[start : ctrl.start()], start
        start = ctrl.end()
    yield "content", text[start:], start


def _windows(text: str):
    start = 0
    while start < len(text):
        while start < len(text) and text[start].isspace():
            start += 1
        if start == len(text):
            break
        end = min(start + MAX_SPAN_CHARS, len(text))
        if end < len(text):
            for sep in ("\n\n", "\n", " "):
                split = text.rfind(sep, start + 100, end)
                if split >= 0:
                    end = split
                    break
        while end > start and text[end - 1].isspace():
            end -= 1
        yield start, end, text[start:end]
        start = end


def _signal(text: str, event: SessionEvent, command: str) -> tuple[str, int]:
    hits = [(kind, weight) for kind, weight, pat in _SIGNALS if pat.search(text)]
    score = sum(weight for _, weight in hits)
    if event.role == "user":
        return "user", score + 4
    if event.event_type in {"command_result", "tool_result"}:
        lines = text.splitlines()
        code_lines = sum(bool(_CODE_LINE.match(ln)) for ln in lines)
        if code_lines > max(2, len(lines) // 3):
            score -= 9
        if _OBS_CMD.search(command):
            score += 5
        if command and len(text) <= MAX_SPAN_CHARS and code_lines <= 2:
            score = max(score, 5)
        return "tool", score - 2
    kind = next((k for k, _ in hits if k in {"reasoning", "failure"}), "discussion")
    return kind, max(score, 3 if len(text) >= 80 else 0)


def _command_record(event: SessionEvent, payload: Mapping[str, Any]) -> dict[str, Any] | None:
    command = redact_text(payload.get("command")).strip()
    if event.event_type not in {"command_result", "tool_result"} or event.role in {"system", "developer"} or not command:
        return None
    identity = parse_check_command(command, redact_text(payload.get("cwd") or payload.get("workdir")))
    status, exit_code = verification_outcome(
        payload,
        str(payload.get("async_result_output") or event.content or ""),
        family=identity.family,
        piped=identity.piped,
    )
    return {
        "command_key": identity.key,
        "command": command,
        "normalized_command": identity.command,
        "display_command": identity.display,
        "cwd": identity.cwd,
        "check_family": identity.family,
        "piped": identity.piped,
        "status": status,
        "exit_code": exit_code,
        "source_event_id": event.event_id,
        "source_event_sha256": event.content_sha256,
        "source_sequence_number": event.sequence_number,
        "occurred_at": event.occurred_at,
        "verification_check": identity.verification,
        **({"async_link_status": payload["async_link_status"]} if payload.get("async_link_status") else {}),
        **({"async_link": payload["async_link"]} if payload.get("async_link") else {}),
    }


def analyze_events(events: Iterable[SessionEvent], *, boundary_sequence: int | None = None) -> dict[str, Any]:
    """Single chronological pass over capture-bounded events; zero LLM calls."""
    ordered = sorted(
        (e for e in events if boundary_sequence is None or e.sequence_number <= boundary_sequence),
        key=lambda e: (e.sequence_number, e.event_id),
    )
    linker = AsyncResultLinker()
    timeline = SessionTimeline()
    recent: deque[tuple[SessionEvent, dict[str, Any], dict[str, Any] | None]] = deque(maxlen=MAX_RECENT_EVENTS)
    command_runs: dict[str, list[dict[str, Any]]] = defaultdict(list)
    eligible = sensitive = injections = unattributed = 0

    for event in ordered:
        payload = linker.observe(event)
        req = authored_request(event)
        if req:
            timeline.request(event, req)
        elif event.event_type == "assistant_update" and event.role == "assistant":
            text = event.content or ""
            if redact_text(text) == text and prompt_injection_risk(text) < INJECTION_RISK_LIMIT:
                timeline.assistant(event, text)
        record = _command_record(event, payload)
        payload.pop("async_result_output", None)
        if record is not None:
            command_runs[record["command_key"]].append(record)
            timeline.check(event, record)
        elif (
            event.event_type == "command_result"
            and event.role not in {"system", "developer"}
            and payload.get("async_link_status") != "already_complete"
        ):
            unattributed += 1
        if event.event_type not in {"command_call", "tool_call"}:
            eligible += 1
            recent.append((event, payload, record))

    spans: list[dict[str, Any]] = []
    for event, payload, record in reversed(recent):
        command = redact_text(payload.get("command"))
        is_tool = event.event_type in {"tool_result", "command_result"}
        if is_tool and has_structured_secret(event.content or ""):
            sensitive += 1
            continue
        fields = list(_extract_fields(event))
        if is_tool and prompt_injection_risk("\n".join(t for _, t, _ in fields)) >= INJECTION_RISK_LIMIT:
            injections += 1
            continue
        for field_idx, (field, text, offset) in enumerate(fields):
            if redact_text(text) != text:
                sensitive += 1
                continue
            if is_tool and prompt_injection_risk(text) >= INJECTION_RISK_LIMIT:
                injections += 1
                continue
            for start, end, excerpt in _windows(text):
                kind, score = _signal(excerpt, event, command)
                if score < 3 or (len(excerpt) < 12 and not command):
                    continue
                if is_tool and prompt_injection_risk(excerpt) >= INJECTION_RISK_LIMIT:
                    injections += 1
                    continue
                digest = sha256_text(excerpt)
                spans.append({
                    "id": f"ev:{event.event_id}:{field_idx}:{offset + start}:{digest[:12]}",
                    "kind": kind,
                    "score": score,
                    "statement": excerpt,
                    "source_event_id": event.event_id,
                    "source_event_sha256": event.content_sha256,
                    "excerpt_sha256": digest,
                    "source_sequence_number": event.sequence_number,
                    "source_role": event.role,
                    "event_type": event.event_type,
                    "occurred_at": event.occurred_at,
                    "field": field,
                    "field_index": field_idx,
                    "start_char": offset + start,
                    "end_char": offset + end,
                    "command": command,
                    **({"command_key": record["command_key"], "command_status": record["status"]} if record else {}),
                    **({"async_link": record["async_link"]} if record and record.get("async_link") else {}),
                })

    latest_checks: list[dict[str, Any]] = []
    latest_by_key: dict[str, dict[str, Any]] = {}
    for key, runs in command_runs.items():
        runs.sort(key=lambda r: (r["source_sequence_number"], r["source_event_id"]), reverse=True)
        latest = dict(runs[0])
        latest["capture_state"] = "latest_at_capture"
        latest["superseded_event_ids"] = [r["source_event_id"] for r in runs[1:]]
        latest["pinned"] = bool(latest["verification_check"])
        latest_by_key[key] = latest
        latest_checks.append(latest)

    passing_pytest = sorted(
        (
            (run, parse_check_command(run["normalized_command"], run["cwd"]))
            for runs in command_runs.values()
            for run in runs
            if run["verification_check"] and run["status"] == "passed" and run["check_family"] == "pytest"
        ),
        key=lambda pair: (pair[0]["source_sequence_number"], pair[0]["source_event_id"]),
        reverse=True,
    )
    for latest in latest_checks:
        if not latest["verification_check"] or latest["status"] != "failed" or latest["check_family"] != "pytest":
            continue
        ident = parse_check_command(latest["normalized_command"], latest["cwd"])
        covering = next(
            (
                run
                for run, later_id in passing_pytest
                if run["source_sequence_number"] > latest["source_sequence_number"]
                and covers_check(later_id, ident)
            ),
            None,
        )
        if covering is not None:
            latest.update(capture_state="superseded", pinned=False, coverage_result=dict(covering))

    for span in spans:
        latest = latest_by_key.get(span.get("command_key", ""))
        if latest is not None:
            eff = latest.get("coverage_result") or latest
            span["command_state"] = (
                "latest_at_capture" if span["source_event_id"] == eff["source_event_id"] else "superseded"
            )
            span["latest_result_status"] = eff["status"]
            span["latest_result_event_id"] = eff["source_event_id"]

    limitations: list[str] = []
    if eligible > MAX_RECENT_EVENTS:
        limitations.append(
            f"Excerpt selection used newest {MAX_RECENT_EVENTS} events; timeline and check linking scanned all {len(ordered)} events."
        )
    if sensitive:
        limitations.append(f"{sensitive} source field(s) matching secret-redaction rules were omitted.")
    if injections:
        limitations.append(f"{injections} tool-output excerpt(s) containing prompt-injection signals were omitted.")
    if unattributed:
        limitations.append(f"{unattributed} command result(s) had no command identity.")

    return {
        "scanned_events": len(ordered),
        "reviewed_events": min(eligible, MAX_RECENT_EVENTS),
        "async_linked": linker.linked_results,
        "async_unlinked": linker.unlinked_results,
        "async_ambiguous": linker.ambiguous_origins,
        "async_ignored_completed": linker.ignored_completed_polls,
        "secrets_blocked": sensitive,
        "injections_blocked": injections,
        "latest_checks": sorted(latest_checks, key=lambda r: (r["source_sequence_number"], r["source_event_id"])),
        "timeline": timeline.to_dict(),
        "spans": spans,
        "limitations": limitations,
    }
