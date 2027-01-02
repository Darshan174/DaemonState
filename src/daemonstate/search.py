"""Progressive disclosure: zero-LLM full-transcript search and paginated event drill-down."""

from __future__ import annotations

import math
import re
from collections import Counter
from typing import Any

from daemonstate.models import SessionTranscript, sha256_text
from daemonstate.safety import (
    INJECTION_RISK_LIMIT,
    has_structured_secret,
    prompt_injection_risk,
    redact_text,
)

_TOKEN = re.compile(r"[a-z0-9][a-z0-9_./-]*[a-z0-9]|[a-z0-9]{2,}", re.I)


def _tokenize(text: str) -> list[str]:
    return [m.group(0).casefold() for m in _TOKEN.finditer(text)]


def _safe_event_text(content: str, *, is_tool: bool) -> tuple[str | None, str | None]:
    if is_tool and has_structured_secret(content):
        return None, "structured_secret"
    if is_tool and prompt_injection_risk(content) >= INJECTION_RISK_LIMIT:
        return None, "prompt_injection"
    return redact_text(content), None


def search_transcript(
    transcript: SessionTranscript,
    query: str,
    *,
    limit: int = 8,
    max_excerpt_chars: int = 600,
) -> dict[str, Any]:
    """BM25 + literal search across 100% of events with secret/injection gating."""
    clean_query = query.strip()
    if not clean_query:
        return {"query": query, "total_matches": 0, "results": []}
    q_low = clean_query.casefold()
    q_terms = list(dict.fromkeys(_tokenize(clean_query)))
    if not q_terms:
        return {"query": query, "total_matches": 0, "results": []}

    docs: list[tuple[Any, str, Counter[str], int]] = []
    df: Counter[str] = Counter()
    for ev in transcript.events:
        if ev.role in {"system", "developer"}:
            continue
        is_tool = ev.event_type in {"tool_result", "command_result"}
        cmd = redact_text(ev.payload.get("command"))
        edited = " ".join(str(p) for p in (ev.payload.get("edited_paths") or []))
        if not ev.content and not cmd and not edited:
            continue
        safe, blocked = _safe_event_text(ev.content or "", is_tool=is_tool)
        if blocked:
            continue
        searchable = "\n".join(p for p in (cmd, edited, safe or "") if p)
        if not searchable:
            continue
        tokens = _tokenize(searchable)
        if not tokens:
            continue
        counts = Counter(tokens)
        if not any(t in counts for t in q_terms) and q_low not in searchable.casefold():
            continue
        docs.append((ev, searchable, counts, len(tokens)))
        for term in set(q_terms) & counts.keys():
            df[term] += 1

    if not docs:
        return {"query": clean_query, "total_matches": 0, "results": []}

    avg_len = sum(d[3] for d in docs) / len(docs)
    n_docs = max(len(docs), len(transcript.events))
    scored: list[tuple[float, Any, str]] = []
    for ev, safe, counts, length in docs:
        score = 0.0
        for t in q_terms:
            tf = counts.get(t, 0)
            if tf:
                idf = math.log1p((n_docs - df[t] + 0.5) / (df[t] + 0.5))
                score += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * length / max(1.0, avg_len)))
        if q_low in safe.casefold():
            score += 3.0
        if score > 0:
            scored.append((score, ev, safe))

    scored.sort(key=lambda item: (-item[0], -item[1].sequence_number, item[1].event_id))
    results: list[dict[str, Any]] = []
    for score, ev, safe in scored[: max(1, min(limit, 25))]:
        low = safe.casefold()
        pos = low.find(q_low)
        if pos < 0:
            pos = min((p for t in q_terms if (p := low.find(t)) >= 0), default=0)
        half = max_excerpt_chars // 2
        start = max(0, pos - half)
        end = min(len(safe), start + max_excerpt_chars)
        start = max(0, end - max_excerpt_chars)
        excerpt = safe[start:end]
        results.append({
            "event_id": ev.event_id,
            "sequence_number": ev.sequence_number,
            "event_type": ev.event_type,
            "role": ev.role,
            "command": redact_text(ev.payload.get("command")) or None,
            "score": round(score, 3),
            "start_char": start,
            "end_char": end,
            "total_chars": len(safe),
            "excerpt_sha256": sha256_text(excerpt),
            "excerpt": excerpt,
        })

    return {
        "query": clean_query,
        "provider": transcript.provider,
        "session_id": transcript.session_id,
        "total_matches": len(scored),
        "results": results,
    }


def read_event_excerpt(
    transcript: SessionTranscript,
    event_id: str,
    *,
    start_char: int = 0,
    max_chars: int = 4_000,
) -> dict[str, Any] | None:
    """Paginated character-offset read of any single event with safety gating."""
    target = next((ev for ev in transcript.events if ev.event_id == event_id), None)
    if target is None:
        return None
    is_tool = target.event_type in {"tool_result", "command_result"}
    safe, blocked = _safe_event_text(target.content or "", is_tool=is_tool)
    if blocked:
        return {
            "event_id": target.event_id,
            "sequence_number": target.sequence_number,
            "event_type": target.event_type,
            "blocked": True,
            "blocked_reason": blocked,
        }
    text = safe or ""
    offset = max(0, min(int(start_char), len(text)))
    budget = max(100, min(int(max_chars), 16_000))
    end = min(len(text), offset + budget)
    excerpt = text[offset:end]
    return {
        "event_id": target.event_id,
        "sequence_number": target.sequence_number,
        "event_type": target.event_type,
        "role": target.role,
        "command": redact_text(target.payload.get("command")) or None,
        "start_char": offset,
        "end_char": end,
        "total_chars": len(text),
        "next_start_char": end if end < len(text) else None,
        "excerpt_sha256": sha256_text(excerpt),
        "excerpt": excerpt,
    }
