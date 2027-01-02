"""Antigravity local JSONL transcript parser (~/.gemini/antigravity/brain/*/.system_generated/logs/transcript_full.jsonl)."""

from __future__ import annotations

import json
import os
import re
from collections import Counter, deque
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from daemonstate.models import SessionEvent, SessionTranscript

_EDIT_TOOLS = frozenset({"edit_file", "write_file", "replace_file_content", "multi_replace_file_content"})
_CMD_TOOLS = frozenset({"run_command"})
_PATH_HINT = re.compile(r'/(?:Users|home|workspace|repos|srv|opt|var)/[^\s"\'<>|;,)`]+')


def antigravity_brain_dir(home: str | Path | None = None) -> Path:
    base = Path(
        home or os.environ.get("ANTIGRAVITY_HOME") or (Path.home() / ".gemini" / "antigravity")
    ).expanduser()
    return base / "brain"


def _strip_user_wrappers(text: str) -> str:
    cleaned = re.sub(r"<ADDITIONAL_METADATA>[\s\S]*?</ADDITIONAL_METADATA>", "", text)
    cleaned = re.sub(r"<USER_SETTINGS_CHANGE>[\s\S]*?</USER_SETTINGS_CHANGE>", "", cleaned)
    req_blocks = re.findall(r"<USER_REQUEST>([\s\S]*?)</USER_REQUEST>", cleaned)
    if req_blocks:
        return "\n\n".join(b.strip() for b in req_blocks if b.strip()).strip()
    return cleaned.strip()


def _infer_repo_cwd(paths: list[str], repo_roots: list[Path] | None = None) -> str | None:
    if repo_roots:
        for p in paths:
            try:
                resolved = Path(p).expanduser().resolve()
            except OSError:
                continue
            for root in repo_roots:
                if resolved == root or root in resolved.parents:
                    return str(root)
    counts: Counter[str] = Counter()
    for p in paths:
        if "/.gemini/" in p or "/.system_generated/" in p:
            continue
        cur = Path(p).parent
        for _ in range(8):
            if (cur / ".git").exists():
                counts[str(cur)] += 1
                break
            if cur.parent == cur:
                break
            cur = cur.parent
    return counts.most_common(1)[0][0] if counts else None


def peek_antigravity_matches(path: Path, repo_roots: list[Path], max_bytes: int = 262_144) -> str | None:
    """Fast scan of the transcript prefix to check whether it references any target repo root."""
    if not repo_roots:
        return None
    needles = [(str(r), r) for r in repo_roots]
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            chunk = fh.read(max_bytes)
    except OSError:
        return None
    for needle, root in needles:
        if needle in chunk:
            return str(root)
    return None


