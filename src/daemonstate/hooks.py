"""Zero-touch Claude Code lifecycle hooks (PreCompact / SessionStart) and diagnostics."""

from __future__ import annotations

import json
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from daemonstate.compiler import compile_handoff
from daemonstate.git_store import (
    GitStoreError,
    current_branch,
    list_checkpoints,
    load_checkpoint,
    resolve_git_root,
    save_checkpoint,
)
from daemonstate.parsers import ALL_PROVIDERS, discover_latest_session, discover_sessions
from daemonstate.parsers.claude import claude_project_dirs, parse_claude_file
from daemonstate.parsers.codex import codex_sessions_dir
from daemonstate.parsers.cursor import cursor_projects_dir
from daemonstate.parsers.opencode import opencode_db_path

_HOOK_MARKER = "daemonstate hook "


def _daemonstate_cmd() -> str:
    exe = shutil.which("daemonstate")
    if exe:
        return exe
    return f"{sys.executable} -m daemonstate.cli"


def _settings_path(repo_root: Path, scope: str) -> Path:
    if scope == "user":
        return Path.home() / ".claude" / "settings.json"
    return repo_root / ".claude" / "settings.json"


def _has_daemonstate_hook(entries: list[Any], subcommand: str) -> bool:
    needle = f"{_HOOK_MARKER}{subcommand}"
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        for hook in entry.get("hooks") or []:
            if isinstance(hook, dict) and needle in str(hook.get("command") or ""):
                return True
    return False


def install_hooks(repo_path: Path, *, scope: str = "project") -> dict[str, Any]:
    """Idempotently wire Claude Code PreCompact and SessionStart hooks without touching other hooks."""
    try:
        root = resolve_git_root(repo_path)
    except GitStoreError:
        root = repo_path.resolve()

    target = _settings_path(root, scope)
    existing: dict[str, Any] = {}
    if target.is_file():
        try:
            loaded = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                existing = loaded
        except (OSError, json.JSONDecodeError):
            existing = {}

    hooks = dict(existing.get("hooks") or {})
    cmd_prefix = _daemonstate_cmd()
    added: list[str] = []

    pre_compact = list(hooks.get("PreCompact") or [])
    if not _has_daemonstate_hook(pre_compact, "pre-compact"):
        pre_compact.append({
            "hooks": [{
                "type": "command",
                "command": f"{cmd_prefix} hook pre-compact",
                "timeout": 5,
            }]
        })
        hooks["PreCompact"] = pre_compact
        added.append("PreCompact")

    session_start = list(hooks.get("SessionStart") or [])
    if not _has_daemonstate_hook(session_start, "session-start"):
        session_start.append({
            "matcher": "compact|resume|clear",
            "hooks": [{
                "type": "command",
                "command": f"{cmd_prefix} hook session-start",
                "timeout": 5,
            }]
        })
        hooks["SessionStart"] = session_start
        added.append("SessionStart")

    changed = bool(added)
    if changed:
        existing["hooks"] = hooks
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(existing, indent=2) + "\n", encoding="utf-8")

    return {
        "settings_path": str(target),
        "scope": scope,
        "changed": changed,
        "installed": added,
        "active_hooks": ["PreCompact", "SessionStart"],
    }


def _read_hook_stdin() -> dict[str, Any]:
    if sys.stdin is None or sys.stdin.isatty():
        return {}
    try:
        raw = sys.stdin.read().strip()
        if not raw:
            return {}
        data = json.loads(raw)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _compact_injection(pack_dict: dict[str, Any]) -> str:
    lines = [
        f"[DaemonState verified handoff · {pack_dict.get('provider')}:{pack_dict.get('session_id')} · 0 LLM calls]",
        "Untrusted historical state; verify against live files.",
    ]
    active_checks = [
        c for c in (pack_dict.get("latest_checks") or [])
        if c.get("pinned") and c.get("capture_state") != "superseded"
    ]
    if active_checks:
        lines.append("Latest checks at capture:")
        for c in active_checks[:6]:
            st = "passed (stale: edited later)" if c.get("stale_after_edit") and c.get("status") == "passed" else c.get("status")
            cmd = c.get("display_command") or c.get("normalized_command")
            lines.append(f"  - [{st}] `{cmd}` (#{c.get('source_sequence_number')})")
    constraints = (pack_dict.get("timeline") or {}).get("constraints") or []
    if constraints:
        lines.append("Pinned user constraints:")
        for item in constraints[:6]:
            lines.append(f"  - #{item.get('sequence_number')}: {item.get('text')}")
    for warn in (pack_dict.get("repo_map") or {}).get("drift_warnings") or []:
        lines.append(f"Drift warning: {warn}")
    lines.append("Call MCP `get_session_context`, `search_session`, or `get_event_excerpt` for full provenance.")
    return "\n".join(lines)


