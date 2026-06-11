# FitFindr — planning.md

---

## Tools

List every tool agent use. Each tool fill all four fields.
Min 3 tools. Three required listed — add extras below.

### Tool 1: search_listings

**What it does:**
Search mock listings dataset for items matching free-text description. Optional `size` + `max_price` filters. Return ranked by relevance (best first). Pure/deterministic — no LLM, never raises.

**Input parameters:**
- `description` (str): keywords describing item, e.g. `"vintage graphic tee"`.
- `size` (str | None): size filter, case-insensitive substring match (`"M"` matches `"S/M"`). `None` = no size filter.
- `max_price` (float | None): inclusive price ceiling. `None` = no price filter.

**What it returns:**
`list[dict]` — matching listing dicts, sorted by `(-score, price)`. Each dict: `id, title, description, category, style_tags (list[str]), size, condition, price (float), colors (list[str]), brand (str|None), platform`. Scoring: each lowercased query word, substring-match vs listing fields, sum weighted hits — **3× style_tags, 2× title, 1× description/brand/category**. Score 0 -> dropped.

**What happens if fails / returns nothing:**
Return `[]` (never raises). Planning loop owns recovery via retry ladder (loosen `max_price`, then `size`) — see Planning Loop.

---

### Tool 2: suggest_outfit

**What it does:**
Given one listing + user wardrobe, ask LLM (Groq `meta-llama/llama-4-scout-17b-16e-instruct`) for 1–2 complete outfits, name real wardrobe pieces when possible.

**Input parameters:**
- `new_item` (dict): listing dict (thrifted item considered).
- `wardrobe` (dict): `{"items": list[dict]}`; each item: `id, name, category, colors, style_tags, notes`. May be empty.

**What it returns:**
Non-empty `str` styling advice. Two prompt paths:
- **Wardrobe has items:** format all items as `name (category; style_tags)` into prompt; ask 1–2 outfits referencing specific pieces.
- **Empty wardrobe:** ask *general* styling advice (what pairs well, what vibe) — no fabricated pieces.

**What fails / returns nothing:**
Wrap LLM call in shared `call_llm` helper (retry 3× exponential backoff). Final failure -> graceful string with HTTP status code, e.g. `"Couldn't generate outfit ideas right now — Groq error 429 (rate limited). Try again shortly."` Never raises; never returns `""`.

---

### Tool 3: create_fit_card

**What it does:**
Generate short shareable social-caption-style outfit description (not product blurb). High LLM temp -> output varies run to run.

**Input parameters:**
- `outfit` (str): suggestion string from `suggest_outfit`.
- `new_item` (dict): listing dict (name, price, platform).

**What it returns:**
2–4 sentence `str` caption. Mention item name, price, platform once each. Capture vibe in specific terms.

**What happens if fails / returns nothing:**
1. **Guard:** `outfit` empty/whitespace -> return error string (`"Can't write a fit card without an outfit suggestion."`) — no LLM call, no raise.
2. **LLM failure:** same `call_llm` backoff + graceful status-coded string as Tool 2.

---

### Additional Tools (if any)

None as separate fns. **Retry-with-loosened-constraints** stretch lives in planning loop (re-calls `search_listings`), not new tool. `call_llm` + `parse_query` = internal helpers, not agent-selectable tools.

---

## Planning Loop

Loop branches on tool output — does **not** call all three tools unconditionally. State = one `session` dict.

1. **Parse** `query` → `{description, size, max_price}`. Primary: one LLM call returning JSON (`size`/`max_price` may be `null`). Fallback: LLM errors / unusable JSON -> regex parser (`$NN`/`under NN` → price, `size X` → size, whole query → description). Store `session["parsed"]`.
2. **Search** `search_listings(description, size, max_price)` → `session["search_results"]`.
3. **Retry ladder** if results empty:
   - Retry `max_price=None`. Now non-empty -> set `session["notice"]` (`"Nothing under $X — showing over-budget matches."`).
   - Still empty -> retry `size=None, max_price=None`. Non-empty -> notice (`"Nothing in size Y either — showing all sizes."`).
   - Still empty -> set `session["error"]` (`"No <desc> found, even after dropping size and price. Try different keywords."`) + **return early — do NOT call suggest_outfit/create_fit_card.**
4. **Select** `session["selected_item"] = results[0]` (best score, cheapest on ties).
5. **Style** `suggest_outfit(selected_item, wardrobe)` → `session["outfit_suggestion"]`; then `create_fit_card(outfit_suggestion, selected_item)` → `session["fit_card"]`.
6. **Return** `session`.

**Done condition:** run ends when search branch errors (early return) OR selected item styled into fit card.

---

## State Management

One `session` dict (created by `_new_session`) = single source of truth per run. Each step writes output back before next step reads — no value re-entered by user or hardcoded between tools.

| Key | Written by | Read by |
|-----|-----------|---------|
| `query` | entry | parser |
| `parsed` (`{description,size,max_price}`) | parse step | search step |
| `search_results` (`list[dict]`) | search/retry | selection |
| `notice` (`str\|None`, **added field**) | retry | UI |
| `selected_item` (`dict`) | selection | suggest_outfit / UI |
| `wardrobe` (`dict`) | entry | suggest_outfit |
| `outfit_suggestion` (`str`) | suggest_outfit | create_fit_card / UI |
| `fit_card` (`str`) | create_fit_card | UI |
| `error` (`str\|None`) | any early-exit branch | UI (checked first) |

`app.py` reads finished `session`: `error` set -> show in panel 1, blank panels 2–3. Else map `selected_item`, `outfit_suggestion`, `fit_card` into three panels + surface `notice`.

---

## Error Handling

