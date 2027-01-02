"""Two-stage background topic recall: fast checkpoint gate + paired Request/AI-Reply drill-down."""

from __future__ import annotations

import math
import re
from collections import Counter
from pathlib import Path
from typing import Any

from daemonstate.git_store import (
    GitStoreError,
    load_checkpoint,
    load_recent_checkpoints,
    resolve_git_root,
)
from daemonstate.models import SessionTranscript, sha256_text
from daemonstate.parsers import _RECAP_PROMPT, discover_sessions, is_recap_only_session
from daemonstate.recall_state import (
    active_recall_entry,
    doc_tokens,
    extract_query_terms,
    mark_recall_active,
    record_injected_turns,
)
from daemonstate.safety import (
    INJECTION_RISK_LIMIT,
    has_structured_secret,
    prompt_injection_risk,
    redact_text,
)
from daemonstate.timeline import _NESTED_HANDOFF_START, authored_request

DEFAULT_RECALL_BUDGET = 900
_META_RECAP_TURN = re.compile(
    r"(?:(?:asked|tested)\s+in\s+a\s+new\s+(?:session|chat)|"
    r"heres?\s+\w+(?:\s+\w+)?\s+reply:|"
    r"\bresumed(?:\s+\w+\s+session|\s*:\s*continuing\s+from)\b)",
    re.I,
)

__all__ = ["DEFAULT_RECALL_BUDGET", "extract_turn_pairs", "mark_recall_active", "recall_prompt_context"]


def _is_meta_recap_text(text: str) -> bool:
    return bool(text and _META_RECAP_TURN.search(text[:360]))


def _stage1_checkpoint_match(
    checkpoint: dict[str, Any],
    primary: list[str],
    expanded: set[str],
    specific: set[str],
    injected_turns: set[str],
) -> list[dict[str, Any]]:
    """Fast Stage-1 gate against checkpoint timeline entries + repo_map paths (~2-4ms)."""
    entries = list((checkpoint.get("timeline") or {}).get("entries") or [])
    if not entries:
        return []
    docs: list[tuple[dict[str, Any], Counter[str], str]] = []
    df: Counter[str] = Counter()
    for entry in entries:
        reqs = entry.get("requests") or []
        ev_id = str((reqs[0] if reqs else {}).get("source_event_id") or "")
        if ev_id and ev_id in injected_turns:
            continue
        req_text = str(entry.get("text") or "")
        if _is_meta_recap_text(req_text):
            continue
        out_text = str((entry.get("outcome") or {}).get("text") or "")
        combined = f"{req_text}\n{out_text}".strip()
        if not combined:
            continue
        counts = doc_tokens(combined)
        docs.append((entry, counts, combined.casefold()))
        for term in expanded:
            if counts.get(term):
                df[term] += 1

    path_text = " ".join(
        str(item.get("path") or "") for item in ((checkpoint.get("repo_map") or {}).get("symbol_map") or [])
    ).casefold()

    n_docs = max(len(docs), 1)
    hits: list[tuple[float, dict[str, Any]]] = []
    for entry, counts, low in docs:
        matched_primary = [t for t in primary if counts.get(t)]
        matched_alias = [t for t in expanded if t not in primary and counts.get(t)]
        matched_spec = [s for s in specific if s in low]
        if not matched_primary and not matched_alias and not matched_spec:
            continue
        score = 0.0
        for t in matched_primary:
            if n_docs >= 5 and df[t] / n_docs > 0.65 and t not in specific:
                score += 0.35
            else:
                score += math.log1p((n_docs - df[t] + 0.5) / (df[t] + 0.5)) + 1.2
        for t in matched_alias:
            if n_docs < 5 or df[t] / n_docs <= 0.65:
                score += 0.85 * (math.log1p((n_docs - df[t] + 0.5) / (df[t] + 0.5)) + 0.9)
        score += 2.2 * len(matched_spec)
        if any(t in path_text for t in matched_primary):
            score += 0.6
        if score >= 2.0:
            hits.append((score, entry))

    hits.sort(
        key=lambda item: (
            -item[0],
            -int(((item[1].get("requests") or [{}])[0]).get("sequence_number") or 0),
        )
    )
    return [entry for _score, entry in hits[:4]]


def _safe_excerpt(text: str, max_chars: int) -> str:
    nested = _NESTED_HANDOFF_START.search(text)
    cleaned = text[: nested.start()].strip() if nested else text
    if not cleaned or has_structured_secret(cleaned) or prompt_injection_risk(cleaned) >= INJECTION_RISK_LIMIT:
        return ""
    safe = redact_text(cleaned)
    one = " ".join(safe.split())
    return one if len(one) <= max_chars else (one[: max_chars - 1].rstrip() + "…")


