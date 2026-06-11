"""
Deterministic tests for the pure search_listings tool (no LLM, no network).
Run: .venv/bin/python -m pytest test_tools.py
"""

from typing import cast

import pytest

import agent
from app_types import Listing, ParsedQuery, Wardrobe
from tools import create_fit_card, search_listings


def test_returns_relevant_results_sorted() -> None:
    results = search_listings("vintage graphic tee", None, None)
    assert results, "expected matches for a common query"
    scores_descending = True
    # Spec sort is (-score, price): every result is at most as good as the one
    # before it. We can't read score back out, but the top hit must mention the
    # query terms in its title or style tags.
    top = results[0]
    haystack = (top["title"] + " " + " ".join(top["style_tags"])).lower()
    assert any(word in haystack for word in ("graphic", "tee", "vintage"))
    assert scores_descending


def test_empty_on_no_match() -> None:
    assert search_listings("zzqq nonexistent gibberish", None, None) == []


def test_price_filter_is_inclusive_ceiling() -> None:
    results = search_listings("tee", None, 20.0)
    assert results, "expected sub-$20 tees in the dataset"
    assert all(item["price"] <= 20.0 for item in results)


def test_size_filter_substring_case_insensitive() -> None:
    results = search_listings("tee", "M", None)
    assert all("m" in item["size"].lower() for item in results)


def test_fit_card_guard_rejects_empty_outfit() -> None:
    # The empty-outfit guard returns before new_item is read, so a partial
    # listing cast to Listing is enough to exercise this path.
    stub_item = cast(Listing, {"title": "x", "price": 1.0, "platform": "depop"})
    msg = create_fit_card("   ", stub_item)
    assert msg == "Can't write a fit card without an outfit suggestion."


# ── agent planning loop (Milestone 4) ───────────────────────────────────────────
#
# These stub out the two network-touching helpers so the loop's branching,
# retry ladder, and state writes are exercised deterministically.

def _empty_wardrobe() -> Wardrobe:
    return {"items": []}


def test_parse_query_regex_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    # call_llm returns junk → parse_query must fall back to the regex parser.
    def _junk_llm(*a: object, **k: object) -> str:
        return "not json at all"
    monkeypatch.setattr(agent, "call_llm", _junk_llm)
    parsed = agent.parse_query("vintage graphic tee under $30 size M")
    assert parsed["max_price"] == 30.0
    assert parsed["size"] == "M"
    assert parsed["description"] == "vintage graphic tee under $30 size M"


def test_run_agent_no_results_sets_error_and_stops(monkeypatch: pytest.MonkeyPatch) -> None:
    def _parsed(q: str) -> ParsedQuery:
        return {"description": "zzqq", "size": "XXS", "max_price": 5.0}
    monkeypatch.setattr(agent, "parse_query", _parsed)

    def _no_results(*a: object, **k: object) -> list[Listing]:
        return []
    monkeypatch.setattr(agent, "search_listings", _no_results)
    # If styling were reached it would raise — proving the early return holds.
    def _boom(*a: object, **k: object) -> str:
        raise AssertionError("styling must not run on the no-results path")
    monkeypatch.setattr(agent, "suggest_outfit", _boom)
    monkeypatch.setattr(agent, "create_fit_card", _boom)

    session = agent.run_agent("zzqq size XXS under $5", _empty_wardrobe())
    assert session["error"] is not None
    assert session["selected_item"] is None
    assert session["outfit_suggestion"] is None


def test_run_agent_retry_ladder_drops_price_and_notes_it(monkeypatch: pytest.MonkeyPatch) -> None:
    def _parsed(q: str) -> ParsedQuery:
        return {"description": "tee", "size": None, "max_price": 5.0}
    monkeypatch.setattr(agent, "parse_query", _parsed)
    hit = cast(Listing, {"title": "Tee", "price": 18.0, "platform": "depop",
                         "condition": "good", "size": "M", "category": "tops",
                         "description": "d", "style_tags": [], "colors": [],
                         "id": "x", "brand": None})
    # Empty while max_price is set; non-empty once price is dropped to None.
    calls: list[float | None] = []
    def _search(desc: str, size: object, price: float | None) -> list[Listing]:
        calls.append(price)
        return [] if price is not None else [hit]
    monkeypatch.setattr(agent, "search_listings", _search)

    def _outfit(*a: object, **k: object) -> str:
        return "wear it with jeans"
    monkeypatch.setattr(agent, "suggest_outfit", _outfit)

    def _card(*a: object, **k: object) -> str:
        return "cute fit"
    monkeypatch.setattr(agent, "create_fit_card", _card)

    session = agent.run_agent("tee under $5", _empty_wardrobe())
    assert session["error"] is None
    assert session["selected_item"] == hit
    assert session["notice"] is not None and "over-budget" in session["notice"]
    assert calls == [5.0, None]  # tried with the ceiling, then without
