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


def search_sessions(
    transcripts: list[SessionTranscript],
    query: str,
    *,
    limit: int = 8,
    token_budget: int = 1_200,
    max_excerpt_chars: int = 600,
) -> dict[str, Any]:
    """Token-budgeted BM25 + literal search across multiple repo sessions with self-echo filtering."""
    clean_query = query.strip()
    if not clean_query or not transcripts:
        return {
            "query": query,
            "sessions_searched": [],
            "token_budget": token_budget,
            "estimated_tokens": 0,
            "total_matches": 0,
            "results": [],
        }

    q_norm = " ".join(clean_query.casefold().split())
    combined: list[dict[str, Any]] = []
    seen_sha: set[str] = set()
    for idx, transcript in enumerate(transcripts):
        res = search_transcript(transcript, clean_query, limit=limit, max_excerpt_chars=max_excerpt_chars)
        for item in res.get("results") or []:
            ex_norm = " ".join(str(item.get("excerpt") or "").casefold().split())
            # Suppress exact self-echo of the query in the newest active session
            if idx == 0 and item.get("event_type") == "user_request" and (ex_norm == q_norm or ex_norm.endswith(q_norm) and len(ex_norm) <= len(q_norm) + 24):
                continue
            sha = str(item.get("excerpt_sha256") or "")
            if sha and sha in seen_sha:
                continue
            if sha:
                seen_sha.add(sha)
            boost = 0.6 if item.get("event_type") in {"user_request", "assistant_update", "file_edit"} else 0.0
            recency = max(0.0, 0.25 - 0.05 * idx)
            combined.append({
                **item,
                "provider": transcript.provider,
                "session_id": transcript.session_id,
                "score": round(float(item["score"]) + boost + recency, 3),
            })

    combined.sort(key=lambda r: (-float(r["score"]), -int(r["sequence_number"]), str(r["event_id"])))
    max_chars = max(400, int(token_budget) * 4)
    packed: list[dict[str, Any]] = []
    used_chars = 0
    for item in combined:
        if len(packed) >= max(1, min(limit, 25)):
            break
        size = len(str(item.get("excerpt") or "")) + 140
        if packed and used_chars + size > max_chars:
            continue
        packed.append(item)
        used_chars += size

    return {
        "query": clean_query,
        "sessions_searched": [
            {"provider": s.provider, "session_id": s.session_id} for s in transcripts
        ],
        "token_budget": int(token_budget),
        "estimated_tokens": max(0, (used_chars + 3) // 4),
        "total_matches": len(combined),
        "results": packed,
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
