"""Diagnostics (`doctor`), universal MCP registration, and per-repo pause/resume state."""

from __future__ import annotations

import json
import os
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from daemonstate.compiler import compile_handoff
from daemonstate.git_store import GitStoreError, current_branch, list_checkpoints, resolve_git_root
from daemonstate.parsers import ALL_PROVIDERS, discover_sessions
from daemonstate.parsers.antigravity import antigravity_brain_dir
from daemonstate.parsers.claude import claude_project_dirs
from daemonstate.parsers.codex import codex_sessions_dir
from daemonstate.parsers.cursor import cursor_projects_dir
from daemonstate.parsers.opencode import opencode_db_path

HOOK_MARKER = "daemonstate hook "
AGENTS_START = "<!-- daemonstate:continuity:start -->"


def antigravity_config_dir() -> Path:
    return Path(os.environ.get("ANTIGRAVITY_CONFIG_DIR") or (Path.home() / ".gemini" / "config")).expanduser()


def load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def has_hook_cmd(entries: list[Any], needle: str) -> bool:
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if needle in str(entry.get("command") or ""):
            return True
        for hook in entry.get("hooks") or []:
            if isinstance(hook, dict) and needle in str(hook.get("command") or ""):
                return True
    return False


def _pause_marker(repo_root: Path) -> Path:
    git_dir = repo_root / ".git"
    return (git_dir / "daemonstate-paused") if git_dir.is_dir() else (repo_root / ".daemonstate-paused")


def is_paused(repo_path: Path) -> bool:
    try:
        root = resolve_git_root(repo_path)
    except GitStoreError:
        root = repo_path.resolve()
    try:
        return _pause_marker(root).is_file()
    except OSError:
        return False


def set_paused(repo_path: Path, paused: bool) -> dict[str, Any]:
    """Pause or resume automatic checkpoint capture for this repo (stored inside .git/)."""
    try:
        root = resolve_git_root(repo_path)
    except GitStoreError:
        root = repo_path.resolve()
    marker = _pause_marker(root)
    if paused:
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text("paused\n", encoding="utf-8")
    elif marker.exists():
        marker.unlink()
    return {"repo_root": str(root), "paused": paused, "marker": str(marker)}


def mcp_server_entry() -> dict[str, Any]:
    exe = shutil.which("daemonstate") or sys.executable
    return (
        {"command": exe, "args": ["mcp"]}
        if Path(exe).name == "daemonstate"
        else {"command": sys.executable, "args": ["-m", "daemonstate.cli", "mcp"]}
    )


def register_antigravity_mcp(*, config_dir: Path | None = None) -> dict[str, Any]:
    """Idempotently register DaemonState stdio MCP server in Antigravity's mcp_config.json."""
    target = (config_dir or antigravity_config_dir()) / "mcp_config.json"
    data = load_json(target)
    servers = dict(data.get("mcpServers") or {})
    entry = mcp_server_entry()
    changed = servers.get("daemonstate") != entry
    if changed:
        servers["daemonstate"] = entry
        data["mcpServers"] = servers
        write_json(target, data)
    return {"path": str(target), "changed": changed}


def register_mcp_configs(repo_path: Path) -> list[dict[str, Any]]:
    """Idempotently register DaemonState stdio MCP in .mcp.json, .cursor/mcp.json, and Antigravity."""
    try:
        root = resolve_git_root(repo_path)
    except GitStoreError:
        root = repo_path.resolve()
    entry = mcp_server_entry()
    targets = (
        ("project", root / ".mcp.json"),
        ("cursor", root / ".cursor" / "mcp.json"),
        ("antigravity", antigravity_config_dir() / "mcp_config.json"),
    )
    results: list[dict[str, Any]] = []
    for name, target in targets:
        data = load_json(target)
        servers = dict(data.get("mcpServers") or {})
        changed = servers.get("daemonstate") != entry
        if changed:
            servers["daemonstate"] = entry
            data["mcpServers"] = servers
            write_json(target, data)
        results.append({"target": name, "path": str(target), "changed": changed})
    return results


def _safe_exists(path: Path) -> bool:
    try:
        return path.exists()
    except OSError:
        return False


def run_doctor(repo_path: Path) -> dict[str, Any]:
    """Diagnose repo git state, all 5 local harnesses, hooks, MCP configs, pause state, and compile speed."""
    try:
        root = resolve_git_root(repo_path)
        branch = current_branch(root)
        git_ok = True
        checkpoints = list_checkpoints(root, limit=5)
    except GitStoreError:
        root, branch, git_ok, checkpoints = repo_path.resolve(), None, False, []

    harnesses = {
        "claude": {"dirs": [str(p) for p in claude_project_dirs()], "detected": bool(claude_project_dirs())},
        "codex": {"dir": str(codex_sessions_dir()), "detected": _safe_exists(codex_sessions_dir())},
        "opencode": {"path": str(opencode_db_path()), "detected": _safe_exists(opencode_db_path())},
        "cursor": {"dir": str(cursor_projects_dir()), "detected": _safe_exists(cursor_projects_dir())},
        "antigravity": {"dir": str(antigravity_brain_dir()), "detected": _safe_exists(antigravity_brain_dir())},
    }
    t0 = time.perf_counter()
    sessions = discover_sessions(root, limit=10)
    discover_ms = round((time.perf_counter() - t0) * 1000, 1)
    by_provider = {p: sum(1 for s in sessions if s.provider == p) for p in ALL_PROVIDERS}
    compile_ms = compile_handoff(sessions[0], repo_path=root).latency_ms if sessions else None

    mcp_configured = "daemonstate" in (load_json(root / ".mcp.json").get("mcpServers") or {})
    cursor_mcp = "daemonstate" in (load_json(root / ".cursor" / "mcp.json").get("mcpServers") or {})
    agy_mcp_configured = "daemonstate" in (load_json(antigravity_config_dir() / "mcp_config.json").get("mcpServers") or {})
    claude_hooks = any(
        has_hook_cmd((load_json(p).get("hooks") or {}).get("PreCompact") or [], HOOK_MARKER)
        or has_hook_cmd((load_json(p).get("hooks") or {}).get("SessionStart") or [], HOOK_MARKER)
        for p in (root / ".claude" / "settings.json", Path.home() / ".claude" / "settings.json")
    )
    agy_hooks = any(
        "daemonstate-continuity" in load_json(p)
        for p in (root / ".agents" / "hooks.json", antigravity_config_dir() / "hooks.json")
    )
    cursor_hooks = any(
        has_hook_cmd((load_json(p).get("hooks") or {}).get("sessionStart") or [], HOOK_MARKER)
        for p in (root / ".cursor" / "hooks.json", Path.home() / ".cursor" / "hooks.json")
    )
    agents_file = root / "AGENTS.md"
    agents_md = agents_file.is_file() and AGENTS_START in agents_file.read_text(encoding="utf-8", errors="replace")
    return {
        "repo_root": str(root), "git_ok": git_ok, "branch": branch, "harnesses": harnesses,
        "sessions_discovered": len(sessions), "sessions_by_provider": by_provider,
        "discover_ms": discover_ms, "compile_ms": compile_ms, "checkpoints_saved": len(checkpoints),
        "paused": is_paused(root),
        "mcp_json_configured": mcp_configured, "antigravity_mcp_configured": agy_mcp_configured,
        "cursor_mcp_configured": cursor_mcp,
        "claude_hooks_configured": claude_hooks, "antigravity_hooks_configured": agy_hooks,
        "cursor_hooks_configured": cursor_hooks, "agents_md_configured": agents_md,
    }
