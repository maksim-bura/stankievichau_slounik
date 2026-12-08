# Stankievichau Slounik — Architecture Guide

Two applications share code: the **dictionary app** (`dictionary_app/`, which
also holds every shared module) and the **markup app** (`markup_app/`, which
imports shared code from it). This file is the shared + dictionary architecture
guide; it sits in `dictionary_app/` alongside the shared modules, and the markup
app has its own guide.

- `markup_app/AGENTS.md` — markup app architecture (editor, save flow, link
  markers, completion, broken-link filters).
- `markup_app/data/MARKUP_PATTERNS.md` — raw OCR → XML markup conventions.
- `tools/docs/DEVELOPMENT_PRACTICES.md` — workflow, tooling (including every script in
  `tools/`), environment, code standards, end-of-cycle cleanup checklist.

Do not restate those files here; cross-reference them.

# Dictionary App

## Goal

A Belarusian–Russian bilingual dictionary. Queries search headwords
(Belarusian), translations (Russian `<t>`), or examples (`<ex>`), with
tab-separated search modes and a split-pane UI. The markup app
(`markup_app/AGENTS.md`) edits entries and saves them back to the source XML.

## Project Layout

```
stankievichau_slounik/
├── dictionary_app/          # dictionary app + ALL shared modules
│   ├── AGENTS.md            # shared + dictionary architecture (this file)
│   ├── main_window.py       # window, search/navigation orchestration
│   ├── panels/              # EntryViewer, SearchResultsList, SourcesPanel, SourcesToggle
│   ├── widgets/             # SearchBox, icon/menu buttons, delegates, row-nav helpers
│   ├── db/                  # SearchEngine, build_database, create_search_engine
│   ├── format/              # format_entry, entry_previews, highlight_formatter, link_handler, render_sources, source_mapper
│   ├── utils/               # shared primitives (table below)
│   ├── theme/               # layout_constants.py, styles.py
│   ├── localization/        # load_strings.py + manually maintained strings.json
│   ├── data/                # sources.xml, source_mappings.json, dictionary/dictionary_*.xml
│   ├── build/               # dictionary.db (gitignored)
│   └── run.py               # launcher
├── markup_app/              # entry editor; imports dictionary_app, never the reverse
│   └── AGENTS.md            # markup-only architecture
└── tools/                   # grouped helper scripts; docs/ has DEVELOPMENT_PRACTICES.md
```

`dictionary_app/utils/` (shared primitives):

| module | contents |
|---|---|
| `remove_accents.py` | `remove_accents` |
| `sort_keys.py` | `alphabet_sort_key`, `SORT_ORDER_STANDARD`/`SORT_ORDER_DICTIONARY`, `entry_id_sort_key`, `encode_order_key` |
| `normalize_headword.py` | `strip_quotes`, `resolve_headword`, `result_headword`, `has_keep_acc`, `normalize_jo_to_je` |
| `collapse_duplicates.py` | `collapse_with_identities` |
| `compile_search_regex.py` | `compile_search_regex` |
| `extract_content_text.py` | `is_excluded_child`, `content_text`, `canonical_text`, `hw_text_excluding_n(…, sep_marker)`, `d_hw_variants`, `index_text` |
| `measure_scrollbars.py` | `scrollbar_extent`, `vertical_scrollbar_shown`, `overlay_right_inset` |
| `justify_document.py` | `justify_document` (block-level `Qt.AlignJustify` for rendered documents) |
| `scroll_state.py` | `ScrollState` |
| `install_global_copy.py` | `install_global_copy` |
| `constants.py` | glyphs + URL schemes + `SEP_SORT_SENTINEL` (single source) |
| `xml_schema.py` | tag attribute registry (single source) |
| `item_roles.py` | Qt item role constants |

## Key Design Decisions

### Search Modes

- Three boolean options: `search_in_headwords`, `search_in_translations`,
  `search_in_examples`.
- **Exclusive mode**: exactly one of translations/examples ON, headwords OFF —
  preview snippets in the entry pane, results list hidden.
- **Combined mode**: headwords ON + examples ON, translations OFF — headword
  matches fill the results list, example matches fill previews.
- **Any other combination** (or headwords-only) → standard headword search with
  the results list visible.
- Empty main-search results leave the entry pane empty and clear the list. The
  "no results" message (`strings.sources_panel.no_results.message`,
  "Няма вынікаў.") is used ONLY by `render_sources.build_filtered_html` when a
  sources search matches nothing.
- **Settings state machine** (`SettingsButton.get_option_states`):
  `_russian_radio` → `{headwords:False, translations:True, examples:False}`;
  `_belarusian_radio` → `{headwords:_headwords_option(), translations:False,
  examples:_examples_option()}` — translations is ALWAYS False for Belarusian;
  the sub-options control headwords + examples only.
- **Combined mode does a dual search**: `on_search` runs TWO `search_engine.search()`
  calls (headwords-only fills the list, examples-only fills previews). Do NOT
  collapse this into one call.
- `SearchEngine.search` raises `ValueError` when translations AND examples are
  requested together; the settings menu never produces that state.
- **Headword search shows duplicate rows by design**: `_HEADWORD_ROWS_SQL` joins
  the `dictionary` and `sub_headwords` selects with `UNION ALL` (not `UNION`), so
  an entry whose sub-headwords include a duplicate of itself appears as multiple
  identical list rows (e.g. `зачапіцца` returns entry 88 twice). Keep it `ALL` —
  the markup duplicate-group filter relies on every row being visible. The
  results LIST collapses same-entry duplicates to one row via
  `collapse_with_identities` (key = DB entry id + accent-resolved canonical
  headword, first occurrence wins; it also returns each surviving row's identity so the
  list never re-resolves it); genuine homonyms in DIFFERENT entries stay, and
  the SQL is never narrowed. The build enforces the same invariant: `insert_entry`
  emits EVERY non-`excl`, non-main `<hw>` as a `sub_headwords` row with **no
  dedup**.

### Content Index

- `content_index` table: `(entry_id, tag_type, searchable_text)` + indexes, built
  by `build_database.py` with the same exclusion rules as the search engine.
- Translation/example search first queries the trigram FTS5 indexes
  (`content_fts_t`/`content_fts_ex`, populated from `content_index`) when the
  query's longest alphanumeric span is ≥3 chars (`_TRIGRAM_MIN_SPAN`), else falls
  back to `LIKE '%…%'` over `content_index`; only matching entries are fetched
  and parsed to build previews.
- `SearchEngine.get_parsed_entry(entry_id, xml_string)` parses once and caches the
  root in `_parsed_cache` keyed by `entry_id`; reused by `_annotate_content_matches`,
  `get_main_headword`, and preview-link clicks. It is an LRU
  (`collections.OrderedDict`, `move_to_end`, evicts at
  `_PARSED_CACHE_MAX_SIZE = 512`). Eviction is per entry: a miss reparses the
  supplied `xml_string`, so no bulk clearing is needed.
- `SearchEngine.invalidate_entry(entry_id)` drops that entry from `_parsed_cache`
  (the markup app calls it after a save).
- Preview results are cached in the LRU `_preview_cache`
  (`_PREVIEW_CACHE_MAX_SIZE = 2048`) under
  `(entry_id, headword, keep_acc, tag, pattern)`.
- Every public result row is
  `(id, headword, xml, entry_link, source_file, previews, keep_acc,
  canonical_headword)`: index 1 is the exact display text, index 6 is `keep_acc`,
  and index 7 is the lossless canonical form. `result_headword(result)` returns
  index 7 (index 1 fallback). List labels, navigation identities, and previews
  use it; entry pane, editor, and source-block `<hw>` matching keep index 1
  (see `<omit>`).
- `SearchEngine.get_main_headword(entry_id, xml_string)` returns the FIRST
  `<hw>`'s canonical text (`canonical_text(...)`), keeping an embedded `<n>` and
  an `excl` variant but dropping any `<omit>` content — the main-vs-sub
  comparison text. It deliberately does NOT skip `excl`.
- `SearchEngine.get_main_headword_display(...)` returns that canonical text in
  its accent-resolved anchor form (`resolve_headword`), used for anchor
  scrolling and highlight-word comparison.
- List queries carry `NULL` instead of the entry XML;
  `SearchEngine.materialize_result(result)` loads the `entry_body` table's `xml`
  column when an entry is actually displayed.

### Exclusion Rules

| Context | Excluded elements |
|---|---|
| Translation (`<t>`) search indexing | `<src>`, `<st>`, `<g>`, `<see>`, `<i lang="vl">`, `<i excl="true">`, `<b lang="vl">`, `<lang code="vl">`, `<lang code="la">`, `<lang excl="true">` (any child with `lang="vl"` is excluded) |
| Translation preview highlight | Same as indexing — excluded children rendered but not highlightable |
| Example (`<ex>`) search indexing | `<src>`, `<st>`, a nested `<t>` (Russian gloss), `<i lang="ru">`, `<lang code="ru">`, `<p lang="ru">` (any child carrying `lang="ru"` is excluded) |
| Example preview highlight | Same as indexing |
| Headword (`<hw>`) row indexing | `<hw excl="true">`; `<omit>` content (displayed, but not part of the canonical form) |

The rules live once in `dictionary_app/utils/extract_content_text.py`
(`is_excluded_child`, `content_text`, `index_text`) and are shared by the DB build
and the search engine.

### `<hw excl="true">`

- A `<hw>` carrying `excl` (any value, e.g. `excl="true"`) is excluded from ALL
  index/logic: never a `dictionary` or `sub_headwords` row (so never in the entry
  list, headword search, empty query, or collation; the entry is indexed under its
  first non-excl `<hw>`) and skipped in `d_hw_variants` /
  `_preview_hw_fields`.
- It is STILL rendered (bold, anchor id, comma absorption) and STILL participates
  in the pointing-finger (`👉`) logic — the ONLY logic it stays in:
  `SearchEngine.get_main_headword` does NOT skip it, and `is_target_headword` can
  point at it. In `•<hw excl="true">ёсьць</hw>, <hw>ёсьцяка</hw>` the comparison
  main is `ёсьць`, so clicking the listed `ёсьцяка` row points 👉 at `ёсьцяка`,
  exactly like a sub-headword. Only the same-entry duplicate-main arrow rule
  skips `excl` like indexing (`get_duplicate_main_headword`, see Entry Formatting).
- Data example (`dictionary_Jo.xml`):
  `•<hw excl="true">ёсьць</hw>, <hw>ёсьцяка</hw>,—<i>см. под <see>ё</see>.</i>` —
  a homographic cross-ref variant that must not be indexed (real `ёсьць` stays a
  sub-headword of `ё`) yet stays visible in the headword line.
- Applied at DB build (main row = first non-`excl` `<hw>`, sub-rows skip `excl`),
  preview headword aggregation, and `d_hw_variants`. The finger logic in
  `format/format_entry.py` and `get_main_headword` intentionally do NOT skip them.

### `<omit>` (inside `<hw>`)

- `<omit>` is an inline tag allowed ONLY inside `<hw>`. Its content is DISPLAYED
  exactly in the dictionary entry pane and the markup editor/source block, but
  the results list and previews show the canonical form. It is OMITTED from the
  canonical headword used by search, `<see>` resolution, collation, list/nav
  identities, and markup link analysis.
