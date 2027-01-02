"""Claude Code local JSONL transcript parser (~/.claude/projects/**/*.jsonl)."""

from __future__ import annotations

import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from daemonstate.models import SessionEvent, SessionTranscript

_EXIT_PATTERNS = (
    re.compile(r'"exit_code"\s*:\s*(-?\d+)', re.I),
    re.compile(r"(?:exit|exited with)\s+code\s*[:=]?\s*(-?\d+)", re.I),
    re.compile(r"process exited with code\s+(-?\d+)", re.I),
)
_BACKGROUND_HINT = re.compile(
    r"(?:running in (?:the )?background|process running with (?:session|bash|task) ID|<status>\s*(?:running|pending)\s*</status>)",
    re.I,
)
_EDIT_TOOLS = frozenset({"edit", "write", "multiedit", "notebookedit"})


def _safe_exists(path: Path) -> bool:
    try:
        return path.exists()
    except OSError:
        return False


def _safe_is_dir(path: Path) -> bool:
    try:
        return path.is_dir()
    except OSError:
        return False


def claude_project_dirs(home: str | Path | None = None) -> list[Path]:
    """Return all Claude Code project directories (CLAUDE_CONFIG_DIR, ~/.claude, ~/.claude-*)."""
    if home is not None:
        return [Path(home).expanduser() / "projects"]

    candidates: list[Path] = []
    for env_key in ("CLAUDE_CONFIG_DIR", "CLAUDE_HOME"):
        val = os.environ.get(env_key)
        if val:
            candidates.append(Path(val).expanduser() / "projects")

    user_home = Path.home()
    candidates.append(user_home / ".claude" / "projects")
    try:
        for entry in sorted(user_home.glob(".claude-*")):
            if _safe_is_dir(entry):
                proj = entry / "projects"
                if _safe_is_dir(proj):
                    candidates.append(proj)
    except OSError:
        pass

    seen: set[Path] = set()
    unique: list[Path] = []
    for cand in candidates:
        try:
            key = cand.resolve()
        except OSError:
            key = cand
        if key not in seen and _safe_exists(cand):
            seen.add(key)
            unique.append(cand)
    return unique


def claude_projects_dir(home: str | Path | None = None) -> Path:
    dirs = claude_project_dirs(home)
    if dirs:
        return dirs[0]
    base = Path(
        home or os.environ.get("CLAUDE_CONFIG_DIR") or os.environ.get("CLAUDE_HOME") or (Path.home() / ".claude")
    ).expanduser()
    return base / "projects"


def peek_claude_cwd(path: Path, max_lines: int = 40) -> str | None:
    """Fast-read the session cwd from the first few JSONL lines."""
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for idx, raw in enumerate(fh):
                if idx >= max_lines:
                    break
                if '"cwd"' not in raw:
                    continue
                try:
                    item = json.loads(raw)
                except json.JSONDecodeError:
                    continue
                if isinstance(item, dict) and item.get("cwd"):
                    return str(item["cwd"]).strip() or None
    except OSError:
        return None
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


def _extract_tool_output(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        return "\n".join(_extract_tool_output(item) for item in value if item is not None)
    if isinstance(value, dict):
        if "text" in value and isinstance(value["text"], str):
            return value["text"]
        return json.dumps(value, ensure_ascii=False)
    return ""


def _infer_exit(output: str) -> int | None:
    for pat in _EXIT_PATTERNS:
        m = pat.search(output)
        if m:
            try:
                return int(m.group(1))
            except ValueError:
                pass
    return None


def parse_claude_file(path: Path) -> SessionTranscript | None:
    """Parse one Claude Code session JSONL file into a normalized SessionTranscript."""
    if "subagents" in path.parts or path.stem.startswith("agent-"):
        return None
    events: list[SessionEvent] = []
    tool_calls: dict[str, dict[str, Any]] = {}
    session_id = path.stem
    cwd: str | None = None
    branch: str | None = None
    model: str | None = None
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
            if not isinstance(item, dict) or item.get("isSidechain") is True:
                continue
            if item.get("sessionId"):
                session_id = str(item["sessionId"]).strip() or session_id
            if item.get("cwd"):
                cwd = str(item["cwd"]).strip()
            if item.get("gitBranch"):
                branch = str(item["gitBranch"]).strip()
            if item.get("model"):
                model = str(item["model"]).strip()
            ts = item.get("timestamp")
            if ts:
                updated_at = str(ts)

            item_type = str(item.get("type") or "").strip().lower()
            subtype = str(item.get("subtype") or "").strip().lower()
            if item_type == "summary" or "compact" in subtype:
                events.append(SessionEvent(
                    event_id=str(item.get("uuid") or f"compact:{line_no}"),
                    sequence_number=line_no * 1000,
                    event_type="compaction_boundary",
                    role="system",
                    content=str(item.get("summary") or "").strip(),
                    occurred_at=ts,
                ))
                continue
            if item.get("isMeta") is True:
                continue

            message = item.get("message") if isinstance(item.get("message"), dict) else {}
            role = str(message.get("role") or item_type or "assistant").lower()
            content_obj = message.get("content")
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
                        t_cwd = str(inp.get("cwd") or cwd or "").strip() or None
                        cmd_like = bool(cmd) or name.lower() in {"bash", "shell", "exec", "exec_command"}
                        edited = (
                            [str(inp[k]).strip() for k in ("file_path", "path", "notebook_path") if isinstance(inp.get(k), str) and inp[k].strip()]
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
                        out = _extract_tool_output(block.get("content"))
                        is_err = block.get("is_error") is True
                        exit_code = _infer_exit(out)
                        is_bg = bool(_BACKGROUND_HINT.search(out))
                        if call.get("cmd_like") and exit_code is None and not is_bg:
                            exit_code = 1 if is_err else 0
                        passed: bool | None = (
                            None if is_bg else (exit_code == 0 if exit_code is not None else (False if is_err else None))
                        )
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
                                "passed": passed,
                            },
                        ))
            text = _extract_text(content_obj)
            if text:
                ev_type = "user_request" if role == "user" else "assistant_update"
                events.append(SessionEvent(
                    event_id=str(item.get("uuid") or f"msg:{line_no}"),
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
        provider="claude",
        session_id=session_id,
        cwd=cwd,
        events=tuple(events),
        source_path=str(path),
        branch=branch,
        model=model,
        updated_at=updated_at,
    )


def discover_claude_files(home: str | Path | None = None, *, limit: int = 200) -> list[Path]:
    files: list[Path] = []
    seen: set[Path] = set()
    for root in claude_project_dirs(home):
        if not _safe_exists(root):
            continue
        try:
            candidates = list(root.rglob("*.jsonl"))
        except OSError:
            continue
        for p in candidates:
            try:
                if not p.is_file() or "subagents" in p.parts or p.stem.startswith("agent-"):
                    continue
                key = p.resolve()
            except OSError:
                continue
            if key not in seen:
                seen.add(key)
                files.append(p)
    files.sort(key=lambda p: _safe_mtime(p), reverse=True)
    return files[:limit]


def _safe_mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return 0.0
