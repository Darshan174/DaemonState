from __future__ import annotations

import json
from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.models import SourceDocument, Workspace
from app.services.access import AccessScope
from app.services.session_events import NormalizedSessionEvent, persist_session_events
from app.services.session_retrieval import latest_command_state_view, load_session_retrieval_context


async def _history(db_session, events, *, boundary=None, restricted_sequences=()):
    workspace = Workspace(name="Async check history", slug=f"async-{uuid4().hex}")
    db_session.add(workspace)
    await db_session.flush()
    public = SourceDocument(workspace_id=workspace.id, source_type="agent_session", external_id=f"public-{uuid4()}",
                            content="Synthetic async capture", metadata_json="{}", visibility_scope="workspace")
    restricted = SourceDocument(workspace_id=workspace.id, source_type="agent_session", external_id=f"restricted-{uuid4()}",
                                content="Restricted source", metadata_json="{}", visibility_scope="restricted")
    db_session.add_all([public, restricted])
    await db_session.flush()
    session_id = f"async-{uuid4()}"
    for source, rows in ((public, [e for e in events if e.sequence_number not in restricted_sequences]),
                         (restricted, [e for e in events if e.sequence_number in restricted_sequences])):
        await persist_session_events(db_session, workspace_id=workspace.id, source_document=source,
                                     provider="codex", session_id=session_id, events=rows)
    return await load_session_retrieval_context(
        db_session, SimpleNamespace(workspace_id=workspace.id, provider="codex", session_id=session_id),
        boundary_sequence=boundary if boundary is not None else max(e.sequence_number for e in events),
        access_scope=AccessScope(principal_id="reader", workspace_ids=frozenset({workspace.id})),
    )


def _events(kind="cell", *, wrong_handle=False, batch=False):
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
        NormalizedSessionEvent(provider_event_id="user", sequence_number=1, event_type="user_request", role="user", content="Fix cache ordering. Do not push changes."),
        NormalizedSessionEvent(provider_event_id="call", sequence_number=2, event_type="command_call", role="assistant",
                               payload={"call_id": "start", "tool_name": start, "input": raw_input, "command": command, "cwd": "/repo"}),
        NormalizedSessionEvent(provider_event_id="running", sequence_number=3, event_type="command_result", role="tool", content=running,
                               payload={"call_id": "start", "tool_name": start, "command": command, "cwd": "/repo", "exit_code": None}),
        NormalizedSessionEvent(provider_event_id="poll", sequence_number=4, event_type="tool_call", role="assistant",
                               payload={"call_id": "poll", "tool_name": poll, "input": {key: "wrong" if wrong_handle else handle}}),
        NormalizedSessionEvent(provider_event_id="result", sequence_number=5, event_type="tool_result", role="tool",
                               content="Process exited with code 0\n2 passed in 0.2s",
                               payload={"call_id": "poll", "tool_name": poll, "command": None, "exit_code": 0, "passed": True}),
    ]


@pytest.mark.parametrize("kind", ["cell", "session", "bash"])
async def test_delayed_result_binds_to_original_command_and_source_chain(db_session, kind):
    context = await _history(db_session, _events(kind))
    latest = context["latest_commands"][0]
    assert latest["status"] == "passed"
    assert latest["normalized_command"] == "pytest tests/test_cache.py"
    assert latest["source_sequence_number"] == 5
    assert latest["async_link"]["origin"]["source_sequence_number"] == 3
    assert latest["async_link"]["poll_call"]["source_sequence_number"] == 4
    assert context["async_linked_result_count"] == 1
    original = next(span for span in context["spans"] if span["source_sequence_number"] == 3)
    assert original["command_state"] == "superseded"
    assert original["latest_result_status"] == "passed"
    linked = next(span for span in context["spans"] if span["source_sequence_number"] == 5)
    assert linked["async_link"] == latest["async_link"]


@pytest.mark.parametrize("reason", ["missing-link", "future-result", "restricted-call", "ambiguous-batch"])
async def test_missing_or_unsafe_link_never_claims_a_completed_check(db_session, reason):
    context = await _history(
        db_session, _events(wrong_handle=reason == "missing-link", batch=reason == "ambiguous-batch"),
        boundary=4 if reason == "future-result" else None,
        restricted_sequences=(4,) if reason == "restricted-call" else (),
    )
    assert context["latest_commands"][0]["status"] == "running"
    view = latest_command_state_view({**context, "token_budget": 4_000})
    assert "no result recorded" in view["content"]
    assert "| passed |" not in view["content"]
    assert context["async_linked_result_count"] == 0


async def test_wrapper_completion_without_a_check_result_stays_unknown(db_session):
    events = _events()
    events[-1] = NormalizedSessionEvent(
        provider_event_id="result", sequence_number=5, event_type="tool_result", role="tool",
        content="Script completed\nOutput:\n", payload={"call_id": "poll", "tool_name": "wait", "exit_code": 0, "passed": True},
    )
    context = await _history(db_session, events)
    assert context["latest_commands"][0]["status"] == "unknown"


