"""DaemonState v2 CLI: init, handoff, status, checkpoints, search, install-hooks, hook, doctor, mcp."""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

from daemonstate.compiler import DEFAULT_TOKEN_BUDGET, compile_handoff
from daemonstate.git_store import (
    GitStoreError,
    current_branch,
    list_checkpoints,
    load_checkpoint,
    load_recent_checkpoints,
    resolve_git_root,
    save_checkpoint,
)
from daemonstate.hooks import install_hooks, register_antigravity_mcp, run_doctor, run_hook
from daemonstate.models import SessionTranscript
from daemonstate.parsers import ALL_PROVIDERS, discover_latest_session, discover_sessions
from daemonstate.parsers.antigravity import parse_antigravity_file
from daemonstate.parsers.claude import parse_claude_file
from daemonstate.parsers.codex import parse_codex_file
from daemonstate.parsers.cursor import parse_cursor_file
from daemonstate.search import search_transcript


def _copy_to_clipboard(text: str) -> bool:
    for cmd in (["pbcopy"], ["wl-copy"], ["xclip", "-selection", "clipboard"]):
        if shutil.which(cmd[0]):
            proc = subprocess.run(cmd, input=text.encode("utf-8"), check=False)
            return proc.returncode == 0
    return False


def _repo_root(raw_path: str) -> Path:
    path = Path(raw_path).expanduser().resolve()
    try:
        return resolve_git_root(path)
    except GitStoreError:
        return path


def _load_explicit_file(path_str: str, provider: str | None) -> SessionTranscript:
    path = Path(path_str).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Session file not found: {path}")
    parsers = (
        [parse_claude_file] if provider == "claude"
        else [parse_codex_file] if provider == "codex"
        else [parse_cursor_file] if provider == "cursor"
        else [parse_antigravity_file] if provider == "antigravity"
        else [parse_codex_file, parse_claude_file, parse_cursor_file, parse_antigravity_file]
    )
    for parser in parsers:
        parsed = parser(path)
        if parsed is not None:
            return parsed
    raise ValueError(f"Could not parse session transcript: {path}")


