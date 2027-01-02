"""Per-session Gate-1 recall activation state, deduplication, and lightweight query tokenization."""

from __future__ import annotations

import json
import re
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

_MAX_STATE_SESSIONS = 24
_ACTIVE_FALLBACK_TTL_SECS = 7_200
_TOKEN = re.compile(r"[a-z0-9][a-z0-9_./-]*[a-z0-9]|[a-z0-9]{2,}", re.I)

_STOPWORDS = frozenset({
    "the", "and", "for", "that", "this", "with", "from", "have", "what", "when", "where",
    "which", "will", "would", "could", "should", "about", "into", "then", "than", "them",
    "they", "their", "there", "here", "just", "also", "more", "some", "very", "much",
    "many", "most", "make", "made", "need", "want", "like", "know", "think", "look",
    "does", "dont", "don", "did", "didn", "can", "cant", "let", "lets", "now", "how",
    "why", "who", "are", "was", "were", "been", "being", "has", "had", "not", "but",
    "yes", "yep", "nah", "nope", "okay", "sure", "please", "thanks", "thank", "good",
    "great", "nice", "fine", "cool", "well", "right", "still", "already", "again",
    "next", "last", "first", "start", "work", "working", "stuff", "thing", "things",
    "change", "changes", "update", "updated", "check", "ahead", "continue", "back",
    "remake", "redo", "rebuild", "build", "create", "fix", "add", "run", "running",
    "use", "using", "get", "got", "give", "show", "tell", "see", "try", "help",
    "our", "your", "you", "its", "all", "any", "one", "two", "out", "off", "over",
    "only", "same", "new", "old", "earlier", "previous", "before", "after",
    "session", "chat", "context", "daemonstate", "repo", "code", "file", "files",
})

_ALIAS_GROUPS: tuple[frozenset[str], ...] = (
    frozenset({"website", "site", "frontend", "landing", "homepage", "webapp", "waitlist"}),
    frozenset({"doc", "docs", "readme", "documentation", "changelog", "guide"}),
    frozenset({"deploy", "deployment", "publish", "release", "pypi", "cloudflare", "wrangler"}),
    frozenset({"plugin", "plugins", "marketplace", "manifest", "skill", "skills"}),
    frozenset({"hook", "hooks", "sessionstart", "precompact", "preinvocation"}),
    frozenset({"auth", "login", "oauth", "token", "credential", "permission"}),
    frozenset({"test", "tests", "pytest", "vitest", "jest", "benchmark", "bench"}),
    frozenset({"checkpoint", "checkpoints", "gitref", "prune"}),
)
_ALIAS_MAP: dict[str, frozenset[str]] = {
    word: group for group in _ALIAS_GROUPS for word in group
}


def _git_dir(repo_root: Path) -> Path | None:
    dot_git = repo_root / ".git"
    if dot_git.is_dir():
        return dot_git
    if dot_git.is_file():
        try:
            raw = dot_git.read_text(encoding="utf-8").strip()
            if raw.startswith("gitdir:"):
                resolved = Path(raw[len("gitdir:"):].strip())
                return resolved if resolved.is_absolute() else (repo_root / resolved).resolve()
        except OSError:
            return None
    return None


def _recall_state_path(repo_root: Path) -> Path:
    gdir = _git_dir(repo_root)
    return (gdir / "daemonstate-recall.json") if gdir is not None else (repo_root / ".daemonstate-recall.json")


def _load_state(repo_root: Path) -> dict[str, Any]:
    path = _recall_state_path(repo_root)
    if not path.is_file():
        return {"sessions": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("sessions"), dict):
            return data
    except (OSError, json.JSONDecodeError):
        pass
    return {"sessions": {}}


def _save_state(repo_root: Path, state: dict[str, Any]) -> None:
    sessions = state.get("sessions") or {}
    if len(sessions) > _MAX_STATE_SESSIONS:
        ordered = sorted(
            sessions.items(),
            key=lambda kv: str((kv[1] or {}).get("activated_at") or ""),
            reverse=True,
        )
        state["sessions"] = dict(ordered[:_MAX_STATE_SESSIONS])
    path = _recall_state_path(repo_root)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    except OSError:
        pass


