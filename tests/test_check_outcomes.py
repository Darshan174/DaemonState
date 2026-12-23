"""Captured verification output must override a successful downstream shell stage."""

import json

import pytest

from app.services.check_outcomes import parse_verification_summary, verification_outcome


@pytest.mark.parametrize("output", [
    "=============================== 1 error in 0.48s ===============================",
    "FAILED tests/test_admin.py::test_seed\n1 failed in 0.32s",
    "=================== 9 failed, 369 passed, 8 errors in 11.27s ===================",
    "========================= 2 failed, 49 passed in 2.64s =========================",
    "========================= 3 failed, 48 passed in 2.76s =========================",
    "8 failed, 390 passed, 8 errors in 13.78s",
    "========================= 1 failed, 54 passed in 2.60s =========================",
    "ERROR tests/test_graph.py::test_graph - ValidationError\n1 error in 0.44s",
    "======================== 14 failed, 37 passed in 4.00s =========================",
])
def test_nine_piped_pytest_failure_patterns_override_shell_success(output):
    # The development session had these nine failure-summary forms behind tail.
    payload = {"command": "python3 -m pytest -q tests 2>&1 | tail -50", "exit_code": 0, "passed": True}
    assert verification_outcome(payload, output, family="pytest", piped=True) == ("failed", 0)


@pytest.mark.parametrize(("family", "output"), [
    ("pytest", "\x1b[31mERROR collecting tests/test_a.py\x1b[0m"),
    ("pytest", "FAILED tests/test_a.py::test_it - AssertionError"),
    ("pytest", "ERROR: unrecognized arguments: --invalid"),
    ("pytest", "!!!!!!!!!!!!!!!!!!! Interrupted: 1 error during collection !!!!!!!!!!!!!!!!!!!"),
    ("ruff", "Found 2 errors."),
    ("jest", "Test Suites: 1 failed, 2 passed, 3 total\nTests: 1 failed, 12 passed, 13 total"),
    ("vitest", "Test Files  1 failed | 2 passed (3)\nTests  2 failed | 15 passed (17)"),
    ("npm", "Tests: 9 failed, 30 passed, 39 total"),
    ("swift", "Executed 12 tests, with 1 failure (0 unexpected) in 0.12 (0.12) seconds"),
    ("swift-test", "Test Suite 'All tests' failed at 2026-10-01 10:00:00"),
    ("tsc", "src/a.ts(3,7): error TS2322: Type 'string' is not assignable to type 'number'."),
    ("tsc", "src/a.ts:3:7 - error TS2322: Type mismatch."),
    ("tsc", "error TS18003: No inputs were found in config file."),
    ("cargo", "test result: FAILED. 12 passed; 1 failed; 0 ignored; finished in 0.02s"),
    ("cargo-test", "error: test failed, to rerun pass `--lib`"),
    ("go", "--- FAIL: TestThing (0.00s)\nFAIL example.test/pkg 0.05s"),
    ("go-test", "FAIL\texample.test/pkg [build failed]"),
    ("pytest", "zsh:1: command not found: python"),
])
def test_runner_failures_override_success_payload(family, output):
    assert parse_verification_summary(output, family) == "failed"
    assert verification_outcome({"exit_code": 0, "passed": True}, output, family=family, piped=True) == ("failed", 0)


@pytest.mark.parametrize(("family", "output"), [
    ("pytest", "================ 12 passed, 4 warnings in 1.1s ================"),
    ("pytest", "Script completed\nWall time 1.3 seconds\nOutput:\n2 passed, 52 deselected in 0.05s"),
    ("pytest", "12 passed, 0 failed in 0.2s"),
    ("ruff", "All checks passed!"),
    ("jest", "Test Suites: 2 passed, 2 total\nTests: 12 passed, 12 total"),
    ("vitest", "Test Files  2 passed (2)\nTests  12 passed (12)"),
    ("swift", "Executed 12 tests, with 0 failures (0 unexpected) in 0.12 seconds"),
    ("swift", "✔ Test run with 12 tests passed after 0.12 seconds."),
    ("tsc", "Found 0 errors."),
    ("cargo", "test result: ok. 12 passed; 0 failed; 0 ignored; finished in 0.02s"),
    ("go", "ok  example.test/pkg 0.05s"),
])
def test_terminal_success_summaries_allow_piped_pass(family, output):
    assert verification_outcome({"exit_code": 0}, output, family=family, piped=True) == ("passed", 0)


