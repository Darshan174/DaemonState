"""OpenCode local SQLite transcript parser (~/.local/share/opencode/opencode.db)."""

from __future__ import annotations

import json
import os
import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from daemonstate.models import SessionEvent, SessionTranscript

_EXIT_PAT = re.compile(r'(?:"exit_code"\s*:\s*|(?:exit|exited with)\s+code\s*[:=]?\s*)(-?\d+)', re.I)
_EDIT_TOOLS = frozenset({"edit", "write", "patch", "apply_patch", "multiedit"})


def opencode_db_path(home: str | Path | None = None) -> Path:
    base = Path(
        home or os.environ.get("OPENCODE_HOME") or (Path.home() / ".local/share/opencode")
    ).expanduser()
    return base / "opencode.db"


def _ms_iso(value: Any) -> str | None:
    if value in (None, ""):
        return None
    try:
        return datetime.fromtimestamp(int(value) / 1000, tz=UTC).isoformat()
    except (TypeError, ValueError, OSError):
        return None


def _text(value: Any) -> str:
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, dict):
        parts = [_text(value.get(k)) for k in ("text", "content", "output") if k in value]
        return "\n".join(p for p in parts if p).strip()
    if isinstance(value, list):
        return "\n".join(p for p in (_text(x) for x in value) if p).strip()
    return ""


def discover_opencode_sessions(
    home: str | Path | None = None,
    *,
    limit: int = 30,
) -> list[SessionTranscript]:
    db_path = opencode_db_path(home)
    try:
        if not db_path.is_file():
            return []
    except OSError:
        return []
    conn: sqlite3.Connection | None = None
    try:
        conn = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        conn.row_factory = sqlite3.Row
        cols = {str(r["name"]) for r in conn.execute("pragma table_info(session)").fetchall()}
        parent_col = "parent_id" if "parent_id" in cols else "null"
        sessions = conn.execute(
            f"select id, title, directory, model, time_updated, {parent_col} as parent_id "
            "from session order by time_updated desc, id desc limit ?",
            (limit,),
        ).fetchall()
        results: list[SessionTranscript] = []
        for srow in sessions:
            if srow["parent_id"]:
                continue
            sid = str(srow["id"] or "").strip()
            if not sid:
                continue
            rows = conn.execute(
                """
                select p.id as part_id, m.data as message_data, p.data as part_data, p.time_created
                from part p
                left join message m on m.id = p.message_id
                where p.session_id = ?
                order by p.time_created, p.id
                """,
                (sid,),
            ).fetchall()
            events: list[SessionEvent] = []
            for idx, row in enumerate(rows, start=1):
                try:
                    msg = json.loads(row["message_data"] or "{}")
                    part = json.loads(row["part_data"] or "{}")
                except json.JSONDecodeError:
                    continue
                role = str(msg.get("role") or "assistant").lower()
                ptype = str(part.get("type") or "").lower()
                ts = _ms_iso(row["time_created"])
                eid = str(row["part_id"] or f"part:{idx}")

                if ptype in {"compaction", "summary"}:
                    events.append(SessionEvent(eid, idx * 2, "compaction_boundary", "system", occurred_at=ts))
                    continue
                if ptype in {"tool", "tool_use", "tool_result"}:
                    state = part.get("state") if isinstance(part.get("state"), dict) else {}
                    inp = state.get("input") if isinstance(state.get("input"), dict) else {}
                    name = str(part.get("tool") or part.get("name") or "tool")
                    call_id = str(part.get("callID") or part.get("call_id") or eid)
                    cmd = str(inp.get("command") or inp.get("cmd") or "").strip() or None
                    cwd = str(inp.get("cwd") or srow["directory"] or "").strip() or None
                    out = _text(state.get("output") or part.get("output"))
                    status = str(state.get("status") or part.get("status") or "").lower()
                    is_res = bool(out) or status in {"completed", "error", "failed"}
                    cmd_like = bool(cmd) or name.lower() in {"bash", "shell", "exec", "exec_command"}
                    edited = (
                        [str(inp[k]).strip() for k in ("filePath", "file_path", "path") if isinstance(inp.get(k), str) and inp[k].strip()]
                        if name.lower() in _EDIT_TOOLS
                        else []
                    )
                    call_payload: dict[str, Any] = {
                        "call_id": call_id, "tool_name": name, "command": cmd, "cwd": cwd, "input": inp,
                    }
                    if edited:
                        call_payload["edited_paths"] = edited
                    if inp or not is_res:
                        events.append(SessionEvent(
                            event_id=f"{eid}:call" if is_res else eid,
                            sequence_number=idx * 2 - 1,
                            event_type="command_call" if cmd_like else "tool_call",
                            role="assistant",
                            content=cmd or "",
                            occurred_at=ts,
                            payload=call_payload,
                        ))
                    if is_res:
                        match = _EXIT_PAT.search(out)
                        exit_code = int(match.group(1)) if match else (
                            (1 if status in {"error", "failed"} else 0) if cmd_like else None
                        )
                        events.append(SessionEvent(
                            event_id=eid,
                            sequence_number=idx * 2,
                            event_type="command_result" if cmd_like else "tool_result",
                            role="tool",
                            content=out,
                            occurred_at=ts,
                            payload={
                                "call_id": call_id, "tool_name": name, "command": cmd, "cwd": cwd,
                                "exit_code": exit_code, "passed": exit_code == 0 if exit_code is not None else None,
                                "status": status or None, "input": inp,
                            },
                        ))
                    continue
                body = _text(part)
                if body:
                    ev_type = "user_request" if role == "user" else "assistant_update"
                    events.append(SessionEvent(eid, idx * 2, ev_type, role, body, occurred_at=ts))
            if events:
                results.append(SessionTranscript(
                    provider="opencode",
                    session_id=sid,
                    cwd=srow["directory"],
                    events=tuple(events),
                    source_path=str(db_path),
                    model=srow["model"],
                    updated_at=_ms_iso(srow["time_updated"]),
                    title=srow["title"],
                ))
        return results
    except sqlite3.Error:
        return []
    finally:
        if conn is not None:
            conn.close()
