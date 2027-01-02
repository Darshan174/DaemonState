"""Link captured polling output to one exact command without executing it."""

from __future__ import annotations

import ast
import json
import re
from collections.abc import Mapping
from typing import Any

from daemonstate.check_outcomes import unwrap_output_text
from daemonstate.models import SessionEvent

_POLL_KEYS = {
    "wait": ("cell", "cell_id"),
    "write_stdin": ("session", "session_id"),
    "bashoutput": ("bash", "bash_id"),
    "taskoutput": ("task", "task_id"),
}
_RUNNING_HANDLES = (
    ("cell", re.compile(r"^\s*Script running with cell ID\s+([\w-]+)", re.I | re.M)),
    ("session", re.compile(r"^\s*Process running with session ID\s+([\w-]+)", re.I | re.M)),
    (
        "bash",
        re.compile(
            r"^\s*(?:Command running in (?:the )?background with ID|Bash process running with ID)\s*:?\s*([\w-]+)",
            re.I | re.M,
        ),
    ),
    (
        "task",
        re.compile(
            r"^\s*(?:Command running in (?:the )?background with (?:task )?ID|Background task running with ID)\s*:?\s*([\w-]+)",
            re.I | re.M,
        ),
    ),
)
_HANDLE_FAST_HINTS = ("running", "pending", "cell_id", "session_id", "bash_id", "task_id")
_COMMAND_PROPERTY = re.compile(r"""(?:\b(?:cmd|command)\s*:|["'](?:cmd|command)["']\s*:)""")
_WRAPPED_POLL = re.compile(
    r"^\s*(?:(?:const|let|var)\s+\w+\s*=\s*|(?:text|console\.log)\(\s*)?"
    r"await\s+tools\.(wait|write_stdin)\s*\(\s*\{",
    re.S,
)


def _tool_name(value: Any) -> str:
    return str(value or "").rsplit(".", 1)[-1].rsplit("__", 1)[-1].casefold()


