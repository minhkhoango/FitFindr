"""
tools.py

The three required FitFindr tools. Each tool is a standalone function that
can be called and tested independently before being wired into the agent loop.

Complete and test each tool before moving to agent.py.

Tools:
    search_listings(description, size, max_price)  → list[dict]
    suggest_outfit(new_item, wardrobe)              → str
    create_fit_card(outfit, new_item)               → str
"""

import os
import time
from typing import cast

from dotenv import load_dotenv
from groq import APIError, APIStatusError, Groq
from groq.types.chat import ChatCompletionMessageParam

from app_types import ChatMessage, Listing, Wardrobe
from utils.data_loader import load_listings

load_dotenv()

_MODEL = "meta-llama/llama-4-scout-17b-16e-instruct"


# ── Groq client ───────────────────────────────────────────────────────────────

def _get_groq_client() -> Groq:
    """Initialize and return a Groq client using GROQ_API_KEY from .env."""
    api_key = os.environ.get("GROQ_API_KEY")
    if not api_key:
        raise ValueError(
            "GROQ_API_KEY not set. Add it to a .env file in the project root."
        )
    return Groq(api_key=api_key)


# ── Shared LLM helper ─────────────────────────────────────────────────────────

_STATUS_LABELS: dict[int, str] = {
    429: "rate limited",
    500: "server error",
    502: "bad gateway",
    503: "service unavailable",
    529: "overloaded",
}


def call_llm(
    messages: list[ChatMessage],
    temperature: float,
    context: str = "generate a response",
    max_retries: int = 3,
) -> str:
    """
    Send a chat completion to Groq with exponential-backoff retry.

    Args:
        messages:    Chat messages (role/content dicts) for the completion.
        temperature: Sampling temperature for this call.
        context:     Short human phrase describing the intent, woven into the
                     graceful failure string (e.g. "generate outfit ideas").
        max_retries: How many attempts before giving up (each retry waits
                     2**attempt seconds: 1s, 2s, ...).

    Returns:
        The model's text on success. On final failure, a graceful string that
        names the HTTP status code so the user knows it was transient — this
        function never raises and never returns an empty string.
    """
    client = _get_groq_client()
    last_status: int | None = None
    last_reason = "a network error"

    for attempt in range(max_retries):
        try:
            response = client.chat.completions.create(
                model=_MODEL,
                messages=cast(list[ChatCompletionMessageParam], messages),
                temperature=temperature,
            )
            content = response.choices[0].message.content
            if content and content.strip():
                return content.strip()
            last_reason = "an empty model response"
        except APIStatusError as exc:
            last_status = exc.status_code
            last_reason = _STATUS_LABELS.get(exc.status_code, "an API error")
        except APIError:
            last_status = None
            last_reason = "a network error"

        if attempt < max_retries - 1:
            time.sleep(2 ** attempt)

    if last_status is not None:
        return (
            f"Couldn't {context} right now — Groq error {last_status} "
            f"({last_reason}). Try again shortly."
        )
    return f"Couldn't {context} right now — {last_reason}. Try again shortly."


# ── Tool 1: search_listings ───────────────────────────────────────────────────

def search_listings(
    description: str,
    size: str | None = None,
    max_price: float | None = None,
) -> list[Listing]:
    """
    Search the mock listings dataset for items matching the description,
    optional size, and optional price ceiling.

    Args:
        description: Keywords describing what the user is looking for
                     (e.g., "vintage graphic tee").
        size:        Size string to filter by, or None to skip size filtering.
                     Matching is case-insensitive (e.g., "M" matches "S/M").
        max_price:   Maximum price (inclusive), or None to skip price filtering.

    Returns:
        A list of matching listing dicts, sorted by relevance (best match first).
        Returns an empty list if nothing matches — never raises for a no-match.
        The ONE exception it propagates is DataUnavailable from load_listings
        (dataset file missing/corrupt) — an infra error, not a query outcome;
        the planning loop catches it and reports it distinctly.

    Each listing dict has the following fields:
        id, title, description, category, style_tags (list), size,
        condition, price (float), colors (list), brand, platform

    Pure/deterministic: hard-filter on price+size, then score by weighted
    keyword overlap (style_tags 3x, title 2x, rest 1x), drop score-0, sort
    by (-score, price).
    """
    words = [w for w in description.lower().split() if w]
    size_filter = size.lower() if size else None

    scored: list[tuple[int, float, Listing]] = []
    for listing in load_listings():
        # Hard filters first — drop anything that violates an explicit constraint.
        if max_price is not None and listing["price"] > max_price:
            continue
        if size_filter is not None and size_filter not in listing["size"].lower():
            continue

        style_text = " ".join(listing["style_tags"]).lower()
        title_text = listing["title"].lower()
        rest_text = " ".join(
            [
                listing["description"],
                listing["category"],
                listing["brand"] or "",
            ]
        ).lower()

        # Weighted keyword overlap: style_tags 3×, title 2×, the rest 1×.
        score = 0
        for word in words:
            if word in style_text:
                score += 3
            if word in title_text:
                score += 2
            if word in rest_text:
                score += 1

        if score > 0:
            scored.append((score, listing["price"], listing))

    # Best score first; cheapest first on ties.
    scored.sort(key=lambda row: (-row[0], row[1]))
    return [listing for _, _, listing in scored]


