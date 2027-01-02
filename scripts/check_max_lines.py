#!/usr/bin/env python3
"""Source-budget ratchet: fail CI if any core file exceeds 400 lines or total > 7,500."""

from __future__ import annotations

import sys
from pathlib import Path

MAX_FILE_LINES = 400
MAX_TOTAL_LINES = 7_500


def main() -> int:
    src_root = Path(__file__).resolve().parents[1] / "src" / "daemonstate"
    files = sorted(src_root.rglob("*.py"))
    violations: list[str] = []
    total = 0

    for path in files:
        lines = len(path.read_text(encoding="utf-8").splitlines())
        total += lines
        rel = path.relative_to(src_root.parents[1])
        if lines > MAX_FILE_LINES:
            violations.append(f"FAIL {rel}: {lines} lines (limit {MAX_FILE_LINES})")
        else:
            print(f"  ok  {rel}: {lines} lines")

    print(f"\nTotal src/daemonstate LOC: {total:,} / {MAX_TOTAL_LINES:,}")
    if total > MAX_TOTAL_LINES:
        violations.append(f"FAIL total LOC {total:,} exceeds limit {MAX_TOTAL_LINES:,}")

    if violations:
        print("\n".join(violations), file=sys.stderr)
        return 1
    print("Source-budget ratchet PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
