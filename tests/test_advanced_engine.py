"""Tests for multi-runner supersession, check staleness, drift, fencing, and branch chaining."""

from __future__ import annotations

import subprocess
from pathlib import Path

from daemonstate.analyzer import analyze_events
from daemonstate.check_identity import covers_check, parse_check_command
from daemonstate.compiler import compile_handoff, markdown_fence_for
from daemonstate.models import SessionEvent, SessionTranscript
from daemonstate.repo_map import build_repo_map


def test_multi_runner_supersession_covers_vitest_jest_ruff_cargo_go():
    # vitest
    assert covers_check(
        parse_check_command("npx vitest run", "/repo"),
        parse_check_command("vitest src/auth.test.ts -t login", "/repo"),
    )
    assert not covers_check(
        parse_check_command("vitest src/auth.test.ts", "/repo"),
        parse_check_command("vitest src/billing.test.ts", "/repo"),
    )
    # jest
    assert covers_check(
        parse_check_command("jest", "/repo"),
        parse_check_command("jest src/api.test.js --testNamePattern auth", "/repo"),
    )
    # ruff
    assert covers_check(
        parse_check_command("ruff check .", "/repo"),
        parse_check_command("ruff check src/app.py", "/repo"),
    )
    assert not covers_check(
        parse_check_command("ruff check src/a.py", "/repo"),
        parse_check_command("ruff check src/b.py", "/repo"),
    )
    # cargo
    assert covers_check(
        parse_check_command("cargo test", "/repo"),
        parse_check_command("cargo test auth_flow", "/repo"),
    )
    assert covers_check(
        parse_check_command("cargo test", "/repo"),
        parse_check_command("cargo test -p core", "/repo"),
    )
    assert not covers_check(
        parse_check_command("cargo check", "/repo"),
        parse_check_command("cargo test auth_flow", "/repo"),
    )
    # go
    assert covers_check(
        parse_check_command("go test ./...", "/repo"),
        parse_check_command("go test -run TestAuth ./pkg/auth", "/repo"),
    )
    assert covers_check(
        parse_check_command("go test ./pkg/...", "/repo"),
        parse_check_command("go test ./pkg/auth", "/repo"),
    )
    assert not covers_check(
        parse_check_command("go test ./pkg/auth", "/repo"),
        parse_check_command("go test ./pkg/billing", "/repo"),
    )
    # Conservative fail-closed on cwd / env mismatch
    assert not covers_check(
        parse_check_command("vitest run", "/other"),
        parse_check_command("vitest src/auth.test.ts", "/repo"),
    )
    assert not covers_check(
        parse_check_command("CI=1 vitest run", "/repo"),
        parse_check_command("vitest src/auth.test.ts", "/repo"),
    )


def test_analyzer_supersedes_vitest_and_marks_stale_checks_after_file_edit():
    events = [
        SessionEvent("u1", 1, "user_request", "user", "Fix auth tests. Never break backwards compatibility."),
        SessionEvent(
            "v1", 2, "command_result", "tool",
            "FAIL src/auth.test.ts\nTests  1 failed | 4 passed",
            payload={"command": "npx vitest src/auth.test.ts", "cwd": "/repo", "exit_code": 1},
        ),
        SessionEvent(
            "v2", 3, "command_result", "tool",
            "Test Files  3 passed (3)\nTests  15 passed (15)",
            payload={"command": "npx vitest run", "cwd": "/repo", "exit_code": 0},
        ),
        SessionEvent(
            "e1", 4, "tool_call", "assistant", "",
            payload={"tool_name": "Edit", "edited_paths": ["src/auth.ts"]},
        ),
        SessionEvent("a_final", 5, "assistant_update", "assistant", "Updated src/auth.ts; re-run vitest."),
    ]
    res = analyze_events(events)
    checks_by_cmd = {c["display_command"]: c for c in res["latest_checks"]}
    assert checks_by_cmd["vitest src/auth.test.ts"]["capture_state"] == "superseded"
    assert checks_by_cmd["vitest src/auth.test.ts"]["pinned"] is False
    assert checks_by_cmd["vitest ."]["status"] == "passed"
    assert checks_by_cmd["vitest ."]["stale_after_edit"] is True
    assert checks_by_cmd["vitest ."]["edited_after_check"] == ["src/auth.ts"]

    # Short final assistant turn must survive span scoring and appear in handoff
    pack = compile_handoff(
        SessionTranscript(provider="claude", session_id="s-stale", cwd="/repo", events=tuple(events)),
        include_repo_map=False,
    )
    assert "passed (stale: files edited later)" in pack.markdown
    assert "Updated src/auth.ts; re-run vitest." in pack.markdown
    assert pack.stats["stale_checks"] == 1


