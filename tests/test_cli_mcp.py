"""End-to-end tests for DaemonState v2 CLI and read-only stdio MCP server."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from daemonstate import cli, mcp_server


def _setup_repo_with_codex_log(tmp_path: Path, monkeypatch) -> Path:
    repo = tmp_path / "app-repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-b", "main", str(repo)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@e.com"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True, capture_output=True)
    (repo / "core.py").write_text("def run_job():\n    return True\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True)

    codex_home = tmp_path / ".codex"
    sess_dir = codex_home / "sessions"
    sess_dir.mkdir(parents=True)
    rows = [
        {"type": "session_meta", "timestamp": "2026-12-24T12:00:00Z", "payload": {"id": "cx-live", "cwd": str(repo)}},
        {"type": "response_item", "timestamp": "2026-12-24T12:00:01Z", "payload": {"type": "message", "role": "user", "content": [{"type": "input_text", "text": "Fix run_job in core.py. Never push to main."}]}},
        {"type": "response_item", "timestamp": "2026-12-24T12:00:02Z", "payload": {"type": "function_call", "call_id": "c1", "name": "exec", "arguments": json.dumps({"cmd": "pytest tests/test_core.py", "workdir": str(repo)})}},
        {"type": "response_item", "timestamp": "2026-12-24T12:00:03Z", "payload": {"type": "function_call_output", "call_id": "c1", "output": "Script running with cell ID 7"}},
        {"type": "response_item", "timestamp": "2026-12-24T12:00:08Z", "payload": {"type": "function_call", "call_id": "c2", "name": "wait", "arguments": json.dumps({"cell_id": "7"})}},
        {"type": "response_item", "timestamp": "2026-12-24T12:00:09Z", "payload": {"type": "function_call_output", "call_id": "c2", "output": "Process exited with code 1\nFAILED tests/test_core.py::test_job\n1 failed, 5 passed"}},
    ]
    (sess_dir / "cx-live.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    monkeypatch.setenv("CODEX_HOME", str(codex_home))
    monkeypatch.setenv("CLAUDE_HOME", str(tmp_path / ".empty-claude"))
    monkeypatch.setenv("OPENCODE_HOME", str(tmp_path / ".empty-opencode"))
    monkeypatch.setenv("ANTIGRAVITY_CONFIG_DIR", str(tmp_path / ".empty-agy-cfg"))
    return repo


def test_cli_init_handoff_status_and_checkpoints(tmp_path: Path, monkeypatch, capsys):
    repo = _setup_repo_with_codex_log(tmp_path, monkeypatch)

    assert cli.main(["init", "--repo", str(repo), "--write-mcp", "--json"]) == 0
    init_data = json.loads(capsys.readouterr().out)
    assert init_data["discovered_sessions"] == 1
    assert (repo / ".mcp.json").is_file()

    assert cli.main(["handoff", "--repo", str(repo), "--json"]) == 0
    ho_data = json.loads(capsys.readouterr().out)
    assert ho_data["stats"]["async_linked"] == 1
    assert ho_data["latest_checks"][0]["status"] == "failed"
    assert "Never push to main." in ho_data["markdown"]
    assert ho_data["git_checkpoint"]["ref"].startswith("refs/daemonstate/checkpoints/main/")

    assert cli.main(["checkpoints", "--repo", str(repo), "--json"]) == 0
    cps = json.loads(capsys.readouterr().out)
    assert len(cps) == 1

    assert cli.main(["status", "--repo", str(repo), "--json"]) == 0
    st = json.loads(capsys.readouterr().out)
    assert st["branch"] == "main"
    assert len(st["sessions"]) == 1


async def test_mcp_tools_surface_delayed_poll_and_constraints(tmp_path: Path, monkeypatch):
    repo = _setup_repo_with_codex_log(tmp_path, monkeypatch)
    tools = {t.name: t for t in await mcp_server.list_tools()}
    assert {"get_session_context", "get_latest_checks", "get_pinned_constraints", "list_checkpoints"} <= set(tools)
    for t in tools.values():
        assert "read-only" in t.description

    ctx = json.loads((await mcp_server.call_tool("get_session_context", {"repo_path": str(repo)}))[0].text)
    assert ctx["ok"] is True
    assert ctx["stats"]["async_linked"] == 1
    assert "| failed | `pytest tests/test_core.py` | #6 (from #4) |" in ctx["markdown"]
    assert "Never push to main." in ctx["markdown"]

    checks = json.loads((await mcp_server.call_tool("get_latest_checks", {"repo_path": str(repo)}))[0].text)
    assert checks["ok"] is True
    assert checks["latest_checks"][0]["status"] == "failed"

    constraints = json.loads((await mcp_server.call_tool("get_pinned_constraints", {"repo_path": str(repo)}))[0].text)
    assert any("Never push to main." in c["text"] for c in constraints["constraints"])