- Example: `<hw>заця́м<omit>-</omit>іць</hw>` displays `заця́м-іць`; the canonical
  form is `зацяміць`. A query carrying the omitted hyphen (`зацям-`) matches
  nothing, `зацямі` matches, and `<see>зацяміць</see>` resolves to the headword.
- Extraction is recursive, so the tag works at any depth
  (`<hw>зацям<i><omit>-</omit>іць</i></hw>`). It lives once in `canonical_text` /
  `hw_text_excluding_n` (`utils/extract_content_text.py`), so `sort_headword`,
  both normalized columns, the collation keys, and the FTS input all derive the
  canonical text automatically. Markup-side matching uses
  `canonical_markup_text` (`markup_app/services/link_text.py`).
- The DB keeps BOTH forms: `headword` is the exact display text (entry pane,
  editor/source-block `<hw>` matching, and broken-link flag keys),
  `canonical_headword` is the lossless canonical text (case, accents, and an
  embedded `<n>` intact). The canonical form drives list/preview labels,
  list/nav identities, the headword regex re-filter, `<see>` matching, and
  markup link analysis.
- `<see>` content and `entry=` / `hw=` / `g hw=` attribute values must be
  written in canonical form (never contain `<omit>`). The formatter canonicalises
  a `<see>`'s content for its link target while keeping the displayed label
  exact.
- `omit` renders transparently (no wrapper class); literal parens inside it are
  kept plain like the surrounding `<hw>`.

### Source Data State

- Ґ-initial entries live in `dictionary_app/data/dictionary/dictionary_G.xml`.
  Authoritative OCR per letter: `markup_app/data/dictionary_raw/dictionary_<letter>_raw.txt`.
  Rebuilds/saves resolve the file via `build_database.get_source_path`.
- Markup conventions (tags, entry shapes, spacing, OCR fixes, homonyms/`link`)
  are documented in `markup_app/data/MARKUP_PATTERNS.md`; this file covers only
  app behavior.
- Every letter file keeps its raw file's print order. On-screen order is
  alphabetical because results are sorted by a precomputed collation column
  (`collation_key`, or `collation_key_dictionary` when the dictionary alphabet is
  selected); file order and list order are intentionally different. Do not
  re-sort the XML files.

### Cross-Reference IDs (`<hw id>` / `<see>`)

- `<entry id="…">` gives an entry a stable XML ID (`dictionary.entry_link`);
  `<hw id="…">` gives a sub-headword its own ID (`sub_headwords.hw_xml_id`).
- `get_entry_by_link` resolves `<entry id>`: `dictionary.entry_link` first, then
  `sub_headwords.link` (which holds the OWNING entry's ID, not a compound).
  `get_entry_by_xml_id` matches `hw_xml_id`.
- A `<see>` may carry `entry=`, `hw=`, both, or neither (see Link Routing).
  Undeclared references that match nothing take the documented text-match or
  dead-link path; they are not build errors.
- A handful of sense links point at words absent from the corpus — pre-existing
  content gaps, not link-handler bugs; they take the unresolved-target empty step.
- `<entry id>` values use the `_p{n}` page suffix convention (e.g.
  `абора_p5_1`); underscores are part of the ID.

### Preview System

- Translation previews: the sense number is prepended as
  `<span class="{num_tag}">` (`num_tag` = the sense's `<n>` tag name, falling
  back to `<b>`), **unless** the matched `<t>` sits in a sub-headword `<d>` nested inside
  the sense (walk `<t>` → `<sense>` crossing a `<d>`): a sub-headword is its own
  entry and must not carry the main sense number. When the matched `<t>` is
  directly preceded by an `<ex>` with `—` tail, the whole `<ex>—<t>` block is
  emitted as `<span class="g">…</span>—` + the `<t>` preview. Its leading `<t>`
  context is the **first `<t>` of the matched element's span**, not merely the
  immediately preceding one: the nearest ancestor among `<sense>` (its first
  direct `<t>` after `<n>`/`<b>`), `<d>` (its first direct `<t>`), or `<entry>`
  (its first direct `<t>`). A sub-entry `<d>` is its own span, so it never borrows
  the main sense translation. The first `<t>` is not used when it IS the matched
  element; it is instead suppressed from standalone previews when a later matched
  `<t>` in the same span renders it as leading (see absorbed-`<t>` suppression).
- **Nested-`<t>` suppression (translation only):** a matched `<t>` with a
  matched `<t>` ancestor is dropped; the ancestor's preview already renders it
  as content, so the same nested translation is not appended twice.
- **Absorbed-`<t>` suppression (translation only):** two passes, both keyed to
  the span's first `<t>`.
  - First-`<t>` absorption: when the span's first `<t>` matches and a later
    matched `<t>` in the same span is preceded by `<ex>—`, the first `<t>` is
    removed from the standalone preview list; the later preview carries it as
    leading context. This covers non-adjacent matches and gap chains.
  - Adjacent-chain suppression: when a matched `<t>` is immediately followed by
    `<ex>—<t>` whose `<t>` is also matched, that later `<t>` is absorbed into the
    earlier `<t>`'s trailing chain, so the chain renders once. Because first-`<t>`
    absorption runs first, a first `<t>` that starts a matched chain stays as the
    chain head (the later t is absorbed into it) instead of being duplicated.
  - Edge: when the first `<t>` is unmatched and several non-chain later matches
    exist in one span, each may repeat it as leading context; a first `<t>` that
    is itself matched is not reused as leading for a separate gap chain (the
    matched-guard keeps it from duplicating).
- **Sense-number dedup (translation only):** the sense number is prepended at
  most ONCE per enclosing sense across an entry's previews — `highlight` tracks
  emitted sense ids. Both the embedded-`<t>`-in-`<ex>` builder and the plain
  builder share this.
- **Secondary-`<t>` gating (translation only):** after a matched primary `<t>`, a
  trailing `<ex>—<t>` chain is appended ONLY when the secondary `<t>` also matches
  (same `content_text` + `normalize_jo_to_je` as the index); otherwise the whole
  chain is dropped rather than showing unhighlighted gloss context. Leading
  context is NOT gated: an unmatched preceding `<t>` still renders.
- **Embedded-`<t>`-in-`<ex>` previews (translation only):** a matched `<t>`
  whose parent is an `<ex>` is never previewed as a bare fragment. Grouping
  (`_group_embedded_t_matches`) is by **span** — ONE combined preview per nearest
  `<sense>`, `<d>`, or `<entry>`. The preview is the sense number (sense spans
  only), then the span's first `<t>` as leading context, then every matching
  `<ex>` in that span. This applies the same first-`<t>` rule as the plain
  previews: a `<d>` or `<entry>` span now shows its own first `<t>` too, while a
  sense span uses its first direct `<t>`. The first `<t>` is skipped when it is an
  ancestor of the matched `<ex>` and is added to `skipped_main_t` so it is not
  emitted standalone. The combined preview is wrapped in `.t` when a leading
  `<t>` exists, otherwise it is a bare `.g` example. Matched nested `<t>`
  children are passed to `_element_preview_content` as `include_children` (child
  ids), so they render as normal content and the query highlights inside them,
  while the rest of the example keeps the usual ex exclusions (`<src>`/`<st>`
  excluded but shown). The headword comes from `_preview_hw_fields` of the
  matched element.
- Example previews: trailing `—<t>` appended as `<span class="t">` when the
  pattern is detected.
- **Example previews highlight inside `<see>` links:** example previews call
  `HighlightFormatter.apply_highlight(..., protect_anchors=False)` because
  `<see>` text is part of the example index; `<src>`/`<st>` stay unhighlightable
  (their excluded block still protects any anchor inside). Translation previews
  keep the default anchor protection — their `<see>` text is excluded from
  indexing. A matched `<ex>` nested inside a `<t>` uses the ordinary `<ex>`
  preview path — there is no embedded-`<ex>` branch to keep in sync. The
  enclosing `<t>` is not shown, and the base `<ex>—<t>` sibling rule appends the
  trailing `<t>` when the nested example's tail contains `—`; sense number,
  headword fields, grouping, and paragraph breaks come from the matched `<ex>`.
- Multiple matching elements with the same headword in one entry are **grouped**
  into one preview.
- Results are deduplicated by `entry_id`; a deduped row attaches **all** the
  entry's matches (across every sub-headword) — the surviving headword does not
  filter the preview list.
- Preview spacing: `<br>` between sense previews only when `<br>` exists in the
  raw XML between matched elements (`paragraph_break`); ` <br><br>` between
  headword groups.
- Preview headwords are clickable (`preview:{entry_id}|{headword}`) — opens the
  full entry with highlighting.
- **Preview headword aggregation (`_preview_hw_fields`):** a match inside a `<d>`
  → its ancestor `<d>`'s direct `<hw>` children joined with `|` (plus the n-stripped
  sort variant). Otherwise the entry's `<hw>`s that sit **outside any sense OR
  inside the match's sense** (via `_enclosing_sense`) are joined with `|` (no `<d>`
  in the entry), or the first of those taken (entry has `<d>`s elsewhere but the
  match is outside one) — secondary headwords in OTHER senses are not appended.
  Fallback: the caller's headword. Headwords come from `canonical_text`; the
  n-stripped sort variant comes from `hw_text_excluding_n`. The list renders `|`
  as `, ` and scrolls to the first headword. `<hw excl="true">` is skipped in
  both paths.
- Each preview is
  `{'headword', 'sort_headword', 'sort_hw_id', 'preview_html', 'paragraph_break'}`;
  `_show_previews` groups by display headword, sorts by
  `headword_sequence_sort_key(sort_headword, sort_order)` (per-headword keys, see
  Collation Rules), and tie-breaks on `entry_id_sort_key(sort_id)` /
  `entry_id_sort_key(sort_hw_id)`.

### Search Regex (`compile_search_regex`)

Accent-insensitive, wildcard-aware pattern that re-filters candidates.

- Every literal character accepts optional combining marks U+0300/U+0301; a
  literal carrying a combining accent REQUIRES that accent
  (`_ACCENT_COMB_REQUIRED`).
- Wildcards: `*` → one or more word chars, `?` → one word char, stop at whitespace.
- Word-boundary lookarounds: `(?<![\w\'\u2019\u02BC-])` /
  `(?![\w\'\u2019\u02BC-])` — punctuation is a boundary, apostrophe and hyphen
  are word chars.
- `exact_words=True` (query ends with a space) adds a trailing boundary.
- Multi-word queries: `\s+` between word patterns.
- `ё`↔`е` mapping (`normalize_jo_to_je`) — see Accent-Handling Chain.

### Accent-Handling Chain

`remove_accents` is applied at EVERY layer: SQL `normalized_headword` at build,
query normalization, canonical result-list labels/nav identities, entry-link
matching, and preview headwords. Display-exact entry/editor text is untouched.
Never drop it on one layer only.

- **Exception — `keep-acc`:** a `<hw>` tagged `keep-acc` is NOT
  accent-stripped for display or identity. `resolve_headword(text, keep)` returns
  raw `text` when `keep`, else `remove_accents(text)`; `has_keep_acc(attrs_text)`
  tests a raw attribute string; the identity form never converts `ё`→`е`, so
  `<see>ёдка</see>` matches only `<hw>ёдка</hw>`. The flag rides out of the DB as
  the 7th element (index 6) of every result row and must be threaded through
  `display_results`, `_present_clicked`, and the preview cache key.