def test_dynamic_markdown_fencing_and_omitted_index():
    assert markdown_fence_for("plain text") == "```"
    assert markdown_fence_for("contains ```python\nx=1\n```") == "````"

    events = [
        SessionEvent("u1", 1, "user_request", "user", "Refactor parser and never push to main."),
        SessionEvent(
            "a1", 2, "assistant_update", "assistant",
            "Root cause because of fenced code:\n```python\ndef broken():\n    return 1\n```\nFixed it.",
        ),
    ]
    for i in range(3, 40):
        events.append(
            SessionEvent(
                f"a{i}", i, "assistant_update", "assistant",
                f"Diagnosed issue #{i} because module_{i}.py had a regression in function_{i} " + ("detail " * 40),
            )
        )
    pack = compile_handoff(
        SessionTranscript(provider="codex", session_id="s-omit", cwd="/repo", events=tuple(events)),
        token_budget=800,
        include_repo_map=False,
    )
    assert pack.stats["omitted_events"] > 0
    assert "Omitted history (recoverable on demand)" in pack.markdown
    assert "get_event_excerpt" in pack.markdown


def test_branch_chaining_carries_unresolved_prior_failures_and_constraints():
    prior_events = [
        SessionEvent("u1", 1, "user_request", "user", "Build OAuth flow. Never store plaintext tokens."),
        SessionEvent(
            "c1", 2, "command_result", "tool",
            "FAILED tests/test_oauth.py::test_refresh\n1 failed",
            payload={"command": "pytest tests/test_oauth.py", "cwd": "/repo", "exit_code": 1},
        ),
    ]
    prior_pack = compile_handoff(
        SessionTranscript(provider="claude", session_id="sess-day-1", cwd="/repo", events=tuple(prior_events)),
        include_repo_map=False,
    )

    # Next day fresh session hasn't re-run test_oauth.py yet
    day2_events = [
        SessionEvent("u2", 1, "user_request", "user", "Continue finishing the login handler."),
        SessionEvent("a2", 2, "assistant_update", "assistant", "Checked login handler routes."),
    ]
    day2_pack = compile_handoff(
        SessionTranscript(provider="codex", session_id="sess-day-2", cwd="/repo", events=tuple(day2_events)),
        include_repo_map=False,
        prior_checkpoint=prior_pack.to_dict(),
    )
    assert "Prior branch session (`claude:sess-day-1`)" in day2_pack.markdown
    assert "Unresolved prior failure: `pytest tests/test_oauth.py`" in day2_pack.markdown
    assert "Never store plaintext tokens." in day2_pack.markdown


def test_repo_map_drift_detection_and_diff_stat(tmp_path: Path):
    repo = tmp_path / "main-repo"
    other_wt = tmp_path / "other-worktree"
    repo.mkdir()
    other_wt.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(repo)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@e.com"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True, capture_output=True)
    (repo / "app.py").write_text("def hello():\n    return 1\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "initial commit"], check=True, capture_output=True)
    (repo / "app.py").write_text("def hello():\n    return 2\n", encoding="utf-8")

    rmap = build_repo_map(repo, session_cwd=str(other_wt), session_branch="feat/old")
    assert rmap["diff_stat"]
    assert rmap["recent_commits"]
    assert len(rmap["drift_warnings"]) == 2
    assert any("different worktree" in w for w in rmap["drift_warnings"])
    assert any("Branch changed" in w for w in rmap["drift_warnings"])
