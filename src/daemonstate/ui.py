"""Zero-dependency TTY-aware terminal UI for DaemonState CLI (clean plain text when piped)."""

from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any


def _use_color() -> bool:
    if os.environ.get("NO_COLOR"):
        return False
    if os.environ.get("FORCE_COLOR"):
        return True
    try:
        return bool(sys.stdout.isatty())
    except Exception:
        return False


def _style(text: str, code: str, *, color: bool) -> str:
    return f"\033[{code}m{text}\033[0m" if color else text


def _badge(ok: bool, label: str, *, warn: bool = False, color: bool) -> str:
    if ok:
        return _style(f"✓ {label}", "32", color=color)
    if warn:
        return _style(f"⚠ {label}", "33", color=color)
    return _style(f"✗ {label}", "31", color=color)


def _header(title: str, subtitle: str, *, color: bool) -> list[str]:
    bar = _style("◆ DaemonState", "1;36", color=color)
    sep = _style("·", "2", color=color)
    return [
        f"{bar} {sep} {_style(title, '1', color=color)}  {_style(subtitle, '2', color=color)}",
        _style("─" * 64, "2", color=color),
    ]


def render_doctor(report: dict[str, Any], *, color: bool | None = None) -> str:
    c = _use_color() if color is None else color
    lines = _header("Doctor", str(report["repo_root"]), color=c)

    git_str = f"ok ({report['branch']})" if report["git_ok"] else "not a git repo"
    lines.append(f"  {'Git repo':<16} {_badge(bool(report['git_ok']), git_str, color=c)}")

    detected = [name for name, info in report["harnesses"].items() if info["detected"]]
    h_label = ", ".join(detected) if detected else "none detected"
    lines.append(f"  {'Harnesses':<16} {_badge(bool(detected), h_label, warn=not detected, color=c)}")

    counts = " · ".join(f"{k}:{v}" for k, v in (report.get("sessions_by_provider") or {}).items() if v) or "0 matched"
    sess_lbl = f"{report['sessions_discovered']} ({counts}) in {report['discover_ms']}ms"
    lines.append(f"  {'Repo sessions':<16} {_badge(report['sessions_discovered'] > 0, sess_lbl, warn=True, color=c)}")

    if report.get("compile_ms") is not None:
        compile_lbl = f"{report['compile_ms']}ms (0 LLM calls)"
        lines.append(f"  {'Live compile':<16} {_badge(True, compile_lbl, color=c)}")

    paused = bool(report.get("paused"))
    cap_lbl = "PAUSED (run `daemonstate resume`)" if paused else "active"
    lines.append(f"  {'Auto-capture':<16} {_badge(not paused, cap_lbl, warn=paused, color=c)}")
    lines.append(f"  {'Checkpoints':<16} {_style(str(report['checkpoints_saved']) + ' saved in refs/daemonstate/checkpoints/*', '36' if report['checkpoints_saved'] else '2', color=c)}")

    mcp_targets = [
        name for name, ok in (
            (".mcp.json", report.get("mcp_json_configured")),
            ("antigravity", report.get("antigravity_mcp_configured")),
            ("cursor", report.get("cursor_mcp_configured")),
        ) if ok
    ]
    mcp_lbl = ", ".join(mcp_targets) if mcp_targets else "not configured (`daemonstate init --write-mcp`)"
    lines.append(f"  {'MCP servers':<16} {_badge(bool(mcp_targets), mcp_lbl, warn=True, color=c)}")

    hook_targets = [
        name for name, ok in (
            ("claude", report.get("claude_hooks_configured")),
            ("antigravity", report.get("antigravity_hooks_configured")),
            ("cursor", report.get("cursor_hooks_configured")),
            ("AGENTS.md", report.get("agents_md_configured")),
        ) if ok
    ]
    hook_lbl = ", ".join(hook_targets) if hook_targets else "none (`daemonstate install-hooks --target all`)"
    lines.append(f"  {'Continuity':<16} {_badge(bool(hook_targets), hook_lbl, warn=True, color=c)}")
    return "\n".join(lines)


