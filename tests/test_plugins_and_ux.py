"""Tests for plugin bundles (Claude, Antigravity, Cursor), terminal UI, pause/resume, pruning, and universal MCP."""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path

from daemonstate import cli, mcp_server
from daemonstate.doctor import is_paused, register_mcp_configs, run_doctor, set_paused
from daemonstate.git_store import list_checkpoints, prune_checkpoints, save_checkpoint
from daemonstate.hooks import run_hook
from daemonstate.models import HandoffPack
from daemonstate.ui import render_doctor, render_status

REPO_ROOT = Path(__file__).resolve().parents[1]


def _init_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main", str(repo)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@e.com"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True, capture_output=True)
    (repo / "app.py").write_text("def ok():\n    return True\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True)


def _dummy_pack(session_id: str, seq: int = 1) -> HandoffPack:
    return HandoffPack(
        schema_version="daemonstate.handoff.v2",
        provider="claude",
        session_id=session_id,
        boundary_sequence=seq,
        token_budget=4000,
        estimated_tokens=120,
        markdown=f"# Session Handoff — claude `{session_id}`\n",
        markdown_sha256="a" * 64,
        latency_ms=5.0,
        latest_checks=[],
        timeline={"entries": [], "constraints": []},
        spans=[],
        repo_map=None,
        stats={"model_calls": 0},
        limitations=[],
    )


def test_all_plugin_bundles_are_spec_valid_and_portable():
    # 1. Marketplace files point to real directories with valid manifests
    for mpath in (
        REPO_ROOT / ".claude-plugin" / "marketplace.json",
        REPO_ROOT / ".cursor-plugin" / "marketplace.json",
    ):
        mdata = json.loads(mpath.read_text(encoding="utf-8"))
        assert mdata["plugins"]
        for entry in mdata["plugins"]:
            src = (REPO_ROOT / entry["source"]).resolve()
            assert src.is_dir(), f"Missing plugin source dir: {src}"

    # 2. Claude Code plugin bundle
    croot = REPO_ROOT / "plugins" / "claude"
    assert json.loads((croot / ".claude-plugin" / "plugin.json").read_text())["name"] == "daemonstate"
    cmcp = json.loads((croot / ".mcp.json").read_text())
    assert cmcp["mcpServers"]["daemonstate"]["args"] == ["mcp"]
    chooks = json.loads((croot / "hooks" / "hooks.json").read_text())["hooks"]
    assert {"PreCompact", "Stop", "SessionStart", "UserPromptSubmit"} <= set(chooks)

    # 3. Antigravity plugin bundle
    aroot = REPO_ROOT / "plugins" / "antigravity"
    assert json.loads((aroot / "plugin.json").read_text())["name"] == "daemonstate"
    assert json.loads((aroot / "mcp_config.json").read_text())["mcpServers"]["daemonstate"]["args"] == ["mcp"]
    ahooks = json.loads((aroot / "hooks.json").read_text())["daemonstate-continuity"]
    assert "--format antigravity" in ahooks["SessionStart"][0]["command"]
    assert "--format antigravity" in ahooks["PreInvocation"][0]["command"]
    assert "--format antigravity" in ahooks["Stop"][0]["command"]
    assert "trigger: always_on" in (aroot / "rules" / "daemonstate-continuity.md").read_text()

    # 4. Cursor plugin bundle
    kroot = REPO_ROOT / "plugins" / "cursor"
    assert json.loads((kroot / "plugin.json").read_text())["name"] == "daemonstate"
    assert json.loads((kroot / ".mcp.json").read_text())["mcpServers"]["daemonstate"]["args"] == ["mcp"]
    khooks = json.loads((kroot / "hooks" / "hooks.json").read_text())
    assert khooks["version"] == 1 and {"sessionStart", "beforeSubmitPrompt", "stop"} <= set(khooks["hooks"])
    assert "alwaysApply: true" in (kroot / "rules" / "daemonstate-continuity.mdc").read_text()

    # 5. All 4 slash skills exist inside every plugin bundle and contain zero machine-local paths
    for root in (croot, aroot, kroot):
        for skill in ("handoff", "status", "search", "pause"):
            sfile = root / "skills" / skill / "SKILL.md"
            assert sfile.is_file(), f"Missing skill {sfile}"
            txt = sfile.read_text(encoding="utf-8")
            assert txt.startswith("---\nname: ") and "/Users/" not in txt
        for jf in root.rglob("*.json"):
            assert "/Users/" not in jf.read_text(encoding="utf-8")


def test_pause_resume_prune_universal_mcp_and_ui_rendering(tmp_path: Path, monkeypatch, capsys):
    repo = tmp_path / "ux-repo"
    _init_repo(repo)
    agy_cfg = tmp_path / "agy-cfg"
    monkeypatch.setenv("ANTIGRAVITY_CONFIG_DIR", str(agy_cfg))
    monkeypatch.setenv("CLAUDE_HOME", str(tmp_path / ".e1"))
    monkeypatch.setenv("CODEX_HOME", str(tmp_path / ".e2"))
    monkeypatch.setenv("OPENCODE_HOME", str(tmp_path / ".e3"))
    monkeypatch.setenv("CURSOR_HOME", str(tmp_path / ".e4"))
    monkeypatch.setenv("ANTIGRAVITY_HOME", str(tmp_path / ".e5"))

    # Pause blocks ALL hooks (stop, session-start, prompt-recall) AND MCP cleanly without deleting data
    save_checkpoint(repo, _dummy_pack("pre-pause-1", 1))
    assert is_paused(repo) is False
    assert cli.main(["pause", "--repo", str(repo)]) == 0
    assert "Paused" in capsys.readouterr().out
    assert is_paused(repo) is True
    assert run_hook("stop", repo_path=str(repo), stdin_payload={}, output_format="claude")["action"] == "paused"
    assert run_hook("stop", repo_path=str(repo), stdin_payload={}, output_format="antigravity") == {}
    assert run_hook("session-start", repo_path=str(repo), stdin_payload={"cwd": str(repo)}, output_format="antigravity") == {}
    assert run_hook("session-start", repo_path=str(repo), stdin_payload={"cwd": str(repo)}, output_format="plain") == ""
    mcp_paused = json.loads(asyncio.run(mcp_server.call_tool("get_session_context", {"repo_path": str(repo)}))[0].text)
    assert mcp_paused["ok"] is False and mcp_paused["paused"] is True
    assert subprocess.run(["git", "-C", str(repo), "status", "--porcelain"], capture_output=True, text=True).stdout == ""
    assert cli.main(["resume", "--repo", str(repo)]) == 0
    assert "Resumed" in capsys.readouterr().out
    assert is_paused(repo) is False
    set_paused(repo, False)
    prune_checkpoints(repo, session_id="pre-pause-1")

    # Universal MCP registration wires .mcp.json, .cursor/mcp.json, and Antigravity mcp_config.json
    mcp_res = register_mcp_configs(repo)
    assert len(mcp_res) == 3 and all(r["changed"] for r in mcp_res)
    assert (repo / ".mcp.json").is_file()
    assert (repo / ".cursor" / "mcp.json").is_file()
    assert (agy_cfg / "mcp_config.json").is_file()
    assert all(not r["changed"] for r in register_mcp_configs(repo))

    # Checkpoint pruning by session_id and by --keep
    save_checkpoint(repo, _dummy_pack("keep-1", 1))
    save_checkpoint(repo, _dummy_pack("scratch-x", 2))
    save_checkpoint(repo, _dummy_pack("keep-2", 3))
    assert len(list_checkpoints(repo, limit=10)) == 3
    res_del = prune_checkpoints(repo, session_id="scratch-x")
    assert len(res_del["deleted"]) == 1 and res_del["remaining"] == 2
    assert cli.main(["checkpoints", "--repo", str(repo), "--prune", "--keep", "1", "--json"]) == 0
    pruned = json.loads(capsys.readouterr().out)
    assert len(pruned["deleted"]) == 1 and pruned["remaining"] == 1

    # Polished UI renders cleanly in both color and plain modes
    doc = run_doctor(repo)
    assert doc["mcp_json_configured"] and doc["cursor_mcp_configured"] and doc["antigravity_mcp_configured"]
    plain = render_doctor(doc, color=False)
    colored = render_doctor(doc, color=True)
    assert "◆ DaemonState" in plain and "\033[" not in plain
    assert "\033[" in colored
    st_txt = render_status(str(repo), "main", repo, [], [], paused=True, color=False)
    assert "PAUSED" in st_txt