@pytest.mark.parametrize("output", [
    "", "test session starts\ncollected 12 items", ". . .", "assert result == '12 passed'",
    "print('12 passed in 0.2s')", "echo '12 passed in 0.2s'",
    '{"command": "12 passed in 0.2s", "input": {"text": "12 passed in 0.2s"}}',
])
def test_pipeline_without_summary_stays_unknown(output):
    assert verification_outcome({"exit_code": 0, "passed": True}, output, family="pytest", piped=True) == ("unknown", 0)


@pytest.mark.parametrize("family", ["pytest", "tsc", None])
def test_non_piped_exit_status_remains_authoritative_without_summary(family):
    assert verification_outcome({"exit_code": 0}, "", family=family, piped=False) == ("passed", 0)
    assert verification_outcome({"exit_code": 2}, "", family=family, piped=False) == ("failed", 2)


@pytest.mark.parametrize("payload", [
    {"exit_code": 1}, {"exit_code": 1, "passed": False}, {"status": "failed", "passed": False},
])
def test_pipeline_failure_without_runner_summary_stays_unknown(payload):
    assert verification_outcome(payload, "tail: invalid number of lines", family="pytest", piped=True) == ("unknown", payload.get("exit_code"))


@pytest.mark.parametrize("payload", [
    {"exit_code": 1}, {"exit_code": 1, "passed": False}, {"status": "failed", "passed": False},
])
def test_pass_summary_with_failed_pipeline_is_unattributable(payload):
    assert verification_outcome(payload, "12 passed in 1s", family="pytest", piped=True) == ("unknown", payload.get("exit_code"))


@pytest.mark.parametrize("status", ["running", "in_progress", "pending", "queued"])
def test_running_payload_never_becomes_passed(status):
    assert verification_outcome({"status": status, "passed": True, "exit_code": 0}, "12 passed in 1s", family="pytest", piped=True) == ("running", None)


@pytest.mark.parametrize("prefix", ["Script running with cell ID 12", "Process running with session ID 12"])
def test_running_tool_envelope_does_not_verify_incomplete_batch(prefix):
    output = prefix + "\nOutput:\n12 passed in 0.2s"
    assert verification_outcome({}, output, family="pytest", piped=False) == ("running", None)


def test_failures_win_over_later_success_in_ambiguous_batch_output():
    output = "--- command 1 ---\n1 failed, 8 passed in 0.39s\n--- command 2 ---\n9 passed in 0.42s"
    assert verification_outcome({"exit_code": 0}, output, family="pytest", piped=True) == ("failed", 0)


def test_summary_cannot_erase_recorded_failure_status():
    assert verification_outcome({"exit_code": 1}, "12 passed in 1s", family="pytest", piped=False) == ("failed", 1)


@pytest.mark.parametrize("output", [
    {"stdout": "12 passed in 0.2s", "stderr": "1 failed in 0.2s"},
    {"content": [{"type": "text", "text": "1 failed in 0.2s"}]},
    {"output": "1 failed in 0.2s", "command": "echo '12 passed in 0.2s'"},
])
def test_json_tool_envelopes_preserve_failure_output(output):
    assert parse_verification_summary(json.dumps(output), "pytest") == "failed"


def test_large_output_retains_final_failure_summary():
    output = ("traceback details\n" * 150_000) + "1 failed, 12 passed in 0.2s"
    assert parse_verification_summary(output, "pytest") == "failed"


def test_deep_untrusted_json_does_not_crash():
    assert parse_verification_summary("[" * 10_000 + "]" * 10_000, "pytest") is None


@pytest.mark.parametrize(("family", "output"), [
    ("pytest", "no tests ran in 0.02s"),
    ("swift", "Executed 0 tests, with 0 failures (0 unexpected) in 0.0 seconds"),
    ("jest", "No tests found, exiting with code 0"),
])
def test_empty_runs_are_unknown_even_if_shell_succeeded(family, output):
    assert verification_outcome({"exit_code": 0}, output, family=family, piped=False) == ("unknown", 0)