def parse_antigravity_file(
    path: Path,
    *,
    repo_roots: list[Path] | None = None,
    cwd_hint: str | None = None,
) -> SessionTranscript | None:
    """Parse one Antigravity transcript_full.jsonl file into a normalized SessionTranscript."""
    events: list[SessionEvent] = []
    pending_calls: deque[dict[str, Any]] = deque()
    observed_paths: list[str] = []
    session_id = path.parents[2].name if len(path.parts) >= 4 else path.stem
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
            if not isinstance(item, dict):
                continue
            step = int(item.get("step_index") if item.get("step_index") is not None else line_no)
            source = str(item.get("source") or "").upper()
            ev_kind = str(item.get("type") or "").upper()
            ts = item.get("created_at")
            if ts:
                updated_at = str(ts)
            if item.get("model"):
                model = str(item["model"])

            if source == "USER_EXPLICIT" and ev_kind == "USER_INPUT":
                text = _strip_user_wrappers(str(item.get("content") or ""))
                if text:
                    observed_paths.extend(_PATH_HINT.findall(text)[:8])
                    events.append(SessionEvent(
                        event_id=f"agy:step:{step}:user",
                        sequence_number=step * 100,
                        event_type="user_request",
                        role="user",
                        content=text,
                        occurred_at=ts,
                    ))
                continue

            if source == "MODEL" and ev_kind == "PLANNER_RESPONSE":
                text = str(item.get("content") or "").strip()
                if text:
                    events.append(SessionEvent(
                        event_id=f"agy:step:{step}:assistant",
                        sequence_number=step * 100,
                        event_type="assistant_update",
                        role="assistant",
                        content=text,
                        occurred_at=ts,
                    ))
                tcalls = item.get("tool_calls") if isinstance(item.get("tool_calls"), list) else []
                for idx, tc in enumerate(tcalls, start=1):
                    if not isinstance(tc, dict):
                        continue
                    name = str(tc.get("name") or "tool")
                    args = tc.get("args") if isinstance(tc.get("args"), dict) else {}
                    call_id = f"agy:{step}:{idx}"
                    cmd = str(args.get("CommandLine") or args.get("command") or "").strip() or None
                    fpath = str(args.get("Path") or args.get("TargetFile") or "").strip() or None
                    if fpath:
                        observed_paths.append(fpath)
                    cmd_like = name in _CMD_TOOLS and cmd is not None
                    edited = [fpath] if (fpath and name in _EDIT_TOOLS) else []
                    payload: dict[str, Any] = {
                        "call_id": call_id,
                        "tool_name": name,
                        "command": cmd,
                        "input": args,
                    }
                    if edited:
                        payload["edited_paths"] = edited
                    pending_calls.append({"call_id": call_id, "name": name, "command": cmd, "cmd_like": cmd_like})
                    events.append(SessionEvent(
                        event_id=f"{call_id}:call",
                        sequence_number=step * 100 + idx,
                        event_type="command_call" if cmd_like else "tool_call",
                        role="assistant",
                        content=cmd or "",
                        occurred_at=ts,
                        payload=payload,
                    ))
                continue

            if source == "MODEL" and ev_kind == "GENERIC":
                call = pending_calls.popleft() if pending_calls else {}
                out = str(item.get("content") or "")
                exit_code = item.get("exit_code")
                exit_code = exit_code if isinstance(exit_code, int) and not isinstance(exit_code, bool) else None
                cmd_like = bool(call.get("cmd_like"))
                cid = str(call.get("call_id") or f"agy:step:{step}")
                events.append(SessionEvent(
                    event_id=f"{cid}:result",
                    sequence_number=step * 100,
                    event_type="command_result" if cmd_like else "tool_result",
                    role="tool",
                    content=out,
                    occurred_at=ts,
                    payload={
                        "call_id": cid,
                        "tool_name": call.get("name"),
                        "command": call.get("command"),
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
    cwd = cwd_hint or _infer_repo_cwd(observed_paths, repo_roots)
    if cwd:
        # Backfill cwd on command events that lacked explicit workdir
        patched: list[SessionEvent] = []
        for ev in events:
            if ev.event_type in {"command_call", "command_result"} and not ev.payload.get("cwd"):
                patched.append(SessionEvent(
                    event_id=ev.event_id,
                    sequence_number=ev.sequence_number,
                    event_type=ev.event_type,
                    role=ev.role,
                    content=ev.content,
                    occurred_at=ev.occurred_at,
                    payload={**ev.payload, "cwd": cwd},
                    content_sha256=ev.content_sha256,
                ))
            else:
                patched.append(ev)
        events = patched
    return SessionTranscript(
        provider="antigravity",
        session_id=session_id,
        cwd=cwd,
        events=tuple(events),
        source_path=str(path),
        model=model,
        updated_at=updated_at,
    )


def discover_antigravity_files(home: str | Path | None = None, *, limit: int = 100) -> list[Path]:
    root = antigravity_brain_dir(home)
    if not root.exists():
        return []
    files: list[Path] = []
    try:
        for entry in root.iterdir():
            if not entry.is_dir():
                continue
            cand = entry / ".system_generated" / "logs" / "transcript_full.jsonl"
            if cand.is_file():
                files.append(cand)
    except OSError:
        return []
    files.sort(key=lambda p: p.stat().st_mtime if p.exists() else 0.0, reverse=True)
    return files[:limit]
