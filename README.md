# FitFindr 🛍️

A multi-tool LLM agent for thrifting. You describe what you want in plain English;
FitFindr searches mock secondhand listings, styles the best find against your
wardrobe, and writes a shareable caption for it. The agent **branches on what each
tool returns** — it does not run a fixed three-tool sequence every time.

```
"vintage graphic tee under $30, size M"
        │
        ▼
   parse query ─► search_listings ─► suggest_outfit ─► create_fit_card ─► fit card
                      │ (empty?)
                      └─► retry ladder, else error + stop (no styling calls)
```

## Setup

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

Create a `.env` in the repo root (gitignored — never commit it):

```
GROQ_API_KEY=your_key_here
```

Free key at [console.groq.com](https://console.groq.com). `search_listings` and its
tests need no key; the two LLM tools fail gracefully without one.

## Run

```bash
python app.py                              # Gradio UI (URL printed, usually :7860)
python agent.py                            # CLI smoke test: happy path + no-results path
.venv/bin/python -m pytest test_tools.py   # deterministic tests (no LLM/network)
.venv/bin/python -m mypy && .venv/bin/pyright   # both pass under strict mode
```

## Tool Inventory

All three tools live in `tools.py`, are standalone, and are independently testable.
Dicts crossing module boundaries have a `TypedDict` shape in `app_types.py`.

### `search_listings(description, size, max_price) -> list[Listing]`

- **Inputs:** `description` (`str`) keywords; `size` (`str | None`) case-insensitive
  substring match (`"M"` matches `"S/M"`); `max_price` (`float | None`) inclusive ceiling.
- **Output:** list of `Listing` dicts (`id, title, description, category, style_tags,
  size, condition, price, colors, brand, platform`), sorted best-match first, cheapest
  on ties. **Empty list** when nothing matches.
- **Purpose:** pure/deterministic retrieval, no LLM. Hard-filters on size/price, then
  scores by weighted keyword overlap — `style_tags` ×3, `title` ×2, everything else ×1.
  Score-0 listings are dropped; sort key is `(-score, price)`.

### `suggest_outfit(new_item, wardrobe) -> str`

- **Inputs:** `new_item` (`Listing`) the selected pick; `wardrobe` (`Wardrobe`, an
  `items` list that may be empty).
- **Output:** non-empty `str` describing 1–2 outfits.
- **Purpose:** LLM-styled outfit ideas. **Branches on the wardrobe:** with items, it
  names specific owned pieces; with an empty wardrobe it switches to a general-advice
  prompt that is explicitly told *not* to invent pieces the user doesn't own.

### `create_fit_card(outfit, new_item) -> str`

- **Inputs:** `outfit` (`str`) the suggestion text; `new_item` (`Listing`).
- **Output:** a 2–4 sentence social-caption `str`.
- **Purpose:** turns the outfit into an authentic OOTD-style caption mentioning item,
  price, and platform once each. Temperature `1.0`, so output **varies run to run** for
  the same input. Guards an empty/whitespace `outfit` *before* any LLM call.

> Shared helper `call_llm` (also in `tools.py`) wraps Groq
> (`meta-llama/llama-4-scout-17b-16e-instruct`) with 3× exponential-backoff retry. It
> **never raises and never returns `""`** — on final failure it returns a graceful,
> status-coded string. Recovery logic lives in the planning loop, not in the tools.

## How the Planning Loop Works

`run_agent(query, wardrobe)` in `agent.py` owns the control flow. It is conditional,
not a fixed pipeline:

1. **Init** a `Session` dict (`_new_session`) — the single source of truth for the run.
2. **Parse** the query (`parse_query`): ask the LLM for strict JSON
   `{description, size, max_price}`; on bad/empty JSON, fall back to a deterministic
   regex parser. Never raises. → `session["parsed"]`.
3. **Search** with the parsed filters. If empty, climb a **retry ladder**:
   drop `max_price` → if still empty, drop `size` → record exactly what was loosened in
   `session["notice"]`.
4. **Branch:** if the ladder still yields nothing, set `session["error"]` and
   **return early — `suggest_outfit` and `create_fit_card` are never called** with empty
   input. This is the graded "don't call all tools unconditionally" behavior.
5. On results, **select** `results[0]` (already best-ranked) → `session["selected_item"]`.
6. **Suggest** an outfit → `session["outfit_suggestion"]`.
7. **Create** the fit card → `session["fit_card"]`, then return the session.

## State Management

One `Session` dict (typed in `app_types.py`) is threaded through the whole run. Each
step writes its output to a named field; later steps read from it — the user never
re-enters anything. The item `search_listings` ranks is stored as `selected_item` and
handed straight into `suggest_outfit`; that string becomes `outfit_suggestion` and flows
into `create_fit_card`. `app.py`'s `handle_query` reads the finished session, checks
`session["error"]` first, then maps `selected_item` / `outfit_suggestion` / `fit_card`
onto the three UI panels (surfacing `notice` as a banner when the search was loosened).

## Error Handling (per tool)

| Tool | Failure mode | Strategy |
|------|--------------|----------|
| `search_listings` | no matches | returns `[]`, never raises. Loop runs the retry ladder, then sets a specific `error` and stops. |
| `suggest_outfit` | empty wardrobe | switches to a general-advice prompt; never names nonexistent pieces; always returns a non-empty string. |
| `create_fit_card` | empty/whitespace outfit | guard returns a descriptive message before any LLM call. |
| `call_llm` (shared) | API/network error, empty completion | 3× backoff retry, then a graceful status-coded string — never raises, never `""`. |

**Concrete example (tested):** `run_agent("designer ballgown size XXS under $5", …)`
→ search returns `[]`, the ladder drops price then size and still finds nothing, so the
session ends with `error = "No designer ballgown found, even after dropping size and
price. Try different keywords."` and `fit_card` stays `None`. The two LLM tools are never
reached. The corresponding cases are pinned in `test_tools.py`.

## Spec Reflection

- **Where the spec helped:** writing `planning.md` first — exact tool signatures, the
  per-tool failure row, and the branch-on-empty loop logic — meant implementation was
  mostly transcription. The error table in particular turned "handle errors" into
  concrete, testable behavior before any code existed.
- **Where it diverged:** the instructions suggest `llama-3.3-70b-versatile`; the code uses
  `meta-llama/llama-4-scout-17b-16e-instruct` (the Project-1 key works for both). I also
  added two things beyond the base spec: the **retry-with-loosened-constraints** stretch
  feature (the size/price ladder + `notice`), and a regex **fallback** in `parse_query`
  so query parsing still works when the LLM is unavailable.

## AI Usage

Built with Claude Code. Specific instances:

1. **Spec stress-test (grill-me).** Prompt: *"Help me implement planning.md with regards
   to Codepath_instruction.txt. Grill me on to ensure I am getting what I want."* I gave
   it the instruction file and my draft `planning.md` and had it interview me on the loop
   design. **Override:** mid-session I cut my own over-engineered "return top-N (clamp
   1–5)" idea — *"Remove the clamp 1–5 logic. Just return best one. Much more simple"* —
   and the loop now selects `results[0]`.

2. **Planning-loop implementation.** Prompt: *"Implement Milestone 4 in planning.md, allow
   CLAUDE.md standards."* Input was the Planning Loop + State Management sections and the
   agent diagram. It produced `run_agent` and `handle_query`. **Reviewed for:** branching
   on the empty-search result and not calling all three tools unconditionally; I kept the
   retry ladder and early-return exactly as specced.