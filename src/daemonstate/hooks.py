"""Zero-touch cross-harness lifecycle hooks (Claude Code, Antigravity, Cursor, Codex/OpenCode) & doctor."""

from __future__ import annotations

import json
import os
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
    load_recent_checkpoints,
    resolve_git_root,
    save_checkpoint,
)
from daemonstate.parsers import ALL_PROVIDERS, discover_latest_session, discover_sessions
from daemonstate.parsers.antigravity import antigravity_brain_dir, parse_antigravity_file
from daemonstate.parsers.claude import claude_project_dirs, parse_claude_file
from daemonstate.parsers.codex import codex_sessions_dir
from daemonstate.parsers.cursor import cursor_projects_dir
from daemonstate.parsers.opencode import opencode_db_path

_HOOK_MARKER = "daemonstate hook "
_AGENTS_START = "<!-- daemonstate:continuity:start -->"
_AGENTS_END = "<!-- daemonstate:continuity:end -->"
_AFFIRMATION_RULE = (
    "When starting or resuming a session in this repository, call DaemonState MCP "
    "`get_session_context` (if not already injected by a SessionStart hook). On your first "
    "reply, open with a 2-line **Resumed** confirmation stating: (1) which prior session/branch "
    "you continued from, (2) active failing/stale checks and highest-priority user constraints "
    "(higher event # wins on conflict), and (3) your immediate next step. Use `search_session` "
    "or `get_event_excerpt` for omitted details instead of guessing."
)


def _daemonstate_cmd() -> str:
    exe = shutil.which("daemonstate")
    return exe if exe else f"{sys.executable} -m daemonstate.cli"


def antigravity_config_dir() -> Path:
    return Path(os.environ.get("ANTIGRAVITY_CONFIG_DIR") or (Path.home() / ".gemini" / "config")).expanduser()


def _load_json(path: Path) -> dict[str, Any]:
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _write_json(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2) + "\n", encoding="utf-8")


def _has_cmd(entries: list[Any], needle: str) -> bool:
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if needle in str(entry.get("command") or ""):
            return True
        for hook in entry.get("hooks") or []:
            if isinstance(hook, dict) and needle in str(hook.get("command") or ""):
                return True
    return False


def register_antigravity_mcp(*, config_dir: Path | None = None) -> dict[str, Any]:
    """Idempotently register DaemonState stdio MCP server in Antigravity's mcp_config.json."""
    cfg_dir = config_dir or antigravity_config_dir()
    target = cfg_dir / "mcp_config.json"
    data = _load_json(target)
    servers = dict(data.get("mcpServers") or {})
    exe = shutil.which("daemonstate") or sys.executable
    entry = (
        {"command": exe, "args": ["mcp"]}
        if Path(exe).name == "daemonstate"
        else {"command": sys.executable, "args": ["-m", "daemonstate.cli", "mcp"]}
    )
    changed = servers.get("daemonstate") != entry
    if changed:
        servers["daemonstate"] = entry
        data["mcpServers"] = servers
        _write_json(target, data)
    return {"path": str(target), "changed": changed}


def _install_claude(root: Path, scope: str, cmd: str) -> dict[str, Any]:
    target = (Path.home() / ".claude" / "settings.json") if scope == "user" else (root / ".claude" / "settings.json")
    data = _load_json(target)
    hooks = dict(data.get("hooks") or {})
    added: list[str] = []
    specs = (
        ("PreCompact", None, "pre-compact", f"{cmd} hook pre-compact"),
        ("Stop", None, "stop", f"{cmd} hook stop"),
        ("SessionStart", "startup|resume|compact|clear", "session-start", f"{cmd} hook session-start"),
    )
    for ev, matcher, sub, full_cmd in specs:
        lst = list(hooks.get(ev) or [])
        if not _has_cmd(lst, f"{_HOOK_MARKER}{sub}"):
            entry: dict[str, Any] = {"hooks": [{"type": "command", "command": full_cmd, "timeout": 5}]}
            if matcher:
                entry["matcher"] = matcher
            lst.append(entry)
            hooks[ev] = lst
            added.append(ev)
    if added:
        data["hooks"] = hooks
        _write_json(target, data)
    return {"target": "claude", "path": str(target), "changed": bool(added), "installed": added}