- `normalize_jo_to_je` (`ё`→`е`, `Ё`→`Е`) is applied **only** for translation
  search (`tag='t'`), never for examples.
- The content-search regex (`_search_via_index`, `t`/`ex`) is built from
  `remove_accents(text.strip())` plus, for `t` only, `normalize_jo_to_je`.
  Candidate narrowing still uses `index_text`/FTS/LIKE; the de-accented regex is
  authoritative, so accented or `ё`-spelled queries still match. (Headwords
  differ — see Wildcard / LIKE building.)
- In `MainWindow.on_search`, `_search_normalize` is True only when
  translations-only (translations ON, examples OFF); `_search_in_headwords`
  mirrors the option. These flags steer highlighting (see Highlighting).

### Wildcard / LIKE building

- Headword search narrows via `headword_fts`/`sub_headword_fts` trigram indexes
  when the query's longest alphanumeric span (`_alphanumeric_span`) is ≥3 chars;
  otherwise via a SQL `LIKE` pattern (`?` → `_`, `*` → `%`, wrapped in `%`) over
  the normalized headword columns with `collapse_spaces=True`. Both paths then
  re-filter by the compiled regex ON THE RAW (accented) CANONICAL text
  (`pattern.search(r[11])`) — the regex is authoritative, FTS/LIKE only narrow.
  Row index 11 is `canonical_headword`; `headword` (index 1) stays the exact
  display text.
- The regex is case-sensitive per letter (lowercase `ю` → `[юЮ]` matches both
  cases; uppercase `Ю` matches only `Ю`), so an uppercase query finds only
  uppercase headwords.
- Headword-search and empty-query results sort by a precomputed collation column:
  `collation_key` (`r[9]`) for the standard alphabet, `collation_key_dictionary`
  (`r[10]`) for dictionary order. Each encodes
  `(alphabet_sort_key(sort_headword, sort_order), entry_id_sort_key(entry_link)
  or entry_id_sort_key(hw_xml_id))` via `sort_keys.encode_order_key`, whose byte
  order equals the Python tuple order.
- SQL headword rows carry the exact **display** headword (homonym number intact,
  e.g. `ґале́ра ІІ`); the list renders its canonical form via `result_headword`.
  Only the SORT key is stripped (`sort_headword` removes embedded `<n>` via
  `hw_text_excluding_n`). Distinct `<entry>`s such as `ґен І` and
  `ґен ІІ` stay separate rows; equal keys tie-break by entry ID.
- Empty query returns ALL entries (dictionary + sub_headwords) deduplicated by
  `(id, headword)`, with `!SOURCES` filtered out.
- List/nav headword text is
  `resolve_headword(result_headword(result), keep_acc)`; index 1 remains the
  exact display headword for rendering the entry/editor.

### Collation Rules (`alphabet_sort_key` in `dictionary_app/utils/sort_keys.py`)

`alphabet_sort_key(text, sort_order=SORT_ORDER_STANDARD)` returns
`(ranks, case_flags, accent_positions)`; Python compares ranks first, then case
flags, then accent positions. Two alphabet tables live in `_ALPHABET_TOKENS`:

- `SORT_ORDER_STANDARD` (`'standard'`) — the ordinary Belarusian alphabet
  `абвгґдеёжзійклмнопрстуўфхцчшыьэюя` (`ґ` after `г`, before `д`; `ё` between
  `е` and `ж`). Every letter is its own token, so `дз`/`дж` rank as two letters.
- `SORT_ORDER_DICTIONARY` (`'dictionary'`) — the printed dictionary's order:
  `о, а, э, б, г, ґ, х, д, е, ё, я, дз, дж, з, ж, і, й, к, л, м, н, ф, п, р,`
  `с, ш, т, в, у, ў, ь, ц, ч, ы, ю`. The vowels `о`, `а`, `э` lead, `ґ` follows
  `г`, `х` appears once, `ь` sorts before `ц`, and `дз`/`дж` are SINGLE tokens
  ranked between `я` and `з`.

- **`<sep />` breaks a digraph.** `hw_text_excluding_n(hw, SEP_SORT_SENTINEL)`
  (`SEP_SORT_SENTINEL` = `'\u0000'`, `utils/constants.py`) inserts the sentinel
  where the element sits, and `alphabet_sort_key` skips it, so `д<sep />з` ranks
  as `д` then `з` instead of the `дз` token. The same walker drops `<omit>`
  content, so ordering always uses the canonical form. `_normalized_headword`
  strips the sentinel, so search text and the normalized columns still read `дз`;
  the element renders as an empty span and adds nothing to the display
  `headword`. No `<sep />` exists in the corpus yet.
- Combining accents (U+0300/U+0301) are skipped, so accented and unaccented
  letters compare equally. A combining mark after a vowel records its rank index
  in `accent_positions`, so the unaccented form sorts first.
- Apostrophes (`'`, `’`, `ʼ`) are skipped entirely: `Юр'е` collates as `Юре`.
- Word breaks rank BELOW all letters (`-` = 0, space = 1; letters start at rank
  2), so a multi-word entry groups right after its single headword; space ranks
  after hyphen.
- Punctuation (any Unicode `P*` character, including `!`, `?`, `.`, `,`, `(`, `)`,
  `[`, `]`) ranks with hyphen at 0, so `ціха` < `ціха!` < `ціхамірна`.
  Apostrophes are skipped entirely (see above).
- Preview sort keys are compared **headword by headword**, not as one
  concatenated string: `headword_sequence_sort_key` splits the stored `|`-joined
  sort key and returns a tuple of `alphabet_sort_key` results. A completed first
  headword beats a longer word with the same prefix (`ці` < `ці|чы` <
  `ці што`), and only when the first headwords tie are the second, third, … keys
  compared. Among equal prefixes, shorter words come first.
- Case is NOT in the letter rank: uppercase letters only decide ties AFTER
  character ranks, so `юр` sorts before `Юр` (and `юрка` before `Юрка`).
- Other non-alphabet characters (digits, symbols) fall back to
  `len(alphabet) + ord(ch)`, sorting after letters with stable relative order.
- Both orders are precomputed at build time into DB columns (see Database
  Schema): `collation_key` for standard, `collation_key_dictionary` for
  dictionary order. `SearchEngine.search(..., sort_order=…)` picks the matching
  column in `_sorted` (row index 9 or 10), so switching order is a column
  choice, never a Python re-sort. `MainWindow._show_previews` builds its groups
  with the same `sort_order` for `alphabet_sort_key`.
- The active order is chosen at runtime — dictionary: Settings → alphabet
  section; markup: the 🔠 dropdown — and both apps re-run the current query when
  it changes (see Settings Button / `markup_app/AGENTS.md` → Toolbar Buttons).
- XML files keep print order.

### Entry Formatting

- `format/format_entry.py`'s `process_element` is recursive: children go through
  `LinkHandler` for linkable tags (`src`, `st`, `see`), other tags are
  CSS-class-wrapped.
- Each child's CSS class is applied by the **parent iteration** (not
  self-formatting) — no double-wrapping.
- `<src>` links get `font-style: normal`; `<st>` links inherit italic.
- **`<src>`-embedded-`<i>` rule:** `<src>` itself always uses the single
  `src` wrapper (normal style); an `<i>` child is rendered as its own
  `<span class="i">` (italic) and its nested children — including `<see>` —
  render normally, so a link inside `<i>` stays visible and clickable. Text
  outside the `<i>` keeps normal source formatting.
- **`excl` inside `<src>`:** the text of any `<src>` descendant carrying
  `excl` stays visible but is replaced by placeholder characters when source
  abbreviations are matched (`_source_match_text`), so it can never become a
  source link. Placeholders keep the same length, so abbreviation positions
  still map onto the rendered HTML. Nested `src`/`st` children are masked the
  same way, so a `<src>` inside an `<st>` keeps its own plain (non-italic)
  `source-link` instead of being re-linked as an italic `st-link` by the
  parent.
- `LinkHandler.create_link` resolves source abbreviations via `SourceMapper`.
- `format_entry(xml_string, is_sources=False)` caches HTML in an LRU
  (`_format_cache`, `_FORMAT_CACHE_MAX_SIZE = 512`, keyed by the XML string).
  `FormatContext` is **cleared after every render** — write-only for the caller.
- **`<d>`-after-`<br>` indent:** a `<d>` whose previous sibling is `<br>` with
  only whitespace in its tail is prefixed with `_SUBENTRY_INDENT` — a
  `<span class="subentry-indent">` containing the same `ENTRY_BULLET` (`•`) that
  starts entries, with `color: transparent` in `ENTRY_STYLESHEET`. A transparent
  bullet gives the indent exactly the width of the entry bullet without painting
  a second glyph. Applies wherever `format_entry` paints: the dictionary
  entry view and the markup app's Author/UI tab. A `<d>` not preceded by
  `<br>`, or one preceded by visible text, is not indented.
- **`<hw>` separator absorption (preserve):** a `<hw>` tail starting with `,`,
  `:`, `;`, `.` or `…` moves that one separator **inside** the headword span
  (bold and clickable), or two when they are duplicated (e.g. `,,`). Only the
  first character of the tail is checked; the anchor ID was computed before
  absorption, so it stays based on the word alone. The corpus has 23 `</hw>.`
  tails, all in non-italic contexts; the absorbed dot also takes `.hw`'s
  `font-style: normal`. The single `</hw>…` tail (Cz `вычвара́ць`) absorbs the
  ellipsis the same way, so it renders bold with the headword.
- **`<hw>` trailing dash (preserve):** a leading `—`/`–` in a `<hw>` tail
  stays outside the bold headword span, so it renders at normal weight by CSS
  inheritance; no wrapper span is emitted. Punctuation after the dash (e.g.
  `—, text`) is left untouched. A `<hw>` placed inside a bold container would
  make the tail inherit bold; no such case exists in the corpus, so this is not
  handled speculatively.
- **Paren rule (symmetric, same `process_element` logic):** any literal `(` / `)`
  inside `g`, `ex`, `i`, `st`, `see`, `hw`, `omit` or `lang` is auto-wrapped in
  `<span class="p">`, so parens stay non-italic even without `<p>` markup. `<hw>`
  is already non-italic by CSS; `lang` has no class of its own and inherits the
  surrounding style, so the wrap matters when it sits inside an italic parent.
  `<p>` in data still works and is redundant. `<src>` (already normal) is exempt.
- **Embedded-`<p>`-in-`<st>` rule:** a `<p>` child inside `<st>`/`<src>`/`<see>`
  is preserved as `<span class="p">…</span>` in the inner-content loop (NOT
  flattened), so `<st><p>презр.</p></st>` renders plain inside the italic `<st>`.
- **Square-bracket bold rule (preserve):** a literal `[`…`]` pair whose inner
  content contains **only** `<hw>` and/or `<src>`/`<st>` (at least one `<hw>`) is
  auto-wrapped in `<b>`. Detection (`_find_bracket_bold`) scans the element text
  and each child's tail and requires the brackets to be sibling text directly
  around the qualifying tags; other bracket uses are untouched.
- `_sense_matches_headword` / sense targeting: a `<sense>` counts only if its `n`
  attribute matches a target sense (digit for numeric, string otherwise).
  `<sense>` has NO `hw` attribute — sense→headword binding is only via the
  enclosing `<d>` bucket (`_d_variants`, i.e. `d_hw_variants`).
