"""Codex local JSONL rollout parser (~/.codex/sessions/**/*.jsonl)."""

from __future__ import annotations

import json
import os
import re
import shlex
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from daemonstate.models import SessionEvent, SessionTranscript

_EXIT_PATTERNS = (
    re.compile(r'"exit_code"\s*:\s*(-?\d+)', re.I),
    re.compile(r"(?:exit|exited with)\s+code\s*[:=]?\s*(-?\d+)", re.I),
    re.compile(r"process exited with code\s+(-?\d+)", re.I),
)
_PATCH_FILE = re.compile(r"^\*\*\*\s+(?:Update|Add|Delete)\s+File:\s+(.+?)\s*$", re.M)
_SHELL_TOOLS = frozenset({"exec_command", "shell", "shell_command", "local_shell_call", "container.exec"})


def codex_sessions_dir(home: str | Path | None = None) -> Path:
    base = Path(home or os.environ.get("CODEX_HOME") or (Path.home() / ".codex")).expanduser()
    return base / "sessions"


def peek_codex_cwd(path: Path, max_lines: int = 12) -> tuple[str | None, bool]:
    """Fast-read session_meta cwd and subagent flag from the first few JSONL lines."""
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for idx, raw in enumerate(fh):
                if idx >= max_lines:
                    break
                if '"session_meta"' not in raw:
                    continue
                try:
                    item = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if isinstance(item, dict) and item.get("type") == "session_meta":
                    payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
                    if payload.get("thread_source") == "subagent":
                        return None, True
                    return str(payload.get("cwd") or "").strip() or None, False
    except OSError:
        return None, False
    return None, False


def _extract_text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        if value.get("type") in {"text", "input_text", "output_text"} and value.get("text"):
            return str(value["text"]).strip()
        parts = [_extract_text(value.get(k)) for k in ("text", "content") if k in value]
        return "\n".join(p for p in parts if p).strip()
    if isinstance(value, list):
        parts = [_extract_text(item) for item in value]
        return "\n".join(p for p in parts if p).strip()
    return ""


def _js_prop(raw: str, key: str) -> str | None:
    match = re.search(rf"""\b{re.escape(key)}\s*:\s*("(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')""", raw, re.S)
    if not match:
        return None
    lit = match.group(1)
    if lit.startswith('"'):
        try:
            val = json.loads(lit)
            return str(val).strip() or None
        except json.JSONDecodeError:
            pass
    return lit[1:-1].replace("\\'", "'").replace("\\n", "\n").strip() or None


def _cmd_from_argv(argv: Any) -> str | None:
    if isinstance(argv, str):
        return argv.strip() or None
    if isinstance(argv, list) and argv:
        parts = [str(x) for x in argv if x is not None]
        if len(parts) >= 3 and parts[0].rsplit("/", 1)[-1] in {"bash", "sh", "zsh"} and parts[1] in {"-c", "-lc"}:
            return parts[2].strip() or None
        return shlex.join(parts).strip() or None
    return None


def _parse_tool_input(raw: Any) -> tuple[str | None, str | None, list[str]]:
    if isinstance(raw, dict):
        cmd = _cmd_from_argv(raw.get("cmd") or raw.get("command"))
        cwd = str(raw.get("workdir") or raw.get("cwd") or "").strip() or None
        edited: list[str] = []
        for k in ("patch", "input"):
            if isinstance(raw.get(k), str):
                edited.extend(_PATCH_FILE.findall(raw[k]))
        for k in ("path", "file_path"):
            if isinstance(raw.get(k), str) and raw[k].strip():
                edited.append(raw[k].strip())
        return cmd, cwd, list(dict.fromkeys(edited))
    text = str(raw or "")
    try:
        loaded = json.loads(text)
    except (ValueError, TypeError):
        loaded = None
    if isinstance(loaded, dict):
        return _parse_tool_input(loaded)
    edited = _PATCH_FILE.findall(text)
    return (
        _js_prop(text, "cmd") or _js_prop(text, "command"),
        _js_prop(text, "workdir") or _js_prop(text, "cwd"),
        list(dict.fromkeys(edited)),
    )


def _infer_exit(output: str) -> int | None:
    for pat in _EXIT_PATTERNS:
        m = pat.search(output)
        if m:
            try:
                return int(m.group(1))
            except ValueError:
                pass
    low = output.lower()
    if "script completed" in low:
        return 0
    if "script failed" in low or "command failed" in low:
        return 1
    return None


