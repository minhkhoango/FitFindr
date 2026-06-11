"""
app_types.py

Shared structural types for FitFindr. The project passes plain dicts between
the data loader, the three tools, and the agent loop; these TypedDicts pin down
the exact shape of each of those dicts so the whole pipeline type-checks under
strict mode without changing any runtime behavior.
"""

from typing import NotRequired, TypedDict


# ── data shapes (mirrors data/listings.json and data/wardrobe_schema.json) ──────

class Listing(TypedDict):
    """One secondhand listing as stored in data/listings.json."""

    id: str
    title: str
    description: str
    category: str
    style_tags: list[str]
    size: str
    condition: str
    price: float
    colors: list[str]
    brand: str | None
    platform: str


class WardrobeItem(TypedDict):
    """One piece in the user's wardrobe. `notes` is optional per the schema."""

    id: str
    name: str
    category: str
    colors: list[str]
    style_tags: list[str]
    notes: NotRequired[str]


class Wardrobe(TypedDict):
    """A user's wardrobe — an items list that may be empty."""

    items: list[WardrobeItem]


# ── pipeline shapes ─────────────────────────────────────────────────────────────

class ParsedQuery(TypedDict):
    """The structured parameters extracted from a natural-language query."""

    description: str
    size: str | None
    max_price: float | None


class ChatMessage(TypedDict):
    """A single role/content message in a chat completion request."""

    role: str
    content: str


class Session(TypedDict):
    """
    The single source of truth for one agent run. Output fields are populated
    as the planning loop progresses; `error` is set if the run ends early.
    """

    query: str
    parsed: ParsedQuery
    search_results: list[Listing]
    selected_item: Listing | None
    wardrobe: Wardrobe
    outfit_suggestion: str | None
    fit_card: str | None
    notice: str | None
    error: str | None
