"""
agent.py

The FitFindr planning loop. Orchestrates the three tools in response to a
natural language user query, passing state between them via a session dict.

Complete tools.py and test each tool in isolation before implementing this file.

Usage (once implemented):
    from agent import run_agent
    from utils.data_loader import get_example_wardrobe

    result = run_agent(
        query="vintage graphic tee under $30, size M",
        wardrobe=get_example_wardrobe(),
    )
    print(result["fit_card"])
    print(result["error"])   # None on success
"""

import json
import re
from typing import cast

from app_types import ChatMessage, ParsedQuery, Session, Wardrobe
from tools import call_llm, search_listings, suggest_outfit, create_fit_card
from utils.data_loader import DataUnavailable


# ── session state ─────────────────────────────────────────────────────────────

def _new_session(query: str, wardrobe: Wardrobe) -> Session:
    """
    Initialize and return a fresh session dict for one user interaction.

    The session dict is the single source of truth for everything that happens
    during a run — it stores the original query, parsed parameters, tool results,
    and any error that caused early termination.

    You may add fields to this dict as needed for your implementation.
    """
    return {
        "query": query,              # original user query
        "parsed": ParsedQuery(       # extracted description / size / max_price
            description="", size=None, max_price=None
        ),
        "search_results": [],        # list of matching listing dicts
        "selected_item": None,       # top result, passed into suggest_outfit
        "wardrobe": wardrobe,        # user's wardrobe dict
        "outfit_suggestion": None,   # string returned by suggest_outfit
        "fit_card": None,            # string returned by create_fit_card
        "notice": None,              # set when the retry ladder loosened a filter
        "error": None,               # set if the interaction ended early
    }


# ── query parsing ─────────────────────────────────────────────────────────────

def parse_query(query: str) -> ParsedQuery:
    """
    Extract a structured {description, size, max_price} from a free-text query.

    Primary path asks the LLM for strict JSON (size/max_price may be null).
    If the LLM errors or returns JSON we can't use, fall back to a deterministic
    regex parser: "$NN" / "under NN" → max_price, "size X" → size, and the whole
    query text → description. Never raises — always returns a usable ParsedQuery.
    """
    system = (
        "Extract thrift-shopping search parameters from the user's message. "
        "Respond with ONLY a JSON object and nothing else, shaped exactly: "
        '{"description": string, "size": string or null, '
        '"max_price": number or null}. '
        "description holds the item keywords with size/price words removed. "
        "size is a clothing or shoe size if stated, otherwise null. "
        "max_price is the numeric price ceiling if stated, otherwise null."
    )
    messages: list[ChatMessage] = [
        {"role": "system", "content": system},
        {"role": "user", "content": query},
    ]
    raw = call_llm(messages, temperature=0.0, context="understand your request")

    # Primary: pull the JSON object out of the reply (tolerates code fences /
    # stray prose) and validate every field before trusting it.
    blob = re.search(r"\{.*\}", raw, re.DOTALL)
    if blob is not None:
        try:
            data: object = json.loads(blob.group(0))
        except ValueError:
            data = None
        if isinstance(data, dict):
            record = cast("dict[str, object]", data)
            desc = record.get("description")
            if isinstance(desc, str) and desc.strip():
                raw_size = record.get("size")
                raw_price = record.get("max_price")
                size = (
                    raw_size.strip()
                    if isinstance(raw_size, str) and raw_size.strip()
                    else None
                )
                price = (
                    float(raw_price)
                    if isinstance(raw_price, (int, float))
                    and not isinstance(raw_price, bool)
                    else None
                )
                return ParsedQuery(
                    description=desc.strip(), size=size, max_price=price
                )

    # Fallback: deterministic regex over the raw query.
    lowered = query.lower()
    price_match = re.search(r"(?:under|below|less than|<|\$)\s*\$?\s*(\d+(?:\.\d+)?)", lowered)
    size_match = re.search(r"\bsize\s+([a-z0-9]+)", lowered)
    return ParsedQuery(
        description=query.strip(),
        size=size_match.group(1).upper() if size_match else None,
        max_price=float(price_match.group(1)) if price_match else None,
    )


# ── planning loop ─────────────────────────────────────────────────────────────

def run_agent(query: str, wardrobe: Wardrobe) -> Session:
    """
    Main agent entry point. Runs the FitFindr planning loop for a single
    user interaction and returns the completed session dict.

    Args:
        query:    Natural language user request
                  (e.g., "vintage graphic tee under $30, size M")
        wardrobe: User's wardrobe dict — use get_example_wardrobe() or
                  get_empty_wardrobe() from utils/data_loader.py

    Returns:
        The session dict after the interaction completes. Check session["error"]
        first — if it is not None, the interaction ended early and the other
        output fields (outfit_suggestion, fit_card) will be None.

    Pipeline: parse query -> search (with a retry ladder that loosens price
    then size) -> early-return on no results -> style the top pick -> caption it.
    """
    session = _new_session(query, wardrobe)

    # Step 1–2: parse the query, then search with whatever filters came out.
    parsed = parse_query(query)
    session["parsed"] = parsed
    try:
        results = search_listings(
            parsed["description"], parsed["size"], parsed["max_price"]
        )
    except DataUnavailable as exc:
        # Dataset file missing/corrupt — a setup problem, NOT a bad query. Report
        # it distinctly so the user doesn't waste time rewording, and bail before
        # any LLM styling calls.
        session["error"] = (
            f"Couldn't load the {exc.what} catalog — {exc.reason}. "
            "This is a setup issue on our end, not your search."
        )
        return session

    # Step 3: retry ladder — loosen price, then size, before giving up. Each
    # successful loosening records exactly what it relaxed in session["notice"].
    if not results and parsed["max_price"] is not None:
        results = search_listings(parsed["description"], parsed["size"], None)
        if results:
            session["notice"] = (
                f"Nothing under ${parsed['max_price']:.0f} — "
                "showing over-budget matches."
            )
    if not results and parsed["size"] is not None:
        results = search_listings(parsed["description"], None, None)
        if results:
            session["notice"] = (
                f"Nothing in size {parsed['size']} either — showing all sizes."
            )

    session["search_results"] = results
    if not results:
        session["error"] = (
            f"No {parsed['description']} found, even after dropping size and "
            "price. Try different keywords."
        )
        return session  # early exit — do NOT call suggest_outfit/create_fit_card

    # Step 4: search already sorted by (-score, price), so results[0] is the
    # best match (cheapest on ties).
    selected = results[0]
    session["selected_item"] = selected

    # Step 5–6: style the pick, then turn that styling into a fit-card caption.
    outfit = suggest_outfit(selected, wardrobe)
    session["outfit_suggestion"] = outfit
    session["fit_card"] = create_fit_card(outfit, selected)

    # Step 7: hand the completed session back to the caller (app.py).
    return session


# ── CLI test ──────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    from utils.data_loader import get_example_wardrobe

    print("=== Happy path: graphic tee ===\n")
    session = run_agent(
        query="looking for a vintage graphic tee under $30",
        wardrobe=get_example_wardrobe(),
    )
    if session["error"]:
        print(f"Error: {session['error']}")
    else:
        item = session["selected_item"]
        assert item is not None, "no error means an item was selected"
        print(f"Found: {item['title']}")
        print(f"\nOutfit: {session['outfit_suggestion']}")
        print(f"\nFit card: {session['fit_card']}")

    print("\n\n=== No-results path ===\n")
    session2 = run_agent(
        query="designer ballgown size XXS under $5",
        wardrobe=get_example_wardrobe(),
    )
    print(f"Error message: {session2['error']}")