def _parse_input(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    text = str(value or "").lstrip()
    if not text.startswith("{"):
        return {}
    try:
        parsed = json.loads(text)
    except (ValueError, TypeError, RecursionError):
        return {}
    return parsed if isinstance(parsed, dict) else {}


def _valid_handle(value: Any) -> str | None:
    if isinstance(value, bool) or value is None:
        return None
    text = str(value)
    return text if re.fullmatch(r"[\w-]{1,128}", text) else None


def _wrapped_poll(value: Any) -> tuple[str, dict[str, str]] | None:
    """Statically parse a single literal tools.wait/write_stdin inside JS exec."""
    if not isinstance(value, str) or "tools." not in value:
        return None
    text = re.sub(r"(?m)^\s*//[^\n]*\n", "", value).strip()
    match = _WRAPPED_POLL.match(text)
    if not match or len(re.findall(r"\btools\.\w+\s*\(", text)) != 1:
        return None
    name = match[1]
    key = _POLL_KEYS[name][1]
    start = match.end() - 1
    depth, quote, escaped = 0, "", False
    for index in range(start, len(text)):
        char = text[index]
        if quote:
            if escaped:
                escaped = False
            elif char == "\\":
                escaped = True
            elif char == quote:
                quote = ""
            continue
        if char in {"'", '"'}:
            quote = char
        elif char == "`":
            return None
        elif char == "{":
            depth += 1
        elif char == "}":
            depth -= 1
            if depth:
                continue
            if not text[index + 1 :].lstrip().startswith(")"):
                return None
            literal = re.sub(r'([{,]\s*)([A-Za-z_][\w]*)\s*:', r'\1"\2":', text[start : index + 1])
            arguments = _parse_input(literal)
            if not arguments:
                try:
                    arguments = ast.literal_eval(literal)
                except (ValueError, SyntaxError, TypeError, RecursionError):
                    return None
            handle = _valid_handle(arguments.get(key)) if isinstance(arguments, dict) else None
            return (name, {key: handle}) if handle is not None else None
    return None


def _ref(event: SessionEvent) -> dict[str, Any]:
    return {
        "source_event_id": event.event_id,
        "source_event_sha256": event.content_sha256,
        "source_sequence_number": event.sequence_number,
    }


def _result_body(text: str) -> str:
    return re.split(r"\nOutput:\s*\n", text, maxsplit=1)[-1]


def _result_objects(text: str):
    body = _result_body(text)
    if not body.lstrip().startswith(("{", "[")):
        return
    pending: list[tuple[Any, int]] = [(_parse_input(body), 0)]
    while pending:
        value, depth = pending.pop()
        if depth > 8:
            continue
        if isinstance(value, dict):
            yield value
            pending.extend(
                (value[k], depth + 1) for k in ("output", "text", "content", "result") if k in value
            )
        elif isinstance(value, list):
            pending.extend((item, depth + 1) for item in value[:256])
        elif isinstance(value, str) and value.lstrip().startswith("{"):
            parsed = _parse_input(value)
            if parsed:
                pending.append((parsed, depth + 1))


def _running_handles(text: str) -> list[tuple[str, str]]:
    low = text.lower()
    if not any(h in low for h in _HANDLE_FAST_HINTS):
        return []
    unwrapped = unwrap_output_text(text)
    bodies = (text,) if unwrapped == text else (text, unwrapped)
    found = [
        (kind, m.group(1))
        for body in bodies
        for kind, pat in _RUNNING_HANDLES
        for m in pat.finditer(body)
    ]
    for envelope in _result_objects(text):
        state = str(envelope.get("status") or "").casefold()
        process_pending = (
            "session_id" in envelope
            and envelope.get("exit_code") is None
            and any(k in envelope for k in ("output", "chunk_id", "wall_time_seconds"))
            and state not in {"completed", "failed", "cancelled"}
        )
        if state in {"running", "pending"} or process_pending:
            for kind, key in _POLL_KEYS.values():
                val = _valid_handle(envelope.get(key))
                if val:
                    found.append((kind, val))
    for tag, kind in (("bash_id", "bash"), ("task_id", "task")):
        match = re.search(rf"<{tag}>([\w-]+)</{tag}>", text)
        if match and re.search(r"<status>\s*(?:running|pending)\s*</status>", text, re.I):
            found.append((kind, match.group(1)))
    return list(dict.fromkeys(found))


def _explicit_result_exit(text: str) -> int | None:
    unwrapped = unwrap_output_text(text)
    bodies = (text,) if unwrapped == text else (text, unwrapped)
    values = {
        int(m.group(1))
        for pat in (
            r'"exit_code"\s*:\s*(-?\d+)',
            r"(?:Process exited with code|Exit code:)\s*(-?\d+)",
            r"<exit_code>\s*(-?\d+)\s*</exit_code>",
        )
        for body in bodies
        for m in re.finditer(pat, body, re.I)
    }
    values.update(
        v["exit_code"]
        for v in _result_objects(text)
        if isinstance(v.get("exit_code"), int) and not isinstance(v.get("exit_code"), bool)
    )
    return next(iter(values)) if len(values) == 1 else None


class AsyncResultLinker:
    """Consume capture-bounded session events in chronological order."""

    def __init__(self) -> None:
        self.calls: dict[str, dict[str, Any]] = {}
        self.pending: dict[tuple[str, str], dict[str, Any] | None] = {}
        self.linked_results = 0
        self.unlinked_results = 0
        self.ambiguous_origins = 0
        self.ignored_completed_polls = 0

    def observe(self, event: SessionEvent) -> dict[str, Any]:
        payload = dict(event.payload or {})
        if event.role in {"system", "developer"}:
            return payload
        call_id = str(payload.get("call_id") or "")
        name = _tool_name(payload.get("tool_name"))

        if event.event_type in {"tool_call", "command_call"}:
            if call_id:
                raw = payload.get("input")
                wrapped = _wrapped_poll(raw) if name == "exec" and not payload.get("command") else None
                if wrapped:
                    name, arguments = wrapped
                else:
                    arguments = _parse_input(raw)
                key = _POLL_KEYS[name][1] if name in _POLL_KEYS else None
                poll_input: dict[str, Any] = {}
                if key:
                    val = arguments.get(key)
                    if val is None and name == "taskoutput":
                        val = arguments.get("bash_id")
                    poll_input[key] = val
                self.calls[call_id] = {
                    "name": name,
                    "input": poll_input,
                    "wrapped": bool(wrapped),
                    "reference": _ref(event),
                    "ambiguous": isinstance(raw, str)
                    and (len(_COMMAND_PROPERTY.findall(raw)) > 1 or "Promise.all" in raw),
                }
            return payload

        if event.event_type not in {"tool_result", "command_result"}:
            return payload

        text = event.content or ""
        handles = _running_handles(text)
        active = bool(handles)
        if not active and ("running" in text.lower() or "pending" in text.lower()):
            active = bool(re.search(r"<status>\s*(?:running|pending)\s*</status>", text, re.I)) or any(
                str(v.get("status") or "").casefold() in {"running", "pending"}
                for v in _result_objects(text)
            )
        if active:
            payload.update(status="running", exit_code=None, passed=None)

        call = self.calls.get(call_id)
        if name == "exec" and call and call["wrapped"]:
            name = call["name"]

        origin: dict[str, Any] | None = None
        if name in _POLL_KEYS:
            kind, key = _POLL_KEYS[name]
            handle = (
                _valid_handle(_parse_input(call.get("input")).get(key))
                if call and call["name"] == name
                else None
            )
            if handle:
                origin = self.pending.get((kind, handle))
                if origin is None and kind in {"task", "bash"}:
                    alt = "bash" if kind == "task" else "task"
                    origin = self.pending.get((alt, handle))
                    if origin is not None:
                        kind = alt
            if origin is None:
                self.unlinked_results += 1
                payload.update(command=None, async_link_status="unlinked")
                return payload
            if origin["terminal"]:
                self.ignored_completed_polls += 1
                payload.update(command=None, async_link_status="already_complete")
                return payload
            self.linked_results += 1
            payload.update(command=origin["command"], cwd=origin["cwd"], async_link_status="linked")
            payload["async_link"] = {
                "handle_kind": kind,
                "handle_id": handle,
                "origin": origin["reference"],
                "poll_call": call["reference"],
                "result": _ref(event),
            }
            payload["async_result_output"] = unwrap_output_text(_result_body(text))
            exit_code = _explicit_result_exit(text)
            payload["exit_code"] = exit_code
            payload["passed"] = exit_code == 0 if exit_code is not None else None
            if active:
                payload["status"] = "running"
            elif str(payload.get("status") or "").casefold() in {"running", "pending"}:
                payload.pop("status", None)
            origin["terminal"] = not active
        elif handles and payload.get("command"):
            if call and call["ambiguous"]:
                self.ambiguous_origins += 1
                payload.update(
                    async_link_status="ambiguous", status="running", exit_code=None, passed=None
                )
                return payload
            origin = {
                "command": payload["command"],
                "cwd": payload.get("cwd") or payload.get("workdir"),
                "reference": _ref(event),
                "terminal": False,
            }
            payload.update(
                async_link_status="pending", status="running", exit_code=None, passed=None
            )

        if origin is not None:
            for handle in handles:
                existing = self.pending.get(handle)
                if handle in self.pending and existing is None:
                    continue
                if existing and not existing["terminal"] and existing["reference"] != origin["reference"]:
                    self.pending[handle] = None
                    self.ambiguous_origins += 1
                else:
                    self.pending[handle] = origin
        return payload
