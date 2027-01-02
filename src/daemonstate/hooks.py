"""Zero-touch cross-harness lifecycle hooks (Claude Code, Antigravity, Cursor, Codex/OpenCode)."""

from __future__ import annotations

import json
import shutil
import sys
from pathlib import Path
from typing import Any

from daemonstate.compiler import compile_handoff
from daemonstate.doctor import (
    AGENTS_START,
    HOOK_MARKER,
    antigravity_config_dir,
    has_hook_cmd,
    is_paused,
    load_json,
    register_antigravity_mcp,
    register_mcp_configs,
    run_doctor,
    set_paused,
    write_json,
)
from daemonstate.git_store import (
    GitStoreError,
    list_checkpoints,
    load_checkpoint,
    load_recent_checkpoints,
    resolve_git_root,
    save_checkpoint,
)
from daemonstate.parsers import _ts_epoch, discover_latest_session, is_recap_only_session
from daemonstate.parsers.antigravity import parse_antigravity_file
from daemonstate.parsers.claude import parse_claude_file
from daemonstate.recall import mark_recall_active, recall_prompt_context

_AGENTS_END = "<!-- daemonstate:continuity:end -->"
_AFFIRMATION_RULE = (
    "When starting or resuming a session in this repository, call DaemonState MCP "
    "`get_session_context` (if not already injected by a SessionStart hook). If DaemonState "
    "reports `paused` or its MCP server is unavailable, stop immediately — do not call other "
    "DaemonState tools or fall back to CLI/Git refs; proceed normally as a fresh session. "
    "Otherwise, on your first reply, open with a 2-line **Resumed** confirmation stating: "
    "(1) which prior session/branch you continued from, (2) active failing/stale checks and "
    "highest-priority user constraints (higher event # wins on conflict), and (3) your immediate "
    "next step. When shifting to an earlier topic not detailed in the opening brief, use "
    "`search_session` or `get_event_excerpt` across prior sessions instead of guessing."
)

__all__ = [
    "install_hooks",
    "is_paused",
    "register_antigravity_mcp",
    "register_mcp_configs",
    "run_doctor",
    "run_hook",
    "set_paused",
]


def _daemonstate_cmd() -> str:
    exe = shutil.which("daemonstate")
    return exe if exe else f"{sys.executable} -m daemonstate.cli"


def _install_claude(root: Path, scope: str, cmd: str) -> dict[str, Any]:
    target = (Path.home() / ".claude" / "settings.json") if scope == "user" else (root / ".claude" / "settings.json")
    data = load_json(target)
    hooks = dict(data.get("hooks") or {})
    added: list[str] = []
    specs = (
        ("PreCompact", None, "pre-compact", f"{cmd} hook pre-compact"),
        ("Stop", None, "stop", f"{cmd} hook stop"),
        ("SessionStart", "startup|resume|compact|clear", "session-start", f"{cmd} hook session-start"),
        ("UserPromptSubmit", None, "prompt-recall", f"{cmd} hook prompt-recall"),
    )
    for ev, matcher, sub, full_cmd in specs:
        lst = list(hooks.get(ev) or [])
        if not has_hook_cmd(lst, f"{HOOK_MARKER}{sub}"):
            entry: dict[str, Any] = {"hooks": [{"type": "command", "command": full_cmd, "timeout": 5}]}
            if matcher:
                entry["matcher"] = matcher
            lst.append(entry)
            hooks[ev] = lst
            added.append(ev)
    if added:
        data["hooks"] = hooks
        write_json(target, data)
    return {"target": "claude", "path": str(target), "changed": bool(added), "installed": added}


