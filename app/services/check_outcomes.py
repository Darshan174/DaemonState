"""Conservative outcomes from verification tool output, including shell pipelines.

These describe a captured run, not present-day verification. A shell's successful
exit is insufficient for a pipeline: it may belong to ``tail`` or ``tee``.
"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any


_ANSI = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07]*(?:\x07|\x1b\\))")
_COUNT = re.compile(r"\b(\d+)\s+(failed|failures?|errors?|passed)\b", re.I)
_PYTEST_SUMMARY = re.compile(
    r"^(?:=+\s*)?(?:\d+ (?:failed|passed|errors?|skipped|deselected|xfailed|xpassed|warnings?)"
    r"(?:,\s*|\s*(?:in\b|=+|$)))+", re.I,
)
_PYTEST_FAILURE = re.compile(r"^(?:FAILED\s+\S|ERROR(?:\s+(?:\S+::|collecting\b)|:))")
_SHELL_FAILURE = re.compile(
    r"^(?:(?:[\w./-]+:){1,3}\s*)?(?:\S+: )?command not found\b|"
    r"^(?:/[^\s:]+/)?(?:ba|z|fi)?sh:\s*(?:line \d+:\s*)?[^\n]*"
    r"(?:command not found|No such file or directory)\b",
)
_JS_SUMMARY = re.compile(r"^(?:Test\s+(?:Suites|Files)|Tests)\s*:?\s+\d+\s", re.I)
_NONTERMINAL_OUTPUT = re.compile(
    r"^(?:Script|Process) running with (?:cell|session) ID\b", re.M,
)


def _output_text(output: str) -> str:
    """Unwrap known tool envelope fields without interpreting command/input JSON.

    Limits bound work for hostile/deep JSON. Plain output remains unbounded so a
    final summary is still considered after very large traceback/tool output.
    """
    stripped = output.lstrip()
    if len(output) <= 2_000_000 and stripped.startswith(("{", "[")):
        try:
            pending = [(json.loads(output), 0)]
        except (ValueError, TypeError, RecursionError):
            pending = []
        pieces: list[str] = []
        visited = 0
        while pending and visited < 256:
            value, depth = pending.pop()
            visited += 1
            if depth > 8:
                continue
            if isinstance(value, str):
                pieces.append(value)
            elif isinstance(value, dict):
                for key in ("output", "stdout", "stderr", "text", "content"):
                    if key in value:
                        pending.append((value[key], depth + 1))
            elif isinstance(value, list):
                pending.extend((child, depth + 1) for child in value[:256])
        if pieces:
            output = "\n".join(pieces)
    return _ANSI.sub("", output)


def parse_verification_summary(output: str, family: str | None) -> str | None:
    """Return a runner's evidenced outcome; failures dominate mixed/batch output.

    Matching is line-oriented to avoid source snippets or echoed shell commands
    such as ``echo '10 passed'`` being mistaken for successful runner summaries.
    ``None`` means no recognized summary; ``unknown`` is an explicit empty run.
    """
    if not family:
        return None
    family = family.casefold().replace("_", "-")
    if family in {"swift-test", "cargo-test", "go-test"}:
        family = family.removesuffix("-test")
    found_pass = False
    found_empty = False
    for match in re.finditer(r"[^\r\n]+", _output_text(output)):
        line = match.group().strip()
        if _SHELL_FAILURE.search(line):
            return "failed"
        summary = False
        if family == "pytest":
            if _PYTEST_FAILURE.match(line) or re.match(
                r"^!+\s*Interrupted: [1-9]\d* errors? during collection\b", line,
            ):
                return "failed"
            summary = bool(_PYTEST_SUMMARY.match(line))
            if re.match(r"^(?:=+\s*)?no tests ran\b", line, re.I):
                found_empty = True
        elif family == "ruff":
            errors = re.match(r"^Found (\d+) errors?\b", line)
            if errors:
                if int(errors[1]):
                    return "failed"
                found_pass = True
            if line in {"All checks passed!", "All checks passed."}:
                found_pass = True
        elif family in {"jest", "vitest", "npm", "pnpm", "yarn", "node", "javascript"}:
            summary = bool(_JS_SUMMARY.match(line))
            if re.match(r"^(?:FAIL|❯)\s+\S+\.(?:[cm]?[jt]sx?)\b", line):
                return "failed"
            if re.match(r"^No tests found\b", line):
                found_empty = True
        elif family == "swift":
            summary = bool(re.match(r"^Executed \d+ tests?, with \d+ failures?\b", line))
            if re.match(r"^Test Suite '[^']+' failed\b", line):
                return "failed"
            if re.match(r"^(?:✔\s*)?Test run with [1-9]\d* tests? passed\b", line):
                found_pass = True
            if summary and re.match(r"^Executed 0 tests?\b", line):
                found_empty = True
        elif family == "tsc":
            if re.match(r"^(?:[^\s'\"<>][^\n]*?:\s*|[^\s'\"<>][^\n]*? -\s*)?error TS\d+:", line):
                return "failed"
            if re.match(r"^Found 0 errors?\b", line):
                found_pass = True
        elif family == "cargo":
            if re.match(r"^test result: FAILED\b|^error(?:\[E\d+\])?:", line):
                return "failed"
            summary = line.startswith("test result: ok.")
        elif family == "go":
            if re.match(r"^(?:--- FAIL:|FAIL(?:\s|$))", line):
                return "failed"
            if re.match(r"^ok\s+\S+(?:\s+|$)", line):
                found_pass = True
        if summary:
            counts = [(int(count), kind.casefold()) for count, kind in _COUNT.findall(line)]
            if any(count > 0 and kind != "passed" for count, kind in counts):
                return "failed"
            if any(count > 0 and kind == "passed" for count, kind in counts):
                found_pass = True
            elif family == "swift" and not found_empty:
                # XCTest states executed count and failure count, not "N passed".
                found_pass = True
    if found_empty:
        return "unknown"
    return "passed" if found_pass else None


def verification_outcome(
    payload: Mapping[str, Any], output: str, *, family: str | None, piped: bool,
) -> tuple[str, int | None]:
    """Combine runner evidence with metadata without trusting a pipeline's exit."""
    status = str(payload.get("status") or payload.get("state") or "").casefold()
    exit_code = payload.get("exit_code")
    exit_code = exit_code if isinstance(exit_code, int) and not isinstance(exit_code, bool) else None
    if status in {"running", "in_progress", "pending", "queued"} or _NONTERMINAL_OUTPUT.search(output):
        return "running", None
    summary = parse_verification_summary(output, family)
    if summary == "failed":
        return "failed", exit_code
    if piped and family and summary in {None, "unknown"}:
        # A failing downstream tail/tee does not establish the check's outcome.
        return "unknown", exit_code
    if payload.get("passed") is False or exit_code not in (None, 0) or status in {
        "failed", "error", "cancelled", "timed_out",
    }:
        if piped and summary == "passed":
            # A pass summary plus a failed pipeline cannot safely establish
            # which stage failed; do not label the check passed or failed.
            return "unknown", exit_code
        return "failed", exit_code
    if summary is not None:
        return summary, exit_code
    if piped:
        return "unknown", exit_code
    if exit_code == 0 or payload.get("passed") is True:
        return "passed", exit_code
    return "unknown", exit_code
