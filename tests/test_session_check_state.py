from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

import pytest

from app.models import SourceDocument, Workspace
from app.services.access import AccessScope
from app.services.check_identity import parse_check_command
from app.services.session_events import NormalizedSessionEvent, persist_session_events
from app.services.session_retrieval import latest_command_state_view, load_session_retrieval_context


async def _load(db_session, runs, *, boundary=None):
    workspace = Workspace(name="Check history", slug=f"checks-{uuid4().hex}")
    db_session.add(workspace)
    await db_session.flush()
    source = SourceDocument(workspace_id=workspace.id, source_type="agent_session",
                            external_id=f"test:{uuid4()}", content="Synthetic check history", metadata_json="{}")
    db_session.add(source)
    await db_session.flush()
    session_id = f"checks-{uuid4()}"
    await persist_session_events(
        db_session, workspace_id=workspace.id, source_document=source, provider="codex", session_id=session_id,
        events=[NormalizedSessionEvent(
            provider_event_id=f"run-{index}", sequence_number=index, event_type="command_result", role="tool",
            content=output, payload={"command": command, "cwd": "/repo", "exit_code": exit_code, "passed": exit_code == 0},
        ) for index, (command, output, exit_code) in enumerate(runs, 1)],
    )
    return await load_session_retrieval_context(
        db_session, SimpleNamespace(workspace_id=workspace.id, provider="codex", session_id=session_id),
        boundary_sequence=len(runs) if boundary is None else boundary, access_scope=AccessScope.local(),
    )


async def test_nine_piped_failures_are_not_promoted_by_tail_exit_zero(db_session):
    context = await _load(db_session, [
        (f"python3 -m pytest tests/test_case_{index}.py -q 2>&1 | tail -50",
         f"FAILED tests/test_case_{index}.py::test_check\n{index + 1} failed, 8 passed in 1.20s", 0)
        for index in range(9)
    ])
    assert len(context["latest_commands"]) == 9
    assert {item["status"] for item in context["latest_commands"]} == {"failed"}
    assert all(item["verification_check"] and item["pinned"] for item in context["latest_commands"])
    assert {span["command_status"] for span in context["spans"]} == {"failed"}


@pytest.mark.parametrize(("earlier", "later", "covered"), [
    ("pytest tests/test_cache.py::test_bad", "pytest tests/test_cache.py", True),
    ("pytest tests/test_cache.py", "python3.13 -m pytest tests/ -q | tail -50", True),
    ("pytest tests/test_cache.py", "pytest", True),
    ("pytest tests/test_cache.py -k bad", "pytest tests/", True),
    ("pytest tests/test_cache.py", "pytest tests/ -k good", False),
    ("pytest tests/", "pytest tests/test_cache.py", False),
    ("pytest tests/test_cache.py tests/test_other.py", "pytest tests/test_cache.py", False),
])
async def test_later_passing_scope_supersedes_only_covered_failures(db_session, earlier, later, covered):
    context = await _load(db_session, [(earlier, "1 failed in 0.2s", 1), (later, "25 passed in 0.3s", 0)])
    old = next(item for item in context["latest_commands"] if item["source_sequence_number"] == 1)
    span = next(item for item in context["spans"] if item["source_sequence_number"] == 1)
    if covered:
        assert old["capture_state"] == "superseded"
        assert old["pinned"] is False
        assert old["coverage_result"]["source_sequence_number"] == 2
        assert span["command_state"] == "superseded"
        assert span["latest_result_status"] == "passed"
    else:
        assert old["capture_state"] == "latest_at_capture"
        assert old["pinned"] is True
        assert span["latest_result_status"] == "failed"


async def test_future_passing_suite_cannot_clear_capture_time_failure(db_session):
    context = await _load(db_session, [
        ("pytest tests/test_cache.py", "1 failed in 0.2s", 1),
        ("pytest tests/", "25 passed in 0.3s", 0),
    ], boundary=1)
    assert len(context["latest_commands"]) == 1
    assert context["latest_commands"][0]["capture_state"] == "latest_at_capture"
    assert context["latest_commands"][0]["status"] == "failed"


def _state(index, command, status):
    identity = parse_check_command(command, "/repo")
    return {
        "command_key": identity.key, "normalized_command": identity.command, "display_command": identity.display,
        "cwd": identity.cwd, "source_event_id": str(uuid4()), "source_sequence_number": index,
        "status": status, "verification_check": identity.verification, "pinned": True,
        "capture_state": "latest_at_capture",
    }


def test_latest_table_is_verification_only_and_prioritizes_unresolved_checks():
    rows = [_state(index, f"pytest tests/test_{index}.py", "passed") for index in range(10, 35)]
    rows += [_state(1, "ruff check app", "failed"), _state(2, "tsc --noEmit", "unknown")]
    rows += [_state(100 + index, command, "failed") for index, command in enumerate([
        "ps aux", "pgrep python", "kill 42", "git status", "osascript status.scpt",
        "log show", "curl localhost", "ls app", "rg pytest app", "sleep 3; curl localhost",
    ])]
    view = latest_command_state_view({"latest_commands": rows, "token_budget": 4_000})
    data = [line for line in view["content"].splitlines() if line.startswith("| ") and not line.startswith(("| Result", "| ---"))]
    assert view["row_count"] == len(data) == 8
    assert "unknown" in data[0] and "tsc --noEmit" in data[0]
    assert "failed" in data[1] and "ruff check app" in data[1]
    assert "test_34.py" in data[2]
    assert "test_29.py" in data[-1]
    assert all("pytest" in line or "ruff" in line or "tsc" in line for line in data)


@pytest.mark.parametrize("budget", [300, 1_000, 4_000, 8_000])
def test_latest_table_including_notice_and_headers_stays_under_ten_percent(budget):
    rows = [_state(index, f"pytest tests/test_api/component_{index}/test_graph.py", "failed") for index in range(30)]
    view = latest_command_state_view({"latest_commands": rows, "token_budget": budget})
    chars = len(view["content"].rstrip()) + 2 if view["content"] else 0
    assert view["row_count"] <= 8
    assert (chars + 3) // 4 <= budget // 10
    assert view["estimated_tokens"] == (chars + 3) // 4


def test_latest_table_preserves_targets_and_uses_short_event_references():
    command = "pytest tests/test_api/very_long_component_name/test_graph_regression_with_annotations.py"
    row = _state(731, command, "failed")
    view = latest_command_state_view({"latest_commands": [row], "token_budget": 4_000})
    assert command in view["content"]
    assert "| 731 |" in view["content"]
    assert row["source_event_id"] not in view["content"]
    assert "…" not in view["content"]