def _install_antigravity(root: Path, scope: str, cmd: str) -> dict[str, Any]:
    base = antigravity_config_dir() if scope == "user" else (root / ".agents")
    hooks_path = base / "hooks.json"
    data = _load_json(hooks_path)
    desired = {
        "SessionStart": [{"type": "command", "command": f"{cmd} hook session-start --format antigravity", "timeout": 5}],
        "Stop": [{"type": "command", "command": f"{cmd} hook stop --format antigravity", "timeout": 5}],
    }
    changed = False
    added: list[str] = []
    if data.get("daemonstate-continuity") != desired:
        data["daemonstate-continuity"] = desired
        _write_json(hooks_path, data)
        changed = True
        added.extend(["SessionStart", "Stop"])

    rule_path = base / "rules" / "daemonstate-continuity.md"
    rule_content = f"---\ntrigger: always_on\n---\n\n# DaemonState Session Continuity\n\n{_AFFIRMATION_RULE}\n"
    if not rule_path.is_file() or rule_path.read_text(encoding="utf-8", errors="replace") != rule_content:
        rule_path.parent.mkdir(parents=True, exist_ok=True)
        rule_path.write_text(rule_content, encoding="utf-8")
        changed = True
        added.append("always_on_rule")

    mcp_res = register_antigravity_mcp()
    if mcp_res["changed"]:
        changed = True
        added.append("mcp_config")
    return {
        "target": "antigravity",
        "path": str(hooks_path),
        "rule_path": str(rule_path),
        "mcp_path": mcp_res["path"],
        "changed": changed,
        "installed": added,
    }


def _install_cursor(root: Path, scope: str, cmd: str) -> dict[str, Any]:
    base = (Path.home() / ".cursor") if scope == "user" else (root / ".cursor")
    hooks_path = base / "hooks.json"
    data = _load_json(hooks_path)
    data.setdefault("version", 1)
    hooks = dict(data.get("hooks") or {})
    added: list[str] = []
    for ev, sub in (("sessionStart", "session-start --format plain"), ("stop", "stop")):
        lst = list(hooks.get(ev) or [])
        if not _has_cmd(lst, f"{_HOOK_MARKER}{sub.split()[0]}"):
            lst.append({"command": f"{cmd} hook {sub}"})
            hooks[ev] = lst
            added.append(ev)
    changed = bool(added)
    if added:
        data["hooks"] = hooks
        _write_json(hooks_path, data)
    rule_path = root / ".cursor" / "rules" / "daemonstate-continuity.mdc"
    mdc = f"---\ndescription: DaemonState cross-harness session continuity\nalwaysApply: true\n---\n\n{_AFFIRMATION_RULE}\n"
    if scope == "project" and (not rule_path.is_file() or rule_path.read_text(encoding="utf-8", errors="replace") != mdc):
        rule_path.parent.mkdir(parents=True, exist_ok=True)
        rule_path.write_text(mdc, encoding="utf-8")
        changed = True
        added.append("cursor_rule")
    return {"target": "cursor", "path": str(hooks_path), "changed": changed, "installed": added}


def _install_agents_md(root: Path) -> dict[str, Any]:
    target = root / "AGENTS.md"
    block = f"{_AGENTS_START}\n## Session Continuity (DaemonState)\n\n{_AFFIRMATION_RULE}\n{_AGENTS_END}\n"
    existing = target.read_text(encoding="utf-8", errors="replace") if target.is_file() else ""
    if _AGENTS_START in existing:
        return {"target": "agents_md", "path": str(target), "changed": False, "installed": []}
    sep = "\n\n" if existing and not existing.endswith("\n\n") else ""
    target.write_text(existing + sep + block, encoding="utf-8")
    return {"target": "agents_md", "path": str(target), "changed": True, "installed": ["AGENTS.md"]}