| Tool | Failure mode | Agent response |
|------|-------------|----------------|
| search_listings | No results match query | Loop retries `max_price=None`, then `size=None`. Each loosened success sets `notice` saying exactly what relaxed. Still empty -> set `session["error"]` + stop before styling — never call suggest_outfit with empty input. |
| suggest_outfit | Wardrobe empty | Detect `wardrobe["items"] == []` -> switch to *general styling advice* prompt, no naming nonexistent pieces. Returns useful advice, not `""`. |
| suggest_outfit / create_fit_card | LLM/Groq call fails (429, 500, 529, network) | `call_llm` retries 3× exponential backoff; final failure -> graceful string **with status code** -> user knows transient, not crash. |
| create_fit_card | Outfit input missing/incomplete | Guard empty/whitespace `outfit` up front; return error string, no LLM call, no raise. |
| parse_query | LLM bad JSON / errors | Fall back to deterministic regex parser; run continues with whatever extracted (missing size/price → `None` → no filter). |

---

## Architecture

```
User query ──► run_agent(query, wardrobe)
                    │
                    ▼
              ┌───────────────┐
              │  parse_query  │  LLM → JSON  (regex fallback on failure)
              └──────┬────────┘  session["parsed"] = {desc,size,max_price}
                     ▼
        ┌────────────────────────────┐
        │  search_listings(d,s,p)    │  deterministic, no LLM
        └────────────┬───────────────┘
                     │ results == []
          ┌──────────┴───────────────────────────────┐
          │ retry: max_price=None                     │
          │   still [] → retry: size=None,price=None  │
          │     still [] → session["error"], RETURN ◄─┼── ERROR PATH ends here
          └──────────┬───────────────────────────────┘  (no styling)
                     │ results = [item, ...]   (notice set if loosened)
                     ▼
        session["selected_item"] = results[0]
                     │
                     ▼
        ┌────────────────────────────┐
        │  suggest_outfit(item, w)   │  LLM (empty-wardrobe path if w empty)
        └────────────┬───────────────┘  → session["outfit_suggestion"]
                     ▼
        ┌────────────────────────────┐
        │  create_fit_card(outfit,i) │  LLM, high temp (guard empty outfit)
        └────────────┬───────────────┘  → session["fit_card"]
                     ▼
              Return session ──► app.py maps to 3 panels (+ notice)
```

---

## AI Tool Plan

**AI tool used:** Claude (in Claude Code), one tool/spec block at a time.

**Milestone 3 — Individual tool impls:**
- **search_listings**: give Claude Tool 1 block (inputs, weighted scoring, `(-score, price)` sort, `[]`-on-empty), require `load_listings()`. Verify before trust: filters size + max_price, applies 3/2/1 weights, drops score-0, never raises. Test 3 pytest cases (returns results / empty / price filter).
- **suggest_outfit**: give Tool 2 block + wardrobe schema. Verify branches on `wardrobe["items"] == []`, routes two prompt paths; confirm non-empty string on empty wardrobe.
- **create_fit_card**: give Tool 3 block. Verify empty-`outfit` guard returns string (no raise) + temp high enough repeated runs differ.
- Shared: Claude writes `call_llm` backoff helper from Error Handling spec; verify catches Groq exceptions + surfaces status code.

**Milestone 4 — Planning loop + state management:**
- Give Claude **Planning Loop**, **State Management**, **Architecture diagram**. Impl `run_agent` matching numbered steps. Verify before trust: branches on search result (early return on empty), writes every value into `session` (no re-entry/hardcoding), applies retry ladder + notices, selects `results[0]`, does **not** call all three tools unconditionally.
- `handle_query` in `app.py`: give State Management table; verify checks `session["error"]` first + maps `selected_item`/`outfit_suggestion`/`fit_card` + notice into three panels.

---

## A Complete Interaction (Step by Step)

**Example user query:** "I'm looking for a vintage graphic tee under $30. I mostly wear baggy jeans and chunky sneakers. What's out there and how would I style it?"

**Step 1 — Parse:**
`parse_query` (LLM) → `{description: "vintage graphic tee", size: null, max_price: 30.0}`. Stored `session["parsed"]`. (LLM call failed -> regex extracts `max_price=30.0`, no size, full text as description.)

**Step 2 — Search:**
`search_listings("vintage graphic tee", size=None, max_price=30.0)` → `list[dict]` sorted `(-score, price)`. Y2K butterfly baby tee (`graphic tee` style_tag, `$18`) scores high + cheap -> ranks at/near top. `session["search_results"]` set; `selected_item = results[0]`. (Empty -> retry ladder drops price, then size; still empty -> `session["error"]` set + run stops here — `suggest_outfit` never called.)

**Step 3 — Suggest outfit:**
`suggest_outfit(new_item=<top tee>, wardrobe=<example wardrobe>)`. Wardrobe non-empty -> LLM gets all 10 pieces -> returns e.g. *"Pair it with your baggy straight-leg jeans and chunky white sneakers; throw the black denim jacket over for a 90s grunge look."* Stored `session["outfit_suggestion"]`. (On 429, `call_llm` backs off 3× then returns status-coded graceful string.)

**Step 4 — Fit card:**
`create_fit_card(outfit=<suggestion>, new_item=<top tee>)`. `outfit` non-empty (guard passes), high temp → unique caption mentioning item, `$18`, Depop once each, e.g. *"snagged this y2k butterfly tee off depop for $18 🦋 made for my baggy jeans + chunky sneaks — full fit in stories."* Stored `session["fit_card"]`.

**Final output to user:**
`app.py` shows three panels: (1) matched listing(s) — title, price, condition, platform; (2) outfit suggestion; (3) fit-card caption. Any `notice` (e.g. loosened search) surfaced above. No-results path -> panel 1 shows `error`, panels 2–3 blank.