- Context (`FormatContext`) is module-level state set via
  `set_target_subheadword` / `set_target_senses` / `clear_target`;
  `process_element` reads it to prepend `👉` and wrap targeted senses/headwords in
  anchor spans. It is **cleared after every render** — never read it back to
  learn what was applied (see Navigation History).
- **Anchor IDs for a scoped target are entry-local:** a `<hw>` gets its `id`
  attribute when present, else `remove_accents(text)`. No entry-ID prefix, because
  the anchor is looked up only inside the already-resolved entry. Sense anchors
  use `SENSE_ANCHOR_PREFIX` (`sense_`).
- **Glyphs and schemes (single source):** `dictionary_app/utils/constants.py`
  defines every emoji/scheme — `ARROW_MARKER` (`👉`), `CROSS_MARKER` (`❌`),
  `BACK_ARROW` (`⬅️`), `FORWARD_ARROW` (`➡️`), `CHECK_MARK` (`✅`),
  `CHECK_BLANK` (`⬜`), `RADIO_ON` (`🟢`), `RADIO_OFF` (`⚪`), `GEAR_MARKER`
  (`⚙️`), `MAGNIFIER_MARKER` (`🔍`), `BOOKS_MARKER` (`📚`), `ALPHABET_MARKER`
  (`🔠`),
  `COLLAPSED_TRIANGLE_GLYPH`/`EXPANDED_TRIANGLE_GLYPH` (`▶`/`▼`) plus their
  `COLLAPSED_TRIANGLE_ENTITY`/`EXPANDED_TRIANGLE_ENTITY` HTML forms,
  `SENSE_ANCHOR_PREFIX`, and `SCHEME_WORD/SOURCE/PREVIEW/WORD_ATTR/TOGGLE_SECTION`.
  Import the constant; never re-type a glyph/scheme. The arrow is used in the
  entry view (`headword-arrow`/`sense-arrow`) and injected by
  `render_sources.build_filtered_html` (which receives only the target anchor id);
  the navigation bar uses `BACK_ARROW`/`FORWARD_ARROW`; the sources-search
  close uses `CROSS_MARKER`. Markup-only glyphs live in
  `markup_app/utils/constants.py`.
- **Tag attributes (single source):** `dictionary_app/utils/xml_schema.py` holds
  `ATTRIBUTES` (tag → ordered `(name, kind)`, `kind` = `TEXT`/`BOOL`), the
  `ATTR_*` constants. Every attribute read imports from here; the markup
  completion prompt reads the same registry. `sources.xml` (`section/@id`) is a
  separate document shape and intentionally NOT in this registry.
- **Arrow-suppression for homonyms:** whether the opened headword is the *main*
  one MUST compare against the canonical `<hw>` text via
  `SearchEngine.get_main_headword` (`canonical_text(...)`), NEVER `hw.text` —
  `hw.text` drops an embedded `<n>` numeral ("ґен " + "І") and makes a homonym
  look like a sub-headword. Applies in ALL paths: entry-list click
  (`search_results_list.py`), see/word/nav links (`open_entry_by_headword`), and
  preview links. Sub-headword targets legitimately still get the arrow. A
  word/see link opening an entry whose target IS the main `<hw>` shows NO 👉. The
  comparison main keeps `excl` variants but drops `<omit>` content, matching the
  canonical target text. Exception: when another NON-`excl` `<hw>` in the SAME
  entry has that canonical text under the same `keep-acc` comparison as
  `is_target_headword` (exact if the candidate has `keep-acc`; different accent
  placement under `keep-acc` is NOT identical), targeting the main headword
  applies the target and `👉` appears on BOTH copies.
  `SearchEngine.get_duplicate_main_headword` detects it from the cached parsed
  entry and returns the main's exact canonical text for the target.
- **Italics rule:** `.g`/`.ex`/`.i` are italic, but a nested `<hw>` inside a gloss
  (e.g. `один <hw>ґалёш</hw>`) and any inserted 👉 stay **non-italic** —
  `font-style: normal` on `.hw`, `.headword-arrow`, `.sense-arrow` in
  `dictionary_app/theme/styles.py`. An `<st>` embedded in a `<hw>` (possibly
  inside `<omit>`) keeps its own formatting: `.hw .st` / `.hw .st-link` are
  `font-style: italic; font-weight: normal`, so the style marker stays italic
  instead of inheriting the headword's bold.

### Source Mapping (`SourceMapper`)

- Singleton (`__new__`, exported as `source_mapper`), loads
  `dictionary_app/data/source_mappings.json`, builds `_variant_to_abbr`. Every
  mapping currently lists exactly ONE (default) variant — keep new mappings
  single-variant.
- **Space-prefix rule (preserve):** six abbreviations (`акр.`, `п.`, `пав.`,
  `р.`, `с.`, `вол.`) are in `_space_prefixed_only` and match only when preceded
  by a space or at position 0. Do NOT remove or generalize this whitelist.
- `get_abbreviation(text)`: exact match first, then longest-variant-first.
- `extract_abbreviations(text)`: compiled combined regex returning `(abbr,
  variant)` pairs; same space-prefix check. Single-letter variants (currently only
  `С`) also require word boundaries, so `С` links standalone (`<src>С</src>`,
  `С.`) but not inside `Старадуб`/`Старина`.

### Window Layout (`MainWindow.setup_ui`)

- Vertical main layout: top row (search box [stretch 1] + insert-ґ button +
  sources button + settings button); bottom row (results list + splitter).
- Bottom row is a `QHBoxLayout` (not a splitter): results list at stretch 0
  (fixed `RESULTS_MIN_WIDTH`) + `bottom_splitter` at stretch 1.
- `bottom_splitter` (Horizontal) holds entry viewer (`SPLITTER_ENTRY_INITIAL`) +
  sources viewer (`SPLITTER_SOURCES_INITIAL`); both panes non-collapsible.
- Window default `WINDOW_DEFAULT_WIDTH` × `WINDOW_DEFAULT_HEIGHT`; minimum width
  is computed from visible panel minimums.
- `_update_min_width()` recalculates on every show/hide of the results list or
  sources panel.
- Global stylesheet: `GLOBAL_STYLE`; the results list uses `RESULTS_LIST_STYLE`
  (both in `dictionary_app/theme/styles.py`).

### Entry Viewer (`EntryViewer`)

- `DictTextBrowser` (QTextBrowser subclass) sits in a `QGridLayout` row below the
  horizontal `NavigationBar` (see Navigation Bar). An empty rail widget is
  overlaid on the viewer's top-right in column 1, and the viewer reserves
  `NAV_RAIL_WIDTH` as a constant right viewport margin (`setViewportMargins`) so
  that strip stays empty.
- Read-only, no external links (`setOpenExternalLinks(False)`), `ClickFocus`.
- `DictTextBrowser` calls `setOpenLinks(False)` and installs its focus-frame
  style through `install_no_blue_focus_style(self)`
  (`dictionary_app/widgets/dict_text_browser.py`), which constructs
  `NoBlueFocusFrameStyle()` with NO base and parents it to the widget. The markup
  editor's Text and Author edits use the same helper. `QWidget::setStyle` takes no
  ownership and `QProxyStyle` takes ownership of a base style, so never pass a
  live style (`self.style()`, `app.style()`) — that hands the application style
  to the proxy. Link navigation
  is handled ONLY by `anchorClicked` handlers. QTextBrowser's built-in
  `setSource` is non-virtual, so a Python `setSource` override cannot stop a
  click: without `setOpenLinks(False)` a custom-scheme click tries to load the
  URL, fails, and CLEARS the document. Keep the override for direct Python calls
  (`word:`, `source:`, `preview:`, checked against `SCHEME_*`).
- **`setHtml` builds a detached document:** `QTextDocument` →
  `setDefaultStyleSheet(ENTRY_STYLESHEET)` → `setHtml` → `justify_document`
  (block-level `Qt.AlignJustify`; CSS `text-align: justify` is ignored by this
  Qt build) → `DOCUMENT_MARGIN` left and `right_margin` on the root frame
  (`right_margin` defaults to `DOCUMENT_MARGIN`; icon-strip callers pass
  `ICON_TEXT_MARGIN`) → `setDocument`; the replaced document is
  `deleteLater()`-ed. Margins are fixed before the widget lays the document out,
  so the widget does one layout at the final width instead of `QTextEdit.setHtml`
  plus a margin-triggered relayout (~22 → ~18 ms on the largest entry). The
  editor does not own a parentless document, so `_document` keeps the current one
  alive and the explicit delete frees the previous one.
- `stored_html` holds the last displayed HTML for refresh/restore.
- `ScrollState` handles anchor scroll, resize re-scroll, and cached state restore
  (see Scroll State).
- `display_entry(result, formatter)` formats `result[2]` (the entry XML) and
  stores the HTML.
- **Repeat clicks skip the document re-parse (`_show_html`):** every entry and
  preview render goes through `_show_html`, which always updates `stored_html`
  but calls `setHtml` only when the HTML differs from what the viewer currently
  shows (`_shown_html`) or the pane has a text selection. Clicking the same
  result row therefore costs a format-cache hit plus the anchor scroll instead
  of a document parse/relayout; a changed target or highlight produces
  different HTML and re-renders normally. `_shown_html` is reset by `clear()`
  and re-synced by `refresh()`.

### Navigation Bar (`NavigationBar`)

- A horizontal bar above the entry viewer, taking its own `QGridLayout` row
  (`BAR_HEIGHT` 30), so showing or hiding it moves the entry text — the
  pre-rail behaviour.
- Back/Forward are flat labelled buttons (`_nav_button`,
  `NAV_BUTTON_WIDTH` 95, `FLAT_BUTTON_STYLE`): glyph + text through
  `set_emoji_prefixed_text` (`⬅️` `strings.nav.back`, `➡️`
  `strings.nav.forward`), so the emoji stays in its own emoji-font span and
  never shapes under Cambria (see Startup Latency). The text is centred in a
  child `QLabel` that is transparent for mouse events.
- `back_spacer` (fixed `NAV_BUTTON_WIDTH`, hidden while Back is visible) keeps
  Forward in place when Back is hidden; `button_spacer`
  (`NAV_SPACER_MIN_WIDTH`…`NAV_SPACER_MAX_WIDTH`, 5…15) absorbs the remaining
  width before Forward.
- A close `IconButton` (`CROSS_MARKER`, `BUTTON_SIZE`) hides the bar
  (`clicked → hide`); `MainWindow` also connects it to `_dismiss_highlight`
  (see Highlighting).
- **Hidden without history:** the bar is hidden while `navigation_stack` has
  ≤1 entry, including startup. `push()` shows it once real history exists and
  `clear()` hides it again.
- `update_buttons()` shows Back only when `current_index > 0` (swapping in
  `back_spacer`) and shows Forward only when
  `current_index < len(navigation_stack) - 1`.