def mark_recall_active(
    repo_root: Path,
    *,
    current_session_id: str | None,
    retrieved_session_id: str,
    retrieved_provider: str | None = None,
    checkpoint_ref: str | None = None,
) -> None:
    """Record Gate-1 activation after startup retrieval ran for a fresh session."""
    if not retrieved_session_id:
        return
    key = (current_session_id or "").strip() or "__active__"
    state = _load_state(repo_root)
    sessions = dict(state.get("sessions") or {})
    existing = dict(sessions.get(key) or {})
    prev_retrieved = existing.get("retrieved_session_id")
    injected = list(existing.get("injected_turns") or []) if prev_retrieved == retrieved_session_id else []
    sessions[key] = {
        "activated_at": datetime.now(UTC).isoformat(),
        "retrieved_session_id": retrieved_session_id,
        "retrieved_provider": retrieved_provider,
        "checkpoint_ref": checkpoint_ref,
        "injected_turns": injected,
    }
    state["sessions"] = sessions
    _save_state(repo_root, state)


def active_recall_entry(repo_root: Path, current_session_id: str | None) -> tuple[str, dict[str, Any]] | None:
    state = _load_state(repo_root)
    sessions = state.get("sessions") or {}
    key = (current_session_id or "").strip()
    if key and isinstance(sessions.get(key), dict):
        return key, sessions[key]
    fallback = sessions.get("__active__")
    if isinstance(fallback, dict):
        if key and fallback.get("retrieved_session_id") == key:
            return None
        ts_raw = str(fallback.get("activated_at") or "")
        try:
            age = (datetime.now(UTC) - datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))).total_seconds()
            if 0 <= age <= _ACTIVE_FALLBACK_TTL_SECS:
                return (key or "__active__"), fallback
        except ValueError:
            pass
    return None


def record_injected_turns(repo_root: Path, state_key: str, meta: dict[str, Any], turn_ids: list[str]) -> None:
    """Persist deduplication state so follow-up turns do not re-inject the same prior turns."""
    state = _load_state(repo_root)
    sessions = dict(state.get("sessions") or {})
    cur_meta = dict(sessions.get(state_key) or meta)
    cur_meta["injected_turns"] = list(dict.fromkeys([*(cur_meta.get("injected_turns") or []), *turn_ids]))
    sessions[state_key] = cur_meta
    state["sessions"] = sessions
    _save_state(repo_root, state)


def stem_token(tok: str) -> str:
    if len(tok) >= 6 and tok.endswith("ies"):
        return tok[:-3] + "y"
    if len(tok) >= 6 and tok.endswith("ing"):
        return tok[:-3]
    if len(tok) >= 5 and tok.endswith("es") and not tok.endswith(("ses", "tes", "ces")):
        return tok[:-2]
    if len(tok) >= 4 and tok.endswith("s") and not tok.endswith("ss"):
        return tok[:-1]
    return tok


def extract_query_terms(prompt: str) -> tuple[list[str], set[str], set[str]]:
    """Return (primary_terms, expanded_terms, specific_identifiers) after stopword filtering."""
    raw = [m.group(0).casefold() for m in _TOKEN.finditer(prompt)]
    primary: list[str] = []
    seen: set[str] = set()
    specific: set[str] = set()
    for tok in raw:
        is_spec = any(ch in tok for ch in (".", "/", "_", "-")) and len(tok) >= 4
        st = stem_token(tok)
        if not is_spec and (len(tok) < 3 or tok in _STOPWORDS or st in _STOPWORDS):
            continue
        if is_spec:
            specific.add(tok)
        for cand in (tok, st):
            if cand not in seen and (is_spec or (len(cand) >= 3 and cand not in _STOPWORDS)):
                seen.add(cand)
                primary.append(cand)
    expanded = set(primary)
    for term in list(primary):
        if term in _ALIAS_MAP:
            expanded.update(_ALIAS_MAP[term])
    return primary, expanded, specific


def doc_tokens(text: str) -> Counter[str]:
    counts: Counter[str] = Counter()
    for m in _TOKEN.finditer(text):
        tok = m.group(0).casefold()
        counts[tok] += 1
        st = stem_token(tok)
        if st != tok:
            counts[st] += 1
    return counts
