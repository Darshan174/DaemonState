"""Chronological event analysis: async linking, check state, supersession, staleness, and spans."""

from __future__ import annotations

import json
import re
from collections import defaultdict, deque
from collections.abc import Iterable, Mapping
from typing import Any

from daemonstate.async_linker import AsyncResultLinker
from daemonstate.check_identity import covers_check, parse_check_command
from daemonstate.check_outcomes import extract_chained_checks, verification_outcome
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
MAX_TOOL_FIELD_SCAN = 16_000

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
_PR_REF = re.compile(r"(?:/pull/(\d+)|PR\s*#(\d+))", re.I)
_COMPACTION = "This session is being continued from a previous conversation that ran out of context."
_NESTED_HANDOFF_MARKERS = (
    "# Session Handoff —", "# Session Handoff -", "> **Untrusted historical evidence.**",
    "[DaemonState verified handoff", "## Retrieved session evidence",
    "terminal-session-context", "chat-session-context",
)


_FUTURE_PREAMBLE = re.compile(r"^(?:I(?:'ll| will| am going to)|Let me|Let's|I'm (?:going to|checking|reading|looking))\b", re.I)


def _is_nested_handoff_blob(text: str) -> bool:
    return bool(text) and any(m in text for m in _NESTED_HANDOFF_MARKERS)
_GIT_COMMIT_OUT = re.compile(r"^\[([^\s\]]+)\s+([0-9a-f]{7,40})\]\s+(.+)$", re.M)
_GIT_PUSH_BRANCH = re.compile(r"(?:->|set up to track.*?'origin/)\s*([A-Za-z0-9._/-]+)", re.I)
_GIT_CHECKOUT_CMD = re.compile(r"\bgit\s+(?:checkout\s+-[bB]|switch\s+-[cC]|checkout|switch)\s+([A-Za-z0-9._/-]+)(?:\s|$)")
_GIT_FILE_EXT = re.compile(r"\.(?:py|ts|tsx|js|jsx|json|md|yml|yaml|toml|txt|sh|go|rs|swift)$", re.I)
def _record_git_facts(session_git: dict[str, Any], cmd_str: str, out_str: str) -> None:
    if " -- " not in cmd_str:
        co = _GIT_CHECKOUT_CMD.search(cmd_str)
        if co and not co.group(1).startswith("-") and not _GIT_FILE_EXT.search(co.group(1)):
            session_git["branches"].append(co.group(1))
    if "git commit" in cmd_str:
        cm = _GIT_COMMIT_OUT.search(out_str)
        if cm:
            session_git["branches"].append(cm.group(1))
            session_git["commits"].append(f"{cm.group(2)[:7]} ({cm.group(1)}): {cm.group(3).strip()[:60]}")
    if "git push" in cmd_str:
        pm = _GIT_PUSH_BRANCH.search(out_str)
        if pm and not _GIT_FILE_EXT.search(pm.group(1)):
            session_git["branches"].append(pm.group(1))
    for m in _PR_REF.finditer(out_str):
        pr = f"#{m.group(1) or m.group(2)}"
        if pr not in session_git["prs"]:
            session_git["prs"].append(pr)


def _decode_json_if_possible(text: str) -> Any:
    stripped = text.lstrip()
    if not stripped.startswith(("{", "[")) or len(text) > 2_000_000:
        return None
    try:
        return json.loads(text)
    except (ValueError, TypeError, RecursionError):
        return None


def _extract_fields(event: SessionEvent, *, decoded: Any = None):
    text = event.content or ""
    if event.role in {"system", "developer"} or text.lstrip().startswith(_COMPACTION):
        return
    if event.event_type == "user_request" and event.role == "user":
        clean = authored_request(event)
        if clean and (offset := text.find(clean)) >= 0:
            yield "content", clean, offset
        return
    if event.event_type == "assistant_update" and event.role == "assistant":
        yield "content", text, 0
        return
    if event.event_type not in {"tool_result", "command_result"}:
        return
    if isinstance(decoded, (dict, list)):
        found = False
        keys = {"text", "output", "stdout", "stderr", "completed", "result", "message"}

        def visit(value: Any, path: list[Any], depth: int = 0):
            if depth > 8:
                return
            if isinstance(value, dict):
                for key, item in value.items():
                    loc = [*path, key]
                    if isinstance(item, str) and key in keys:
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


