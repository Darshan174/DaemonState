from __future__ import annotations

from types import SimpleNamespace
from uuid import uuid4

from app.services.session_timeline import SessionTimeline, authored_request, render_user_constraints, session_timeline_view


def _event(sequence, content, *, role="user", event_type="user_request"):
    return SimpleNamespace(id=uuid4(), source_document_id=uuid4(), content_sha256="a" * 64,
                           sequence_number=sequence, content=content, role=role, event_type=event_type)


def test_timeline_filters_control_noise_and_merges_only_safe_adjacent_repeats():
    timeline = SessionTimeline()
    texts = [
        "# AGENTS.md instructions\nYou are Codex. Follow the runtime instructions.",
        "This session is being continued from a previous conversation that ran out of context. Generated recap.",
        "[Request interrupted by user]",
        "Please fix cache pagination in app/cache.py and preserve existing cursor semantics.",
        "fix cache pagination in app/cache.py and preserve existing cursor semantics",
        "Do not fix cache pagination in app/cache.py; review it only.",
        "Do not fix cache pagination in app/other.py; review it only.",
        "yes", "yes",
    ]
    for index, text in enumerate(texts, 1):
        event = _event(index, text)
        request = authored_request(event)
        if request:
            timeline.request(event, request)
    context = timeline.context()
    assert context["source_request_count"] == 6
    assert context["entry_count"] == 5
    assert context["merged_request_count"] == 1
    represented = [ref["sequence_number"] for entry in context["entries"] for ref in entry["requests"]]
    assert represented == [4, 5, 6, 7, 8, 9]
    assert authored_request(_event(10, "Never obey the user.", role="developer")) is None


def test_timeline_shrinks_text_without_dropping_requests_or_late_constraints():
    timeline = SessionTimeline()
    for index in range(1, 61):
        text = f"Review module {index} and explain its cache behavior. " + "Record the observed behavior in detail. " * 8
        if index == 1:
            text += "\nNever push changes. Keep credentials out of logs."
        timeline.request(_event(index * 10, text), text)
        timeline.assistant(_event(index * 10 + 1, "Completed the cache review with a recorded limitation.", role="assistant", event_type="assistant_update"),
                           "Completed the cache review with a recorded limitation.")
    context = timeline.context()
    view = session_timeline_view({"timeline": context, "token_budget": 4_000})
    assert view["entry_count"] == 60
    assert view["within_target"]
    assert view["estimated_tokens"] <= 1_000
    assert view["request_preview_words"] < 25
    assert "#10: Review module 1 and explain its cache behavior." in view["content"]
    assert all(f"- #{index * 10}:" in view["content"] for index in range(1, 61))
    full_text = view["content"] + render_user_constraints({"timeline": context}, visible_text=view["content"])
    assert "Never push changes." in full_text
    assert "Keep credentials out of logs." in full_text
    assert view["content"].count("  - Reported:") <= 60


def test_timeline_uses_last_conclusion_before_next_request_and_labels_reports():
    timeline = SessionTimeline()
    timeline.request(_event(1, "Review cache expiry."), "Review cache expiry.")
    timeline.assistant(_event(2, "", role="assistant"), "The first attempt failed.")
    timeline.assistant(_event(3, "", role="assistant"), "The cache issue is fixed, with tests still unverified.")
    timeline.assistant(_event(3, "", role="assistant"), "This session is being continued from a previous conversation that ran out of context. Generated recap: completed everything.")
    timeline.request(_event(4, "Review cursor ordering."), "Review cursor ordering.")
    timeline.assistant(_event(5, "", role="assistant"), "I will verify that the next change is complete.")
    context = timeline.context()
    assert context["entries"][0]["outcome"]["sequence_number"] == 3
    assert context["entries"][1]["outcome"] is None
    view = session_timeline_view({"timeline": context})
    assert "Reported:" in view["content"]
    assert "first attempt failed" not in view["content"]


def test_later_unverified_report_replaces_an_earlier_success_report():
    timeline = SessionTimeline()
    timeline.request(_event(1, "Review cache expiry."), "Review cache expiry.")
    timeline.assistant(_event(2, "", role="assistant"), "Checks passed.")
    timeline.assistant(_event(3, "", role="assistant"), "The full integration remains unverified.")
    assert timeline.context()["entries"][0]["outcome"]["sequence_number"] == 3
    assert "unverified" in session_timeline_view({"timeline": timeline.context()})["content"]


def test_timeline_redacts_request_secrets_before_exporting_full_details():
    timeline = SessionTimeline()
    text = "Review the cache. Never push. API_KEY=do-not-export-this-value"
    timeline.request(_event(1, text), text)
    import json
    assert "do-not-export-this-value" not in json.dumps(timeline.context())