def parse_codex_file(path: Path) -> SessionTranscript | None:
    """Parse one Codex rollout JSONL file into a normalized SessionTranscript."""
    events: list[SessionEvent] = []
    tool_calls: dict[str, dict[str, Any]] = {}
    session_id = path.stem
    cwd: str | None = None
    model: str | None = None
    updated_at: str | None = None
    seen_meta = False

    try:
        fh = path.open("r", encoding="utf-8", errors="replace")
    except OSError:
        return None

    with fh:
        for line_no, raw in enumerate(fh, start=1):
            try:
                item = json.loads(raw)
            except json.JSONDecodeError:
                continue
            if not isinstance(item, dict):
                continue
            item_type = str(item.get("type") or "")
            payload = item.get("payload") if isinstance(item.get("payload"), dict) else {}
            ts = item.get("timestamp")
            if ts:
                updated_at = str(ts)

            if item_type == "session_meta":
                if not seen_meta:
                    seen_meta = True
                    if payload.get("thread_source") == "subagent":
                        return None
                    session_id = str(payload.get("id") or session_id).strip()
                    cwd = str(payload.get("cwd") or "").strip() or cwd
                    model = str(payload.get("model") or "").strip() or model
                continue

            if item_type in {"compacted", "context_compaction", "contextCompaction"}:
                events.append(SessionEvent(
                    event_id=f"compact:{line_no}",
                    sequence_number=line_no,
                    event_type="compaction_boundary",
                    role="system",
                    occurred_at=ts,
                ))
                continue

            if item_type != "response_item":
                continue

            ptype = str(payload.get("type") or "")
            if ptype == "message":
                role = str(payload.get("role") or "assistant").strip().lower()
                text = _extract_text(payload.get("content"))
                if text:
                    ev_type = (
                        "user_request" if role == "user"
                        else "assistant_update" if role == "assistant"
                        else "runtime_instruction"
                    )
                    events.append(SessionEvent(
                        event_id=str(payload.get("id") or f"msg:{line_no}"),
                        sequence_number=line_no,
                        event_type=ev_type,
                        role=role,
                        content=text,
                        occurred_at=ts,
                    ))
            elif ptype == "local_shell_call":
                call_id = str(payload.get("call_id") or payload.get("id") or line_no)
                action = payload.get("action") if isinstance(payload.get("action"), dict) else {}
                cmd = _cmd_from_argv(action.get("command"))
                t_cwd = str(action.get("working_directory") or cwd or "").strip() or None
                tool_calls[call_id] = {"name": "local_shell_call", "command": cmd, "cwd": t_cwd, "cmd_like": True}
                events.append(SessionEvent(
                    event_id=f"{call_id}:call",
                    sequence_number=line_no,
                    event_type="command_call",
                    role="assistant",
                    content=cmd or "",
                    occurred_at=ts,
                    payload={"call_id": call_id, "tool_name": "local_shell_call", "command": cmd, "cwd": t_cwd, "input": action},
                ))
            elif ptype in {"custom_tool_call", "function_call"}:
                call_id = str(payload.get("call_id") or payload.get("id") or line_no)
                name = str(payload.get("name") or "tool").strip()
                raw_in = payload.get("input") or payload.get("arguments") or ""
                cmd, t_cwd, edited = _parse_tool_input(raw_in)
                # Codex JS REPL `exec` without a `cmd`/`command` property is a JS snippet, not an unattributed shell call.
                cmd_like = (name in _SHELL_TOOLS) or (name == "exec" and cmd is not None)
                tool_calls[call_id] = {"name": name, "command": cmd, "cwd": t_cwd or cwd, "cmd_like": cmd_like}
                ev_payload: dict[str, Any] = {
                    "call_id": call_id,
                    "tool_name": name,
                    "command": cmd,
                    "cwd": t_cwd or cwd,
                    "input": raw_in if isinstance(raw_in, (str, dict)) else str(raw_in),
                }
                if edited and name in {"apply_patch", "write_file", "edit_file", "exec"}:
                    ev_payload["edited_paths"] = edited
                events.append(SessionEvent(
                    event_id=f"{call_id}:call",
                    sequence_number=line_no,
                    event_type="command_call" if cmd_like else "tool_call",
                    role="assistant",
                    content=cmd or "",
                    occurred_at=ts,
                    payload=ev_payload,
                ))
            elif ptype in {"custom_tool_call_output", "function_call_output", "local_shell_call_output"}:
                call_id = str(payload.get("call_id") or payload.get("id") or line_no)
                call = tool_calls.get(call_id, {})
                out = _extract_text(payload.get("output"))
                exit_code = _infer_exit(out)
                cmd_like = bool(call.get("cmd_like")) or ptype == "local_shell_call_output"
                events.append(SessionEvent(
                    event_id=f"{call_id}:result",
                    sequence_number=line_no,
                    event_type="command_result" if cmd_like else "tool_result",
                    role="tool",
                    content=out,
                    occurred_at=ts,
                    payload={
                        "call_id": call_id,
                        "tool_name": call.get("name"),
                        "command": call.get("command"),
                        "cwd": call.get("cwd"),
                        "exit_code": exit_code,
                        "passed": exit_code == 0 if exit_code is not None else None,
                    },
                ))

    if not events:
        return None
    if not updated_at:
        try:
            updated_at = datetime.fromtimestamp(path.stat().st_mtime, tz=UTC).isoformat()
        except OSError:
            pass
    return SessionTranscript(
        provider="codex",
        session_id=session_id,
        cwd=cwd,
        events=tuple(events),
        source_path=str(path),
        model=model,
        updated_at=updated_at,
    )


def discover_codex_files(home: str | Path | None = None, *, limit: int = 200) -> list[Path]:
    root = codex_sessions_dir(home)
    try:
        if not root.exists():
            return []
        files = [p for p in root.rglob("*.jsonl") if p.is_file()]
        files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        return files[:limit]
    except OSError:
        return []
