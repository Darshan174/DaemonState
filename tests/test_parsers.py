"""Tests for Claude Code JSONL, Codex JSONL, and OpenCode SQLite local parsers."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from daemonstate.compiler import compile_handoff
from daemonstate.parsers import discover_latest_session, discover_sessions


def test_claude_parser_reads_tool_use_bash_output_and_scopes_to_repo(tmp_path: Path):
    repo = tmp_path / "my-repo"
    repo.mkdir()
    claude_home = tmp_path / ".claude"
    proj_dir = claude_home / "projects" / "my-repo"
    proj_dir.mkdir(parents=True)
    log_file = proj_dir / "session-abc.jsonl"
    rows = [
        {"sessionId": "session-abc", "cwd": str(repo), "gitBranch": "feat/cache", "timestamp": "2026-12-24T10:00:00Z", "type": "user", "message": {"role": "user", "content": "Fix parser bug. Never touch migrations."}},
        {"sessionId": "session-abc", "cwd": str(repo), "timestamp": "2026-12-24T10:00:05Z", "type": "assistant", "message": {"role": "assistant", "content": [{"type": "tool_use", "id": "tu-1", "name": "Bash", "input": {"command": "pytest tests/test_p.py -q 2>&1 | tail -20"}}]}},
        {"sessionId": "session-abc", "cwd": str(repo), "timestamp": "2026-12-24T10:00:08Z", "type": "user", "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "tu-1", "is_error": False, "content": "FAILED tests/test_p.py::test_x\n1 failed, 4 passed"}]}},
    ]
    log_file.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

    found = discover_latest_session(repo, providers=("claude",), claude_home=claude_home)
    assert found is not None
    assert found.provider == "claude"
    assert found.branch == "feat/cache"
    pack = compile_handoff(found, include_repo_map=False)
    assert pack.latest_checks[0]["status"] == "failed"
    assert "Never touch migrations." in pack.markdown


def test_codex_parser_links_delayed_wait_cell_from_jsonl(tmp_path: Path):
    repo = tmp_path / "codex-repo"
    repo.mkdir()
    codex_home = tmp_path / ".codex"
    sess_dir = codex_home / "sessions" / "2026"
    sess_dir.mkdir(parents=True)
    rollout = sess_dir / "rollout-1.jsonl"
    rows = [
        {"type": "session_meta", "timestamp": "2026-12-24T11:00:00Z", "payload": {"id": "cx-1", "cwd": str(repo), "model": "gpt-5-codex"}},
        {"type": "response_item", "timestamp": "2026-12-24T11:00:01Z", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Fix worker timeout. Do not push."}]}},
        {"type": "response_item", "timestamp": "2026-12-24T11:00:02Z", "payload": {"type": "function_call", "call_id": "c1", "name": "exec", "arguments": json.dumps({"cmd": "pytest tests/test_worker.py", "workdir": str(repo)})}},
        {"type": "response_item", "timestamp": "2026-12-24T11:00:03Z", "payload": {"type": "function_call_output", "call_id": "c1", "output": "Script running with cell ID 11"}},
        {"type": "response_item", "timestamp": "2026-12-24T11:00:10Z", "payload": {"type": "function_call", "call_id": "c2", "name": "wait", "arguments": json.dumps({"cell_id": "11"})}},
        {"type": "response_item", "timestamp": "2026-12-24T11:00:11Z", "payload": {"type": "function_call_output", "call_id": "c2", "output": "Process exited with code 1\nFAILED tests/test_worker.py::test_retry\n1 failed, 9 passed"}},
    ]
    rollout.write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")

    found = discover_latest_session(repo, providers=("codex",), codex_home=codex_home)
    assert found is not None
    pack = compile_handoff(found, include_repo_map=False)
    assert pack.stats["async_linked"] == 1
    assert pack.latest_checks[0]["status"] == "failed"
    assert "Do not push." in pack.markdown


def test_opencode_parser_reads_sqlite_sessions(tmp_path: Path):
    repo = tmp_path / "oc-repo"
    repo.mkdir()
    oc_home = tmp_path / "opencode"
    oc_home.mkdir()
    db_path = oc_home / "opencode.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript("""
        CREATE TABLE session (id TEXT PRIMARY KEY, title TEXT, directory TEXT, model TEXT, time_created INT, time_updated INT, parent_id TEXT);
        CREATE TABLE message (id TEXT PRIMARY KEY, data TEXT);
        CREATE TABLE part (id TEXT PRIMARY KEY, session_id TEXT, message_id TEXT, data TEXT, time_created INT);
    """)
    conn.execute("INSERT INTO session VALUES (?, ?, ?, ?, ?, ?, NULL)", ("oc-1", "Fix lint", str(repo), "claude-sonnet", 1735000000000, 1735000010000))
    conn.execute("INSERT INTO message VALUES ('m1', ?)", (json.dumps({"role": "user"}),))
    conn.execute("INSERT INTO part VALUES ('p1', 'oc-1', 'm1', ?, 1735000001000)", (json.dumps({"type": "text", "text": "Fix ruff errors. Never disable rules."}),))
    conn.execute("INSERT INTO message VALUES ('m2', ?)", (json.dumps({"role": "assistant"}),))
    conn.execute("INSERT INTO part VALUES ('p2', 'oc-1', 'm2', ?, 1735000005000)", (json.dumps({"type": "tool", "tool": "bash", "callID": "oc-call", "state": {"status": "completed", "input": {"command": "ruff check src"}, "output": "All checks passed!"}}),))
    conn.commit()
    conn.close()

    sessions = discover_sessions(repo, providers=("opencode",), opencode_home=oc_home)
    assert len(sessions) == 1
    pack = compile_handoff(sessions[0], include_repo_map=False)
    assert pack.latest_checks[0]["status"] == "passed"
    assert "Never disable rules." in pack.markdown


def test_claude_discovers_paradev_worktree_and_claude_config_dir(tmp_path: Path, monkeypatch):
    repo = tmp_path / "Daemonstate"
    repo.mkdir()
    alt_claude = tmp_path / ".claude-alt"
    wt_cwd = tmp_path / ".paradev" / "worktrees" / "Daemonstate" / "solar-maxilla-1234"
    proj_dir = alt_claude / "projects" / "-paradev-worktrees-Daemonstate-solar-maxilla"
    proj_dir.mkdir(parents=True)
    log_file = proj_dir / "sess-wt.jsonl"
    log_file.write_text(
        json.dumps({
            "sessionId": "sess-wt",
            "cwd": str(wt_cwd),
            "timestamp": "2026-12-24T12:00:00Z",
            "type": "user",
            "message": {"role": "user", "content": "Fix Paradev worktree discovery. Never push."},
        })
        + "\n",
        encoding="utf-8",
    )
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(alt_claude))
    monkeypatch.delenv("CLAUDE_HOME", raising=False)

    found = discover_latest_session(repo, providers=("claude",))
    assert found is not None
    assert found.session_id == "sess-wt"
    assert "solar-maxilla" in (found.cwd or "")

    # Also verify --all / all_repos returns sessions regardless of repo directory
    other_repo = tmp_path / "unrelated-repo"
    other_repo.mkdir()
    assert discover_latest_session(other_repo, providers=("claude",)) is None
    any_found = discover_latest_session(other_repo, providers=("claude",), all_repos=True)
    assert any_found is not None
    assert any_found.session_id == "sess-wt"