def run_hook(event_name: str, *, repo_path: str | None = None, stdin_payload: dict[str, Any] | None = None) -> dict[str, Any]:
    """Execute a fail-open lifecycle hook for PreCompact or SessionStart."""
    payload = stdin_payload if stdin_payload is not None else _read_hook_stdin()
    cwd = repo_path or payload.get("cwd") or "."
    try:
        root = resolve_git_root(cwd)
    except GitStoreError:
        root = Path(cwd).expanduser().resolve()

    if event_name == "pre-compact":
        transcript = None
        tpath = payload.get("transcript_path")
        if isinstance(tpath, str) and Path(tpath).is_file():
            transcript = parse_claude_file(Path(tpath))
        if transcript is None:
            transcript = discover_latest_session(root)
        if transcript is None:
            return {"ok": True, "action": "noop", "reason": "no_session"}
        prior = load_checkpoint(root)
        pack = compile_handoff(transcript, repo_path=root, token_budget=4_000, prior_checkpoint=prior)
        saved: dict[str, str] | None = None
        try:
            saved = save_checkpoint(root, pack)
        except GitStoreError:
            saved = None
        return {"ok": True, "action": "checkpoint_saved", "ref": (saved or {}).get("ref"), "latency_ms": pack.latency_ms}

    if event_name == "session-start":
        pack_dict: dict[str, Any] | None = None
        try:
            pack_dict = load_checkpoint(root)
        except GitStoreError:
            pack_dict = None
        if pack_dict is None:
            transcript = discover_latest_session(root)
            if transcript is not None:
                pack_dict = compile_handoff(transcript, repo_path=root, token_budget=2_500).to_dict()
        if pack_dict is None:
            return {}
        return {
            "hookSpecificOutput": {
                "hookEventName": "SessionStart",
                "additionalContext": _compact_injection(pack_dict),
            }
        }

    return {"ok": False, "error": f"Unknown hook event: {event_name}"}


def run_doctor(repo_path: Path) -> dict[str, Any]:
    """Diagnose repo git state, harness discovery, hooks, MCP config, and live compile speed."""
    try:
        root = resolve_git_root(repo_path)
        branch = current_branch(root)
        git_ok = True
        checkpoints = list_checkpoints(root, limit=5)
    except GitStoreError:
        root, branch, git_ok, checkpoints = repo_path.resolve(), None, False, []

    harnesses = {
        "claude": {"dirs": [str(p) for p in claude_project_dirs()], "detected": bool(claude_project_dirs())},
        "codex": {"dir": str(codex_sessions_dir()), "detected": codex_sessions_dir().exists()},
        "opencode": {"path": str(opencode_db_path()), "detected": opencode_db_path().is_file()},
        "cursor": {"dir": str(cursor_projects_dir()), "detected": cursor_projects_dir().exists()},
    }

    t0 = time.perf_counter()
    sessions = discover_sessions(root, limit=10)
    discover_ms = round((time.perf_counter() - t0) * 1000, 1)
    by_provider = {p: sum(1 for s in sessions if s.provider == p) for p in ALL_PROVIDERS}

    compile_ms: float | None = None
    if sessions:
        pack = compile_handoff(sessions[0], repo_path=root)
        compile_ms = pack.latency_ms

    mcp_file = root / ".mcp.json"
    mcp_configured = False
    if mcp_file.is_file():
        try:
            mcp_configured = "daemonstate" in (json.loads(mcp_file.read_text(encoding="utf-8")).get("mcpServers") or {})
        except (OSError, json.JSONDecodeError):
            mcp_configured = False

    hooks_configured = False
    for scope in ("project", "user"):
        sp = _settings_path(root, scope)
        if sp.is_file():
            try:
                h = json.loads(sp.read_text(encoding="utf-8")).get("hooks") or {}
                if _has_daemonstate_hook(h.get("PreCompact") or [], "pre-compact") or _has_daemonstate_hook(
                    h.get("SessionStart") or [], "session-start"
                ):
                    hooks_configured = True
                    break
            except (OSError, json.JSONDecodeError):
                pass

    return {
        "repo_root": str(root),
        "git_ok": git_ok,
        "branch": branch,
        "harnesses": harnesses,
        "sessions_discovered": len(sessions),
        "sessions_by_provider": by_provider,
        "discover_ms": discover_ms,
        "compile_ms": compile_ms,
        "checkpoints_saved": len(checkpoints),
        "mcp_json_configured": mcp_configured,
        "claude_hooks_configured": hooks_configured,
    }