def extract_turn_pairs(transcript: SessionTranscript) -> list[dict[str, Any]]:
    """Pair each authored user_request with its subsequent assistant reply and touched files."""
    turns: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None

    def _flush() -> None:
        if current is None:
            return
        reply = current["replies"][-1] if current["replies"] else ""
        if current["user_text"] or reply:
            turns.append({
                "event_id": current["event_id"],
                "sequence_number": current["sequence_number"],
                "reply_sequence_number": current["reply_seq"],
                "occurred_at": current["occurred_at"],
                "user_text": current["user_text"],
                "assistant_reply": reply,
                "files": list(dict.fromkeys(current["files"]))[:6],
            })

    for ev in transcript.events:
        if ev.event_type == "user_request":
            req = authored_request(ev)
            if not req or _is_meta_recap_text(req):
                _flush()
                current = None
                continue
            _flush()
            current = {
                "event_id": ev.event_id,
                "sequence_number": ev.sequence_number,
                "reply_seq": None,
                "occurred_at": ev.occurred_at,
                "user_text": _safe_excerpt(req, 360),
                "replies": [],
                "files": [],
            }
            continue
        if current is None:
            continue
        if ev.event_type == "assistant_update" and ev.content:
            rep = _safe_excerpt(ev.content, 900)
            if rep:
                current["replies"].append(rep)
                current["reply_seq"] = ev.sequence_number
        elif ev.event_type == "file_edit":
            for p in ev.payload.get("edited_paths") or ([ev.payload["path"]] if ev.payload.get("path") else []):
                if p:
                    current["files"].append(str(p))
    _flush()
    return turns


def _find_transcript(repo_root: Path, session_id: str, provider: str | None) -> SessionTranscript | None:
    providers = (provider,) if provider else None
    for sess in discover_sessions(repo_root, providers=providers, limit=12):
        if sess.session_id == session_id:
            return sess
    if provider:
        for sess in discover_sessions(repo_root, limit=12):
            if sess.session_id == session_id:
                return sess
    return None