- **Empty rail:** the viewer still reserves `NAV_RAIL_WIDTH`
  (`BUTTON_SIZE.width() × 2`, `dictionary_app/theme/layout_constants.py`) as a
  constant right viewport margin (`setViewportMargins`) and renders with
  `right_margin=ICON_TEXT_MARGIN`; an empty `rail` widget is overlaid on the
  viewer's top-right (`Qt.AlignTop | Qt.AlignRight`). `_update_rail_inset`
  (on the viewer's `verticalScrollBar().rangeChanged`) sets the overlay
  column's minimum width to `overlay_right_inset(container, viewer)`, so the
  reserved strip clears the scrollbar when present and sits flush right
  otherwise. The strip stays reserved whether or not the bar is visible.
- Stack entries carry `{headword, sense_parts, entry_row_id, target}`; `push()`
  truncates forward history on a new push — see Navigation History.
- `_PREVIEW_SENTINEL` (`'__preview__'`, module constant in
  `dictionary_app/main_window.py`) is used as a headword — intercepted in
  `open_entry_by_headword` to restore the preview.

### Results List (`SearchResultsList`)

- `QListView` + `ResultsListModel` (a `QAbstractListModel`) renders only visible
  rows. The model stores `(accent-resolved canonical identity, canonical
  headword)` pairs and exposes `DisplayRole` and `ROLE_HEADWORD` (both canonical).
- Fixed width `RESULTS_MIN_WIDTH`, horizontal scrollbar always off, no focus
  policy — keyboard nav goes through `SearchBox` signals via
  `navigate_rows`/`select_row`.
- `ElidingDelegate` (shared with the markup app) elides in `initStyleOption` when
  text exceeds `viewport().width() - RESULTS_ITEM_PADDING` (`Qt.ElideRight`);
  `helpEvent` tests at HOVER time and calls `QToolTip.showText` directly (no
  `ToolTipRole`). Keep the strict `>` comparison.
- **Tooltip show/hide (preserve):** `helpEvent` passes `view.viewport()` and
  `option.rect` (viewport coordinates) to `QToolTip.showText`, so Qt hides the tip
  as soon as the cursor leaves the row (rect-bound tips have no fall-asleep
  delay). A row whose text is NOT elided calls `QToolTip.hideText()` and accepts
  the event, so moving onto a short row never leaves the neighbour's tip visible.
  The wake-up delay is the app-wide `TOOLTIP_WAKE_UP_DELAY` (see Tooltip Timing).
- Tooltip = the row's `DisplayRole` (accent-RESOLVED headword).
- Font: single-family `'Cambria'` (`FONT_STACK`), 12pt bold (via `GLOBAL_STYLE`,
  which also covers `QListView`) — see Startup Latency.
- Item CSS in `RESULTS_LIST_STYLE` (`QListView::item`): 3px left border
  transparent idle / grey hover / blue selected; white → hover → selected
  background; text always black.
- `display_results(results)` calls `collapse_with_identities` once (collapsed
  rows + accent-resolved identities in the same pass), stores
  `current_results`, clears selection and the entry viewer, builds
  `_by_headword`/`_by_identity`/`_by_id` from those identities, reuses them for
  the model display rows, and selects row 0. Never re-resolve a row in a second
  loop.
- `on_clicked(index, formatter, display_entry, scroll_to_anchor)` indexes
  **positionally** into `current_results[index.row()]` (bounds-guarded). It
  materializes the lazy row (`materialize_result`), takes the clicked canonical
  headword via `result_headword`, computes `<hw>` equality via
  `get_main_headword` (does NOT skip `excl`), sets `set_target_subheadword` when
  it differs from the main headword, then `display_entry` + scroll, and finally
  calls `navigation_bar.clear()` **before** returning the applied target (keep
  that order).
- `find_by_headword` / `find_by_identity` / `find_by_id` serve navigation.

### Tooltip Timing (`dictionary_app/widgets/tooltip_timing.py`)

- Both launchers call `configure_tooltips(app)` right after constructing
  `QApplication`, before any window exists. It installs ONE app-level
  `TooltipDelayStyle` (`QProxyStyle`) returning the shared
  `TOOLTIP_WAKE_UP_DELAY` (`dictionary_app/theme/layout_constants.py`, 150 ms vs
  Qt's 700 ms default) for `SH_ToolTip_WakeUpDelay`, plus ONE app-level
  `TooltipShowFilter`. Construct the style with NO base (it proxies the current
  application style) and parent it to the app; never pass `app.style()` — the
  proxy would take ownership of the application style.
- `TooltipShowFilter` intercepts every widget `QEvent.ToolTip` whose
  `toolTip()` is non-empty and re-shows it with `QToolTip.showText(globalPos,
  text, widget, widget.rect())`. Binding the tip to the widget rect makes Qt hide
  it the moment the cursor leaves, whereas `QToolTip.hideText()` alone only fades
  after ~300 ms. Widgets that draw their own tip (elided rows, `🔗` markers) keep
  their handlers and simply pass a rect to `showText`.
- One place covers every `setToolTip` widget (menu/icon/overlay buttons, search
  box); no per-widget style proxies. `configure_tooltips` keeps the style and
  filter in a module-level list — PySide deletes unreferenced style/filter
  objects. Call it before applying `GLOBAL_STYLE` (a stylesheet does not replace
  the proxy style).

### Search Box (`SearchBox`)

- `QLineEdit` subclass, fixed height `SEARCH_BOX_HEIGHT`.
- Signals: `navigate_up` (Up), `navigate_down` (Down), `activate`
  (Enter/Return).
- Style: white bg, 1px `COLOR_BORDER_DEFAULT`, `BORDER_RADIUS_SMALL`, thin
  padding.

### Settings Button (`SettingsButton`)

- Emoji gear (`GEAR_MARKER`), `BUTTON_SIZE`, subclass of `MenuButton` (shared
  size/cursor/`class="menu-button"`/style), opens `QMenu` on click.
- Menu: heading → separator → `_belarusian_radio` "Belarusian" (with
  sub-options) → `_russian_radio` "Russian" → separator → alphabet heading →
  separator → `_standard_radio` → `_dictionary_radio`.
- Built from the shared `CheckOption` / `RadioOption`
  (`dictionary_app/widgets/menu_options.py`); radios use `RADIO_ON`/`RADIO_OFF`,
  sub-options use `CHECK_MARK`/`CHECK_BLANK`, indented with
  `MENU_INDENT_MARGINS`, inserted BEFORE the russian radio (`_add_scope_option`
  + `_all_scope_actions`).
- Sub-options (Belarusian): at least one stays checked — `_sync_sub_options`
  disables the only-checked one (`CheckOption.set_active` applies
  `COLOR_DISABLED_FG`).
- **Alphabet section:** heading built with `_add_heading(ALPHABET_MARKER,
  strings.app_buttons.settings.menu.alphabet_order.title)`; two radios
  labelled `menu.alphabet_order.standard` / `menu.alphabet_order.dictionary`.
  Search modes live under `settings.menu.search` (`belarusian.label` /
  `belarusian.headwords` / `belarusian.examples`, `russian.label`).
  `get_sort_order()` returns the matching `SORT_ORDER_STANDARD` /
  `SORT_ORDER_DICTIONARY`; `_on_alphabet_toggled` clears the other radio and
  emits `sort_order_changed`, which `MainWindow._on_sort_order_changed` turns
  into a re-run of the current query (see Collation Rules).
- **Option clicks keep the menu open (preserve):** `ToggleOption` (base of
  `CheckOption`/`RadioOption`) accepts the mouse **release** as well as the
  press. An ignored release propagates to `QMenu`, which can activate the
  `QWidgetAction` and hide the menu; accepting it keeps the dropdown open until
  the settings button, Esc, or a click outside the menu.
- `_headwords_option()` / `_examples_option()` return the sub-options;
  `_update_sub_visibility` hides them while the russian radio is active.
- `get_option_states()` returns the three-option dict (see Search Modes).

### Insert Letter G Button (`InsertLetterGButton`)

- Momentary `QPushButton` labelled `ґ` (exported as `INSERT_LETTER_G`),
  subclassing `MenuButton` so the letter renders at the shared 12pt size.
- `setFocusPolicy(Qt.NoFocus)` so a click never steals the cursor from a search
  bar — this enables insert-at-cursor.
- Sits between the search box and sources button. `_insert_letter_g` inserts at
  the cursor of whichever `SearchBox` has focus (`QApplication.focusWidget()` —
  main bar or sources search line); if none, it focuses the main search box first.

### Sources Panel (`SourcesPanel`)

- `DictTextBrowser` (read-only) + search `QLineEdit` + magnifier `IconButton`
  (`MAGNIFIER_MARKER`) + close `IconButton` (`CROSS_MARKER`) in a VBox;
  `get_widget()` returns the container.
- **Scrollbar-aware floating magnifier (preserve):** the magnifier overlays the
  viewer top-right in a 2-column `QGridLayout` (viewer spans both; column 1 is a
  spacer). `_update_floating_button_inset` sets column 1's minimum width to
  `overlay_right_inset(...)` on every `rangeChanged`, so the button clears the
  scrollbar when present and sits flush right otherwise. It also recomputes when
  the panel is shown and when the search bar opens or closes (the magnifier is
  swapped for the close button), because those swaps change the viewer width and
  scrollbar without a `rangeChanged`. The viewer keeps a
  constant right viewport margin of `BUTTON_SIZE.width()`, so sections end at the
  reserved icon strip instead of scrolling underneath the fixed button, and its
  document right margin toward that strip is `ICON_TEXT_MARGIN` (0). Text then
  stops exactly at the strip edge, leaving the icon the same visible allowance
  on its top, right, and left (its own centered button padding).
- Toggle button (`SourcesButton`): `BOOKS_MARKER`, `MenuButton` subclass.
- Loaded from `dictionary_app/data/sources.xml`; HTML from
  `format/render_sources.build_filtered_html`. The shared `DictTextBrowser.setHtml`
  justifies the rendered sections.
- **Lazy load (preserve):** `sources.xml` is parsed only on first use via
  `_ensure_loaded()` (called from `_rebuild_content`, `scroll_to_source`,
  `_on_search`, `toggle`), so window startup never pays for it. It ONLY parses;
  `_build_content()` renders on demand, so the first open pays one
  `build_filtered_html`, not two. `content` / `original_content` are `None` until
  a build happens.
- Search filters sections by text; no match renders
  `strings.sources_panel.no_results.message`.
- **Parse-once rendering:** in search mode `build_filtered_html` parses each
  `<section>` once while collecting matches and passes those parsed groups to
  `_render_section`; with no search it parses lazily in the render pass. Never
  parse a section twice. `section_matches` remains the standalone predicate used
  by `SourcesPanel`'s auto-expand pass and shares the same `_parse_section`
  result shape.
- `sources.xml` with no `<entry>` children → content `'<body></body>'` (no
  message string).
- Visibility tracked in `sources_visible`, toggled by the button.
- **Collapse/search state machine (preserve):** `_collapsed_sections` (set)
  tracks collapsed `<section>` ids. Search **auto-expands** matching collapsed
  sections; clearing the search restores the pre-search state. Hiding resets all
  collapsed state and the anchor.
- Section toggle links use `SCHEME_TOGGLE_SECTION`
  (`toggle-section:{id}`), rendered with
  `COLLAPSED_TRIANGLE_ENTITY`/`EXPANDED_TRIANGLE_ENTITY`; `ARROW_MARKER` is
  injected at the start of the anchor span whose id was passed as
  `marker_anchor`, wrapped in `<span class="doc-arrow">` (emoji-family pin, see
  Startup Latency).
- `scroll_to_source(abbr, was_visible=None)`: strips trailing `:`/`.` for anchor
  lookup, auto-expands collapsed sections containing the target, calls
  `QApplication.processEvents()` before scrolling on the rebuild path, then
  restores the focused widget and scroll position.
- **Repeat-anchor fast path (preserve):** when the panel is already visible and
  neither search nor section expansion changed the HTML, `scroll_to_source` does
  NOT rebuild: `_move_marker` removes the old `👉` and inserts it at the target
  anchor with `QTextCursor` (one edit block), then the view scrolls. Re-clicking
  the SAME anchor skips the document edit entirely. `content` is marked stale
  instead of being rebuilt eagerly; `toggle` and the search-clearing path rebuild
  it once on the next render. It rebuilds (one `setHtml`, wrapped in
  `setUpdatesEnabled(False/True)`) only when the panel was hidden, search was
  open, a collapsed section expanded, or the marker/anchor lookup fails. The fast
  path must stay identical to a fresh render in plain text, marker format, and
  anchor scroll. It must NOT call `QApplication.processEvents()`: the scroll has
  to be applied before the next paint, otherwise the old anchor paints first
  (the blink).
- **Qt anchor quirk (preserve):** `scrollToAnchor` only resolves a fragment whose
  `QTextCharFormat` has BOTH `isAnchor()` and matching `anchorNames()`; names
  alone scroll to 0. Marker insertion therefore clones the target anchor's first
  character format, calls `setAnchor(True)`, and pins the emoji family on the
  inserted glyph (`setFontFamilies`, never `setFontFamily` — it crashes this
  PySide build); `_restore_anchor` does the same for the previous anchor.
- `show_panel()` / `SourcesToggle.reveal(...)`: show and resize the panel WITHOUT
  rendering. `MainWindow.open_source` reveals first, then runs the single
  `scroll_to_source` render, and calls `entry_viewer.refresh()` only when the
  panel was hidden.
- `SourcesToggle` resizes the splitter (half entry / half sources) on show; on
  hide it combines entry+sources width back.

### Scroll State (`ScrollState`)

- `scroll_to_anchor(anchor)`: `viewer.scrollToAnchor(anchor)` + records
  `last_anchor`.
- `handle_resize()`: re-scrolls to `last_anchor` if set (no debounce timers).
- `cache_scroll()`: saves only the scrollbar value (an integer).
- `restore_content(html)`: sets HTML with the `right_margin` the instance was
  constructed with (`ICON_TEXT_MARGIN` for the entry viewer, `DOCUMENT_MARGIN`
  by default) and restores the saved scroll value.
- `clear_cache()`: clears the scroll value and `last_anchor`.
- `last_anchor` is set to `None` after every `display_entry` and `clear_cache`.

### Scrollbar Geometry (`dictionary_app/utils/measure_scrollbars.py`)

- `scrollbar_extent(scroll_area)`: vertical scrollbar thickness via
  `verticalScrollBar().sizeHint().width()` (do NOT use
  `style().pixelMetric(PM_ScrollBarExtent)` — it crashes on stylesheet-proxied
  text edits).
- `vertical_scrollbar_shown(scroll_area)`: predicts via
  `verticalScrollBar().maximum() > 0`, never `isVisible()` (which lags the layout
  step emitting `rangeChanged`).
- `overlay_right_inset(container, scroll_area)`: right inset for a top-right
  overlay (entry-viewer rail, sources magnifier, markup editor icon strip) =
  `container.width() - scroll_area.mapTo(container, ...).x() +
  scroll_area.frameWidth() + scrollbar_extent(scroll_area)`; `0` when hidden.
  Covers any frame/pane between container and scroll area (e.g. the markup tab
  pane), so the overlay's right edge meets the scrollbar's left edge.
### Link Routing (`on_link_clicked` + `open_entry_by_headword`)

- Schemes (`dictionary_app/utils/constants.py`): `word:`, `wordattr:`,
  `source:`, `preview:`. Routed through `LinkHandler.process_url` /
  `on_link_clicked` (see Entry Viewer for `setSource` blocking). `process_url`
  returns `(link_type, target, sense_parts, target_hw)`, with `target_hw` only for
  entry-scoped `word:E|H`/`wordattr:E|H`. `wordattr:` is the accent-preserving
  sibling of `word:` (same `E|H` shape), produced by `<see>` with `entry`/`hw`
  and parsed with `keep_accents=True` → `link_type == 'word-attr'`.
- **Word-URL forms:** `word:H` (whole entry; H = entry XML ID or headword text),
  `word:E|TEXT` / `word:E|H` (scoped: open entry E, then target TEXT/H *within
  that entry only*), `word:H n, m` (sense parts). **There is no `E#H` form** — do
  not reintroduce the `#`-fragment scheme.
- **`word:` links with `|` are built as raw `|`, but Qt percent-encodes it to
  `%7C` in the delivered `QUrl`.** `process_url` MUST `unquote()` before
  splitting on `|`, otherwise the target arrives as `E%7CH` and lookup fails.
- **`<see>` target forms:**
  - `<see>TEXT</see>` → `word:TEXT`
  - `<see hw="H">TEXT</see>` → `wordattr:H` (bare whole-entry; text is the label); trailing sense parts in `TEXT` are preserved in the target
  - `<see entry="E">TEXT</see>` → `wordattr:E|TEXT`
  - `<see entry="E" hw="H">TEXT</see>` → `wordattr:E|H`; trailing sense parts in `TEXT` are preserved in the target
  - The `TEXT` used for the target is `canonical_text(see)` (any `<omit>` content
    dropped); the rendered label stays the exact text. Attribute values are
    already canonical plain text (they cannot contain tags). A `<see>` embedding
    `<b>` keeps the bold label and emits `wordattr:` with the accent-preserving
    canonical text, so `<see><b>ацярушы́ць</b></see>` resolves to the sub-headword
    `<hw>ацярушы́ць</hw>` instead of the owning entry's main headword; trailing
    sense parts stay on the target.
- **Accent preservation on attribute sees:** `entry`/`hw` targets are emitted via
  `LinkHandler.create_word_attr_link` under `wordattr:` and parsed with
  `keep_accents=True`. `on_link_clicked` routes them to
  `open_entry_by_headword(..., from_attr=True)`, which sets
  `headword_exact = from_attr and remove_accents(headword) != headword`; an
  accented target matches accent-PRESERVINGLY (`get_entry_by_headword(exact_headword=True)`
  → `_get_exact_headword`), while a text-only `word:` see stays
  accent-insensitive.
- **`<see>` text resolution (`get_entry_by_headword`) is EXACT — case- and
  space-preserving:** SQL equality on `normalized_headword`/
  `normalized_plain_headword` (spaces preserved) across BOTH tables, then exact
  `remove_accents(canonical_headword) == remove_accents(target)` (the canonical
  column, so `<omit>` content never participates); the first candidate
  matching with the SAME case wins (a case-distinct `Юр` vs `юр` is never
  conflated). `collapse_spaces=True` appears only in the search-box LIKE
  narrowing (`_like_pattern`); the final regex filter uses `\s+`. The click path
  never applies `normalize_jo_to_je`. `remove_accents` never touches `ў`
  (U+045E), so `<see>ў</see>` ↔ `<hw>ў</hw>` resolves in precomposed form.
- **Text sees matching a sub-headword resolve to the OWNING entry:** the packed
  row returned for a `sub_headwords` hit carries the parent entry's display
  headword, but the final exact filter compares that hit's own
  `sub_headwords.canonical_headword`, never the parent canonical text. So
  `<see>даціраць 1, 2</see>` opens the `це́рці` entry with senses `[1, 2]`;
  collapsing the two canonical columns here makes such sub-headword links
  resolve to an empty page.
- **Scoped target resolution is entry-local:** `get_entry_sub_headword(entry_row_id,
  target)` looks only inside the resolved entry's own sub-headwords, so a homonym
  elsewhere can never be picked up. It matches `<hw id>` exactly first, then
  de-accented **canonical** sub-headword text **CASE-EXACTLY**; an **ambiguous text match
  (more than one)** returns `(None, None)` and the author must use the explicit
  `hw` attribute. A scope matching nothing or ambiguously is a MISS, not a
  fallback to the whole entry (see the empty-page rule below).
- **`<see>` with a homonym `<n>`**: the target is built from the whole `<see>`
  content (`canonical_text`, including an embedded `<n>`), so
  `<see>грыжа <n>ІІ</n>, 1, 2</see>` renders `грыжа ІІ, 1, 2` as a `word:` link to
  `грыжа ІІ` with senses `[1, 2]`. `LinkHandler.parse_link_text` is token-based:
  it detaches a *trailing* sense list (digit or single-letter tokens) from the
  word; a trailing Roman numeral (Cyrillic `І`/`і`, Latin `I`/`i`, `V`, `X`) stays
  on the word as the homonym marker. `get_entry_by_headword`'s final exact filter
  compares accent-stripped *canonical* headwords (the normalized columns only
  narrow), so `<omit>` content never participates; homonym numerals stay in the
  canonical text.
- **Preview links** (`preview:{entry_id}|{anchor}`): URL-decode the anchor if it
  contains `%`; look up via `find_by_id` on current results first, else
  `get_entry_by_id`. Set `_highlight_entry = True`, save `_last_preview_html`,
  and push the canonical headword (`result_headword`) with `_PREVIEW_SENTINEL`
  as the older entry.
- **`_PREVIEW_SENTINEL`**: `open_entry_by_headword` intercepts it and calls
  `_restore_preview()` (restores `_last_preview_html`, clears display state and
  the navigation history). Preserve the sentinel and always set
  `_highlight_entry = True` when following a preview link. The nav clear is
  INTENDED: previews terminate the entry-history chain.
- `open_entry_by_headword(headword, sense_parts=None, target_hw=None,
  from_navigation=False, from_word_link=False, from_attr=False,
  entry_row_id=None, target_subheadword=None)`:
  - `_PREVIEW_SENTINEL` → restore preview and return.
  - Resolves the entry: by `entry_row_id`, else by headword (current results by
    exact headword, then accent-resolved identity, then the DB, then
    `get_entry_by_xml_id` for `from_word_link`). Materializes the row and parses
    via `get_parsed_entry` (shared with `get_main_headword`).
  - **Resolves the entry FIRST, then the target inside it** when `target_hw` is
    set: `get_entry_sub_headword(resolved_entry_row_id, target_hw)` supplies the
    highlight word and local anchor. Never resolve against the whole corpus.
  - **Empty page when the scoped target is missing:** if the entry resolves but
    `get_entry_sub_headword` returns `(None, None)`, `result_to_display` is
    dropped and the click falls to the EMPTY step — a
    `<see entry="абора_p5_2">юра</see>` or `<see entry="E" hw="dangling">` must
    not present `абора` as if it contained the target. ONE exception: a scope
    naming the entry's **own main `<hw>`** (exact, then de-accented case-exactly)
    counts as a hit and renders the plain entry with no sub-target and no 👉,
    because the analyzer's `entry=` narrowing matches main + sub rows alike.
  - Sets format target: `from_navigation` + recorded `target_subheadword`
    re-applies it verbatim; else `set_target_senses(sense_parts, headword)` if
    sense parts; else `set_target_subheadword` if the resolved highlight word is
    non-empty and differs from the main headword; else `clear_target()`. There is
    no separate `from_word_link` branch: a link to the entry's own main `<hw>`
    falls through to `clear_target()` and renders WITHOUT 👉.
  - Tracks `current_display_xml` / `current_display_headword` /
    `current_display_row_id` / `current_display_senses` /
    `current_display_target`; reset on previews, search, close, unresolved.
  - Pushes to the nav stack only when NOT `from_navigation` and the **full
    identity** changed — entry row, headword, applied sub-headword target, or
    sense list (see Navigation History). If the previous headword was None but
    `_last_preview_html` exists, pushes `_PREVIEW_SENTINEL` as the older entry.
  - **Unresolved target:** when the headword/link resolves to nothing — or the
    entry resolves but its scoped target does not — the click is NOT a no-op: it
    becomes an explicit EMPTY step (pushes the target, same old-headword/sentinel
    rules) and displays an empty `<body></body>`. Keeps Back/Forward in increments.
  - Scrolls to the right anchor (`sense_{n}`, entry-local sub-headword anchor, or
    the headword).

### Navigation History (`NavigationBar.push` + display state)

- **Navigation identity = `(canonical headword, entry_row_id, sub-headword
  target, sense_parts)`.** All four participate in dedup; sense/scoped links
  create a real step even when the entry is unchanged. A repeated identical click
  is a no-op.
- `push(headword, sense_parts, old_headword, entry_row_id=None, old_row_id=None,
  target=None, old_target=None, old_senses=None)`.
- The stack tip must be the entry actually being left. It can be stale because a
  results-list click calls `display_entry()` directly and never `push()` — and it
  has already cleared the stack (`navigation_bar.clear()` in `_present_clicked`),
  so the leaving state is seeded fresh; when the tip disagrees on headword, row,
  **or senses**, re-append the leaving state before the new one.
- `old_target`/`old_senses` must come from `current_display_*`, **not**
  `formatter.get_target_subheadword()` — `format_entry` clears the context after
  every render, so the formatter cannot report what was applied. Same for the
  combined-mode preview push in `on_result_clicked`: new `applied_target` as
  `target`, pre-click `old_target` as `old_target`, `_PREVIEW_SENTINEL` as the
  leaving headword.
- **Back/Forward restore the recorded target verbatim.** Target derivation runs
  only when `from_navigation` is False; the nav callback
  (`open_entry_by_headword_nav`, the only `from_navigation=True` caller) uses the
  stack entry's `target_subheadword`/`sense_parts` as-is.
- Unresolved targets are explicit empty steps (see Link Routing), so Back/Forward
  stay in increments.
- `same_senses(a, b)` (`dictionary_app/panels/entry_viewer.py`, re-exported from
  `dictionary_app.panels`) normalizes `None`/`[]`; use it for every sense
  comparison.

### Highlighting

- Entry opened from a preview → search terms highlighted with
  `COLOR_HIGHLIGHT_BG` (`dictionary_app/theme/styles.py`).
- Same-entry see links preserve the highlight (`_highlighted_entry_id` matches);
  different-entry see links clear it.
- The navigation bar's close button dismisses the highlight
  (`_dismiss_highlight`): it re-renders the current entry without highlighting
  and clears `_search_pattern` / `_highlighted_entry_id`, so the highlight
  also clears on the next search or different-entry navigation.
- Applied via `SearchEngine.apply_highlight`, delegating to
  `HighlightFormatter` (`format/highlight_formatter.py`). Previews are built by
  `PreviewBuilder` (`format/entry_previews.py`), which owns the match search and
  every preview fragment. Exclusion is enforced at
  two levels:
  - `apply_highlight` protects `<a>` tags (`_ANCHOR_RANGE_RE`) and each excluded
    class block via `_protect_class_blocks` (manually tracks `<span>` nesting
    depth to find the matching close); protected blocks become placeholders, so
    the regex scans only highlightable (indexed-equivalent) text. Example
    previews opt out of the anchor protection (`protect_anchors=False` — see
    Preview System);
  - `PreviewBuilder._element_preview_content` wraps excluded children in
    `<span class="search-excluded">` and passes
    `exclude_classes=[EXCLUDED_HIGHLIGHT_CLASS]` (same class as the Exclusion
    Rules table);
  - text parts containing a placeholder are sub-split so a protected block never
    merges adjacent plain text into one skipped part;
  - `finditer` across concatenated parts, mapped back per part; placeholders are
    restored twice (nesting).
- In `MainWindow.display_entry` the exclude set starts with `hw` **always**. When
  `_search_normalize` is True (translations-only), `ex` is also excluded. When
  `_search_in_headwords` is True, `t` is excluded. `<hw>` is NEVER highlighted in
  any Belarusian-headword search variant. Belarusian examples-only (headwords
  OFF, examples ON) therefore excludes only `hw`: matching text highlights in a
  plain `<ex>` **and** in an `<ex>` embedded in a `<t>`; `<t>` text itself is also
  highlightable in that mode.

### Global Shortcut

- Ctrl+C is the window-level `QShortcut` from `install_global_copy`
  (`dictionary_app/utils/install_global_copy.py`), installed by both windows. It
  copies the focused `QLineEdit` selection when there is one (search/sources
  boxes), else the first `QTextEdit` with a selection — so copy keeps working when
  the selected text sits in an unfocused viewer or editor.

### Localization Strings

- Each app exposes `strings` by calling
  `load_strings(base_dir, filename, shared=None)`
  (`dictionary_app/localization/load_strings.py`); nested groups are attribute
  access, a missing key renders `[key]` instead of raising.
- **Cross-app reuse is explicit:** any value may be a ref object,
  `{"$ref": "<source>:<dotted.key>"}` — both a whole group and a single leaf
  string work. Markup passes
  `shared={'dictionary_app': dictionary_app.localization.strings}`, so
  `{"$ref": "dictionary_app:app_buttons.settings.menu.alphabet_order.standard"}`
  resolves to that one label without copying strings. A ref **without** a
  `<source>:` prefix (e.g. `{"$ref": "dialog.unsaved_changes.buttons.cancel"}`)
  resolves against the CURRENT file, so within-file reuse needs no app prefix.
  Refs resolve against the SOURCE loader (shared groups keep using it), an
  unknown source/key renders `[ref]`, and the dictionary app passes no `shared`
  map — nothing in `dictionary_app/` can depend on `markup_app/` (see
  `markup_app/AGENTS.md` → Project Layout).

## Writing Conventions

- No comments in code (hard rule; see `tools/docs/DEVELOPMENT_PRACTICES.md`).
- Module-level constants, no inline literals (`theme/layout_constants.py` for
  metrics, `utils/constants.py` for glyphs/schemes, `theme/styles.py` for
  colors/styles).
- All CSS in `dictionary_app/theme/styles.py` (one source of truth;
  `RESULTS_LIST_STYLE` included).
- Qt signals for cross-component communication; private methods use `_`.
- Pane = self-contained UI component (EntryViewer, SourcesPanel,
  SearchResultsList); Window = top-level OS window (MainWindow).
- **Docs must stay de-duplicated**: each fact in exactly ONE place; later mentions
  cross-reference (`see <section>`).
- **`dictionary_app/localization/strings.json` and
  `markup_app/localization/strings.json` are manually maintained by the user —
  NEVER rewrite them wholesale, re-serialize, or reformat.** Edit individual keys
  only, reading the file immediately before each edit and preserving all existing
  content (including indentation quirks).

## Database Schema

- `dictionary`: `(id INTEGER PRIMARY KEY, headword, sort_headword,
  normalized_headword, normalized_plain_headword, collation_key BLOB, entry_link,
  hw_xml_id, source_file, keep_acc, collation_key_dictionary BLOB,
  canonical_headword)` — `headword` keeps the full display text; `sort_headword`
  drops embedded `<n>` and `<omit>` content (and encodes `<sep />` as
  `SEP_SORT_SENTINEL`); `canonical_headword` is the lossless canonical text
  (display minus `<omit>` content, `<n>` kept); `collation_key` /
  `collation_key_dictionary` are the two precomputed order-preserving keys (see
  Collation Rules); `entry_link` is the entry's `<entry id>`; `hw_xml_id` its main
  `<hw id>`; `keep_acc` the main `<hw>`'s flag. Full XML lives in `entry_body`.
- `entry_body`: `(id INTEGER PRIMARY KEY, xml TEXT)` — full `<entry>` XML keyed
  by `dictionary.id`; joined by `materialize_result` and preview clicks, never
  carried by list queries.
- `sub_headwords`: `(id, headword, sort_headword, normalized_headword,
  normalized_plain_headword, collation_key BLOB, main_entry_id, link, hw_xml_id,
  keep_acc, collation_key_dictionary BLOB, canonical_headword)` — `main_entry_id`
  points at the parent; `link` is the OWNING entry's XML ID (never an `E#H`
  compound); `hw_xml_id` is the sub-`<hw id>`; `keep_acc` is the sub-headword's
  own flag; `canonical_headword` follows the same display/canonical split.
- `content_index`: `(id, entry_id, tag_type, searchable_text)`.
- `schema_meta`: `(key, value)` — holds `schema_version` (`_SCHEMA_VERSION`,
  currently 9; a version bump forces a full rebuild).
- FTS5 trigram tables: `headword_fts(word)` (rowid = `dictionary.id`),
  `sub_headword_fts(word)` (rowid = `sub_headwords.id`) — populated from
  `normalized_headword`; `content_fts_t`/`content_fts_ex` (rowid =
  `content_index.id`) by `tag_type`.
- `source_file` tracks which file each entry came from (used by the markup save).
- **Indexed:** `content_index(tag_type, searchable_text)`,
  `content_index(entry_id)`, `dictionary(normalized_headword)`,
  `dictionary(normalized_plain_headword)`, `sub_headwords(normalized_headword)`,
  `sub_headwords(normalized_plain_headword)`, plus one index per column used by
  link resolution and incremental deletes: `dictionary(source_file)`,
  `dictionary(headword)`, `dictionary(entry_link)`, `dictionary(hw_xml_id)`,
  `sub_headwords(main_entry_id)`, `sub_headwords(headword)`,
  `sub_headwords(link)`, `sub_headwords(hw_xml_id)`. Every build and click query
  is a B-tree SEARCH, never a table scan (see Performance / Scale Notes).
  `get_entry_by_link` checks `dictionary.entry_link` first, then
  `sub_headwords.link` (returning the sub-headword's display headword with the
  parent's XML).

## Build / Rebuild

- Entry points: `dictionary_app/run.py` and `markup_app/run.py` each insert the
  project root on `sys.path`, construct `QApplication` first, then the window with
  `create_search_engine()` (`dictionary_app.db.create_search_engine`).
- `create_search_engine()`: `stale_source_files()` finds sources needing rebuild —
  the whole set if the DB is missing, else any `sources.xml` or `*.xml` in
  `dictionary_app/data/dictionary/` newer than the DB (non-XML artifacts
  ignored). If stale, `build_database(stale_files)` rebuilds ONLY those; else if
  `database_schema_is_current(db_path)` is false, `build_database()` does a full
  rebuild. Then returns `SearchEngine(db_path)`.
- `build_database(file_names=None)`: with no argument, or if the DB is missing or
  its schema outdated (`_schema_is_current`), does a FULL rebuild — drops/recreates
  `dictionary`, `entry_body`, `sub_headwords`, `content_index`, their indexes,
  `schema_meta`, and the four FTS5 tables; re-inserts every `*.xml` in sorted
  order plus `sources.xml`. Otherwise rebuilds incrementally: per named file,
  deletes that file's FTS rows by `rowid`, deletes its
  `dictionary`/`entry_body`/`sub_headwords`/`content_index` rows (by
  `source_file`), re-inserts from XML, then repopulates that file's FTS rows — FTS
  is maintained PER FILE, no full-corpus FTS scan. It reuses the existing DB file
  (never `os.remove`s it) so a second process holding the DB open does not block a
  rebuild on Windows.
- Inserts are batched (`_BATCH_SIZE`) with `PRAGMA synchronous = OFF` and a fixed
  cache size.
- `reindex_entry(entry_id, xml_text)` replaces ONE entry in place (delete by id →
  re-insert → repopulate its FTS rows), returning `(headword, entry_link,
  keep_acc)`; the markup app calls it after a save.
- `delete_entry(entry_id)` removes ONE entry through the same `_delete_rows`
  path (dictionary row + `entry_body` + `sub_headwords` + `content_index` + all
  FTS rows); the markup app calls it after deleting the block from the source.
- `get_source_path(source_file)` maps a `source_file` (`'sources.xml'` or a split
  file name) to its absolute path; both apps use it. `get_source_names()` /
  `stale_source_files()` / `get_paths()` provide the file set and DB location.
- The SAME exclusion rules apply when building `content_index`. Translation index
  text is `normalize_jo(remove_accents(...))`; example index is
  `remove_accents(...)` only (no ё→е).
- `normalized_headword = remove_accents(sort_headword).lower()` (n- and
  omit-stripped, so homonym numerals are not searchable);
  `normalized_plain_headword = remove_accents(canonical_headword).lower()` keeps
  the `<n>`.
- `sort_headword` = canonical headword with embedded `<n>` removed
  (`hw_text_excluding_n`), used for ordering and as the discriminated text; the
  `headword` column keeps the exact display text and `canonical_headword` the
  canonical text. A `<sep />` child is encoded as `SEP_SORT_SENTINEL` here only
  (see Collation Rules); the normalized columns and the display headword never
  see the sentinel, because `_normalized_headword` strips it before
  `remove_accents(...).lower()`.
- `collation_key` and `collation_key_dictionary` are built in the same insert by
  `_collation_key` = `encode_order_key(*alphabet_sort_key(sort_headword, order),
  entry_id_sort_key(entry_link) or entry_id_sort_key(hw_xml_id))` for
  `SORT_ORDER_STANDARD` and `SORT_ORDER_DICTIONARY`.

## Performance / Scale Notes

### Startup Latency

Measured with `py -3` (Python 3.14): both launchers reach first paint in
~0.3–0.4 s. Do not undo these without re-measuring end-to-end.

- **`FONT_STACK` is the single family `'Cambria'`.** A multi-family stack
  (`'Cambria', 'Times New Roman', Times, serif`) resolves to the identical face
  and metrics but costs ~0.15–0.25 s on the first shaping pass. Do not add
  fallbacks back.
- **Emoji must be shaped with `'Segoe UI Emoji'` (`EMOJI_FONT_STACK`).** Shaping
  an emoji glyph under Cambria triggers an expensive fallback at first paint.
  Use the emoji-aware variants: `EMOJI_FLAT_BUTTON_STYLE`,
  `MENU_BUTTON_EMOJI_STYLE` / `menu_button_style(font_family=…)` /
  `MenuButton(emoji_font=True)`, and `flat_button_style(font_family=…)`.
  Mixed glyph+text widgets use rich text via `set_emoji_prefixed_text`
  (`dictionary_app/widgets/emoji_label.py`), which puts ONLY the glyph in an
  emoji-font span. Widget-level style beats `setFont`. Rendering is
  pixel-identical to the old whole-stack version. Never pin a whole mixed
  widget to the emoji family: the Latin/Cyrillic text then pays the fallback
  instead. Measured on a mixed glyph+text button (the nav-bar Back
  button, `⬅️` + "Назад"):
  text in a `QPushButton` under `FONT_STACK` 233 ms, whole button in
  `EMOJI_FONT_STACK` 371 ms, glyph-only span in a child `QLabel` 1 ms (see
  Navigation Bar).
  **Entry document too:** `ENTRY_STYLESHEET` pins `font-family:
  {EMOJI_FONT_STACK}` on `.headword-arrow` / `.sense-arrow`, and `.doc-arrow`
  wraps the sources-panel marker (`render_sources.build_filtered_html` and
  `_move_marker`). `EMOJI_FONT_FAMILY` is the raw family for `setFontFamilies`;
  `EMOJI_FONT_STACK` is its CSS-quoted form. Without the pin, the first 👉 costs
  ~0.25 s of font fallback — it lands on whichever click first shows a
  sub-headword/sense arrow or jumps to a source. Even pinned, the first emoji in
  a document pays ~28 ms of one-time shaping (sources marker: 108.7 ms with the
  marker vs 80.8 ms without). Never render an emoji under `FONT_STACK`, in a
  widget or in a `QTextDocument`.
- **`dictionary_app/__init__.py` is lazy** (PEP 562 `__getattr__`): importing the
  package (as `markup_app` does) does not import `main_window`. Keep
  `from dictionary_app import MainWindow` working through `__getattr__`.
- **Initial all-entries load is deferred** to `QTimer.singleShot(0, …)` after the
  first `showEvent` (see Key UI Wiring) and **`SourcesPanel` parses
  `sources.xml` lazily** (see Sources Panel).

### Runtime Hot Paths

- **One resolve per list row:** `collapse_with_identities` returns the collapsed
  rows and their accent-resolved identities from the same pass; the dictionary
  list, its lookup indexes, and its model display rows all reuse those values.
  Filter modes in the markup list compute identities once while building rows.
- **Sources render parses once:** `build_filtered_html` reuses the
  `_parse_section` result for matching and rendering (see Sources Panel).
- **Sources marker moves are incremental:** a repeat `scroll_to_source` on a
  visible, unchanged panel moves only the `👉` marker instead of rebuilding the
  document (one `setHtml` per first open/search/expansion, see Sources Panel).
- **Save patches only changed rows:** `_apply_saved_result` compares each
  same-entry model row before replacing it and emits `dataChanged` only for the
  contiguous runs that actually changed (usually none for unchanged saves).
- **Hash indexes in the broken-link analyzer:** `LinkIndexes`
  (`markup_app/services/link_indexes.py`) builds compact (single-value-first)
  indexes for rows-by-entry, raw/normalized
  headword, raw/normalized link, and `hw_xml_id`, so `entry=`/`hw=` attribute
  classification is a lookup instead of a scan over every headword row. Ambiguous
  blocks resolve their entry id by a cached whitespace-normalized comparison with
  `entry_body.xml` (one `SELECT` per candidate id, cached), never a full-corpus
  scan. All caches are cleared by `invalidate()` together with the flags cache.
- **Source reads trust their index:** `SourceBlocks.entry_block`
  (`markup_app/services/source_blocks.py`) uses the cached
  `by_headword` index directly instead of re-running `block_matches` over each
  candidate block.
- **Row tooltips touch no model state:** `ElidingDelegate.helpEvent` shows the
  hovered row's text through the shared rect-bound `QToolTip.showText` (see
  Tooltip Timing); no `ToolTipRole` request or per-row widget is created.
- **Headword lookups memoize repeats:** `get_entry_by_headword` caches its answer
  under `(headword, exact_headword)` in `_headword_cache` (bounded to
  `_HEADWORD_CACHE_MAX_SIZE = 256`, LRU order) — a MISS is cached too
  (`_EMPTY_ENTRY_ROW`), so repeated dead-link clicks stop querying. It is
  cleared by `close()` and wholesale by `invalidate_entry(entry_id)`, so a
  save/delete cannot resurrect a stale target.

### Scale

- Already scale-safe: trigram FTS5 for headword (`headword_fts`/`sub_headword_fts`)
  and content (`content_fts_t`/`content_fts_ex`), precomputed `collation_key` /
  `collation_key_dictionary` (switching alphabet order never re-sorts in Python),
  list rows carrying `NULL` instead of entry XML, indexes on the normalized
  headword columns plus every link/identity column (`entry_link`, `link`,
  `hw_xml_id`, `headword`) and the incremental-delete columns (`source_file`,
  `main_entry_id`), LRU `_parsed_cache` (≤ `_PARSED_CACHE_MAX_SIZE`) and
  `_preview_cache` (≤ `_PREVIEW_CACHE_MAX_SIZE`), LRU `_format_cache` in
  `format_entry`, virtualized `QListView` + `ResultsListModel`, and per-file
  FTS-scoped incremental rebuild.
- Projected at ~300k headwords: headword/content searches use trigram FTS when
  the longest alphanumeric span is ≥3 chars, degrading to `LIKE '%…%'` only for
  1–2-char spans; empty/all-results list rows are lightweight; per-click headword
  and XML-ID lookups are indexed hits.
  - Measured at the current corpus (295 entries / 467 rows): a full rebuild is
    ~0.08 s warm (~0.5 s cold in a fresh process, including module imports) and
    an incremental one-file rebuild ~0.015 s. The extra indexes do not move
    those numbers measurably; they matter only as the corpus grows. These are
    baselines, not a verdict that current behavior needs no optimization: a
    measured change that reduces resource usage or execution time is still
    worth making at this size. No other build-time technique currently shows a
    measured win; re-measure before adding one.
- Remaining 300k-scale work: build previews lazily (on click / visible rows) —
  `_preview_cache` only serves identical repeat queries; make short (1–2 char)
  spans fast — a B-tree cannot serve `LIKE '%…%'`; the first-run full build is
  synchronous (ship a prebuilt DB or build in the background if it matters).
  Per-edit rebuilds are always incremental.

## Key UI Wiring to Preserve

- **Settings button `_consume_next_press`**: after the menu closes
  (`aboutToHide`), if the cursor is still over the button,
  `_consume_next_press` makes `mousePressEvent` consume the release so the menu
  does NOT immediately re-open. Keep this workaround.
- **`show_all_entries()` first-show guard**: runs on the FIRST `showEvent` only
  (guarded by `_initial_shown`), deferred with `QTimer.singleShot(0,
  self._initial_load)` so the first paint happens before the all-entries query;
  `_initial_load` returns immediately if the search box already has text, so an
  early user query is never overwritten. Both apps use this.
- **Result-click state writes in `on_result_clicked`**: captures
  `old_target`/`old_senses` from the display state, stores
  `current_display_target = applied_target`, then unconditionally resets
  `current_display_senses = None`. A click that fails to materialize (`on_clicked`
  early-returns `None` — stale `QModelIndex` out of range, or an entry deleted
  while the list was live) clobbers `current_display_target` to `None` while the
  previous entry stays on screen; the next `push()` gets a wrong
  `old_target`/`old_senses`. Known edge; needs a stale index/DB row.
- **Combined-mode result click**: clicking a headword match while
  `_last_preview_html` exists pushes `_PREVIEW_SENTINEL` so Back returns to the
  previews.
- **`SearchResultsList.on_clicked` must call `navigation_bar.clear()` BEFORE
  returning the applied target** (see Results List).

# Markup App

Markup app code lives in `markup_app/` and imports `dictionary_app/` (never the
reverse). Before editing it, read `markup_app/AGENTS.md` — editor panes, save
flow, link markers, attribute completion, broken-link filters, entry loading.

Markup conventions and the raw-OCR → XML workflow are in
`markup_app/data/MARKUP_PATTERNS.md`. Everything shared with the dictionary app
is documented in this file: search modes, collation, `<hw excl="true">`,
previews, link routing, highlighting, DB schema, build, and UI wiring.
