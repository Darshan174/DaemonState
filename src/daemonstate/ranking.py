"""Query-free deterministic span selection: consolidation, pins, recency reserve, and 4-way RRF."""

from __future__ import annotations

import math
import re
from collections import Counter, defaultdict
from collections.abc import Mapping
from typing import Any

_RRF_K = 60
_PIN_SHARE = 0.35
_RECENCY_SHARE = 0.30
_TOOL_SHARE = 0.45
_PER_EVENT_CAP = 2

_CONSTRAINT_CUE = re.compile(
    r"\b(must|never|always|only|do not|don't|dont|cannot|can't|without|avoid|at most|"
    r"no more than|forbidden|required|budget|free|instead of|make sure|ensure)\b",
    re.I,
)
_WORD = re.compile(r"[a-z0-9][a-z0-9_./-]*[a-z0-9]", re.I)
_STOPWORDS = frozenset(
    "and are but can could did does for from had has have how into its just let not "
    "our out that the their them then there these this those too was were what when "
    "where which while who why will with would you your yes also now here been being "
    "all any some more most other such than very should shall may might must again "
    "about above after before because only own same each few both".split()
)
_ENTITY = re.compile(
    r"`([^`\n]{3,80})`|\b((?:[\w.-]+/)+[\w.-]+)|\b([A-Z][A-Za-z]+(?:Error|Exception))\b"
    r"|\b([a-z][a-z0-9]*_[a-z0-9_]+)\b|(--[a-z][\w-]+)"
)


def _terms(text: str) -> list[str]:
    return [
        m.group().casefold()
        for m in _WORD.finditer(text)
        if len(m.group()) > 2 and m.group().casefold() not in _STOPWORDS
    ]


def _shingles(words: list[str], size: int = 3) -> set[str]:
    if len(words) < size:
        return {" ".join(words)} if words else set()
    return {" ".join(words[i : i + size]) for i in range(len(words) - size + 1)}


def _entities(text: str) -> set[str]:
    out = set()
    for m in _ENTITY.finditer(text):
        val = next(g for g in m.groups() if g).strip().casefold()
        if len(val) >= 3:
            out.add(val)
    return out


def _chrono(span: Mapping[str, Any]) -> tuple[int, str, int, int, str]:
    return (
        span["source_sequence_number"],
        span["source_event_id"],
        span["field_index"],
        span["start_char"],
        span["id"],
    )


def select_spans(
    spans: list[dict[str, Any]],
    *,
    baseline_text: str,
    available_chars: int,
    render_span,
) -> list[dict[str, Any]]:
    """Consolidate duplicates, pin user intent, reserve recency, then fuse 4-way RRF."""
    if available_chars <= 0 or not spans:
        return []
    base_norm = " ".join(baseline_text.split()).casefold()
    base_shingles = _shingles(baseline_text.casefold().split())
    kept: list[dict[str, Any]] = []
    seen_exact: set[str] = set()
    kept_shingles: set[str] = set()
    for sp in sorted(spans, key=_chrono, reverse=True):
        norm = " ".join(sp["statement"].split()).casefold()
        sh = _shingles(sp["statement"].casefold().split())
        if norm in seen_exact or norm in base_norm or (sh and (sh <= base_shingles or sh <= kept_shingles)):
            continue
        seen_exact.add(norm)
        kept_shingles |= sh
        kept.append({**sp, "_terms": _terms(sp["statement"]), "_entities": _entities(sp["statement"])})
    if not kept:
        return []

    selected: list[dict[str, Any]] = []
    per_event: Counter[str] = Counter()
    used = tool_used = 0

    def admit(sp: dict[str, Any], ceiling: int, *, cap_tools: bool = True) -> bool:
        nonlocal used, tool_used
        cost = 1 + len(render_span(sp))
        is_tool = sp["event_type"] in {"tool_result", "command_result"}
        if used + cost > ceiling or per_event[sp["source_event_id"]] >= _PER_EVENT_CAP:
            return False
        if cap_tools and is_tool and tool_used + cost > available_chars * _TOOL_SHARE:
            return False
        selected.append(sp)
        per_event[sp["source_event_id"]] += 1
        used += cost
        tool_used += cost if is_tool else 0
        return True

    users = sorted((s for s in kept if s["source_role"] == "user"), key=_chrono)
    final_asst = [s for s in kept if s.get("is_final_assistant")]
    pinned = list(
        dict.fromkeys(
            s["id"]
            for s in ([users[0], users[-1]] if users else [])
            + final_asst[:1]
            + [s for s in users if _CONSTRAINT_CUE.search(s["statement"])]
        )
    )
    by_id = {s["id"]: s for s in kept}
    admitted_ids: set[str] = set()
    for sid in pinned:
        if admit(by_id[sid], int(available_chars * _PIN_SHARE)):
            admitted_ids.add(sid)

    recency_ceiling = min(available_chars, used + int(available_chars * _RECENCY_SHARE))
    for sp in sorted(kept, key=_chrono, reverse=True):
        if used >= recency_ceiling:
            break
        if sp["id"] not in admitted_ids and admit(sp, recency_ceiling):
            admitted_ids.add(sp["id"])

    newest = max(s["source_sequence_number"] for s in kept) + 1
    recency = {s["id"]: 1.0 / (newest - s["source_sequence_number"] + s["start_char"] / 1e9) for s in kept}
    salience = {s["id"]: float(s["score"]) for s in kept}
    ent_events: dict[str, set[str]] = defaultdict(set)
    for s in kept:
        for e in s["_entities"]:
            ent_events[e].add(s["source_event_id"])
    centrality = {
        s["id"]: sum(math.log1p(len(ent_events[e])) for e in sorted(s["_entities"]) if len(ent_events[e]) > 1)
        for s in kept
    }
    query = {t for s in kept if s["source_role"] == "user" for t in s["_terms"]}
    others = {s["id"]: s for s in kept if s["source_role"] != "user"}
    df = Counter(t for s in others.values() for t in set(s["_terms"]))
    avg_len = sum(len(s["_terms"]) for s in others.values()) / max(1, len(others))
    lexical: dict[str, float] = {}
    for sid, s in others.items():
        cnt = Counter(s["_terms"])
        length = len(s["_terms"]) or 1
        lexical[sid] = sum(
            math.log1p((len(others) - df[t] + 0.5) / (df[t] + 0.5))
            * cnt[t]
            * 2.2
            / (cnt[t] + 1.2 * (0.25 + 0.75 * length / max(1.0, avg_len)))
            for t in sorted(query & cnt.keys())
        )
    fused: dict[str, float] = defaultdict(float)
    for strat in (recency, salience, centrality, lexical):
        ranked_keys = sorted((k for k, v in strat.items() if v > 0), key=lambda k: (-strat[k], k))
        for rank, k in enumerate(ranked_keys, 1):
            fused[k] += 1.0 / (_RRF_K + rank)

    ranked = sorted(kept, key=lambda s: (-fused.get(s["id"], 0.0), s["id"]))
    for cap_tools in (True, False):
        for sp in ranked:
            if sp["id"] not in admitted_ids and admit(sp, available_chars, cap_tools=cap_tools):
                admitted_ids.add(sp["id"])

    return [
        {k: v for k, v in sp.items() if not k.startswith("_")}
        for sp in sorted(selected, key=_chrono)
    ]
