"""Lightweight Git state, diff stat, drift detection, and AST/symbol map."""

from __future__ import annotations

import ast
import re
import subprocess
from pathlib import Path
from typing import Any

_JS_SYMBOL = re.compile(
    r"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?"
    r"(?:function\s+([A-Za-z_]\w*)|class\s+([A-Za-z_]\w*)|"
    r"(?:const|let)\s+([A-Za-z_]\w*)\s*=\s*(?:async\s*)?\([^)]*\)\s*=>)"
)
_GO_SYMBOL = re.compile(r"^\s*(?:func\s+(?:\([^)]*\)\s*)?([A-Za-z_]\w*)|type\s+([A-Za-z_]\w*)\s+(?:struct|interface))")
_RS_SYMBOL = re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:async\s+)?(?:fn|struct|enum|trait)\s+([A-Za-z_]\w*)")
_SWIFT_SYMBOL = re.compile(r"^\s*(?:public|internal|private|open|final\s+)*(?:func|class|struct|enum|protocol)\s+([A-Za-z_]\w*)")


def _git(repo: Path, *args: str, strip: bool = True) -> str | None:
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            text=True,
            timeout=3,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if proc.returncode != 0:
        return None
    return proc.stdout.strip() if strip else proc.stdout.rstrip("\r\n")


def extract_symbols(path: Path, *, limit: int = 12) -> list[str]:
    """Extract top-level symbols deterministically using stdlib AST or line regex."""
    try:
        if not path.is_file() or path.stat().st_size > 512_000:
            return []
        source = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return []

    suffix = path.suffix.lower()
    symbols: list[str] = []
    if suffix == ".py":
        try:
            tree = ast.parse(source)
        except SyntaxError:
            tree = None
        if tree is not None:
            for node in tree.body:
                if isinstance(node, ast.ClassDef):
                    methods = [
                        n.name
                        for n in node.body
                        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and not n.name.startswith("__")
                    ][:4]
                    suffix_txt = f"({', '.join(methods)})" if methods else ""
                    symbols.append(f"class {node.name}{suffix_txt}")
                elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    symbols.append(f"def {node.name}()")
                if len(symbols) >= limit:
                    break
            return symbols

    pattern = {
        ".ts": _JS_SYMBOL, ".tsx": _JS_SYMBOL, ".js": _JS_SYMBOL, ".jsx": _JS_SYMBOL,
        ".go": _GO_SYMBOL, ".rs": _RS_SYMBOL, ".swift": _SWIFT_SYMBOL,
    }.get(suffix)
    if pattern is None:
        return []
    for line in source.splitlines():
        match = pattern.match(line)
        if match:
            name = next((g for g in match.groups() if g), None)
            if name and name not in symbols:
                symbols.append(name)
                if len(symbols) >= limit:
                    break
    return symbols


def detect_drift(
    repo_map: dict[str, Any],
    *,
    session_cwd: str | None = None,
    session_branch: str | None = None,
) -> list[str]:
    """Compare live repo state against session origin to surface worktree/branch drift."""
    warnings: list[str] = []
    root = Path(repo_map["root"]).resolve()
    if session_cwd:
        try:
            scwd = Path(session_cwd).expanduser().resolve()
        except OSError:
            scwd = None
        if scwd is not None and scwd != root and root not in scwd.parents:
            warnings.append(
                f"Session ran in a different worktree/directory (`{scwd}`); uncommitted edits there are not in `{root}`."
            )
    cur_branch = repo_map.get("branch")
    if session_branch and cur_branch and session_branch != cur_branch:
        warnings.append(f"Branch changed since session: `{session_branch}` -> `{cur_branch}`.")
    return warnings


