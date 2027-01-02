"""Tests for 3-gate background prompt recall and multi-session MCP drill-down."""

from __future__ import annotations

import asyncio
import json
import subprocess
from pathlib import Path

import daemonstate.hooks as hooks_mod
import daemonstate.mcp_server as mcp_mod
import daemonstate.recall as recall_mod
from daemonstate.compiler import compile_handoff
from daemonstate.doctor import set_paused
from daemonstate.git_store import save_checkpoint
from daemonstate.hooks import install_hooks, run_hook
from daemonstate.models import SessionEvent, SessionTranscript
from daemonstate.recall import recall_prompt_context
from daemonstate.search import search_sessions


def _init_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "recall-repo"
    repo.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-b", "main", str(repo)], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.email", "t@e.com"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "config", "user.name", "T"], check=True, capture_output=True)
    (repo / "frontend").mkdir(parents=True, exist_ok=True)
    (repo / "frontend" / "wrangler.jsonc").write_text('{"name":"site"}\n', encoding="utf-8")
    (repo / "app.py").write_text("def ok():\n    return True\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(repo), "add", "."], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True)
    return repo


def _prior_session(repo: Path) -> SessionTranscript:
    return SessionTranscript(
        provider="antigravity",
        session_id="sess-old-001",
        cwd=str(repo),
        updated_at="2027-01-02T10:00:00Z",
        events=[
            SessionEvent(
                "ev-u1", 100, "user_request", "user",
                "Keep the live site www.daemonstate.com in frontend/ intact, we will rework it later.",
            ),
            SessionEvent(
                "ev-e1", 150, "file_edit", "tool", "inspected wrangler",
                payload={"path": str(repo / "frontend" / "wrangler.jsonc")},
            ),
            SessionEvent(
                "ev-a1", 200, "assistant_update", "assistant",
                "Preserved frontend/ for www.daemonstate.com; 122 of 167 files are unused v1 dashboard pages behind WAITLIST_ONLY.",
            ),
            SessionEvent(
                "ev-u-meta", 250, "user_request", "user",
                "i asked in a new session what do u remember, and it gave this: Resumed: Continuing from sess-old-001 about www.daemonstate.com frontend WAITLIST_ONLY",
            ),
            SessionEvent("ev-a-meta", 260, "assistant_update", "assistant", "That recap looks about 8.5/10."),
            SessionEvent("ev-u2", 300, "user_request", "user", "Now harden the MCP server and hooks."),
            SessionEvent("ev-a2", 400, "assistant_update", "assistant", "Hardened MCP tools and hooks; 63 tests passing."),
            SessionEvent("ev-u3", 500, "user_request", "user", "Did we push local changes to origin/main?"),
            SessionEvent("ev-a3", 600, "assistant_update", "assistant", "Yes, origin/main is synced and clean."),
        ],
    )


def test_three_gate_prompt_recall_end_to_end(tmp_path: Path, monkeypatch):
    repo = _init_repo(tmp_path)
    prior = _prior_session(repo)
    saved_prior = save_checkpoint(repo, compile_handoff(prior, repo_path=repo))
    monkeypatch.setattr(hooks_mod, "discover_latest_session", lambda root: prior)

    # Gate 1: BEFORE SessionStart retrieval runs for conv-new-2, prompt-recall must NOT fire
    unactivated = run_hook(
        "prompt-recall",
        repo_path=str(repo),
        stdin_payload={"cwd": str(repo), "conversationId": "conv-new-2", "invocationNum": 0, "lastUserInput": "let's remake the website now"},
        output_format="antigravity",
    )
    assert unactivated == {}

    # Run SessionStart for fresh session conv-new-2 -> activates Gate 1 with immutable ref
    start_out = run_hook(
        "session-start",
        repo_path=str(repo),
        stdin_payload={"cwd": str(repo), "conversationId": "conv-new-2"},
        output_format="antigravity",
    )
    assert start_out.get("injectSteps")

    # Gate 2 miss: unrelated prompt must bail out at checkpoint stage without opening raw transcript
    scan_calls: list[str] = []
    monkeypatch.setattr(recall_mod, "_find_transcript", lambda root, sid, prov: (scan_calls.append(sid), prior)[1])
    unrelated = recall_prompt_context(repo, "help me write a regex for ISO timestamps", current_session_id="conv-new-2")
    assert unrelated["matched"] is False and unrelated["reason"] == "no_checkpoint_match"
    assert scan_calls == []

    # Short/recap prompts bail out immediately too
    assert recall_prompt_context(repo, "yes push it", current_session_id="conv-new-2")["matched"] is False
    assert recall_prompt_context(repo, "what do you remember from the previous session", current_session_id="conv-new-2")["matched"] is False

    # Antigravity PreInvocation with invocationNum > 0 must never run recall on tool-call loops
    tool_loop = run_hook(
        "prompt-recall",
        repo_path=str(repo),
        stdin_payload={"cwd": str(repo), "conversationId": "conv-new-2", "invocationNum": 2, "lastUserInput": "let's remake the website now"},
        output_format="antigravity",
    )
    assert tool_loop == {}

    # Even after conv-new-2 advances `latest` checkpoint on Stop, immutable ref still recalls prior session!
    new_session = SessionTranscript(
        provider="antigravity",
        session_id="conv-new-2",
        cwd=str(repo),
        updated_at="2027-01-02T11:00:00Z",
        events=[
            SessionEvent("n1", 10, "user_request", "user", "Let's check plugin manifests."),
            SessionEvent("n2", 20, "assistant_update", "assistant", "Checked plugin manifests."),
        ],
    )
    save_checkpoint(repo, compile_handoff(new_session, repo_path=repo))
    assert saved_prior["ref"]

    # Gate 3 hit: website pivot matches alias (site/frontend) -> attaches paired Request + AI Reply!
    hit = run_hook(
        "prompt-recall",
        repo_path=str(repo),
        stdin_payload={"cwd": str(repo), "conversationId": "conv-new-2", "invocationNum": 0, "lastUserInput": "let's remake the website now"},
        output_format="antigravity",
    )
    injected_text = hit["injectSteps"][0]["systemMessage"]["systemMessage"]
    assert "sess-old-001" in injected_text
    assert "HISTORICAL FACTS ONLY" in injected_text
    assert "briefly flag the conflict" in injected_text
    assert "ev-u-meta" not in injected_text
    assert "Request:" in injected_text and "www.daemonstate.com" in injected_text
    assert "AI reply:" in injected_text and "WAITLIST_ONLY" in injected_text
    assert "wrangler.jsonc" in injected_text
    assert len(injected_text) <= 900 * 4 + 200
    assert scan_calls == ["sess-old-001"]

    # Deduplication: second website follow-up does NOT re-inject the same turn
    dup = run_hook(
        "prompt-recall",
        repo_path=str(repo),
        stdin_payload={"cwd": str(repo), "conversationId": "conv-new-2", "invocationNum": 0, "lastUserInput": "clean up the frontend website dashboard"},
        output_format="antigravity",
    )
    assert dup == {}

    # Claude Code UserPromptSubmit format works identically
    run_hook("session-start", repo_path=str(repo), stdin_payload={"cwd": str(repo), "session_id": "claude-new-3"}, output_format="claude")
    claude_hit = run_hook(
        "prompt-recall",
        repo_path=str(repo),
        stdin_payload={"cwd": str(repo), "session_id": "claude-new-3", "prompt": "let's rebuild the frontend website"},
        output_format="claude",
    )
    assert claude_hit["hookSpecificOutput"]["hookEventName"] == "UserPromptSubmit"
    assert "WAITLIST_ONLY" in claude_hit["hookSpecificOutput"]["additionalContext"]

    # Pause suppresses prompt-recall cleanly
    set_paused(repo, True)
    assert run_hook(
        "prompt-recall",
        repo_path=str(repo),
        stdin_payload={"cwd": str(repo), "session_id": "claude-new-3", "prompt": "check MCP server hooks"},
        output_format="claude",
    ) == {}


def test_install_hooks_wires_prompt_recall_everywhere(tmp_path: Path, monkeypatch):
    repo = _init_repo(tmp_path)
    monkeypatch.setenv("ANTIGRAVITY_CONFIG_DIR", str(tmp_path / "agy-cfg"))
    info = install_hooks(repo, scope="project", target="all")
    assert "PromptRecall" in info["active_hooks"]
    assert "UserPromptSubmit" in json.loads((repo / ".claude" / "settings.json").read_text())["hooks"]
    assert "PreInvocation" in json.loads((repo / ".agents" / "hooks.json").read_text())["daemonstate-continuity"]
    assert "beforeSubmitPrompt" in json.loads((repo / ".cursor" / "hooks.json").read_text())["hooks"]


def test_multisession_mcp_search_excerpt_and_checkpoint_ref(tmp_path: Path, monkeypatch):
    repo = _init_repo(tmp_path)
    old_sess = _prior_session(repo)
    saved_old = save_checkpoint(repo, compile_handoff(old_sess, repo_path=repo))

    cur_sess = SessionTranscript(
        provider="antigravity",
        session_id="sess-cur-002",
        cwd=str(repo),
        updated_at="2027-01-02T12:00:00Z",
        events=[
            SessionEvent("cur-u1", 10, "user_request", "user", "WAITLIST_ONLY frontend"),
            SessionEvent("cur-a1", 20, "assistant_update", "assistant", "Looking into it."),
        ],
    )
    save_checkpoint(repo, compile_handoff(cur_sess, repo_path=repo))

    # Multi-session search suppresses self-echo in cur_sess and finds WAITLIST_ONLY in old_sess within token budget
    res = search_sessions([cur_sess, old_sess], "WAITLIST_ONLY frontend", token_budget=600)
    assert res["estimated_tokens"] <= 600
    assert any(r["session_id"] == "sess-old-001" and r["event_id"] == "ev-a1" for r in res["results"])
    assert not any(r["event_id"] == "cur-u1" for r in res["results"])

    # MCP tools resolve multi-session search, cross-session event_id, and explicit checkpoint_ref
    monkeypatch.setattr(mcp_mod, "discover_work_sessions", lambda root, providers=None, limit=5: [cur_sess, old_sess][:limit])
    monkeypatch.setattr(mcp_mod, "discover_latest_session", lambda root, providers=None: cur_sess)

    s_out = json.loads(asyncio.run(mcp_mod.call_tool("search_session", {"repo_path": str(repo), "query": "WAITLIST_ONLY"}))[0].text)
    assert s_out["ok"] and any(r["session_id"] == "sess-old-001" for r in s_out["results"])

    # get_event_excerpt finds ev-a1 in old_sess even without passing session_id
    e_out = json.loads(asyncio.run(mcp_mod.call_tool("get_event_excerpt", {"repo_path": str(repo), "event_id": "ev-a1"}))[0].text)
    assert e_out["ok"] and e_out["session_id"] == "sess-old-001" and "WAITLIST_ONLY" in e_out["excerpt"]

    # get_session_context loads the exact older checkpoint_ref even after latest moved to cur_sess
    c_out = json.loads(asyncio.run(mcp_mod.call_tool("get_session_context", {"repo_path": str(repo), "checkpoint_ref": saved_old["ref"]}))[0].text)
    assert c_out["ok"] and c_out["session_id"] == "sess-old-001"
