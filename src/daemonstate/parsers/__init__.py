"""Repo- and worktree-scoped local session discovery across Claude Code, Codex, and OpenCode."""

from __future__ import annotations

import subprocess
from collections.abc import Iterable
from pathlib import Path

from daemonstate.models import SessionTranscript
from daemonstate.parsers.claude import discover_claude_files, parse_claude_file, peek_claude_cwd
from daemonstate.parsers.codex import discover_codex_files, parse_codex_file, peek_codex_cwd
from daemonstate.parsers.opencode import discover_opencode_sessions

ALL_PROVIDERS = ("claude", "codex", "opencode")


def _norm_path(raw: str | Path) -> Path | None:
    try:
        return Path(raw).expanduser().resolve()
    except OSError:
        return None


def _git_worktree_roots(repo_root: Path) -> list[Path]:
    """Return the repo root plus every active/prunable Git worktree (Paradev, Codex, Orca, etc.)."""
    roots: list[Path] = []
    seen: set[Path] = set()

    def _add(p: Path | None) -> None:
        if p is not None and p not in seen:
            seen.add(p)
            roots.append(p)

    _add(_norm_path(repo_root))
    try:
        proc = subprocess.run(
            ["git", "-C", str(repo_root), "worktree", "list", "--porcelain"],
            capture_output=True,
            text=True,
            check=False,
            timeout=3,
        )
    except (OSError, subprocess.SubprocessError):
        return roots

    if proc.returncode == 0:
        for line in proc.stdout.splitlines():
            if line.startswith("worktree "):
                _add(_norm_path(line[len("worktree ") :].strip()))
    return roots


def _matches_repo(
    session_cwd: str | None,
    repo_roots: list[Path],
    repo_name: str | None = None,
) -> bool:
    if not repo_roots:
        return True
    if not session_cwd:
        return False
    cwd_path = _norm_path(session_cwd)
    if cwd_path is None:
        return False
    for root in repo_roots:
        if cwd_path == root or root in cwd_path.parents:
            return True

    # Fallback for pruned/archived Paradev, Superset, Orca, or Codex worktrees:
    # e.g. ~/.paradev/worktrees/<repo_name>/<slug>
    if repo_name:
        target = repo_name.lower()
        parts = [part.lower() for part in cwd_path.parts]
        for idx, part in enumerate(parts[:-1]):
            if part == "worktrees" and parts[idx + 1] == target:
                return True
    return False


def discover_sessions(
    repo_path: str | Path | None = None,
    *,
    providers: Iterable[str] | None = None,
    limit: int = 20,
    all_repos: bool = False,
    claude_home: str | Path | None = None,
    codex_home: str | Path | None = None,
    opencode_home: str | Path | None = None,
) -> list[SessionTranscript]:
    """Discover newest local coding-agent sessions for a repo (including all Git worktrees)."""
    requested = tuple(dict.fromkeys(p.strip().lower() for p in (providers or ALL_PROVIDERS)))
    if all_repos or repo_path is None:
        repo_roots: list[Path] = []
        repo_name: str | None = None
    else:
        resolved = _norm_path(repo_path)
        repo_roots = _git_worktree_roots(resolved) if resolved else []
        repo_name = resolved.name if resolved else None

    scan_limit = max(limit * 20, 200)
    found: list[SessionTranscript] = []
    seen_ids: set[tuple[str, str]] = set()

    def _add(transcript: SessionTranscript | None) -> bool:
        if transcript is None:
            return False
        key = (transcript.provider, transcript.session_id)
        if key in seen_ids:
            return False
        seen_ids.add(key)
        found.append(transcript)
        return True

    if "claude" in requested:
        matched = 0
        for path in discover_claude_files(claude_home, limit=scan_limit):
            if repo_roots:
                cwd_hint = peek_claude_cwd(path)
                if cwd_hint and not _matches_repo(cwd_hint, repo_roots, repo_name):
                    continue
            transcript = parse_claude_file(path)
            if transcript and _matches_repo(transcript.cwd, repo_roots, repo_name):
                if _add(transcript):
                    matched += 1
                    if matched >= limit:
                        break

    if "codex" in requested:
        matched = 0
        for path in discover_codex_files(codex_home, limit=scan_limit):
            if repo_roots:
                cwd_hint, is_sub = peek_codex_cwd(path)
                if is_sub:
                    continue
                if cwd_hint and not _matches_repo(cwd_hint, repo_roots, repo_name):
                    continue
            transcript = parse_codex_file(path)
            if transcript and _matches_repo(transcript.cwd, repo_roots, repo_name):
                if _add(transcript):
                    matched += 1
                    if matched >= limit:
                        break

    if "opencode" in requested:
        for transcript in discover_opencode_sessions(opencode_home, limit=max(limit * 5, 50)):
            if _matches_repo(transcript.cwd, repo_roots, repo_name):
                _add(transcript)

    found.sort(key=lambda s: (s.updated_at or "", s.session_id), reverse=True)
    return found[:limit]


def discover_latest_session(
    repo_path: str | Path | None = None,
    *,
    providers: Iterable[str] | None = None,
    all_repos: bool = False,
    claude_home: str | Path | None = None,
    codex_home: str | Path | None = None,
    opencode_home: str | Path | None = None,
) -> SessionTranscript | None:
    sessions = discover_sessions(
        repo_path,
        providers=providers,
        limit=1,
        all_repos=all_repos,
        claude_home=claude_home,
        codex_home=codex_home,
        opencode_home=opencode_home,
    )
    return sessions[0] if sessions else None