@pytest.mark.parametrize("include_null_exit", [True, False])
async def test_cell_wait_can_handoff_to_a_process_poll(db_session, include_null_exit):
    events = _events()
    events[-1] = NormalizedSessionEvent(
        provider_event_id="spawned-process", sequence_number=5, event_type="tool_result", role="tool",
        content='Script completed\nOutput:\n' + json.dumps({"session_id": 23, "output": "collecting tests", **({"exit_code": None} if include_null_exit else {})}),
        payload={"call_id": "poll", "tool_name": "wait", "exit_code": 0, "passed": True},
    )
    events.extend([
        NormalizedSessionEvent(provider_event_id="process-poll", sequence_number=6, event_type="tool_call", role="assistant",
                               payload={"call_id": "process-poll", "tool_name": "write_stdin", "input": '{"session_id":23}'}),
        NormalizedSessionEvent(provider_event_id="process-result", sequence_number=7, event_type="tool_result", role="tool",
                               content='Process exited with code 1\n1 failed, 2 passed in 0.2s',
                               payload={"call_id": "process-poll", "tool_name": "write_stdin", "exit_code": 1}),
    ])
    context = await _history(db_session, events)
    latest = context["latest_commands"][0]
    assert latest["status"] == "failed"
    assert latest["source_sequence_number"] == 7
    assert latest["async_link"]["origin"]["source_sequence_number"] == 3
    assert context["async_linked_result_count"] == 2


async def test_single_literal_poll_inside_exec_is_linked_without_evaluating_script(db_session):
    events = _events("session")
    events[-2] = NormalizedSessionEvent(
        provider_event_id="poll", sequence_number=4, event_type="command_call", role="assistant",
        payload={"call_id": "poll", "tool_name": "exec", "command": None,
                 "input": 'const r = await tools.write_stdin({session_id: 23, chars: ""}); text(r);'},
    )
    events[-1] = NormalizedSessionEvent(
        provider_event_id="result", sequence_number=5, event_type="command_result", role="tool",
        content='Script completed\nOutput:\n{"exit_code":0,"output":"2 passed in 0.2s"}',
        payload={"call_id": "poll", "tool_name": "exec", "command": None, "exit_code": 0},
    )
    context = await _history(db_session, events)
    assert context["latest_commands"][0]["status"] == "passed"
    assert context["latest_commands"][0]["source_sequence_number"] == 5
    assert context["async_linked_result_count"] == 1


async def test_repolling_a_completed_cell_cannot_replace_its_actual_result(db_session):
    events = _events()
    events.extend([
        NormalizedSessionEvent(provider_event_id="extra-poll", sequence_number=6, event_type="tool_call", role="assistant",
                               payload={"call_id": "extra", "tool_name": "wait", "input": {"cell_id": "7"}}),
        NormalizedSessionEvent(provider_event_id="closed-cell", sequence_number=7, event_type="tool_result", role="tool",
                               content="Unknown cell ID 7", payload={"call_id": "extra", "tool_name": "wait", "passed": False}),
    ])
    context = await _history(db_session, events)
    assert context["latest_commands"][0]["status"] == "passed"
    assert context["latest_commands"][0]["source_sequence_number"] == 5
    assert context["async_ignored_completed_poll_count"] == 1


async def test_bash_poll_running_status_without_repeated_id_is_nonterminal(db_session):
    from dataclasses import replace
    events = _events("bash")
    final = replace(events[-1], provider_event_id="final", sequence_number=7,
                    payload={"call_id": "final-poll", "tool_name": "BashOutput"})
    events[-1] = replace(events[-1], content="<status>running</status>\n1 passed so far",
                         payload={"call_id": "poll", "tool_name": "BashOutput", "passed": True})
    events.extend([
        NormalizedSessionEvent(provider_event_id="final-poll", sequence_number=6, event_type="tool_call", role="assistant",
                               payload={"call_id": "final-poll", "tool_name": "BashOutput", "input": {"bash_id": "b123"}}),
        final,
    ])
    context = await _history(db_session, events)
    assert context["latest_commands"][0]["status"] == "passed"
    assert context["latest_commands"][0]["source_sequence_number"] == 7
    assert context["async_linked_result_count"] == 2


async def test_completion_after_next_request_does_not_rewrite_previous_interval(db_session):
    events = _events()
    events[3:3] = [NormalizedSessionEvent(provider_event_id="next-user", sequence_number=4, event_type="user_request", role="user",
                                         content="Now review the documentation only.")]
    # Give the poll and completion distinct positions after that new request.
    from dataclasses import replace
    events[-2] = replace(events[-2], sequence_number=5)
    events[-1] = replace(events[-1], sequence_number=6)
    context = await _history(db_session, events)
    first, second = context["timeline"]["entries"]
    assert first["outcome"]["status"] == "running"
    assert first["outcome"]["sequence_number"] == 3
    assert second["outcome"]["status"] == "passed"
    assert second["outcome"]["sequence_number"] == 6
    assert second["outcome"]["origin_sequence_number"] == 3


async def test_earliest_request_survives_beyond_the_recent_excerpt_window(db_session):
    from app.services.session_timeline import render_user_constraints, session_timeline_view
    first = "Review the original cache migration carefully before changing the parser. Never push changes."
    events = [NormalizedSessionEvent(provider_event_id="first", sequence_number=1,
                                     event_type="user_request", role="user", content=first)]
    events.extend(NormalizedSessionEvent(
        provider_event_id=f"note-{index}", sequence_number=index, event_type="assistant_update", role="assistant",
        content=f"Completed routine inspection {index} of cache diagnostics.",
    ) for index in range(2, 5_205))
    events.append(NormalizedSessionEvent(provider_event_id="last", sequence_number=5_205,
                                         event_type="user_request", role="user", content="Now explain the final cache behavior."))
    context = await _history(db_session, events)
    assert context["reviewed_event_count"] == 5_000
    assert context["scanned_event_count"] == 5_205
    assert all(span["source_sequence_number"] > 1 for span in context["spans"])
    assert context["timeline"]["source_request_count"] == 2
    view = session_timeline_view(context)
    full_text = view["content"] + render_user_constraints(context, visible_text=view["content"])
    assert "#1: Review the original cache migration" in full_text
    assert "Never push changes." in full_text