def cmd_init(args: argparse.Namespace) -> int:
    root = _repo_root(args.repo)
    exe = shutil.which("daemonstate") or sys.executable
    mcp_entry = (
        {"command": exe, "args": ["mcp"]}
        if Path(exe).name == "daemonstate"
        else {"command": sys.executable, "args": ["-m", "daemonstate.cli", "mcp"]}
    )
    sessions = discover_sessions(root, limit=5)

    wrote_mcp: str | None = None
    if args.write_mcp:
        mcp_path = root / ".mcp.json"
        existing: dict[str, Any] = {}
        if mcp_path.is_file():
            try:
                existing = json.loads(mcp_path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                existing = {}
        servers = dict(existing.get("mcpServers") or {})
        servers["daemonstate"] = mcp_entry
        existing["mcpServers"] = servers
        mcp_path.write_text(json.dumps(existing, indent=2) + "\n", encoding="utf-8")
        wrote_mcp = str(mcp_path)
        register_antigravity_mcp()

    hooks_info = install_hooks(root, scope="project", target="all") if args.install_hooks else None
    payload = {
        "repo_root": str(root),
        "discovered_sessions": len(sessions),
        "mcp_config": {"mcpServers": {"daemonstate": mcp_entry}},
        "wrote_mcp_json": wrote_mcp,
        "hooks": hooks_info,
    }
    if args.json:
        print(json.dumps(payload, indent=2))
        return 0

    print(f"DaemonState initialized for: {root}")
    print(f"Discovered local sessions for this repo: {len(sessions)}")
    for s in sessions[:3]:
        print(f"  - [{s.provider}] {s.session_id} ({len(s.events)} events, updated {s.updated_at or 'unknown'})")
    if wrote_mcp:
        print(f"\nWrote MCP config: {wrote_mcp}")
    if hooks_info:
        print(f"Installed Claude hooks: {hooks_info['settings_path']}")
    if not wrote_mcp:
        print("\nConnect via MCP (or pass --write-mcp --install-hooks):")
        print(f"  Claude Code: claude mcp add -s user daemonstate -- {mcp_entry['command']} {' '.join(mcp_entry['args'])}")
        print(f"  Codex CLI:   codex mcp add daemonstate -- {mcp_entry['command']} {' '.join(mcp_entry['args'])}")
    print("\nCompile a handoff right now:\n  daemonstate handoff --copy")
    return 0


def cmd_handoff(args: argparse.Namespace) -> int:
    root = _repo_root(args.repo)
    if args.session_file:
        transcript = _load_explicit_file(args.session_file, args.provider)
    else:
        providers = (args.provider,) if args.provider else None
        transcript = discover_latest_session(root, providers=providers, all_repos=bool(args.all_repos))
        if transcript is None:
            print(f"No local Claude Code, Codex, OpenCode, or Cursor session found for {root}.", file=sys.stderr)
            return 1

    effective_root = root
    if (args.all_repos or args.session_file) and transcript.cwd:
        try:
            effective_root = resolve_git_root(transcript.cwd)
        except GitStoreError:
            effective_root = root
    priors: list[dict[str, Any]] = []
    if not args.no_chain:
        try:
            priors = load_recent_checkpoints(effective_root, limit=5, exclude_session_id=transcript.session_id)
        except GitStoreError:
            priors = []
    pack = compile_handoff(
        transcript, repo_path=effective_root, token_budget=args.budget,
        include_repo_map=not args.no_repo_map, prior_checkpoints=priors,
    )

    saved_ref: dict[str, str] | None = None
    if not args.no_save:
        try:
            saved_ref = save_checkpoint(root, pack)
        except GitStoreError:
            saved_ref = None

    if args.out:
        out_path = Path(args.out).expanduser()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(pack.markdown, encoding="utf-8")

    copied = _copy_to_clipboard(pack.markdown) if args.copy else False

    if args.json:
        print(json.dumps({**pack.to_dict(), "git_checkpoint": saved_ref, "copied": copied}, indent=2))
        return 0

    if args.out or args.copy:
        info = [
            f"Compiled {pack.provider}:{pack.session_id} -> {pack.estimated_tokens:,} tokens in {pack.latency_ms:.1f}ms (0 LLM calls)",
            f"Async polls linked: {pack.stats['async_linked']} | Active checks: {sum(1 for c in pack.latest_checks if c.get('pinned'))} | Constraints: {len(pack.timeline.get('constraints') or [])}",
        ]
        if saved_ref:
            info.append(f"Saved hidden Git ref: {saved_ref['ref']}")
        if args.out:
            info.append(f"Wrote: {args.out}")
        if args.copy:
            info.append("Copied to clipboard." if copied else "Clipboard utility unavailable; use --out or stdout.")
        print("\n".join(info))
    else:
        print(pack.markdown, end="")
        if saved_ref:
            print(f"\n<!-- saved: {saved_ref['ref']} ({pack.latency_ms:.1f}ms, 0 LLM calls) -->", file=sys.stderr)
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    root = _repo_root(args.repo)
    try:
        branch = current_branch(root)
        saved = list_checkpoints(root, limit=5)
    except GitStoreError:
        branch, saved = "not-a-git-repo", []
    sessions = discover_sessions(root, limit=args.limit, all_repos=bool(args.all_repos))

    if args.json:
        print(json.dumps({
            "repo_root": str(root),
            "branch": branch,
            "sessions": [
                {"provider": s.provider, "session_id": s.session_id, "cwd": s.cwd, "events": len(s.events), "updated_at": s.updated_at}
                for s in sessions
            ],
            "checkpoints": saved,
        }, indent=2))
        return 0

    scope_label = "all repos" if args.all_repos else str(root)
    print(f"Repo:   {scope_label} (branch: {branch})")
    print(f"Local sessions ({len(sessions)}):")
    for s in sessions:
        wt_tag = f" · cwd:{Path(s.cwd).name}" if s.cwd and Path(s.cwd).expanduser() != root else ""
        print(f"  - [{s.provider}] {s.session_id} · {len(s.events)} events · {s.updated_at or 'unknown'}{wt_tag}")
    print(f"Saved Git-ref checkpoints ({len(saved)}):")
    for cp in saved:
        print(f"  - {cp['ref']} · {cp['provider']}:{cp['session_id']} · {cp['estimated_tokens']} tok")
    return 0


def cmd_checkpoints(args: argparse.Namespace) -> int:
    root = _repo_root(args.repo)
    if args.load:
        data = load_checkpoint(root, ref=None if args.load == "latest" else args.load, branch=args.branch)
        if data is None:
            print("Checkpoint not found.", file=sys.stderr)
            return 1
        print(json.dumps(data, indent=2) if args.json else data.get("markdown", ""))
        return 0
    items = list_checkpoints(root, branch=args.branch, limit=args.limit)
    if args.json:
        print(json.dumps(items, indent=2))
        return 0
    if not items:
        print("No saved checkpoints in refs/daemonstate/checkpoints/*.")
        return 0
    for cp in items:
        print(f"{cp['ref']}  {cp['provider']}:{cp['session_id']}  {cp['estimated_tokens']}tok  {cp['saved_at_utc']}")
    return 0


def cmd_search(args: argparse.Namespace) -> int:
    root = _repo_root(args.repo)
    providers = (args.provider,) if args.provider else None
    transcript = discover_latest_session(root, providers=providers, all_repos=bool(args.all_repos))
    if transcript is None:
        print(f"No local session found for {root}.", file=sys.stderr)
        return 1
    res = search_transcript(transcript, args.query, limit=args.limit)
    if args.json:
        print(json.dumps(res, indent=2))
        return 0
    print(f"Matches for {args.query!r} in {transcript.provider}:{transcript.session_id} ({res['total_matches']} total):")
    for item in res["results"]:
        snippet = " ".join(item["excerpt"].split())[:140]
        print(f"  - #{item['sequence_number']} [{item['event_id']}] ({item['event_type']}): {snippet}")
    return 0


def cmd_install_hooks(args: argparse.Namespace) -> int:
    info = install_hooks(_repo_root(args.repo), scope=args.scope, target=args.target)
    if args.json:
        print(json.dumps(info, indent=2))
        return 0
    for d in info["details"]:
        state = f"Installed ({', '.join(d['installed'])})" if d["changed"] else "Already configured"
        print(f"  [{d['target']}] {state} -> {d['path']}")
    return 0


def cmd_hook(args: argparse.Namespace) -> int:
    result = run_hook(args.event, repo_path=args.repo, output_format=args.format)
    if isinstance(result, str):
        if result:
            print(result)
    elif result:
        print(json.dumps(result))
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    report = run_doctor(_repo_root(args.repo))
    if args.json:
        print(json.dumps(report, indent=2))
        return 0
    print(f"DaemonState Doctor · {report['repo_root']}")
    print(f"  Git repo:        {'ok' if report['git_ok'] else 'no'} (branch: {report['branch'] or 'n/a'})")
    detected = [name for name, info in report["harnesses"].items() if info["detected"]]
    print(f"  Harnesses found: {', '.join(detected) or 'none'}")
    print(f"  Repo sessions:   {report['sessions_discovered']} ({report['sessions_by_provider']}) in {report['discover_ms']}ms")
    if report["compile_ms"] is not None:
        print(f"  Live compile:    {report['compile_ms']}ms (0 LLM calls)")
    print(f"  Git checkpoints: {report['checkpoints_saved']} saved")
    print(f"  .mcp.json:       {'configured' if report['mcp_json_configured'] else 'not configured (run daemonstate init --write-mcp)'}")
    print(f"  Antigravity MCP: {'configured' if report.get('antigravity_mcp_configured') else 'not configured (run daemonstate init --write-mcp)'}")
    hook_state = ", ".join(
        h for h, ok in (
            ("claude", report["claude_hooks_configured"]),
            ("antigravity", report["antigravity_hooks_configured"]),
            ("cursor", report["cursor_hooks_configured"]),
        ) if ok
    ) or "none (run daemonstate install-hooks --target all)"
    print(f"  Continuity hooks: {hook_state}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="daemonstate",
        description="Zero-LLM deterministic session state compiler & MCP server for AI coding agents.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="Inspect repo sessions and print/write MCP & hook config.")
    p_init.add_argument("--repo", default=".")
    p_init.add_argument("--write-mcp", action="store_true")
    p_init.add_argument("--install-hooks", action="store_true")
    p_init.add_argument("--json", action="store_true")
    p_init.set_defaults(func=cmd_init)

    p_ho = sub.add_parser("handoff", help="Compile a deterministic handoff pack from the latest session.")
    p_ho.add_argument("--repo", default=".")
    p_ho.add_argument("--all", dest="all_repos", action="store_true")
    p_ho.add_argument("--from", dest="provider", choices=list(ALL_PROVIDERS), default=None)
    p_ho.add_argument("--session-file", default=None)
    p_ho.add_argument("--budget", type=int, default=DEFAULT_TOKEN_BUDGET)
    p_ho.add_argument("--out", default=None)
    p_ho.add_argument("--copy", action="store_true")
    p_ho.add_argument("--no-save", action="store_true")
    p_ho.add_argument("--no-repo-map", action="store_true")
    p_ho.add_argument("--no-chain", action="store_true", help="Do not carry forward prior branch checkpoint state")
    p_ho.add_argument("--json", action="store_true")
    p_ho.set_defaults(func=cmd_handoff)

    p_st = sub.add_parser("status", help="Show discovered local sessions and Git-ref checkpoints.")
    p_st.add_argument("--repo", default=".")
    p_st.add_argument("--all", dest="all_repos", action="store_true")
    p_st.add_argument("--limit", type=int, default=10)
    p_st.add_argument("--json", action="store_true")
    p_st.set_defaults(func=cmd_status)

    p_cp = sub.add_parser("checkpoints", help="List or load hidden Git-ref checkpoints.")
    p_cp.add_argument("--repo", default=".")
    p_cp.add_argument("--branch", default=None)
    p_cp.add_argument("--load", default=None)
    p_cp.add_argument("--limit", type=int, default=20)
    p_cp.add_argument("--json", action="store_true")
    p_cp.set_defaults(func=cmd_checkpoints)

    p_sr = sub.add_parser("search", help="Search 100%% of the latest local session transcript.")
    p_sr.add_argument("query")
    p_sr.add_argument("--repo", default=".")
    p_sr.add_argument("--all", dest="all_repos", action="store_true")
    p_sr.add_argument("--from", dest="provider", choices=list(ALL_PROVIDERS), default=None)
    p_sr.add_argument("--limit", type=int, default=8)
    p_sr.add_argument("--json", action="store_true")
    p_sr.set_defaults(func=cmd_search)

    p_ih = sub.add_parser("install-hooks", help="Idempotently install continuity hooks & rules across harnesses.")
    p_ih.add_argument("--repo", default=".")
    p_ih.add_argument("--scope", choices=["project", "user"], default="project")
    p_ih.add_argument("--target", choices=["all", "claude", "antigravity", "cursor", "agents"], default="all")
    p_ih.add_argument("--json", action="store_true")
    p_ih.set_defaults(func=cmd_install_hooks)

    p_hk = sub.add_parser("hook", help="Internal lifecycle hook entrypoint (pre-compact | stop | session-start).")
    p_hk.add_argument("event", choices=["pre-compact", "stop", "session-start"])
    p_hk.add_argument("--repo", default=None)
    p_hk.add_argument("--format", choices=["claude", "antigravity", "plain"], default="claude")
    p_hk.set_defaults(func=cmd_hook)

    p_doc = sub.add_parser("doctor", help="Diagnose harnesses, hooks, MCP config, and live compile speed.")
    p_doc.add_argument("--repo", default=".")
    p_doc.add_argument("--json", action="store_true")
    p_doc.set_defaults(func=cmd_doctor)

    p_mcp = sub.add_parser("mcp", help="Run the read-only stdio MCP server.")
    p_mcp.set_defaults(func=lambda _args: _run_mcp())
    return parser


def _run_mcp() -> int:
    from daemonstate.mcp_server import serve_mcp

    serve_mcp()
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return int(args.func(args))
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
