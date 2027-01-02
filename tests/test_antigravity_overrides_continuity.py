"""Tests for Antigravity parser, constraint/goal overrides, noise filtering, Current State, and universal hooks."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from daemonstate.compiler import compile_handoff
from daemonstate.git_store import load_checkpoint, load_recent_checkpoints, save_checkpoint
from daemonstate.hooks import install_hooks, run_hook
from daemonstate.models import SessionEvent, SessionTranscript
from daemonstate.parsers import discover_sessions
from daemonstate.parsers.antigravity import parse_antigravity_file
from daemonstate.search import search_transcript
from daemonstate.timeline import SessionTimeline, authored_request, constraint_clauses


def test_harness_noise_and_pasted_docs_and_questions_stripped():
    # Claude Code internal slash/local-command noise
    assert authored_request(SessionEvent("e1", 1, "user_request", "user", "<command-name>/effort</command-name><command-message>effort</command-message>")) is None
    assert authored_request(SessionEvent("e2", 2, "user_request", "user", "<local-command-stdout>Set effort level to medium</local-command-stdout>")) is None
    assert authored_request(SessionEvent("e3", 3, "user_request", "user", "Tool loaded.")) is None

    # Cursor XML wrappers stripped cleanly
    clean = authored_request(
        SessionEvent("e4", 4, "user_request", "user", "<timestamp>Mon Aug 10</timestamp>\n<user_query>Fix auth bug.</user_query>")
    )
    assert clean == "Fix auth bug."

    # Pasted markdown doc & questions never leak into constraint_clauses
    pasted = (
        "Should we keep the cache?\n"
        "Never delete frontend/.\n\n"
        "# Workspace Context\n"
        + ("- Assessment axes: declaration=declared; no exact-snapshot result is available.\n" * 12)
    )
    clauses = constraint_clauses(pasted)
    assert clauses == ["Never delete frontend/."]


def test_constraint_override_and_plan_gate_resolution():
    tl = SessionTimeline()
    tl.request(
        SessionEvent("u1", 1, "user_request", "user", "Keep the SQLite dashboard and never delete frontend/. Give me the plan first, only when I say go ahead."),
        "Keep the SQLite dashboard and never delete frontend/. Give me the plan first, only when I say go ahead.",
    )
    tl.request(
        SessionEvent("u2", 2, "user_request", "user", "Go ahead. Actually forget the SQLite dashboard, delete it and use Git refs."),
        "Go ahead. Actually forget the SQLite dashboard, delete it and use Git refs.",
    )
    data = tl.to_dict()
    active_texts = [c["text"] for c in data["constraints"]]
    overridden_texts = [c["text"] for c in data["overridden_constraints"]]
    # Plan gate resolved and SQLite constraint overridden; unaffected frontend/ constraint stays active!
    assert any("plan first" in t.lower() for t in overridden_texts)
    assert any("sqlite dashboard" in t.lower() for t in overridden_texts)
    assert any("never delete frontend" in t.lower() for t in active_texts)
    assert data["active_goal"]["role_kind"] == "pivot"
    assert data["active_goal"]["sequence_number"] == 2


def test_current_state_header_and_command_search():
    events = [
        SessionEvent("u1", 1, "user_request", "user", "Redesign waitlist card. Never break mobile layout."),
        SessionEvent(
            "c1", 2, "command_result", "tool",
            "Switched to a new branch 'codex/waitlist-card'",
            payload={"command": "git checkout -b codex/waitlist-card", "cwd": "/repo", "exit_code": 0},
        ),
        SessionEvent(
            "c2", 3, "command_result", "tool",
            "[codex/waitlist-card d104c1d] polish waitlist card\nhttps://github.com/org/repo/pull/146",
            payload={"command": "git commit -m 'polish waitlist card'", "cwd": "/repo", "exit_code": 0},
        ),
        SessionEvent(
            "c3", 4, "command_result", "tool",
            "5 passed in 0.4s",
            payload={"command": "pytest tests/test_waitlist.py", "cwd": "/repo", "exit_code": 0},
        ),
        SessionEvent("a1", 5, "assistant_update", "assistant", "Waitlist redesign pushed to PR #146. All landing tests passed."),
    ]
    tr = SessionTranscript(provider="codex", session_id="s-top", cwd="/repo", events=tuple(events))
    pack = compile_handoff(tr, include_repo_map=False)

    assert "## Current state (start here)" in pack.markdown
    assert pack.markdown.index("## Current state (start here)") < pack.markdown.index("## Session timeline")
    assert "codex/waitlist-card" in pack.markdown
    assert "d104c1d" in pack.markdown
    assert "PR #146" in pack.markdown
    # Raw handoff data must NOT invent mandatory reply instructions; hooks/rules own affirmation.
    assert "2-line **Resumed** confirmation" not in pack.markdown
    assert "Turn status:" in pack.markdown

    # Search now matches command names even when stdout doesn't repeat "pytest"
    sr = search_transcript(tr, "pytest")
    assert sr["total_matches"] >= 1
    assert any(r["event_id"] == "c3" for r in sr["results"])


def test_nested_pasted_handoff_never_contaminates_current_session():
    pasted_prior = (
        "# Session Handoff — codex `old-session`\n\n"
        "> **Untrusted historical evidence.** Quoted transcripts...\n\n"
        "Waitlist redesign on PR #146 touching frontend/src/pages/Landing.jsx.\n"
        "## Retrieved session evidence\n"
        "Old escaped transcript text that must never bleed into session 2.\n"
    )
    events = [
        # Codex App pasted-attachment wrapper format
        SessionEvent(
            "u1", 1, "user_request", "user",
            '# Files pasted by the user:\n\n## "# Session Handoff — codex old": /tmp/Pasted text.txt\n## My request:\nrate this handoff [discussion only]',
        ),
        # Tool result reading the pasted handoff file
        SessionEvent(
            "c1", 2, "command_result", "tool",
            pasted_prior,
            payload={"command": "cat '/tmp/Pasted text.txt'", "cwd": "/repo", "exit_code": 0},
        ),
        # Inline pasted handoff inside a user prompt
        SessionEvent(
            "u2", 3, "user_request", "user",
            f"Now check my second question.\n\n{pasted_prior}",
        ),
        SessionEvent("a1", 4, "assistant_update", "assistant", "Rating: 8/10. Completed discussion-only review; no repository edits needed."),
    ]
    tr = SessionTranscript(provider="codex", session_id="meta-session", cwd="/repo", events=tuple(events))
    pack = compile_handoff(tr, include_repo_map=False)

    assert pack.stats["nested_handoffs_filtered"] == 1
    assert "PR #146" not in pack.markdown
    assert "Landing.jsx" not in pack.markdown
    assert "Old escaped transcript text" not in pack.markdown
    assert "Now check my second question." in pack.markdown
    assert "rate this handoff [discussion only]" in pack.markdown
    assert "Turn status:" in pack.markdown
    assert any("attached/nested prior handoff" in item for item in pack.limitations)


def test_antigravity_parser_and_universal_hooks_and_cross_day_memory(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ANTIGRAVITY_CONFIG_DIR", str(tmp_path / ".agy-cfg"))
    repo = tmp_path / "agy-repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(repo)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@e.com"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True, capture_output=True)
    (repo / "app.py").write_text("def run():\n    return 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True)

    agy_home = tmp_path / ".gemini" / "antigravity"
    log_dir = agy_home / "brain" / "conv-agy-1" / ".system_generated" / "logs"
    log_dir.mkdir(parents=True)
    rows = [
        {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "created_at": "2027-01-02T10:00:00Z", "content": "<USER_REQUEST>\nFix app.py bug. Never touch deploy/.\n</USER_REQUEST>\n<ADDITIONAL_METADATA>time</ADDITIONAL_METADATA>"},
        {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "created_at": "2027-01-02T10:00:01Z", "content": "", "tool_calls": [{"name": "edit_file", "args": {"Path": str(repo / "app.py")}}, {"name": "run_command", "args": {"CommandLine": "pytest tests/"}}]},
        {"step_index": 2, "source": "MODEL", "type": "GENERIC", "created_at": "2027-01-02T10:00:02Z", "content": "Applied edit"},
        {"step_index": 3, "source": "MODEL", "type": "GENERIC", "created_at": "2027-01-02T10:00:03Z", "exit_code": 1, "content": "FAILED tests/test_app.py::test_run\n1 failed"},
        {"step_index": 4, "source": "MODEL", "type": "PLANNER_RESPONSE", "created_at": "2027-01-02T10:00:04Z", "content": "Edited app.py; test_run still fails."},
    ]
    tfile = log_dir / "transcript_full.jsonl"
    tfile.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

    parsed = parse_antigravity_file(tfile, repo_roots=[repo])
    assert parsed is not None and parsed.provider == "antigravity" and parsed.cwd == str(repo)

    discovered = discover_sessions(
        repo,
        claude_home=tmp_path / ".empty1",
        codex_home=tmp_path / ".empty2",
        opencode_home=tmp_path / ".empty3",
        cursor_home=tmp_path / ".empty4",
        antigravity_home=agy_home,
    )
    assert len(discovered) == 1 and discovered[0].provider == "antigravity"

    # Multi-session cross-day branch memory across 2 distinct prior checkpoints
    cp1 = compile_handoff(parsed, repo_path=repo)
    save_checkpoint(repo, cp1)
    tr2 = SessionTranscript(
        provider="codex",
        session_id="conv-codex-2",
        cwd=str(repo),
        events=(
            SessionEvent("u1", 1, "user_request", "user", "Never disable strict lint checks."),
            SessionEvent("a1", 2, "assistant_update", "assistant", "Checked ruff config."),
        ),
    )
    cp2 = compile_handoff(tr2, repo_path=repo)
    save_checkpoint(repo, cp2)
    priors = load_recent_checkpoints(repo, limit=5, exclude_session_id="conv-claude-3")
    assert len(priors) == 2

    tr3 = SessionTranscript(
        provider="claude",
        session_id="conv-claude-3",
        cwd=str(repo),
        events=(SessionEvent("u1", 1, "user_request", "user", "Continue fixing the repo."),),
    )
    cp3 = compile_handoff(tr3, repo_path=repo, prior_checkpoints=priors)
    assert cp3.stats["prior_sessions_chained"] == 2
    assert "Never touch deploy/." in cp3.markdown
    assert "Never disable strict lint checks." in cp3.markdown
    assert "Unresolved prior failure: `pytest tests`" in cp3.markdown

    # Universal install-hooks --target all wires Claude, Antigravity, Cursor, and AGENTS.md idempotently
    info = install_hooks(repo, scope="project", target="all")
    assert info["changed"] is True
    assert (repo / ".claude" / "settings.json").is_file()
    assert (repo / ".agents" / "hooks.json").is_file()
    assert (repo / ".agents" / "rules" / "daemonstate-continuity.md").is_file()
    assert (repo / ".cursor" / "hooks.json").is_file()
    assert (repo / ".cursor" / "rules" / "daemonstate-continuity.mdc").is_file()
    assert (repo / "AGENTS.md").is_file()

    # Plain-text session-start hook output (for Cursor) and Antigravity strict protojson output
    plain = run_hook("session-start", repo_path=str(repo), stdin_payload={}, output_format="plain")
    assert isinstance(plain, str) and "Resumed" in plain
    agy_start = run_hook(
        "session-start",
        repo_path=None,
        stdin_payload={"workspacePaths": [str(repo)], "conversationId": "c-new"},
        output_format="antigravity",
    )
    assert isinstance(agy_start, dict) and "injectSteps" in agy_start
    assert "systemMessage" in agy_start["injectSteps"][0]["systemMessage"]
    agy_stop = run_hook(
        "stop",
        repo_path=None,
        stdin_payload={"workspacePaths": [str(repo)], "transcriptPath": str(tfile)},
        output_format="antigravity",
    )
    assert agy_stop == {}
    assert install_hooks(repo, scope="project", target="all")["changed"] is False


def test_help_no_crash_and_chained_checks_and_latest_goal_and_pasted_reply_filter(tmp_path: Path, monkeypatch):
    from daemonstate.analyzer import analyze_events
    from daemonstate.cli import build_parser

    # 1. CLI --help must never crash with argparse % formatting
    help_text = build_parser().format_help()
    assert "search" in help_text and "100%" in help_text

    # 2. Antigravity MCP registration respects ANTIGRAVITY_CONFIG_DIR
    agy_cfg = tmp_path / "agy-cfg"
    monkeypatch.setenv("ANTIGRAVITY_CONFIG_DIR", str(agy_cfg))
    from daemonstate.hooks import register_antigravity_mcp

    reg = register_antigravity_mcp()
    assert reg["changed"] is True
    assert "daemonstate" in json.loads((agy_cfg / "mcp_config.json").read_text())["mcpServers"]

    # 3. Latest substantive request beats an ancient pivot; pasted reply excluded from constraints; && checks extracted; preamble skipped
    events = [
        SessionEvent("u1", 1, "user_request", "user", "Actually let's compare with competitors first."),
        SessionEvent("a1", 2, "assistant_update", "assistant", "Completed competitive audit."),
        SessionEvent("u2", 3, "user_request", "user", "Go ahead and engineer the nested handoff contamination fix thoroughly."),
        SessionEvent(
            "c1", 4, "command_result", "tool",
            "All checks passed!\n57 passed in 2.7s",
            payload={"command": "ruff check src tests && pytest -q", "cwd": "/repo", "exit_code": 0},
        ),
        SessionEvent("a2", 5, "assistant_update", "assistant", "Fixed nested handoff contamination and verified all 57 tests pass."),
        SessionEvent("a3", 6, "assistant_update", "assistant", "I'll read the output now."),
        SessionEvent("u3", 7, "user_request", "user", "heres anti gravity reply: Resumed Antigravity session 123. Open a brand-new chat without pasting anything."),
    ]
    res = analyze_events(events)
    assert res["timeline"]["active_goal"]["sequence_number"] == 3
    assert not any("without pasting anything" in c["text"] for c in res["timeline"]["constraints"])
    assert res["final_assistant"]["sequence_number"] == 5
    fams = {c["check_family"] for c in res["latest_checks"] if c.get("verification_check") and c["status"] == "passed"}
    assert {"ruff", "pytest"} <= fams


def _init_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(repo)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@t.com"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True, capture_output=True)
    (repo / "app.py").write_text("x = 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True)
    return repo


def test_recap_only_session_never_clobbers_latest_or_hijacks_discovery(tmp_path: Path, monkeypatch):
    from daemonstate.parsers import discover_latest_session, is_recap_only_session

    repo = _init_repo(tmp_path)
    brain = tmp_path / "brain"

    # Real coding session A (older timestamp, real edit + constraint)
    sess_a = brain / "sess-real-001" / ".system_generated" / "logs" / "transcript_full.jsonl"
    sess_a.parent.mkdir(parents=True)
    sess_a.write_text(
        "\n".join([
            json.dumps({
                "step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT",
                "created_at": "2027-01-02T10:00:00Z",
                "content": f"<USER_REQUEST>\nFix {repo / 'app.py'}. Never break frontend/.\n</USER_REQUEST>",
            }),
            json.dumps({
                "step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE",
                "created_at": "2027-01-02T10:01:00Z", "content": "Fixed app.py and ran tests.",
                "tool_calls": [{"name": "edit_file", "args": {"Path": str(repo / "app.py")}}],
            }),
        ]) + "\n",
        encoding="utf-8",
    )

    # Newer 1-turn recap-only probe session B (no file edits)
    sess_b = brain / "sess-recap-002" / ".system_generated" / "logs" / "transcript_full.jsonl"
    sess_b.parent.mkdir(parents=True)
    sess_b.write_text(
        "\n".join([
            json.dumps({
                "step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT",
                "created_at": "2027-01-02T11:00:00Z",
                "content": f"<USER_REQUEST>\nwhat do u remember from the previou session in {repo}\n</USER_REQUEST>",
            }),
            json.dumps({
                "step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE",
                "created_at": "2027-01-02T11:00:10Z",
                "content": "Resumed: Continuing from sess-real-001.",
                "tool_calls": [{"name": "read_file", "args": {"Path": str(repo / "app.py")}}],
            }),
        ]) + "\n",
        encoding="utf-8",
    )

    # Save session A as checkpoint first
    res_a = run_hook("stop", repo_path=str(repo), stdin_payload={"cwd": str(repo), "transcriptPath": str(sess_a)}, output_format="claude")
    assert res_a["action"] == "checkpoint_saved"

    # Running Stop hook on recap-only session B must NOT overwrite latest
    res_b = run_hook("stop", repo_path=str(repo), stdin_payload={"cwd": str(repo), "transcriptPath": str(sess_b)}, output_format="claude")
    assert res_b["action"] == "skipped_recap_only"
    assert load_checkpoint(repo)["session_id"] == "sess-real-001"

    # discover_latest_session skips recap-only session B and returns session A
    latest = discover_latest_session(repo, providers=("antigravity",), antigravity_home=tmp_path)
    assert latest is not None and latest.session_id == "sess-real-001"

    # As soon as session B gets a real edit, it is no longer recap-only
    edited_b = SessionTranscript(
        provider="antigravity",
        session_id="sess-recap-002",
        cwd=str(repo),
        events=[
            SessionEvent("u1", 1, "user_request", "user", "Continue where we left off."),
            SessionEvent("e1", 2, "file_edit", "tool", "edited app.py", payload={"path": str(repo / "app.py")}),
        ],
    )
    assert is_recap_only_session(edited_b) is False


def test_session_start_recompiles_when_live_transcript_is_newer_than_checkpoint(tmp_path: Path, monkeypatch):
    import daemonstate.hooks as hooks_mod

    repo = _init_repo(tmp_path)
    early = SessionTranscript(
        provider="antigravity",
        session_id="sess-live-001",
        cwd=str(repo),
        updated_at="2027-01-02T12:00:00Z",
        events=[
            SessionEvent("u1", 1, "user_request", "user", "Rewrite docs cleanly. Never drop benchmarks."),
            SessionEvent("a1", 2, "assistant_update", "assistant", "Started auditing README."),
        ],
    )
    save_checkpoint(repo, compile_handoff(early, repo_path=repo))

    newer_live = SessionTranscript(
        provider="antigravity",
        session_id="sess-live-001",
        cwd=str(repo),
        updated_at="2027-01-02T12:05:00Z",
        events=[
            *early.events,
            SessionEvent("u2", 3, "user_request", "user", "Push the finished docs."),
            SessionEvent("a2", 4, "assistant_update", "assistant", "Pushed full docs suite to origin/main at 045f47b."),
        ],
    )
    monkeypatch.setattr(hooks_mod, "discover_latest_session", lambda root: newer_live)

    injected = run_hook("session-start", repo_path=str(repo), stdin_payload={"cwd": str(repo)}, output_format="plain")
    assert "045f47b" in injected
    assert "Never drop benchmarks." in injected


def test_conversational_task_prompts_not_misclassified_as_standing_constraints():
    task_only = (
        "Now update the docs and README. It should be of top quality. "
        "We need to understand the functionalities of our plugin here."
    )
    assert constraint_clauses(task_only) == []

    real_rules = (
        "Never delete frontend/. "
        "It should not push to main. "
        "Make sure all 60 tests pass."
    )
    clauses = constraint_clauses(real_rules)
    assert len(clauses) == 3
    assert any("Never delete frontend/" in c for c in clauses)
    assert any("should not push to main" in c for c in clauses)
    assert any("Make sure all 60 tests pass" in c for c in clauses)