def build_repo_map(
    repo_path: Path,
    *,
    referenced_paths: list[str] | None = None,
    session_cwd: str | None = None,
    session_branch: str | None = None,
    max_files: int = 12,
) -> dict[str, Any]:
    """Snapshot live Git branch/HEAD/diff/commits/dirty paths and touched-file symbols."""
    root_str = _git(repo_path, "rev-parse", "--show-toplevel")
    root = Path(root_str) if root_str else repo_path.resolve()
    raw_v2 = _git(root, "status", "--porcelain=v2", "--branch", strip=False) or ""
    branch: str | None = None
    head: str | None = None
    dirty_files: list[str] = []
    for line in raw_v2.splitlines():
        if line.startswith("# branch.head "):
            val = line[len("# branch.head ") :].strip()
            branch = "detached" if val == "(detached)" else val
        elif line.startswith("# branch.oid "):
            val = line[len("# branch.oid ") :].strip()
            head = None if val == "(initial)" else val[:12]
        elif line.startswith(("1 ", "2 ")):
            rel = line.split("\t", 1)[0].rsplit(" ", 1)[-1].strip('"')
            if rel and rel not in dirty_files:
                dirty_files.append(rel)
        elif line.startswith("? "):
            rel = line[2:].strip().strip('"')
            if rel and rel not in dirty_files:
                dirty_files.append(rel)
    raw_diff_stat = _git(root, "diff", "--stat", "--no-color") if dirty_files else ""
    raw_log = _git(root, "log", "-n", "5", "--oneline", "--no-decorate") or ""

    diff_lines = [ln.strip() for ln in (raw_diff_stat or "").splitlines() if ln.strip()]
    diff_stat = diff_lines[-1] if diff_lines else ""
    recent_commits = [ln.strip() for ln in raw_log.splitlines() if ln.strip()][:5]

    candidates = list(dict.fromkeys([*dirty_files, *(referenced_paths or [])]))[:max_files]
    symbol_map: list[dict[str, Any]] = []
    for rel in candidates:
        full = (root / rel).resolve()
        try:
            full.relative_to(root.resolve())
        except ValueError:
            continue
        if not full.is_file():
            continue
        symbols = extract_symbols(full)
        symbol_map.append({
            "path": rel,
            "dirty": rel in dirty_files,
            "symbols": symbols,
        })

    data: dict[str, Any] = {
        "root": str(root),
        "branch": branch,
        "head": head,
        "dirty_count": len(dirty_files),
        "dirty_files": dirty_files[:20],
        "diff_stat": diff_stat,
        "recent_commits": recent_commits,
        "symbol_map": symbol_map,
    }
    data["drift_warnings"] = detect_drift(data, session_cwd=session_cwd, session_branch=session_branch)
    return data


def render_repo_map(repo_map: dict[str, Any] | None, *, max_chars: int = 1_800) -> str:
    if not repo_map:
        return ""
    lines = ["## Current repository state & touched symbols", ""]
    branch = repo_map.get("branch") or "detached"
    head = repo_map.get("head") or "unknown"
    dirty = repo_map.get("dirty_count", 0)
    summary = f"- Git: branch `{branch}` @ `{head}` ({dirty} dirty path{'s' if dirty != 1 else ''})"
    if repo_map.get("diff_stat"):
        summary += f" · `{repo_map['diff_stat']}`"
    lines.append(summary)
    for warn in repo_map.get("drift_warnings") or []:
        lines.append(f"- **Drift warning:** {warn}")
    commits = repo_map.get("recent_commits") or []
    if commits:
        lines.append("- Recent commits: " + " | ".join(f"`{c[:72]}`" for c in commits[:3]))
    for entry in repo_map.get("symbol_map") or []:
        tag = "[modified] " if entry.get("dirty") else ""
        syms = ", ".join(f"`{s}`" for s in entry.get("symbols") or [])
        row = f"- {tag}`{entry['path']}`" + (f": {syms}" if syms else "")
        if sum(len(x) + 1 for x in lines) + len(row) > max_chars:
            break
        lines.append(row)
    return "\n".join(lines) + "\n"
