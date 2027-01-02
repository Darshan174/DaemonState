"""Tests for delayed async tool-result linking (cell, session, bash, handoffs, safety)."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest

from daemonstate.analyzer import analyze_events
from daemonstate.models import SessionEvent


def _async_events(kind: str = "cell", *, wrong_handle: bool = False, batch: bool = False) -> list[SessionEvent]:
    start, poll, key, handle, running = {
        "cell": ("exec", "wait", "cell_id", "7", "Script running with cell ID 7"),
        "session": ("exec_command", "write_stdin", "session_id", 23, "Process running with session ID 23"),
        "bash": ("Bash", "BashOutput", "bash_id", "b123", "Command running in background with ID: b123"),
    }[kind]
    command = "pytest -q tests/test_cache.py"
    raw_input = json.dumps({"cmd": command, "workdir": "/repo"})
    if batch:
        raw_input = 'await Promise.all([tools.exec_command({cmd:"pytest tests/a.py"}), tools.exec_command({cmd:"pytest tests/b.py"})])'
    return [
        SessionEvent("u1", 1, "user_request", "user", "Fix cache ordering. Never push changes."),
        SessionEvent(
            "call", 2, "command_call", "assistant", command,
            payload={"call_id": "start", "tool_name": start, "input": raw_input, "command": command, "cwd": "/repo"},
        ),
        SessionEvent(
            "run", 3, "command_result", "tool", running,
            payload={"call_id": "start", "tool_name": start, "command": command, "cwd": "/repo", "exit_code": None},
        ),
        SessionEvent(
            "poll", 4, "tool_call", "assistant", "",
            payload={"call_id": "poll", "tool_name": poll, "input": {key: "wrong" if wrong_handle else handle}},
        ),
        SessionEvent(
            "res", 5, "tool_result", "tool", "Process exited with code 0\n2 passed in 0.2s",
            payload={"call_id": "poll", "tool_name": poll, "command": None, "exit_code": 0, "passed": True},
        ),
    ]


@pytest.mark.parametrize("kind", ["cell", "session", "bash"])
def test_delayed_result_binds_across_providers(kind: str):
    res = analyze_events(_async_events(kind))
    latest = res["latest_checks"][0]
    assert latest["status"] == "passed"
    assert latest["normalized_command"] == "pytest tests/test_cache.py"
    assert latest["source_sequence_number"] == 5
    assert latest["async_link"]["origin"]["source_sequence_number"] == 3
    assert latest["async_link"]["poll_call"]["source_sequence_number"] == 4
    assert res["async_linked"] == 1


@pytest.mark.parametrize("reason", ["wrong-handle", "future-boundary", "ambiguous-batch"])
def test_unsafe_or_missing_link_fails_closed(reason: str):
    events = _async_events(wrong_handle=reason == "wrong-handle", batch=reason == "ambiguous-batch")
    boundary = 4 if reason == "future-boundary" else None
    res = analyze_events(events, boundary_sequence=boundary)
    assert res["latest_checks"][0]["status"] == "running"
    assert res["async_linked"] == 0


def test_cell_wait_hands_off_to_pty_session_poll():
    events = _async_events("cell")
    events[-1] = SessionEvent(
        "spawn", 5, "tool_result", "tool",
        "Script completed\nOutput:\n" + json.dumps({"session_id": 23, "output": "collecting", "exit_code": None}),
        payload={"call_id": "poll", "tool_name": "wait", "exit_code": 0, "passed": True},
    )
    events.extend([
        SessionEvent("p2", 6, "tool_call", "assistant", "", payload={"call_id": "p2", "tool_name": "write_stdin", "input": '{"session_id": 23}'}),
        SessionEvent("r2", 7, "tool_result", "tool", "Process exited with code 1\n1 failed, 2 passed in 0.2s", payload={"call_id": "p2", "tool_name": "write_stdin", "exit_code": 1}),
    ])
    res = analyze_events(events)
    latest = res["latest_checks"][0]
    assert latest["status"] == "failed"
    assert latest["source_sequence_number"] == 7
    assert res["async_linked"] == 2


def test_single_literal_wrapped_js_poll_linked_without_eval():
    events = _async_events("session")
    events[-2] = SessionEvent(
        "poll", 4, "command_call", "assistant", "",
        payload={"call_id": "poll", "tool_name": "exec", "command": None, "input": 'const r = await tools.write_stdin({session_id: 23, chars: ""}); text(r);'},
    )
    events[-1] = SessionEvent(
        "res", 5, "command_result", "tool", 'Script completed\nOutput:\n{"exit_code":0,"output":"2 passed in 0.2s"}',
        payload={"call_id": "poll", "tool_name": "exec", "command": None, "exit_code": 0},
    )
    res = analyze_events(events)
    assert res["latest_checks"][0]["status"] == "passed"
    assert res["async_linked"] == 1


def test_stale_repoll_on_completed_cell_cannot_overwrite_outcome():
    events = _async_events("cell")
    events.extend([
        SessionEvent("extra", 6, "tool_call", "assistant", "", payload={"call_id": "extra", "tool_name": "wait", "input": {"cell_id": "7"}}),
        SessionEvent("closed", 7, "tool_result", "tool", "Unknown cell ID 7", payload={"call_id": "extra", "tool_name": "wait", "passed": False}),
    ])
    res = analyze_events(events)
    assert res["latest_checks"][0]["status"] == "passed"
    assert res["latest_checks"][0]["source_sequence_number"] == 5
    assert res["async_ignored_completed"] == 1


def test_bash_running_status_stays_nonterminal_until_final_poll():
    events = _async_events("bash")
    final = replace(events[-1], event_id="final", sequence_number=7, payload={"call_id": "final-poll", "tool_name": "BashOutput"})
    events[-1] = replace(events[-1], content="<status>running</status>\n1 passed so far", payload={"call_id": "poll", "tool_name": "BashOutput", "passed": True})
    events.extend([
        SessionEvent("fp", 6, "tool_call", "assistant", "", payload={"call_id": "final-poll", "tool_name": "BashOutput", "input": {"bash_id": "b123"}}),
        final,
    ])
    res = analyze_events(events)
    assert res["latest_checks"][0]["status"] == "passed"
    assert res["latest_checks"][0]["source_sequence_number"] == 7
    assert res["async_linked"] == 2