# ── Tool 2: suggest_outfit ────────────────────────────────────────────────────

def suggest_outfit(new_item: Listing, wardrobe: Wardrobe) -> str:
    """
    Given a thrifted item and the user's wardrobe, suggest 1–2 complete outfits.

    Args:
        new_item: A listing dict (the item the user is considering buying).
        wardrobe: A wardrobe dict with an 'items' key containing a list of
                  wardrobe item dicts. May be empty — handle this gracefully.

    Returns:
        A non-empty string with outfit suggestions.
        If the wardrobe is empty, offer general styling advice for the item
        rather than raising an exception or returning an empty string.

    Branches on empty wardrobe -> general-advice prompt (never names pieces
    that don't exist); otherwise prompts for combos using named wardrobe pieces.
    """
    item_line = (
        f"{new_item['title']} — {new_item['category']}, "
        f"{new_item['condition']} condition, ${new_item['price']:.2f}. "
        f"Style tags: {', '.join(new_item['style_tags'])}. "
        f"Colors: {', '.join(new_item['colors'])}."
    )

    items = wardrobe.get("items", [])
    if not items:
        # Empty wardrobe → general advice, never name pieces that don't exist.
        user_prompt = (
            f"A shopper is considering this thrifted item:\n{item_line}\n\n"
            "Their wardrobe is empty. Give general styling advice: what kinds "
            "of pieces pair well with it, what vibe it suits, and how to build "
            "1–2 outfits around it. Do NOT invent specific items they own."
        )
    else:
        closet = "\n".join(
            f"- {it['name']} ({it['category']}; {', '.join(it['style_tags'])})"
            for it in items
        )
        user_prompt = (
            f"A shopper is considering this thrifted item:\n{item_line}\n\n"
            f"Here is their existing wardrobe:\n{closet}\n\n"
            "Suggest 1–2 complete outfits that pair the new item with specific "
            "named pieces from their wardrobe above. Reference the pieces by name."
        )

    messages: list[ChatMessage] = [
        {
            "role": "system",
            "content": "You are a sharp personal stylist for thrifted fashion. "
            "Be concrete and concise.",
        },
        {"role": "user", "content": user_prompt},
    ]
    return call_llm(messages, temperature=0.7, context="generate outfit ideas")


# ── Tool 3: create_fit_card ───────────────────────────────────────────────────

def create_fit_card(outfit: str, new_item: Listing) -> str:
    """
    Generate a short, shareable outfit caption for the thrifted find.

    Args:
        outfit:   The outfit suggestion string from suggest_outfit().
        new_item: The listing dict for the thrifted item.

    Returns:
        A 2–4 sentence string usable as an Instagram/TikTok caption.
        If outfit is empty or missing, return a descriptive error message
        string — do NOT raise an exception.

    The caption should:
    - Feel casual and authentic (like a real OOTD post, not a product description)
    - Mention the item name, price, and platform naturally (once each)
    - Capture the outfit vibe in specific terms
    - Sound different each time for different inputs (use higher LLM temperature)

    Guards empty/whitespace outfit before any LLM call; otherwise prompts for
    a caption at high temperature so output varies run to run.
    """
    if not outfit or not outfit.strip():
        return "Can't write a fit card without an outfit suggestion."

    user_prompt = (
        f"Item: {new_item['title']} (${new_item['price']:.2f}, "
        f"from {new_item['platform']}).\n"
        f"Outfit: {outfit.strip()}\n\n"
        "Write a 2–4 sentence social caption for this thrifted find, like a "
        "real OOTD post (not a product blurb). Mention the item name, its price, "
        "and the platform exactly once each. Capture the vibe in specific terms."
    )
    messages: list[ChatMessage] = [
        {
            "role": "system",
            "content": "You write punchy, authentic fashion captions for social media.",
        },
        {"role": "user", "content": user_prompt},
    ]
    # High temperature → captions vary run to run.
    return call_llm(messages, temperature=1.0, context="write a fit card")
