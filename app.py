"""
app.py

Gradio interface for FitFindr. The layout and wiring are already set up —
your job is to fill in handle_query() so it calls run_agent() and maps
the session results to the three output panels.

Run with:
    python app.py

Then open the localhost URL shown in your terminal (usually http://localhost:7860,
but check your terminal — the port may differ).
"""

import gradio as gr

from agent import run_agent
from utils.data_loader import (
    DataUnavailable,
    get_example_wardrobe,
    get_empty_wardrobe,
)


# ── query handler ─────────────────────────────────────────────────────────────

def handle_query(user_query: str, wardrobe_choice: str) -> tuple[str, str, str]:
    """
    Called by Gradio when the user submits a query.

    Args:
        user_query:     The text the user typed into the search box.
        wardrobe_choice: Either "Example wardrobe" or "Empty wardrobe (new user)".

    Returns:
        A tuple of three strings:
            (listing_text, outfit_suggestion, fit_card)
        Each string maps to one of the three output panels in the UI.

    Guards empty query, picks the wardrobe, runs the agent, and maps the
    session onto the three panels (error -> first panel only).
    """
    if not user_query or not user_query.strip():
        return "Type what you're looking for to get started.", "", ""

    # Wardrobe load reads a data file too — guard it the same way run_agent
    # guards the listings load, so a missing/corrupt data file paints one honest
    # message in panel 1 instead of crashing all three panels into "Error".
    try:
        wardrobe = (
            get_empty_wardrobe()
            if wardrobe_choice.startswith("Empty")
            else get_example_wardrobe()
        )
        session = run_agent(user_query.strip(), wardrobe)
    except DataUnavailable as exc:
        return (
            f"Couldn't load the {exc.what} data — {exc.reason}. "
            "This is a setup issue on our end, not your search.",
            "",
            "",
        )

    # session["error"] is the first thing checked — on the no-results path the
    # other panels stay blank.
    if session["error"]:
        return session["error"], "", ""

    item = session["selected_item"]
    assert item is not None, "no error means the loop selected an item"

    # Surface any loosened-search notice above the listing details.
    notice = session["notice"]
    header = f"ℹ️ {notice}\n\n" if notice else ""
    listing_text = (
        f"{header}"
        f"{item['title']}\n"
        f"${item['price']:.2f} · {item['condition']} condition · {item['platform']}\n"
        f"Size {item['size']} · {item['category']}\n\n"
        f"{item['description']}"
    )
    return (
        listing_text,
        session["outfit_suggestion"] or "",
        session["fit_card"] or "",
    )


# ── interface ─────────────────────────────────────────────────────────────────

EXAMPLE_QUERIES = [
    "vintage graphic tee under $30",
    "90s track jacket in size M",
    "flowy midi skirt under $40",
    "black combat boots size 8",
    "designer ballgown size XXS under $5",   # deliberate no-results test
]

def build_interface() -> gr.Blocks:
    with gr.Blocks(title="FitFindr") as demo:
        gr.Markdown("""
# FitFindr 🛍️
Find secondhand pieces and get outfit ideas based on your wardrobe.
Describe what you're looking for — include size and price if you want to filter.
        """)

        with gr.Row():
            query_input = gr.Textbox(
                label="What are you looking for?",
                placeholder="e.g. vintage graphic tee under $30, size M",
                lines=2,
                scale=3,
            )
            wardrobe_choice = gr.Radio(
                choices=["Example wardrobe", "Empty wardrobe (new user)"],
                value="Example wardrobe",
                label="Wardrobe",
                scale=1,
            )

        submit_btn = gr.Button("Find it", variant="primary")

        with gr.Row():
            listing_output = gr.Textbox(
                label="🛍️ Top listing found",
                lines=8,
                interactive=False,
            )
            outfit_output = gr.Textbox(
                label="👗 Outfit idea",
                lines=8,
                interactive=False,
            )
            fitcard_output = gr.Textbox(
                label="✨ Your fit card",
                lines=8,
                interactive=False,
            )

        gr.Examples(  # pyright: ignore[reportUnknownMemberType]
            examples=[[q, "Example wardrobe"] for q in EXAMPLE_QUERIES],
            inputs=[query_input, wardrobe_choice],
            label="Try these queries",
        )

        submit_btn.click(
            fn=handle_query,
            inputs=[query_input, wardrobe_choice],
            outputs=[listing_output, outfit_output, fitcard_output],
        )
        query_input.submit(
            fn=handle_query,
            inputs=[query_input, wardrobe_choice],
            outputs=[listing_output, outfit_output, fitcard_output],
        )

    # gradio is untyped under mypy, so `demo` is Any there; pyright sees Blocks
    # and rejects a cast, so suppress only mypy's any-return here.
    return demo  # type: ignore[no-any-return]


if __name__ == "__main__":
    demo = build_interface()
    demo.launch()