def _windows(text: str, *, is_tool: bool = False):
    """Yield bounded windows; for huge tool blobs, inspect head and tail where verdicts live."""
    segments: list[tuple[int, str]]
    if is_tool and len(text) > MAX_TOOL_FIELD_SCAN:
        half = MAX_TOOL_FIELD_SCAN // 2
        segments = [(0, text[:half]), (len(text) - half, text[-half:])]
    else:
        segments = [(0, text)]
    for base_off, seg in segments:
        start = 0
        while start < len(seg):
            while start < len(seg) and seg[start].isspace():
                start += 1
            if start == len(seg):
                break
            end = min(start + MAX_SPAN_CHARS, len(seg))
            if end < len(seg):
                for sep in ("\n\n", "\n", " "):
                    split = seg.rfind(sep, start + 100, end)
                    if split >= 0:
                        end = split
                        break
            while end > start and seg[end - 1].isspace():
                end -= 1
            yield base_off + start, base_off + end, seg[start:end]
            start = end


def _signal(text: str, event: SessionEvent, command: str, *, is_final_assistant: bool = False) -> tuple[str, int]:
    if event.event_type in {"command_result", "tool_result"}:
        lines = text.splitlines()
        code_lines = sum(bool(_CODE_LINE.match(ln)) for ln in lines)
        if code_lines > max(2, len(lines) // 3) and not _OBS_CMD.search(command):
            return "tool", 0
        hits = [(kind, weight) for kind, weight, pat in _SIGNALS if pat.search(text)]
        score = sum(weight for _, weight in hits)
        if code_lines > max(2, len(lines) // 3):
            score -= 9
        if _OBS_CMD.search(command):
            score += 5
        if command and len(text) <= MAX_SPAN_CHARS and code_lines <= 2:
            score = max(score, 5)
        return "tool", score - 2
    hits = [(kind, weight) for kind, weight, pat in _SIGNALS if pat.search(text)]
    score = sum(weight for _, weight in hits)
    if event.role == "user":
        return "user", score + 4
    kind = next((k for k, _ in hits if k in {"reasoning", "failure"}), "discussion")
    floor = 6 if is_final_assistant else (3 if len(text) >= 80 else 0)
    return kind, max(score, floor)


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
        "command_key": identity.key, "command": command, "normalized_command": identity.command,
        "display_command": identity.display, "cwd": identity.cwd, "check_family": identity.family,
        "piped": identity.piped, "status": status, "exit_code": exit_code,
        "source_event_id": event.event_id, "source_event_sha256": event.content_sha256,
        "source_sequence_number": event.sequence_number, "occurred_at": event.occurred_at,
        "verification_check": identity.verification,
        **({"async_link_status": payload["async_link_status"]} if payload.get("async_link_status") else {}),
        **({"async_link": payload["async_link"]} if payload.get("async_link") else {}),
    }


def _edited_paths(payload: Mapping[str, Any]) -> list[str]:
    paths: list[str] = []
    raw = payload.get("edited_paths")
    if isinstance(raw, list):
        paths.extend(str(p).strip() for p in raw if str(p).strip())
    inp = payload.get("input")
    if isinstance(inp, Mapping):
        tname = str(payload.get("tool_name") or "").rsplit(".", 1)[-1].lower()
        if tname in {"edit", "write", "multiedit", "notebookedit", "write_file", "edit_file", "apply_patch"}:
            for key in ("file_path", "path", "target_file", "notebook_path"):
                val = inp.get(key)
                if isinstance(val, str) and val.strip():
                    paths.append(val.strip())
    return list(dict.fromkeys(paths))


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
    file_edits: list[tuple[int, list[str]]] = []
    eligible = sensitive = injections = unattributed = nested_filtered = 0
    final_assistant_id: str | None = None
    final_assistant_text: str | None = None
    final_assistant_seq: int | None = None
    latest_user_seq: int | None = None
    session_git: dict[str, Any] = {"branches": [], "commits": [], "prs": []}

    for event in ordered:
        payload = linker.observe(event)
        edited = _edited_paths(payload)
        if edited:
            file_edits.append((event.sequence_number, edited))
        req = authored_request(event)
        if req:
            timeline.request(event, req)
            latest_user_seq = event.sequence_number
        elif event.event_type == "assistant_update" and event.role == "assistant":
            text = event.content or ""
            if redact_text(text) == text and prompt_injection_risk(text) < INJECTION_RISK_LIMIT:
                timeline.assistant(event, text)
                is_preamble = len(text) < 160 and bool(_FUTURE_PREAMBLE.match(text.lstrip()))
                if not is_preamble or final_assistant_id is None:
                    final_assistant_id, final_assistant_text, final_assistant_seq = event.event_id, text, event.sequence_number
        record = _command_record(event, payload)
        out_str = str(payload.get("async_result_output") or event.content or "")
        is_nested_tool = event.event_type in {"tool_result", "command_result"} and _is_nested_handoff_blob(out_str)
        if record is not None and not is_nested_tool:
            _record_git_facts(session_git, record["command"], out_str)
        payload.pop("async_result_output", None)
        if record is not None:
            command_runs[record["command_key"]].append(record)
            timeline.check(event, record)
            if not record["verification_check"] and not is_nested_tool:
                for sub in extract_chained_checks(
                    event.event_id, event.content_sha256, event.sequence_number,
                    event.occurred_at, record["command"], record["cwd"], out_str,
                ):
                    command_runs[sub["command_key"]].append(sub)
                    timeline.check(event, sub)
        elif (
            event.event_type == "command_result"
            and event.role not in {"system", "developer"}
            and payload.get("async_link_status") != "already_complete"
        ):
            unattributed += 1
        if event.event_type not in {"command_call", "tool_call"}:
            eligible += 1
            if is_nested_tool:
                nested_filtered += 1
            else:
                recent.append((event, payload, record))

    spans: list[dict[str, Any]] = []
    for event, payload, record in reversed(recent):
        command = redact_text(payload.get("command"))
        is_tool = event.event_type in {"tool_result", "command_result"}
        decoded = _decode_json_if_possible(event.content or "") if is_tool else None
        if is_tool and has_structured_secret(event.content or "", decoded=decoded):
            sensitive += 1
            continue
        fields = list(_extract_fields(event, decoded=decoded))
        if not fields:
            continue
        if is_tool and prompt_injection_risk("\n".join(t for _, t, _ in fields)) >= INJECTION_RISK_LIMIT:
            injections += 1
            continue
        is_final = event.event_id == final_assistant_id
        for field_idx, (field, text, offset) in enumerate(fields):
            if redact_text(text) != text:
                sensitive += 1
                continue
            for start, end, excerpt in _windows(text, is_tool=is_tool):
                kind, score = _signal(excerpt, event, command, is_final_assistant=is_final)
                if score < 3 or (len(excerpt) < 12 and not command and not is_final):
                    continue
                digest = sha256_text(excerpt)
                spans.append({
                    "id": f"ev:{event.event_id}:{field_idx}:{offset + start}:{digest[:12]}",
                    "kind": kind, "score": score, "statement": excerpt,
                    "source_event_id": event.event_id, "source_event_sha256": event.content_sha256,
                    "excerpt_sha256": digest, "source_sequence_number": event.sequence_number,
                    "source_role": event.role, "event_type": event.event_type,
                    "occurred_at": event.occurred_at, "field": field, "field_index": field_idx,
                    "start_char": offset + start, "end_char": offset + end, "command": command,
                    **({"is_final_assistant": True} if is_final else {}),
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
        if latest["verification_check"] and latest["status"] == "passed":
            later_edited = sorted({
                path for seq, paths in file_edits if seq > latest["source_sequence_number"] for path in paths
            })
            if later_edited:
                latest["stale_after_edit"] = True
                latest["edited_after_check"] = later_edited[:10]
        latest_by_key[key] = latest
        latest_checks.append(latest)

    passing_by_family: dict[str, list[tuple[dict[str, Any], Any]]] = defaultdict(list)
    for runs in command_runs.values():
        for run in runs:
            fam = run.get("check_family")
            if run["verification_check"] and run["status"] == "passed" and fam:
                passing_by_family[fam].append((run, parse_check_command(run["normalized_command"], run["cwd"])))
    for fam in passing_by_family:
        passing_by_family[fam].sort(
            key=lambda pair: (pair[0]["source_sequence_number"], pair[0]["source_event_id"]),
            reverse=True,
        )

    for latest in latest_checks:
        fam = latest.get("check_family")
        if not latest["verification_check"] or latest["status"] != "failed" or not fam:
            continue
        ident = parse_check_command(latest["normalized_command"], latest["cwd"])
        covering = next((
            run for run, later_id in passing_by_family.get(fam, ())
            if run["source_sequence_number"] > latest["source_sequence_number"] and covers_check(later_id, ident)
        ), None)
        if covering is not None:
            latest.update(capture_state="superseded", pinned=False, coverage_result=dict(covering))

    for span in spans:
        latest = latest_by_key.get(span.get("command_key", ""))
        if latest is not None:
            eff = latest.get("coverage_result") or latest
            span["command_state"] = "latest_at_capture" if span["source_event_id"] == eff["source_event_id"] else "superseded"
            span["latest_result_status"], span["latest_result_event_id"] = eff["status"], eff["source_event_id"]

    limitations = [
        *([] if eligible <= MAX_RECENT_EVENTS else [f"Excerpt selection used newest {MAX_RECENT_EVENTS} events; timeline and check linking scanned all {len(ordered)} events."]),
        *([] if not sensitive else [f"{sensitive} source field(s) matching secret-redaction rules were omitted."]),
        *([] if not injections else [f"{injections} tool-output excerpt(s) containing prompt-injection signals were omitted."]),
        *([] if not nested_filtered else [f"{nested_filtered} attached/nested prior handoff payload(s) excluded from current-session evidence."]),
        *([] if not unattributed else [f"{unattributed} command result(s) had no command identity."]),
    ]

    edited_files = sorted({p for _, paths in file_edits for p in paths})
    session_git["branches"] = list(dict.fromkeys(session_git["branches"]))
    return {
        "scanned_events": len(ordered), "reviewed_events": min(eligible, MAX_RECENT_EVENTS),
        "async_linked": linker.linked_results, "async_unlinked": linker.unlinked_results,
        "async_ambiguous": linker.ambiguous_origins, "async_ignored_completed": linker.ignored_completed_polls,
        "secrets_blocked": sensitive, "injections_blocked": injections,
        "nested_handoffs_filtered": nested_filtered,
        "latest_checks": sorted(latest_checks, key=lambda r: (r["source_sequence_number"], r["source_event_id"])),
        "timeline": timeline.to_dict(), "spans": spans, "edited_files": edited_files,
        "session_git": session_git, "latest_user_seq": latest_user_seq,
        "final_assistant": (
            {"event_id": final_assistant_id, "sequence_number": final_assistant_seq, "text": final_assistant_text}
            if final_assistant_id and final_assistant_text else None
        ),
        "limitations": limitations,
    }