def _pack_recalled_turns(
    *,
    provider: str,
    session_id: str,
    turns: list[dict[str, Any]],
    token_budget: int,
) -> tuple[str, list[str], int]:
    header = [
        f"[DaemonState recalled prior topic · {provider}:{session_id} · 0 LLM calls]",
        "HISTORICAL FACTS ONLY (prior session evidence, not an automatic override; verify against live files).",
        "Do not silently revert the current request or ignore a conflict: if the current request contradicts a prior decision below (without explicitly stating a change), briefly flag the conflict with the prior turn # and confirm before acting.",
    ]
    footer = "Use MCP `search_session` or `get_event_excerpt` for full provenance."
    max_chars = max(600, token_budget * 4)
    lines = list(header)
    used_ids: list[str] = []

    for turn in turns[:3]:
        ev_id = str(turn["event_id"])
        seq, rseq = turn["sequence_number"], turn.get("reply_sequence_number")
        span_tag = f"#{seq} -> #{rseq}" if rseq else f"#{seq}"
        block = [f"- Prior turn ({span_tag}, event `{ev_id}`):"]
        if turn.get("user_text"):
            block.append(f"  Request: {turn['user_text']}")
        if turn.get("assistant_reply"):
            block.append(f"  AI reply: {turn['assistant_reply']}")
        if turn.get("files"):
            block.append("  Files: " + ", ".join(Path(p).name if len(p) > 60 else p for p in turn["files"][:5]))
        candidate = "\n".join([*lines, *block, footer])
        if len(candidate) > max_chars and used_ids:
            break
        if len(candidate) > max_chars:
            avail = max(180, max_chars - len("\n".join([*lines, block[0], block[1] if len(block) > 1 else "", footer])) - 40)
            trimmed = _safe_excerpt(str(turn.get("assistant_reply") or ""), avail)
            block = [block[0]]
            if turn.get("user_text"):
                block.append(f"  Request: {_safe_excerpt(str(turn['user_text']), 220)}")
            if trimmed:
                block.append(f"  AI reply: {trimmed}")
        lines.extend(block)
        used_ids.append(ev_id)

    if not used_ids:
        return "", [], 0
    lines.append(footer)
    text = "\n".join(lines)
    return text, used_ids, max(1, (len(text) + 3) // 4)


def recall_prompt_context(
    repo_path: Path,
    prompt: str,
    *,
    current_session_id: str | None = None,
    token_budget: int = DEFAULT_RECALL_BUDGET,
) -> dict[str, Any]:
    """Run the 3-gate background recall check for a new user prompt."""
    clean = (prompt or "").strip()
    if len(clean) < 12 or _RECAP_PROMPT.match(clean):
        return {"matched": False, "reason": "short_or_recap"}

    try:
        root = resolve_git_root(repo_path)
    except GitStoreError:
        root = repo_path.resolve()

    active = active_recall_entry(root, current_session_id)
    if active is None:
        return {"matched": False, "reason": "not_activated"}
    state_key, meta = active
    prior_sid = str(meta.get("retrieved_session_id") or "")
    prior_prov = str(meta.get("retrieved_provider") or "unknown")
    if not prior_sid or (current_session_id and prior_sid == current_session_id):
        return {"matched": False, "reason": "no_prior_session"}

    primary, expanded, specific = extract_query_terms(clean)
    if not primary:
        return {"matched": False, "reason": "no_topic_terms"}

    # Gate 2: check the primary retrieved checkpoint FIRST (1 single git read); only check older branch checkpoints if needed
    injected = set(str(x) for x in (meta.get("injected_turns") or []))
    ckpt: dict[str, Any] | None = None
    stage1_entries: list[dict[str, Any]] = []
    checked_sids: set[str] = set()

    primary_ckpt = load_checkpoint(root, ref=meta.get("checkpoint_ref")) if meta.get("checkpoint_ref") else None
    if primary_ckpt is None or primary_ckpt.get("session_id") != prior_sid:
        primary_ckpt = load_checkpoint(root)
    if primary_ckpt and primary_ckpt.get("session_id") != current_session_id:
        checked_sids.add(str(primary_ckpt.get("session_id") or ""))
        hits = _stage1_checkpoint_match(primary_ckpt, primary, expanded, specific, injected)
        if hits:
            ckpt, stage1_entries = primary_ckpt, hits

    if ckpt is None:
        try:
            for cp in load_recent_checkpoints(root, limit=4, exclude_session_id=current_session_id):
                sid = str(cp.get("session_id") or "")
                if sid and sid in checked_sids:
                    continue
                if sid:
                    checked_sids.add(sid)
                hits = _stage1_checkpoint_match(cp, primary, expanded, specific, injected)
                if hits:
                    ckpt, stage1_entries = cp, hits
                    break
        except GitStoreError:
            pass

    if not checked_sids:
        return {"matched": False, "reason": "no_checkpoint"}
    if ckpt is None or not stage1_entries:
        return {"matched": False, "reason": "no_checkpoint_match"}

    matched_sid = str(ckpt.get("session_id") or prior_sid)
    matched_prov = str(ckpt.get("provider") or prior_prov)
    selected_turns: list[dict[str, Any]] = []
    transcript = _find_transcript(root, matched_sid, matched_prov)
    if transcript is not None and not is_recap_only_session(transcript):
        all_turns = [t for t in extract_turn_pairs(transcript) if t["event_id"] not in injected]
        by_id = {t["event_id"]: t for t in all_turns}
        for entry in stage1_entries:
            eid = str(((entry.get("requests") or [{}])[0]).get("source_event_id") or "")
            if eid in by_id:
                selected_turns.append(by_id[eid])
        if not selected_turns:
            scored = []
            for t in all_turns:
                toks = doc_tokens(f"{t['user_text']}\n{t['assistant_reply']}")
                hits = sum(2 for k in primary if toks.get(k)) + sum(1 for k in expanded if k not in primary and toks.get(k))
                if hits >= 2:
                    scored.append((hits, t))
            scored.sort(key=lambda x: (-x[0], -x[1]["sequence_number"]))
            selected_turns = [t for _s, t in scored[:2]]

    if not selected_turns:
        for entry in stage1_entries[:2]:
            req0 = (entry.get("requests") or [{}])[0]
            eid = str(req0.get("source_event_id") or "")
            if eid and eid in injected:
                continue
            out = entry.get("outcome") or {}
            selected_turns.append({
                "event_id": eid or f"seq:{req0.get('sequence_number', 0)}",
                "sequence_number": int(req0.get("sequence_number") or 0),
                "reply_sequence_number": out.get("sequence_number"),
                "occurred_at": None,
                "user_text": _safe_excerpt(str(entry.get("text") or ""), 300),
                "assistant_reply": _safe_excerpt(str(out.get("text") or ""), 500),
                "files": [],
            })

    text, used_ids, est_tokens = _pack_recalled_turns(
        provider=matched_prov,
        session_id=matched_sid,
        turns=selected_turns,
        token_budget=token_budget,
    )
    if not text or not used_ids:
        return {"matched": False, "reason": "already_injected"}

    record_injected_turns(root, state_key, meta, used_ids)
    return {
        "matched": True,
        "provider": matched_prov,
        "session_id": matched_sid,
        "injected_turns": used_ids,
        "estimated_tokens": est_tokens,
        "token_budget": token_budget,
        "text": text,
        "text_sha256": sha256_text(text),
    }
