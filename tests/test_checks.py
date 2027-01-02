"""Tests for check identity, piped exit-0 rejection, runner summaries, and supersession."""

from __future__ import annotations

import pytest

from daemonstate.analyzer import analyze_events
from daemonstate.check_identity import covers_check, parse_check_command
from daemonstate.check_outcomes import parse_verification_summary, verification_outcome
from daemonstate.models import SessionEvent


def test_piped_pytest_failure_not_masked_by_tail_exit_zero():
    ident = parse_check_command("python3 -m pytest tests/test_cache.py -q 2>&1 | tail -50", "/repo")
    assert ident.verification is True
    assert ident.piped is True
    assert ident.command == "pytest tests/test_cache.py"

    status, _ = verification_outcome(
        {"exit_code": 0, "passed": True},
        "FAILED tests/test_cache.py::test_order\n1 failed, 8 passed in 0.4s",
        family=ident.family,
        piped=ident.piped,
    )
    assert status == "failed"


def test_piped_command_without_summary_stays_unknown_not_passed():
    status, _ = verification_outcome(
        {"exit_code": 0, "passed": True},
        "truncated stdout without runner summary",
        family="pytest",
        piped=True,
    )
    assert status == "unknown"


@pytest.mark.parametrize(
    ("family", "output", "expected"),
    [
        ("pytest", "echo '10 passed'\n", None),
        ("pytest", "12 passed in 0.4s", "passed"),
        ("pytest", "1 failed, 12 passed in 0.4s", "failed"),
        ("ruff", "All checks passed!", "passed"),
        ("ruff", "Found 3 errors.", "failed"),
        ("vitest", "Tests  42 passed (42)", "passed"),
        ("vitest", "FAIL src/App.test.jsx", "failed"),
        ("tsc", "src/index.ts(10,5): error TS2322: Type mismatch", "failed"),
        ("cargo", "test result: ok. 9 passed; 0 failed", "passed"),
        ("cargo", "test result: FAILED. 1 passed; 1 failed", "failed"),
        ("go", "ok  github.com/org/pkg 0.2s", "passed"),
        ("go", "--- FAIL: TestCache (0.01s)", "failed"),
        ("swift", "Executed 12 tests, with 0 failures in 0.2s", "passed"),
    ],
)
def test_runner_summary_parsers(family: str, output: str, expected: str | None):
    assert parse_verification_summary(output, family) == expected


@pytest.mark.parametrize(
    ("earlier", "later", "covered"),
    [
        ("pytest tests/test_cache.py::test_bad", "pytest tests/test_cache.py", True),
        ("pytest tests/test_cache.py", "python3.13 -m pytest tests/ -q | tail -50", True),
        ("pytest tests/test_cache.py -k bad", "pytest tests/", True),
        ("pytest tests/test_cache.py", "pytest tests/ -k good", False),
        ("pytest tests/", "pytest tests/test_cache.py", False),
        ("pytest tests/test_a.py tests/test_b.py", "pytest tests/test_a.py", False),
    ],
)
def test_monotonic_pytest_scope_supersession(earlier: str, later: str, covered: bool):
    e_id = parse_check_command(earlier, "/repo")
    l_id = parse_check_command(later, "/repo")
    assert covers_check(l_id, e_id) is covered

    events = [
        SessionEvent("r1", 1, "command_result", "tool", "1 failed in 0.2s", payload={"command": earlier, "cwd": "/repo", "exit_code": 1}),
        SessionEvent("r2", 2, "command_result", "tool", "25 passed in 0.3s", payload={"command": later, "cwd": "/repo", "exit_code": 0}),
    ]
    res = analyze_events(events)
    old = next(item for item in res["latest_checks"] if item["source_sequence_number"] == 1)
    assert (old["capture_state"] == "superseded") is covered
    assert old["pinned"] is (not covered)


def test_compound_shell_command_never_promoted_as_verification():
    ident = parse_check_command("pytest tests/ && curl https://example.test", "/repo")
    assert ident.verification is False