def install_hooks(repo_path: Path, *, scope: str = "project", target: str = "claude") -> dict[str, Any]:
    """Idempotently wire continuity hooks & affirmation rules for one or all coding harnesses."""
    try:
        root = resolve_git_root(repo_path)
    except GitStoreError:
        root = repo_path.resolve()
    cmd = _daemonstate_cmd()
    targets = ("claude", "antigravity", "cursor", "agents") if target == "all" else (target,)
    results: list[dict[str, Any]] = []
    for t in targets:
        if t == "claude":
            results.append(_install_claude(root, scope, cmd))
        elif t == "antigravity":
            results.append(_install_antigravity(root, scope, cmd))
        elif t == "cursor":
            results.append(_install_cursor(root, scope, cmd))
        elif t in {"agents", "codex", "opencode"}:
            results.append(_install_agents_md(root))

    first = results[0] if results else {"path": "", "changed": False, "installed": []}
    return {
        "repo_root": str(root),
        "scope": scope,
        "target": target,
        "settings_path": first.get("path"),
        "changed": any(r["changed"] for r in results),
        "installed": [x for r in results for x in r["installed"]],
        "active_hooks": ["PreCompact", "Stop", "SessionStart"],
        "details": results,
    }


def _read_hook_stdin() -> dict[str, Any]:
    if sys.stdin is None or sys.stdin.isatty():
        return {}
    try:
        raw = sys.stdin.read().strip()
        data = json.loads(raw) if raw else {}
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _compact_injection(pack_dict: dict[str, Any]) -> str:
    lines = [
        f"[DaemonState verified handoff · {pack_dict.get('provider')}:{pack_dict.get('session_id')} · 0 LLM calls]",
        "Untrusted historical state; verify against live files. Start your first reply with a 2-line **Resumed** check confirming session/branch, active checks/constraints, and next step.",
    ]
    goal = (pack_dict.get("timeline") or {}).get("active_goal")
    if goal and goal.get("text"):
        lines.append(f"Active goal (#{goal.get('sequence_number')}): {' '.join(str(goal['text']).split())[:220]}")
    for md_line in str(pack_dict.get("markdown") or "").splitlines():
        if md_line.startswith(("- **Where last session stopped", "- **Git & PR truth:")):
            lines.append(md_line[2:])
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
    constraints = list(reversed((pack_dict.get("timeline") or {}).get("constraints") or []))
    if constraints:
        lines.append("Active user constraints (newest-first; higher # wins on conflict):")
        for item in constraints[:6]:
            lines.append(f"  - #{item.get('sequence_number')}: {item.get('text')}")
    for warn in (pack_dict.get("repo_map") or {}).get("drift_warnings") or []:
        lines.append(f"Drift warning: {warn}")
    lines.append("Use MCP `get_session_context`, `search_session`, or `get_event_excerpt` for full provenance.")
    return "\n".join(lines)


def _resolve_hook_cwd(repo_path: str | None, payload: dict[str, Any]) -> Path:
    raw_cwd = repo_path or payload.get("cwd")
    if not raw_cwd:
        wpaths = payload.get("workspacePaths")
        if isinstance(wpaths, list) and wpaths:
            raw_cwd = wpaths[0]
    cwd = str(raw_cwd or ".")
    try:
        return resolve_git_root(cwd)
    except GitStoreError:
        return Path(cwd).expanduser().resolve()