def render_init(payload: dict[str, Any], sessions: list[Any], *, color: bool | None = None) -> str:
    c = _use_color() if color is None else color
    lines = _header("Init", str(payload["repo_root"]), color=c)
    disc_lbl = f"{payload['discovered_sessions']} local session(s) discovered"
    lines.append(f"  {_badge(True, disc_lbl, color=c)}")
    for s in sessions[:3]:
        lines.append(f"    {_style('•', '2', color=c)} [{_style(s.provider, '36', color=c)}] {s.session_id} ({len(s.events)} events · {s.updated_at or 'unknown'})")
    mcp_written = payload.get("mcp_written") or ([] if not payload.get("wrote_mcp_json") else [payload["wrote_mcp_json"]])
    if mcp_written:
        lines.append(f"  {_badge(True, f'MCP wired ({len(mcp_written)} config(s)): ' + ', '.join(mcp_written), color=c)}")
    else:
        entry = payload["mcp_config"]["mcpServers"]["daemonstate"]
        cmd = f"{entry['command']} {' '.join(entry['args'])}"
        lines.append(f"  {_style('Tip:', '33', color=c)} Run `daemonstate init --write-mcp --install-hooks` or wire manually:")
        lines.append(f"    Claude Code: claude mcp add -s user daemonstate -- {cmd}")
        lines.append(f"    Codex CLI:   codex mcp add daemonstate -- {cmd}")
    hooks = payload.get("hooks")
    if hooks:
        installed = [d["target"] for d in hooks.get("details") or []]
        lines.append(f"  {_badge(True, 'Continuity hooks active: ' + ', '.join(installed), color=c)}")
    lines.append(f"\n  {_style('Next:', '1', color=c)} daemonstate handoff --copy")
    return "\n".join(lines)


def render_status(
    scope_label: str,
    branch: str,
    root: Path,
    sessions: list[Any],
    saved: list[dict[str, Any]],
    *,
    paused: bool = False,
    color: bool | None = None,
) -> str:
    c = _use_color() if color is None else color
    state_tag = f"branch: {branch}" + (" · PAUSED" if paused else "")
    lines = _header("Status", f"{scope_label} ({state_tag})", color=c)
    lines.append(f"  {_style(f'Local sessions ({len(sessions)})', '1', color=c)}")
    if not sessions:
        lines.append(_style("    (none found for this repository — pass --all to view all repos)", "2", color=c))
    for s in sessions:
        wt_tag = f" · cwd:{Path(s.cwd).name}" if s.cwd and Path(s.cwd).expanduser() != root else ""
        prov = _style(f"{s.provider:<11}", "36", color=c)
        lines.append(f"    {prov} {s.session_id[:36]}  {_style(f'{len(s.events):>4} ev', '2', color=c)}  {s.updated_at or 'unknown'}{wt_tag}")
    lines.append(f"  {_style(f'Saved Git-ref checkpoints ({len(saved)})', '1', color=c)}")
    if not saved:
        lines.append(_style("    (none yet — run `daemonstate handoff`)", "2", color=c))
    for cp in saved:
        lines.append(f"    {_style('•', '32', color=c)} {cp['ref']}  [{cp['provider']}:{cp['session_id'][:12]}]  {cp['estimated_tokens']} tok")
    return "\n".join(lines)


def render_handoff_summary(
    pack: Any,
    saved_ref: dict[str, str] | None,
    out_path: str | None,
    copied: bool,
    want_copy: bool,
    *,
    color: bool | None = None,
) -> str:
    c = _use_color() if color is None else color
    active = sum(1 for ch in pack.latest_checks if ch.get("pinned") and ch.get("capture_state") != "superseded")
    constraints = len(pack.timeline.get("constraints") or [])
    lines = _header("Handoff Compiled", f"{pack.provider}:{pack.session_id}", color=c)
    lines.append(f"  {_badge(True, f'{pack.estimated_tokens:,} tokens in {pack.latency_ms:.1f}ms (0 LLM calls)', color=c)}")
    lines.append(f"  Async polls linked: {pack.stats['async_linked']}  ·  Active checks: {active}  ·  Constraints: {constraints}")
    if saved_ref:
        lines.append(f"  {_style('Checkpoint:', '2', color=c)} {saved_ref['ref']}")
    if out_path:
        lines.append(f"  {_style('Wrote:', '2', color=c)} {out_path}")
    if want_copy:
        lines.append("  " + _badge(copied, "Copied to clipboard" if copied else "Clipboard unavailable; use --out or stdout", warn=not copied, color=c))
    return "\n".join(lines)
