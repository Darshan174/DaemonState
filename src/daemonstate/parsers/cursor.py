"""Cursor local agent-transcript JSONL parser (~/.cursor/projects/*/agent-transcripts/**/*.jsonl)."""

from __future__ import annotations

import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from daemonstate.models import SessionEvent, SessionTranscript

_EXIT_PAT = re.compile(r'(?:"exit_code"\s*:\s*|(?:exit|exited with)\s+code\s*[:=]?\s*)(-?\d+)', re.I)
_EDIT_TOOLS = frozenset({"edit", "write", "edit_file", "write_file", "search_replace", "strreplace"})
_CMD_TOOLS = frozenset({"bash", "shell", "run_terminal_cmd", "run_terminal_command", "exec", "exec_command"})


def cursor_projects_dir(home: str | Path | None = None) -> Path:
    base = Path(home or os.environ.get("CURSOR_HOME") or (Path.home() / ".cursor")).expanduser()
    return base / "projects"


def path_to_cursor_slug(path: Path) -> str:
    """Convert an absolute filesystem path to Cursor's hyphenated project directory slug."""
    raw = str(path.expanduser().resolve()).lstrip("/")
    return re.sub(r"[^A-Za-z0-9_-]+", "-", raw)


def cursor_slug_for_file(path: Path) -> str | None:
    """Extract the <project-slug> directory name containing agent-transcripts/."""
    parts = path.parts
    for idx, part in enumerate(parts):
        if part == "agent-transcripts" and idx >= 1:
            return parts[idx - 1]
    return None


def _extract_text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        if value.get("type") == "text":
            return str(value.get("text") or "").strip()
        parts = [_extract_text(value.get(k)) for k in ("text", "content") if k in value]
        return "\n".join(p for p in parts if p).strip()
    if isinstance(value, list):
        parts = [
            _extract_text(item)
            for item in value
            if not (isinstance(item, dict) and item.get("type") in {"tool_use", "tool_result", "thinking"})
        ]
        return "\n".join(p for p in parts if p).strip()
    return ""


def _extract_output(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(_extract_output(x) for x in value if x is not None)
    if isinstance(value, dict):
        if isinstance(value.get("text"), str):
            return value["text"]
        return json.dumps(value, ensure_ascii=False)
    return ""


def parse_cursor_file(path: Path, *, cwd_hint: str | None = None) -> SessionTranscript | None:
    """Parse one Cursor agent-transcript JSONL file into a normalized SessionTranscript."""
    events: list[SessionEvent] = []
    tool_calls: dict[str, dict[str, Any]] = {}
    session_id = path.stem
    cwd: str | None = cwd_hint
    updated_at: str | None = None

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
            if item.get("timestamp"):
                updated_at = str(item["timestamp"])
            if item.get("cwd"):
                cwd = str(item["cwd"]).strip() or cwd
            if str(item.get("type") or "").lower() in {"turn_ended", "status"}:
                continue

            message = item.get("message") if isinstance(item.get("message"), dict) else {}
            role = str(item.get("role") or message.get("role") or "assistant").lower()
            content_obj = message.get("content") if "content" in message else item.get("content")
            ts = item.get("timestamp")

            if isinstance(content_obj, list):
                for idx, block in enumerate(content_obj, start=1):
                    if not isinstance(block, dict):
                        continue
                    btype = str(block.get("type") or "")
                    seq = line_no * 1000 + idx
                    if btype == "tool_use":
                        call_id = str(block.get("id") or f"{line_no}:{idx}")
                        name = str(block.get("name") or "tool")
                        inp = block.get("input") if isinstance(block.get("input"), dict) else {}
                        cmd = str(inp.get("command") or inp.get("cmd") or "").strip() or None
                        t_cwd = str(inp.get("cwd") or inp.get("working_directory") or cwd or "").strip() or None
                        cmd_like = bool(cmd) or name.lower() in _CMD_TOOLS
                        edited = (
                            [str(inp[k]).strip() for k in ("file_path", "path", "target_file") if isinstance(inp.get(k), str) and inp[k].strip()]
                            if name.lower() in _EDIT_TOOLS
                            else []
                        )
                        tool_calls[call_id] = {"name": name, "command": cmd, "cwd": t_cwd, "cmd_like": cmd_like}
                        ev_payload: dict[str, Any] = {
                            "call_id": call_id, "tool_name": name, "command": cmd, "cwd": t_cwd, "input": inp,
                        }
                        if edited:
                            ev_payload["edited_paths"] = edited
                        events.append(SessionEvent(
                            event_id=f"{call_id}:call",
                            sequence_number=seq,
                            event_type="command_call" if cmd_like else "tool_call",
                            role="assistant",
                            content=cmd or "",
                            occurred_at=ts,
                            payload=ev_payload,
                        ))
                    elif btype == "tool_result":
                        call_id = str(block.get("tool_use_id") or block.get("id") or f"{line_no}:{idx}")
                        call = tool_calls.get(call_id, {})
                        out = _extract_output(block.get("content"))
                        match = _EXIT_PAT.search(out)
                        is_err = block.get("is_error") is True
                        exit_code = int(match.group(1)) if match else ((1 if is_err else 0) if call.get("cmd_like") else None)
                        events.append(SessionEvent(
                            event_id=f"{call_id}:result",
                            sequence_number=seq,
                            event_type="command_result" if call.get("cmd_like") else "tool_result",
                            role="tool",
                            content=out,
                            occurred_at=ts,
                            payload={
                                "call_id": call_id,
                                "tool_name": call.get("name"),
                                "command": call.get("command"),
                                "cwd": call.get("cwd"),
                                "exit_code": exit_code,
                                "passed": exit_code == 0 if exit_code is not None else (not is_err if is_err else None),
                            },
                        ))

            text = _extract_text(content_obj)
            if text:
                ev_type = "user_request" if role == "user" else "assistant_update"
                events.append(SessionEvent(
                    event_id=str(item.get("id") or f"cursor:{line_no}"),
                    sequence_number=line_no * 1000,
                    event_type=ev_type,
                    role=role,
                    content=text,
                    occurred_at=ts,
                ))

    if not events:
        return None
    if not updated_at:
        try:
            updated_at = datetime.fromtimestamp(path.stat().st_mtime, tz=UTC).isoformat()
        except OSError:
            pass
    return SessionTranscript(
        provider="cursor",
        session_id=session_id,
        cwd=cwd,
        events=tuple(events),
        source_path=str(path),
        updated_at=updated_at,
    )


def discover_cursor_files(home: str | Path | None = None, *, limit: int = 200) -> list[Path]:
    root = cursor_projects_dir(home)
    try:
        if not root.exists():
            return []
        files = [p for p in root.rglob("*.jsonl") if p.is_file() and "agent-transcripts" in p.parts]
        files.sort(key=lambda p: p.stat().st_mtime, reverse=True)
        return files[:limit]
    except OSError:
        return []