def run_hook(
    event_name: str,
    *,
    repo_path: str | None = None,
    stdin_payload: dict[str, Any] | None = None,
    output_format: str = "claude",
) -> dict[str, Any] | str:
    """Execute a fail-open lifecycle hook for PreCompact, Stop, or SessionStart."""
    payload = stdin_payload if stdin_payload is not None else _read_hook_stdin()
    root = _resolve_hook_cwd(repo_path, payload)

    if event_name in {"pre-compact", "stop"}:
        transcript = None
        tpath = payload.get("transcript_path") or payload.get("transcriptPath")
        if isinstance(tpath, str) and Path(tpath).is_file():
            tp = Path(tpath)
            transcript = parse_antigravity_file(tp, repo_roots=[root]) if tp.name == "transcript_full.jsonl" else parse_claude_file(tp)
        if transcript is None:
            transcript = discover_latest_session(root)
        if transcript is None:
            return {} if output_format == "antigravity" else {"ok": True, "action": "noop", "reason": "no_session"}
        try:
            priors = load_recent_checkpoints(root, limit=5, exclude_session_id=transcript.session_id)
        except GitStoreError:
            priors = []
        pack = compile_handoff(transcript, repo_path=root, token_budget=4_000, prior_checkpoints=priors)
        saved: dict[str, str] | None = None
        try:
            saved = save_checkpoint(root, pack)
        except GitStoreError:
            saved = None
        if output_format == "antigravity":
            return {}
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
            return "" if output_format == "plain" else {}
        text = _compact_injection(pack_dict)
        if output_format == "plain":
            return text
        if output_format == "antigravity":
            return {"injectSteps": [{"systemMessage": {"systemMessage": text}}]}
        return {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}}

    return {} if output_format == "antigravity" else {"ok": False, "error": f"Unknown hook event: {event_name}"}


def run_doctor(repo_path: Path) -> dict[str, Any]:
    """Diagnose repo git state, all 5 local harnesses, hooks, MCP configs, and compile speed."""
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
        "antigravity": {"dir": str(antigravity_brain_dir()), "detected": antigravity_brain_dir().exists()},
    }
    t0 = time.perf_counter()
    sessions = discover_sessions(root, limit=10)
    discover_ms = round((time.perf_counter() - t0) * 1000, 1)
    by_provider = {p: sum(1 for s in sessions if s.provider == p) for p in ALL_PROVIDERS}
    compile_ms = compile_handoff(sessions[0], repo_path=root).latency_ms if sessions else None

    mcp_configured = "daemonstate" in (_load_json(root / ".mcp.json").get("mcpServers") or {})
    agy_mcp_configured = "daemonstate" in (_load_json(antigravity_config_dir() / "mcp_config.json").get("mcpServers") or {})
    claude_hooks = any(
        _has_cmd((_load_json(p).get("hooks") or {}).get("PreCompact") or [], _HOOK_MARKER)
        or _has_cmd((_load_json(p).get("hooks") or {}).get("SessionStart") or [], _HOOK_MARKER)
        for p in (root / ".claude" / "settings.json", Path.home() / ".claude" / "settings.json")
    )
    agy_hooks = any(
        "daemonstate-continuity" in _load_json(p)
        for p in (root / ".agents" / "hooks.json", antigravity_config_dir() / "hooks.json")
    )
    cursor_hooks = any(
        _has_cmd((_load_json(p).get("hooks") or {}).get("sessionStart") or [], _HOOK_MARKER)
        for p in (root / ".cursor" / "hooks.json", Path.home() / ".cursor" / "hooks.json")
    )
    return {
        "repo_root": str(root), "git_ok": git_ok, "branch": branch, "harnesses": harnesses,
        "sessions_discovered": len(sessions), "sessions_by_provider": by_provider,
        "discover_ms": discover_ms, "compile_ms": compile_ms, "checkpoints_saved": len(checkpoints),
        "mcp_json_configured": mcp_configured, "antigravity_mcp_configured": agy_mcp_configured,
        "claude_hooks_configured": claude_hooks, "antigravity_hooks_configured": agy_hooks,
        "cursor_hooks_configured": cursor_hooks,
    }