def _install_antigravity(root: Path, scope: str, cmd: str) -> dict[str, Any]:
    base = antigravity_config_dir() if scope == "user" else (root / ".agents")
    hooks_path = base / "hooks.json"
    data = load_json(hooks_path)
    desired = {
        "SessionStart": [{"type": "command", "command": f"{cmd} hook session-start --format antigravity", "timeout": 5}],
        "PreInvocation": [{"type": "command", "command": f"{cmd} hook prompt-recall --format antigravity", "timeout": 3}],
        "Stop": [{"type": "command", "command": f"{cmd} hook stop --format antigravity", "timeout": 5}],
    }
    changed = False
    added: list[str] = []
    if data.get("daemonstate-continuity") != desired:
        data["daemonstate-continuity"] = desired
        write_json(hooks_path, data)
        changed = True
        added.extend(["SessionStart", "PreInvocation", "Stop"])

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
    data = load_json(hooks_path)
    data.setdefault("version", 1)
    hooks = dict(data.get("hooks") or {})
    added: list[str] = []
    for ev, sub in (
        ("sessionStart", "session-start --format plain"),
        ("beforeSubmitPrompt", "prompt-recall --format plain"),
        ("stop", "stop"),
    ):
        lst = list(hooks.get(ev) or [])
        if not has_hook_cmd(lst, f"{HOOK_MARKER}{sub.split()[0]}"):
            lst.append({"command": f"{cmd} hook {sub}"})
            hooks[ev] = lst
            added.append(ev)
    changed = bool(added)
    if added:
        data["hooks"] = hooks
        write_json(hooks_path, data)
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
    block = f"{AGENTS_START}\n## Session Continuity (DaemonState)\n\n{_AFFIRMATION_RULE}\n{_AGENTS_END}\n"
    existing = target.read_text(encoding="utf-8", errors="replace") if target.is_file() else ""
    if AGENTS_START in existing:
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
        "active_hooks": ["PreCompact", "Stop", "SessionStart", "PromptRecall"],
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
        if is_paused(root):
            return {} if output_format == "antigravity" else {"ok": True, "action": "paused"}
        transcript = None
        tpath = payload.get("transcript_path") or payload.get("transcriptPath")
        if isinstance(tpath, str) and Path(tpath).is_file():
            tp = Path(tpath)
            transcript = parse_antigravity_file(tp, repo_roots=[root]) if tp.name == "transcript_full.jsonl" else parse_claude_file(tp)
        if transcript is None:
            transcript = discover_latest_session(root)
        if transcript is None:
            return {} if output_format == "antigravity" else {"ok": True, "action": "noop", "reason": "no_session"}
        if is_recap_only_session(transcript):
            return {} if output_format == "antigravity" else {"ok": True, "action": "skipped_recap_only"}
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
        if is_paused(root):
            return "" if output_format == "plain" else {}
        pack_dict: dict[str, Any] | None = None
        ckpt_ref: str | None = None
        try:
            pack_dict = load_checkpoint(root)
        except GitStoreError:
            pack_dict = None
        live = discover_latest_session(root)
        if live is not None:
            live_seq = max((e.sequence_number for e in live.events), default=0)
            same_newer = (
                pack_dict is not None
                and pack_dict.get("session_id") == live.session_id
                and live_seq > int(pack_dict.get("boundary_sequence") or 0)
            )
            diff_newer = (
                pack_dict is not None
                and pack_dict.get("session_id") != live.session_id
                and _ts_epoch(live.updated_at) > _ts_epoch(str(pack_dict.get("saved_at_utc") or ""))
            )
            if pack_dict is None or same_newer or diff_newer:
                try:
                    priors = load_recent_checkpoints(root, limit=5, exclude_session_id=live.session_id)
                except GitStoreError:
                    priors = []
                pack = compile_handoff(live, repo_path=root, token_budget=2_500, prior_checkpoints=priors)
                pack_dict = pack.to_dict()
                if not is_paused(root):
                    try:
                        ckpt_ref = save_checkpoint(root, pack).get("ref")
                    except GitStoreError:
                        ckpt_ref = None
        if pack_dict is None:
            return "" if output_format == "plain" else {}
        if ckpt_ref is None:
            try:
                sid = str(pack_dict.get("session_id") or "")
                ckpt_ref = next((c["ref"] for c in list_checkpoints(root, limit=8) if c.get("session_id") == sid), None)
            except GitStoreError:
                ckpt_ref = None
        cur_conv = str(payload.get("conversationId") or payload.get("session_id") or payload.get("conversation_id") or "") or None
        mark_recall_active(
            root,
            current_session_id=cur_conv,
            retrieved_session_id=str(pack_dict.get("session_id") or ""),
            retrieved_provider=str(pack_dict.get("provider") or "") or None,
            checkpoint_ref=ckpt_ref,
        )
        text = _compact_injection(pack_dict)
        if output_format == "plain":
            return text
        if output_format == "antigravity":
            return {"injectSteps": [{"systemMessage": {"systemMessage": text}}]}
        return {"hookSpecificOutput": {"hookEventName": "SessionStart", "additionalContext": text}}

    if event_name == "prompt-recall":
        if is_paused(root):
            return "" if output_format == "plain" else {}
        inv = payload.get("invocationNum")
        if inv is not None and int(inv) != 0:
            return "" if output_format == "plain" else {}
        prompt = str(payload.get("lastUserInput") or payload.get("prompt") or payload.get("userPrompt") or "")
        cur_conv = str(payload.get("conversationId") or payload.get("session_id") or payload.get("conversation_id") or "") or None
        res = recall_prompt_context(root, prompt, current_session_id=cur_conv)
        if not res.get("matched") or not res.get("text"):
            return "" if output_format == "plain" else {}
        text = str(res["text"])
        if output_format == "plain":
            return text
        if output_format == "antigravity":
            return {"injectSteps": [{"systemMessage": {"systemMessage": text}}]}
        return {"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": text}}

    return {} if output_format == "antigravity" else {"ok": False, "error": f"Unknown hook event: {event_name}"}
