"""Repo- and worktree-scoped local session discovery across Claude Code, Codex, OpenCode, Cursor, and Antigravity."""

from __future__ import annotations

import re
import subprocess
from collections.abc import Iterable
from datetime import datetime
from pathlib import Path

from daemonstate.models import SessionTranscript
from daemonstate.parsers.antigravity import (
    discover_antigravity_files,
    parse_antigravity_file,
    peek_antigravity_matches,
)
from daemonstate.parsers.claude import discover_claude_files, parse_claude_file, peek_claude_cwd
from daemonstate.parsers.codex import discover_codex_files, parse_codex_file, peek_codex_cwd
from daemonstate.parsers.cursor import (
    cursor_slug_for_file,
    discover_cursor_files,
    parse_cursor_file,
    path_to_cursor_slug,
)
from daemonstate.parsers.opencode import discover_opencode_sessions
from daemonstate.timeline import authored_request

ALL_PROVIDERS = ("claude", "codex", "opencode", "cursor", "antigravity")
_RECAP_PROMPT = re.compile(
    r"^\s*(?:what\s+(?:do\s+(?:you|u)\s+remember|did\s+we\s+(?:do|finish|work\s+on)|happened|was\s+the\s+last|is\s+(?:the\s+|our\s+)?(?:current\s+)?status)|"
    r"(?:continue|pick\s+up|resume)\s+(?:where\s+we\s+left\s+off|from\s+(?:the\s+)?(?:last|previous)\s+session|the\s+session)?|"
    r"where\s+did\s+we\s+leave\s+off|catch\s+me\s+up|recap\b|summarize\s+(?:the\s+)?(?:last|previous)\s+session|"
    r"did\s+(?:you|u)\s+get\s+(?:the\s+)?(?:context|handoff)|are\s+(?:you|u)\s+resumed)\b",
    re.I,
)


def is_recap_only_session(transcript: SessionTranscript) -> bool:
    """True when a short chat only asked for a continuity recap and made no file edits."""
    if any(e.event_type == "file_edit" for e in transcript.events):
        return False
    reqs = [r for e in transcript.events if (r := authored_request(e))]
    if not reqs or len(reqs) > 2:
        return False
    return all(len(r) <= 220 and bool(_RECAP_PROMPT.match(r)) for r in reqs)


def _norm_path(raw: str | Path) -> Path | None:
    try:
        return Path(raw).expanduser().resolve()
    except OSError:
        return None


def _ts_epoch(iso: str | None) -> float:
    """Parse ISO-8601 timestamps consistently regardless of 'Z' vs '+00:00' suffix."""
    if not iso:
        return 0.0
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return 0.0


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

    if repo_name:
        target = repo_name.lower()
        parts = [part.lower() for part in cwd_path.parts]
        for idx, part in enumerate(parts[:-1]):
            if part == "worktrees" and parts[idx + 1] == target:
                return True
    return False


def _match_cursor_slug(slug: str | None, repo_roots: list[Path]) -> Path | None:
    if not repo_roots or not slug:
        return None
    slug_low = slug.lower()
    for root in repo_roots:
        root_slug = path_to_cursor_slug(root).lower()
        if slug_low == root_slug or slug_low.startswith(root_slug + "-"):
            return root
    return None


def discover_sessions(
    repo_path: str | Path | None = None,
    *,
    providers: Iterable[str] | None = None,
    limit: int = 20,
    all_repos: bool = False,
    claude_home: str | Path | None = None,
    codex_home: str | Path | None = None,
    opencode_home: str | Path | None = None,
    cursor_home: str | Path | None = None,
    antigravity_home: str | Path | None = None,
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

    if "cursor" in requested:
        matched = 0
        for path in discover_cursor_files(cursor_home, limit=scan_limit):
            slug = cursor_slug_for_file(path)
            matched_root = _match_cursor_slug(slug, repo_roots)
            if repo_roots and matched_root is None:
                continue
            cwd_hint = str(matched_root) if matched_root else None
            transcript = parse_cursor_file(path, cwd_hint=cwd_hint)
            if transcript and (not repo_roots or matched_root is not None or _matches_repo(transcript.cwd, repo_roots, repo_name)):
                if _add(transcript):
                    matched += 1
                    if matched >= limit:
                        break

    if "antigravity" in requested:
        matched = 0
        for path in discover_antigravity_files(antigravity_home, limit=min(scan_limit, 80)):
            cwd_hint = peek_antigravity_matches(path, repo_roots) if repo_roots else None
            if repo_roots and cwd_hint is None:
                continue
            transcript = parse_antigravity_file(path, repo_roots=repo_roots, cwd_hint=cwd_hint)
            if transcript and (not repo_roots or _matches_repo(transcript.cwd, repo_roots, repo_name)):
                if _add(transcript):
                    matched += 1
                    if matched >= limit:
                        break

    found.sort(key=lambda s: (_ts_epoch(s.updated_at), s.session_id), reverse=True)
    return found[:limit]


def discover_work_sessions(
    repo_path: str | Path | None = None,
    *,
    providers: Iterable[str] | None = None,
    limit: int = 5,
    all_repos: bool = False,
    claude_home: str | Path | None = None,
    codex_home: str | Path | None = None,
    opencode_home: str | Path | None = None,
    cursor_home: str | Path | None = None,
    antigravity_home: str | Path | None = None,
) -> list[SessionTranscript]:
    """Return newest repo sessions skipping short recap-only chats when work sessions exist."""
    sessions = discover_sessions(
        repo_path,
        providers=providers,
        limit=max(limit * 3, 10),
        all_repos=all_repos,
        claude_home=claude_home,
        codex_home=codex_home,
        opencode_home=opencode_home,
        cursor_home=cursor_home,
        antigravity_home=antigravity_home,
    )
    work = [s for s in sessions if not is_recap_only_session(s)]
    return (work or sessions)[:limit]


def discover_latest_session(
    repo_path: str | Path | None = None,
    *,
    providers: Iterable[str] | None = None,
    all_repos: bool = False,
    claude_home: str | Path | None = None,
    codex_home: str | Path | None = None,
    opencode_home: str | Path | None = None,
    cursor_home: str | Path | None = None,
    antigravity_home: str | Path | None = None,
) -> SessionTranscript | None:
    sessions = discover_work_sessions(
        repo_path,
        providers=providers,
        limit=1,
        all_repos=all_repos,
        claude_home=claude_home,
        codex_home=codex_home,
        opencode_home=opencode_home,
        cursor_home=cursor_home,
        antigravity_home=antigravity_home,
    )
    return sessions[0] if sessions else None
