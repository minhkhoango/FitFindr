"""
Utility functions for loading the mock listings dataset and wardrobe schema.
Use these in your tool implementations to access the data without re-reading
the files each time.
"""

import json
import os
from typing import cast

from app_types import Listing, Wardrobe

# Resolve the path to the data directory relative to this file
_DATA_DIR = os.path.join(os.path.dirname(__file__), "..", "data")


class DataUnavailable(Exception):
    """
    Raised when a required data file is missing, unreadable, or malformed.

    This is deliberately distinct from a "no results" outcome: it signals a
    setup/deploy problem (the dataset itself is gone or corrupt), not a query
    that happened to match nothing. Callers convert it into an honest user
    message instead of telling the user to reword their search.
    """

    def __init__(self, what: str, path: str, reason: str) -> None:
        super().__init__(f"{what} data unavailable ({reason}): {path}")
        self.what = what            # "listings" or "wardrobe"
        self.path = path            # absolute path we tried to read
        self.reason = reason        # short human cause, e.g. "file not found"


def _read_json(path: str, what: str) -> object:
    """
    Read and parse a JSON data file, converting low-level IO/parse failures into
    a single DataUnavailable signal. Used by every loader below so the missing/
    corrupt-file failure mode is uniform across listings and wardrobe.
    """
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        raise DataUnavailable(what, os.path.abspath(path), "file not found")
    except (OSError, ValueError) as exc:
        # OSError → unreadable (perms, dir); ValueError → JSONDecodeError (corrupt)
        raise DataUnavailable(what, os.path.abspath(path), f"could not parse ({exc})")


def load_listings() -> list[Listing]:
    """
    Load all mock listings from the dataset.

    Returns:
        A list of listing dictionaries. Each listing has the following fields:
        - id (str)
        - title (str)
        - description (str)
        - category (str): one of tops, bottoms, outerwear, shoes, accessories
        - style_tags (list[str])
        - size (str)
        - condition (str): excellent, good, or fair
        - price (float)
        - colors (list[str])
        - brand (str or None)
        - platform (str): depop, thredUp, or poshmark
    """
    path = os.path.join(_DATA_DIR, "listings.json")
    return cast(list[Listing], _read_json(path, "listings"))


def load_wardrobe_schema() -> dict[str, object]:
    """
    Load the wardrobe schema, including the example wardrobe and empty template.

    Returns:
        A dictionary containing:
        - schema: the field definitions for a wardrobe item
        - example_wardrobe: a sample wardrobe with 10 items
        - empty_wardrobe: a starting template for a new user
    """
    path = os.path.join(_DATA_DIR, "wardrobe_schema.json")
    return cast(dict[str, object], _read_json(path, "wardrobe"))


def get_example_wardrobe() -> Wardrobe:
    """
    Convenience function — returns just the example wardrobe items list.

    Returns:
        A wardrobe dict with an 'items' key containing a list of wardrobe items.
    """
    schema = load_wardrobe_schema()
    if "example_wardrobe" not in schema:
        raise DataUnavailable(
            "wardrobe", "wardrobe_schema.json", "missing 'example_wardrobe' key"
        )
    return cast(Wardrobe, schema["example_wardrobe"])


def get_empty_wardrobe() -> Wardrobe:
    """
    Convenience function — returns an empty wardrobe template.

    Returns:
        A wardrobe dict with an empty 'items' list.
    """
    schema = load_wardrobe_schema()
    if "empty_wardrobe" not in schema:
        raise DataUnavailable(
            "wardrobe", "wardrobe_schema.json", "missing 'empty_wardrobe' key"
        )
    return cast(Wardrobe, schema["empty_wardrobe"])


# --- Quick sanity check ---
if __name__ == "__main__":
    listings = load_listings()
    print(f"Loaded {len(listings)} listings.")
    print(f"First listing: {listings[0]['title']} — ${listings[0]['price']}")

    wardrobe = get_example_wardrobe()
    print(f"\nExample wardrobe has {len(wardrobe['items'])} items.")
    print(f"First item: {wardrobe['items'][0]['name']}")
