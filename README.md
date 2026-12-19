# The News

[![CI](https://github.com/omprakashbarik06-prog/the-news/actions/workflows/ci.yml/badge.svg)](https://github.com/omprakashbarik06-prog/the-news/actions/workflows/ci.yml)
[![Ingest](https://github.com/omprakashbarik06-prog/the-news/actions/workflows/ingest.yml/badge.svg)](https://github.com/omprakashbarik06-prog/the-news/actions/workflows/ingest.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%20%7C%203.12-blue)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

An end-to-end automated newspaper. It builds itself every morning at 06:00 IST and
publishes the edition to GitHub Releases.

| # | Stage | State |
|---|-------|-------|
| 1 | **Ingest** — pull stories from RSS, Google News, Bing News, GDELT and newsletters, obeying robots.txt, with a cheap pass and a separate body pass | **working** |
| 2 | **Normalise** — extraction ladder (JSON-LD to feed), boilerplate out, canonical URL, dedupe, desk | **working** |
| 3 | **Cluster** — merge the twelve copies of one wire story into one story with twelve members | **working** |
| 4 | **Enrich** — entities, and a new / followup / repeat verdict against the last seven editions | **working** |
| 5 | **Editorial** — filter, score, allocate to pages and slots, with a reason for every story that missed | **working** |
| 6 | **Copy desk** — clean, structure, house style, fit each slot to its column inches | **working** |
| 7 | **Layout** — column flow: eight cursors per page, each story set into the columns it spans | **working** |
| 8 | **Measure** — real line-breaker fill per box, then a three-pass adjust ladder | **working** |
| 9 | **Render** — broadsheet PDF, photographs at print resolution, 300 dpi | **working** |
| 10 | **Gate** — refuse to publish a page that is wrong, then measure fill from the PDF | **working** |

Everything runs from one SQLite file (or Postgres, one env var away). Each stage reads
only what the one before it wrote, so any stage can be run alone and inspected.

## The daily edition

```
06:00 IST  cron 30 0 * * *   (GitHub cron is UTC; 00:30 UTC is 06:00 IST)
  ingest 24h across 141 sources     yesterday 06:00 → today 06:00
  media backfill                    fetch pictures for anything new
  cluster → enrich → editorial → copy desk
  layout → autofit → render
  measure → gate                    refuse a broken page
  paperd fill                       measure column depth, record it, fail below 95%
  release The-News-DD-MM-YY         the PDF, downloadable from Releases
  retire releases older than 90 days
```

The release name and the file share the date: `The-News-19-12-26` /
`The-News-19-12-26.pdf`. The last 90 days are kept; older releases and their tags are
deleted, so the Releases page is a rolling three-month archive.

Setup for the publishing path — the five secrets, the Drive folder and the traps — is
in [docs/PUBLISHING.md](docs/PUBLISHING.md).

---

## Quickstart

```bash
git clone https://github.com/omprakashbarik06-prog/the-news.git
cd the-news
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"        # add the speed extra: pip install -e ".[dev,speed]"

paperd init                     # create data/paperd.db, register sources
paperd sources verify           # check every feed URL answers with items
paperd ingest --since 24h       # fetch, extract, dedupe, classify, store
paperd stats                    # what is in the database
paperd export --out data/edition.jsonl --since 48h --min-words 150

# the whole paper, end to end
paperd cluster --since 24h --edition-date $(date +%F)
paperd enrich --edition-date $(date +%F)
paperd editorial --edition-date $(date +%F)     # why each story missed, if it did
paperd copydesk --edition-date $(date +%F)
paperd layout --edition-date $(date +%F) --out data/pages.json
paperd autofit --model data/pages.json
paperd render --model data/pages.json --out data/edition.pdf
paperd measure --model data/pages.json
paperd gate --model data/pages.json
paperd fill --pdf data/edition.pdf              # column depth, recorded
```

A first run over the 141 enabled sources takes about ten minutes at 100 items a source
and yields ~2,000 articles, most of them with a real body (the premium feeds are
dek-only by
design - see [Premium and paywalled outlets](#premium-and-paywalled-outlets)).

## Commands

| Command | What it does |
|---|---|
| `paperd init [--reset]` | Create tables, register every source from `config/` |
| `paperd bodies [--since 24h] [--limit N] [--sections ...]` | Stage 1b: fetch article pages for stories the cheap pass deferred |
| `paperd rejected [--show N]` | Why candidates were dropped, by reason |
| `paperd ingest [--source KEY ...] [--since 24h] [--limit N] [--no-body] [--dry-run] [--json]` | Run the pipeline |
| `paperd sources list [--all] [--json]` | Configured sources, last run, article counts |
| `paperd sources verify [--all] [--limit N]` | Fetch each source once, print HTTP status + item count |
| `paperd sources-add --name X --homepage URL [--write]` | Register a publication: derives `/feed`, verifies it parses, only then writes it |
| `paperd doctor [--all] [--json]` | Why each source is or is not answering, by cause, plus coverage |
| `paperd opml import FILE [--aggregator feedly] [--emit-yaml]` | Bulk-add a Feedly / Inoreader / Ground News OPML export |
| `paperd cluster [--since 36h] [--edition-date YYYY-MM-DD] [--dry-run]` | Stage 3: group articles into stories, with a corroboration count per story |
| `paperd enrich [--edition-date YYYY-MM-DD] [--dry-run]` | Stage 4: entities per story, and a new / followup / repeat verdict against the last seven editions |
| `paperd editorial [--edition-date YYYY-MM-DD] [--dry-run]` | Stage 5: filter, score, allocate the eight pages, and report why each story missed |
| `paperd copydesk [--edition-date YYYY-MM-DD] [--dry-run]` | Stage 6: strip boilerplate, structure, apply house style, fit each slot to its column inches |
| `paperd layout [--edition-date YYYY-MM-DD] [--out data/pages.json]` | Stage 7: compose pages against the template library and write the page model |
| `paperd render [--model data/pages.json] [--out data/edition.pdf]` | Stage 9: draw the page model as a broadsheet PDF, 380 x 545 mm |
| `paperd measure [--model data/pages.json]` | Stage 8: measure column fill, correct what can be corrected, report the rest |
| `paperd gate [--model data/pages.json] [--strict] [--verbose]` | Stage 10: refuse to ship a page that is wrong |
| `paperd autofit [--model data/pages.json] [--passes N]` | The dynamic handler: fill each page, then finalise it |
| `paperd edition [--target-fill 90] [--max-attempts 4] [--min-words 80]` | The whole chain with a fill loop: fill every page, measure it, and go back to the editorial for more copy in the sections that came out thin, lowering the word floor after three rounds |
| `paperd fill [--pdf data/edition.pdf] [--min 95] [--history N]` | Measure how full every column is, **record it**, print the trend, fail outside the band |
| `paperd media [--limit N]` | Backfill pictures for stories already stored |
| `paperd stats` | Counts by section, source and day |
| `paperd export --out FILE [--since 48h] [--sections ...] [--min-words N] [--personal-edition]` | JSONL hand-off; refuses personal-only copy without the flag |
| `paperd runs` | Recent ingest runs with per-source outcome |
| `paperd desks [--classify HEADLINE]` | Show desks, or classify a headline |

---

## Architecture

```
config/sources.yaml ─┐
config/newsletters.yaml ─┴─> SourceSpec ──> adapter (rss | substack | google_news | bing | gdelt)
                                              │
                                              ▼
                                     Fetcher: conditional GET, per-host
                                     pacing, bounded retries, one UA
                                              │
                                              ▼
                                     RawItem: url, title, dek, feed body
                                              │
                            ┌─────────────────┼──────────────────┐
                            ▼                 ▼                  ▼
                   extract_from_feed_html  fetch page   extract_from_page
                            └─────────────────┼──────────────────┘
                                              ▼
                            clean_paragraphs: furniture stripped,
                            typography normalised, paragraphs kept
                                              │
                            ┌─────────────────┼──────────────────┐
                            ▼                 ▼                  ▼
                   canonical URL        SimHash +          taxonomy:
                   (unique index)       headline Jaccard   section + topics
                            └─────────────────┼──────────────────┘
                                              ▼
                                    SQLite / Postgres
                                              │
                              ┌───────────────┴───────────────┐
                              ▼                               ▼
                    `paperd stats` / `runs`        `paperd export` -> JSONL
                                                             (stage 2 input)
```

| Module | Responsibility |
|---|---|
| `src/paperd/ingest/adapters/` | One class per source kind. Discovery only - no DB, no extraction, no desk decisions. |
| `src/paperd/ingest/robots.py` | robots.txt per domain, cached daily; `Disallow` is a hard skip, `Crawl-delay` sets the spacing. |
| `src/paperd/ingest/bodies.py` | Stage 1b: the expensive body pass, its own command, rights-aware. |
| `src/paperd/ingest/media.py` | Downloads, measures and localises every image; the placement gate lives here. |
| `src/paperd/ingest/adapters/imap_newsletter.py` | Lane A: newsletters from your own mailbox. |
| `src/paperd/ingest/adapters/authed_web.py` | Lane A fallback: a gated page read with your own cookie, double-gated to personal use. |
| `src/paperd/normalize/boilerplate.py` | The furniture rules, as pure text in / clean paragraphs out. |
| `src/paperd/cluster/simhash.py` | Near-duplicate fingerprints (stage 3 seed). |
| `src/paperd/enrich/classify.py` | Desk classifier - the part of stage 4 ingest needs. |
| `src/paperd/store/` | Schema, sessions, disposable caches. |
| `src/paperd/ingest/fetch.py` | `Fetcher`: ETag/If-Modified-Since, retries, `Retry-After`, robots check, per-host connection cap, injectable transport for tests. |
| `src/paperd/normalize/extract.py` | The extraction ladder: JSON-LD `articleBody` -> trafilatura -> readability -> DOM walk -> feed. |
| `src/paperd/normalize/canonical.py` | `canonicalize_url` (the unique key) and `content_hash`. |
| `src/paperd/enrich/classify.py` | Keyword scorer that assigns the desk a story belongs on. |
| `src/paperd/ingest/pipeline.py` | Orchestration: source -> items -> dedupe -> normalise -> desk -> store, commit per source. |
| `src/paperd/store/models.py` | Schema: `sources`, `articles`, `feed_state`, `ingest_runs`, `duplicate_candidates`, `rejected_items`. |
| `src/paperd/export.py` | The contract with stage 2. |

---

## Stage 3: articles become stories

`paperd cluster --since 36h` groups the window's articles into stories, and each
story carries the number that matters downstream: **how many distinct outlets
reported it**. Twelve copies of one wire story are one story that twelve newsrooms
judged important - a prominence signal, and the pool the copy desk draws on to fill
a short slot.

Similarity is entity overlap plus token Jaccard, because cosine needs an embedding
model this project does not carry offline. Three guards keep single linkage honest,
each added after a measured failure rather than in advance:

| Guard | Value | What it stopped |
|---|---|---|
| Shared entities | at least 2 | nothing on its own |
| Entity-set Jaccard | at least 0.30 | chained 40 unrelated Hindu stories through "keralam" and "court" |
| One shared entity must be rare | in at most 2% of the window | chained a car-tariff story to a box-office story through "china" |

Measured on a real 48-hour window of 1,318 articles: 1,155 stories, 66 carried by
more than one outlet, largest 15 members. Re-running is idempotent - it deletes the
edition's stories and rewrites them, so tuning a threshold costs nothing.

**Cluster over the window you export.** A first production run clustered 6 hours
and exported 48, so 407 of 727 records reached the editorial stage with no story
at all - indistinguishable from a genuinely single-source item. `paperd export`
now counts them and warns; the scheduled workflow keeps both on one `EXPORT_WINDOW`
variable so they cannot drift apart again.

## Stage 4: entities, and whether it is news today

`paperd enrich` attaches two things to every story: the entities it is about, and
a novelty verdict against the previous seven editions.

| Verdict | Meaning | What the paper does |
|---|---|---|
| `new` | no prior coverage in seven days | prints it |
| `followup` | covered before, but something changed | prints it, as a follow-up |
| `repeat` | covered before, nothing changed | drops it |

The point is the third row. Without it the paper reprints yesterday's arrest and
yesterday's rate decision under a fresh timestamp.

**A follow-up needs evidence, not elapsed time.** A changed figure (a toll, a rate,
a count), two new named parties, or one new party *plus* a later report. Time alone
does not qualify - an early version treated "reported more than six hours ago" as a
development, which turned every next-day repeat into a follow-up and made the one
verdict this stage exists to produce unreachable. A test now pins that down.

Measured on two real editions built from a 72-hour window (the 17th, then the 18th):
983 stories in the first, all new; 188 in the second, of which **114 new, 54
follow-up, 20 repeat**.

**Known limit:** entities come from a regex extractor, not NER, so a title-cased
headline ("Massive Blast Tears Through Building") yields capitalised common words as
"names" and can inflate a follow-up. Overlapping phrases are collapsed first
("indian super", "indian super league", "league" become one), which removed most of
it. A real NER model is the proper fix, and it is not a dependency this project
carries.

## Stage 5: ranking and allocation, kept apart

`paperd editorial` turns stories into a page plan. Ranking answers how important a
story is; allocation answers where it goes and how long it runs. Mixing the two is
the usual mistake, and it produces a paper whose front page is fine and whose page
five is filler.

**Score** (spec 7.2, weights in `config/desks.yaml`, never in code):

```
score = 0.30 A + 0.20 R + 0.15 P + 0.15 L + 0.10 N + 0.10 D - penalties
```

Authority, recency (`exp(-age/tau)`, tau 8h news and 48h features), prominence
(`log(1+outlets)/log(41)`), locale, novelty from stage 4, desk fit. Penalties are
subtracted after the sum and reported separately, so an exception stays visible
when a placement is audited.

**Allocation** is a knapsack over the eight pages in `config/pages.yaml` (675 column
inches, 61 slots, spec Appendix B): greedy by score per column inch, then bounded
local search. Every unplaced story comes back with a reason code, because "why is
this not in the paper" is the question that gets asked most often.

**Two constraints earned their place by failing first.** Page 1 led with two Bengal
mine-explosion live blogs, and a sport story took the second above-fold slot:

| Rule | Why it exists |
|---|---|
| One story per event per page | Seven separate Bengal mine stories, each sharing only the word "bengal". Entity overlap could not see it, so the headline slug is compared: two of the first three words in common |
| At most one business/sport above the fold | The cap was checked only for the lead slot, so the second slot took a sport story anyway |

Front-page rules (spec 7.5) are constraints, not weights: lead India-relevant, at
most one business or sport above the fold, three distinct desks, one item from the
last six hours, at most two stories from one source per page. `check_front_page()`
reports violations rather than assuming there are none.

**The binding constraint is body text, not ranking.** Measured on a real edition:
188 stories in, 185 filtered out - 165 for a body under 250 words, 20 repeats - so
3 stories filled 47 of 675 column inches. Across the whole store, only 8 of 1,171
stories have a body of 250+ words and 878 have none at all. The allocator is not the
problem; stage 1b is. Until `paperd bodies` has run over the full window, and until
the 25 IP-blocked publishers are reachable, this stage will keep producing a thin
paper and saying so honestly.

## Stage 6: the copy desk

`paperd copydesk` turns each planned slot into printable copy. Spec 8's governing
principle is the reason this can run unattended: **in heuristic mode it only
deletes and reformats.** It never rewrites a sentence, never merges two facts,
never supplies a transition. A deletion cannot invent a fact.

Order is the spec's, and it matters: strip, then structure, then style, then fit.

| Step | What it does |
|---|---|
| `clean.py` | The nine boilerplate categories of spec 8.2, position-aware |
| `structure.py` | Dateline lifted, byline cleaned, long paragraphs split, first two paragraphs protected |
| `style.py` | House style from `config/style.yaml` - percent as a word, Indian grouping, crore and lakh, en-dash ranges, neutral attribution verbs |
| `fit.py` | The ranked paragraph reservoir and the cut ladder of spec 8.5 |

**Three defects found by running it on real copy, not by writing tests:**

1. The cut loop re-picked the same uncuttable paragraph every pass and spun to its
   guard limit, so a 3,953-word body reached a 630-word slot as 1,543 words. Now a
   paragraph that cannot be trimmed is blocked once and reported.
2. Quote protection was taken as "every paragraph carrying a quotation", which in a
   live blog protects almost everything and the ladder cannot move. The spec says a
   quote *from the principal actor* - singular - so two are protected, the earliest.
3. `cut_safe()` counted the straight double quote as both an opener and a closer, so
   every paragraph looked balanced, including an unbalanced one. Curly quotes are
   counted separately and straight quotes as pairs.

**The copy is left whole by default.** The story keeps every word it came with and
the slot is sized to the story, not the other way round: `sizing.mode: story` in
`config/pages.yaml` gives a 1,400-word report 26 column inches and a 180-word brief
five, and the page carries fewer stories instead of thinner ones.

**Nothing is trimmed.** The article is set exactly as the publisher wrote it, and
the slot is sized to hold it - a 501-word report gets 14.3 column inches, a
1,041-word one gets 29.7. Measured on a real edition: 1,542 words of copy against
1,540 words of slot, nothing over, nothing cut.

**A long story continues onto the next page, and the paper grows.** Eight pages is
a template, not a limit: a 3,942-word live blog needs 113 column inches, so it runs
across the page break, carries 52.9 inches over, and the run reports `pages needed:
3 of 8`. Nothing is cut and nothing is dropped - the page count is an output of the
copy, not an assumption imposed on it.

That is the honest trade: the more words you insist on keeping, the more pages the
edition needs. `pages_required` in the plan and in the run's output is the number to
watch, and the composer (stage 7) is what turns it into real pages.

`paperd copydesk --trim` runs the old cut ladder, for a fixed page shape rather than
a faithful one. It is off by default and the workflow never passes it.

Measured on the real edition: 3 slots, 1,460 words against 1,645 targeted, one slot
under target because the story had no other member to pull copy from.

## Stage 7: layout and typesetting

`paperd layout` turns the plan into pages: an eight-column grid, a template library,
and a page model as JSON for the renderer to draw. Two briefs bind it.

**Form (Weekendavisen).** A strict classical foundation with quiet wit. One
coherent type system - serif body, sans labels, display headlines - with a
distinct folio per section and a muted section colour that tells the reader where
they are. The personality is in small repeatable devices: an oversized quote mark
on a story that carries one, a spot illustration on an opinion or city page. Never
one large gimmick.

**Substance (The Hindu).** Formal, institutional, text-forward. **Editorials run
unsigned** - they represent the paper - and **Op-Eds run signed**, because they
represent the author. `compose_page()` enforces both and marks the editorial box
`no_byline`, so the distinction cannot be lost by accident.

| Module | Spec | What it does |
|---|---|---|
| `grid.py` | 9.1 | **Broadsheet**: 380 x 545 mm, eight columns at a 1.60 in measure, 10 pt gutter, 11 pt baseline; heights snap **down** so a box never grows |
| `templates.py` | 9.2 | Eleven templates - four front variants, seven inner - chosen by lowest mismatch against the copy |
| `headline.py` | 9.4 | Size ladder from real Helvetica metrics, then the shortening ladder; never below 14 pt |
| `compose.py` | - | Folios, section colour, devices, signed/unsigned, lead-versus-inner sizing |
| `design.py` | - | The design system, read from `config/design.yaml` |

### The Weekendavisen discipline, adapted to an Indian broadsheet

The form brief is Weekendavisen's; the substance brief is The Hindu's. Where they
pull against each other, the adaptation is recorded in `config/design.yaml`:

| Weekendavisen | Adapted here | Why |
|---|---|---|
| Six-column classical grid | **Eight columns**, 1.60 in measure | An Indian broadsheet runs eight; two fact-checks describe The Hindu that way |
| Bright colour switches between sections | Colour in the folio and rules only | The Hindu's register is austere; a filled colour panel would break it |
| Wit scattered across every page | **One decorative device per page** | Appendix A asks for small and repeatable, not for volume |
| Folio as section identity | `New Delhi · NATIONAL · 4` | Appendix B: identify the edition first, because city pages change the content |
| One display size for headlines | Front lead from 34 pt, inner lead from 26 pt | A page-5 lead is not a page-1 lead, in any paper |

Structural devices are exempt from the one-per-page budget: `no_byline` on an
editorial is a rule about who speaks, not a flourish.

Measured on the real edition: 2 pages, 3 boxes, 5,484 words, `front_lead_sidebar`
for page 1 and `news_brief_stack` for page 2, with page 2 flagged at 65 percent
density - below the 85 percent the quality gate treats as a defect.

**The page is a broadsheet, because eight columns need one.** The Hindu is an
eight-column broadsheet - two independent fact-checks say so in as many words (AFP and
Alt News, May 2026, both correcting a fake five-column page). Eight columns at 1.83 in
needs a page about 396 mm wide, and A3 is 297 mm: on A3 the measure fell to 1.19 in and
the type set **13.8 characters a line**, far below the 22 to 35 that newspaper columns
are read in. At 380 x 545 mm the measure is 1.60 in and the type sets **23 characters**,
inside the band.

```
A3        297 mm  ->  8 cols at 1.19 in  ->  13.8 chars/line   (choppy)
A3        297 mm  ->  6 cols at 1.83 in  ->  23.0 chars/line   (in band)
Broadsheet 380 mm ->  8 cols at 1.60 in  ->  23.0 chars/line   (in band, and the paper we copy)
```

**Not built yet:** the measure-and-adjust loop of spec 9.3. It needs the renderer
to measure used column heights, so it belongs with stage 9. What the composer
emits today is the page model, not positioned HTML.

## The dynamic handler

`paperd autofit` owns the page as a whole. It takes the packed model, places each
story's picture, and works a ladder until the page is full - undoing any rung that
does not improve it:

| Page | Rung |
|---|---|
| short | grow the picture, then pull the next story up |
| long | shrink the picture, then tighten the leading |
| never | change the type size, the measure, the grid or the copy |

Pictures are placed in the **composer**, before packing, because a picture added
afterwards outgrew the row the box had already been given and the renderer clipped the
story. A picture takes at most 35 percent of its box's copy depth and never more than
the page has room for.

## Pictures

A story with an image that passed the strict gate prints it under the headline, with
its credit beneath - an uncredited photo cannot run. If the image is missing, the
space says so ("photograph held") rather than showing a stock photo.

`paperd ingest` captures media when `PAPERD_FETCH_MEDIA=1`: the picture is downloaded
at ingest and served from local storage, because publisher CDNs move and hotlinks rot.

**This sandbox cannot fetch them.** The publisher image CDNs - `th-i.thgim.com` for
The Hindu, `static.toiimg.com` for the Times of India - are not on the egress
allowlist, so 97 articles arrive with an `image_url` and no local file. The code path
is wired and tested; on a machine that can reach those hosts, the photographs appear
without any change.

## Stage 9: the renderer

`paperd render` draws the page model as a **broadsheet PDF** - 380 by 545 mm (1077 by
1545 points), eight columns at a 1.60 in measure, absolute positions. The type engine only breaks lines inside a box; it
never decides where a box goes, which is spec 9.3's division of labour.

| Piece | How it works |
|---|---|
| Grid | Eight columns at 1.60 in, 10 pt gutters, faint column rules drawn so the page keeps its promise |
| Folio | `New Delhi · FRONT · 1` in the section colour, with a rule under it - Appendix B's edition-first rule made visible |
| Type | Serif body from `config/design.yaml`, display serif for a lead, sans for labels; every role has a fallback chain |
| Boxes | Packed in rows left to right, wrapping when a span will not fit - a shelf packer, which is what a page is |
| Body | Flowed across the span's sub-columns with real line breaking, carrying the remainder into the next column |
| Packing | Rows fill the measure across, then the page's depth down, then the page turns - several stories to a page, as a paper does |
| Spans | Chosen per **row**, in proportion to each story's copy, so every block in a row runs to the same depth. Never one column: a headline at 1.60 in wraps to eight lines |
| Depth | Boxes run to the next row, and the last row runs to the **bottom margin**, with the leading loosened up to 1.45x to land the copy there |
| Devices | One oversized quote mark or spot-art box per page, drawn as a glyph |

Measured on the real edition: **2 A3 pages, 1,439 words on page 1, 191 on page 2**,
folios and column rules in place.

**The masthead is blackletter, after The New York Times** - custom there since 1851,
and closest commercially to **Engravers' Old English BT**, which is Monotype's and
cannot ship in a redistributable project. Four free faces were rendered side by side
and the **lighter OFL blackletter, UnifrakturMaguntia**, was chosen: set at 76 pt it
holds the top of the page without shouting, which suits a brief that asks for quiet
wit. Pirata One stays in the tree as the heavier fallback; UnifrakturCook's heavy
capitals against short lowercase read as lumpy; Grenze Gotisch is more modern than
Old English.

**Engravers' Old English BT is wired in as a drop-in.** It is Bitstream/Monotype's
face and is deliberately not in this repository - shipping a commercial font without
a licence is not something this project does. The masthead chain looks for a licensed
copy first, under the three filenames it is sold as, so buying it is a file drop into
`src/paperd/render/fonts/` and nothing else. `paperd render` then reports
`masthead -> EngraversOldEnglishBT` instead of the stand-in.

It is the one ornamental piece of type in the paper: page 1 only, 76 pt, centred,
sitting on a thin-over-thick rule.

**Fonts.** Publico and WEA are commercial, so each role resolves through a fallback
chain and reports what it actually used: `serif_body -> NotoSerif`,
`display -> NotoSerif-Bold` (Playfair Display is not installed, so the display face
falls through). A licensed build drops the real file in and nothing else changes.

**What it reports rather than fakes.** A box whose copy cannot fit the frame is
named, not drawn off the page:

```
Bengal mine explosion HIGHLIGHT needs 22.6 in, frame has 14.7 in
```

That is the 3,942-word live blog again. Continuing it onto the next page is the
composer's job, and stage 8 - the measure loop - is what should close the gap.

## Stage 8: measure the column, then correct it

`paperd measure` lays each box's copy out with the same line breaker the renderer
uses, so fill is **measured** rather than estimated from a word count, and reports
the band the page is in:

```
pages=8 worst=82% mean=94% defects=1
  p1 front      worst= 93% mean= 96% | s1 99%, s2 93%
  p5 front      worst= 87% mean= 87% short
```

| Verdict | Meaning |
|---|---|
| `ok` | between 92 and 98 percent - the target band |
| `short` | under 92 - the slot wants more copy or a bigger visual |
| `defect` | under 85 - the hole is visible, and stage 10 refuses it |
| `long` | copy spills out of the box: the slot must grow or the copy continues |

The ladder is the spec's: tighten leading on an overrunning box, pull the next
reservoir paragraph or grow the art on a short one, three passes, then accept the
closest fit. Rungs that need data this project does not have - reservoir paragraphs,
a photograph - are **named, not faked**.

**Three defects found by measuring, in order of how much they mattered:**

1. The measurer compared total used height against **one column's** height instead of
   the whole span, so every box read 400 percent over. Capacity is now span times
   column height.
2. Fill alone can never exceed 100 percent, because filling stops at the column
   bottom - so "overrunning" was invisible. `overflow_pt` now measures the copy that
   did not fit.
3. The adjust loop replaced its own report on each pass, wiping the count it had just
   accumulated. It keeps its own record now, and names what is left after the three
   passes rather than returning quietly.

**Row-balanced spans.** Giving every story the full eight columns made each one a
shallow strip and the page ended in a ragged staircase. Spans are now chosen per row
in proportion to the copy, with a floor of two columns - a one-column story wraps its
headline to eight lines and reads as a mistake. Every block in a row now ends at the
same depth, which is what makes a page look composed rather than assembled.

**Vertical justification.** A box used to end where its copy ended, so every page
finished in white. Now the last row is set to the bottom margin and the leading is
loosened - up to 1.45x, and no further - so the final line lands on the margin. That
is what a newspaper does; the alternative is padding the type until it looks wrong.

Measured on the delivered edition, body text ends within **5 to 18 pt** of the bottom
margin on every page, where it previously left gaps of several hundred points. When
the copy is far shorter than the frame the gap remains, because loosening the leading
beyond 1.45x would look padded - that is a content problem, not a layout one.

**Four layout defects the rendered page showed, which no test would have caught:**

1. A template's slots rarely sum to eight columns, so a strip of white ran down the
   right-hand edge. Rows now widen to the measure - the copy expands into the space,
   as it does in a real page.
2. Continuation pages used the *original box's* span, leaving three columns of white.
   A continuation spans the full measure.
3. Continuation chunks were cut for the original box's capacity, so each page stopped
   two-thirds of the way down. They are cut for the page they land on.
4. A credit glued to the end of a sentence - "...in West Bengal. Photo Credit: Coal
   Ministry" - survived the anchored image-credit rule, and a bare media id ending
   in `.jpg` survived inside the copy. Both are stripped now.

**And one real correction to the paper's arithmetic:** `words_per_column_inch` was
35, inherited from Appendix B - but that figure assumes a 1.83 in column. At this
paper's 1.60 in measure, an inch of column holds about **23** words. It is now
derived (`grid.words_per_column_inch()`) rather than copied.

## A real edition

Built from live sources on 18 December 2026:

```
97 articles -> 93 stories -> 33 placed -> 10 broadsheet pages
23,922 words, sections front/states/national/opinion/world/sport/technology
mean column fill 98 percent
```

**One bug made that possible.** The JSON-LD extraction rung returned the article body
through a helper capped at 1,000 characters, so every article was cut at about 180
words - a corpus where no story could be longer than a brief, and the 200-299 word
band was empty. Removing the cap on the body (keeping it on names and captions) took
the corpus from 2 usable stories to 79.

**And one arithmetic error.** A box's column-inches counted the copy but not the
headline, dateline and byline, which occupy the top of *every* column - so boxes ran
out of room and clipped their last paragraph. Worse, the copy was estimated from a
word count, which cannot see that live blogs are made of two-line paragraphs that each
waste the rest of a line. Both are measured now, and the clipping count fell from 49
boxes to 12.

## Stage 10: the gate

`paperd gate` is the only stage whose job is refusal. It reads the page model and
decides whether the edition may print, splitting findings by what a failure means:

| Severity | Meaning | Effect |
|---|---|---|
| **blocker** | the page is *wrong* - copy missing, a picture uncredited, a story on the page twice, a signed editorial, an empty page | fails the build |
| **quality** | the page is legal but poor - a column at 62 percent, a box clipping its last paragraph, a headline below its ladder | reported every run; fails only with `--strict` |

That split is deliberate. A gate that refuses on everything gets switched off in week
one; a gate that never refuses is decoration. An experimental paper should ship while
it is being built, but it must never ship something false.

```
$ paperd gate --model data/pages.json
PASS pages=20 boxes=96 blockers=0 quality=88
  [quality] clipped copy: 87
  [quality] underfull page: 1
```

**It found a real bug on its first run.** Eight blockers, all the same shape: a story's
headline box and its continuation were landing on the *same page*, so the reader got
the same headline twice and the split achieved nothing. The composer now turns the page
when a story is already on it.

**And it caught its own mistake.** Judging every headline against one 14 pt floor
flagged 13 pt briefs, which are correctly 13 pt. Each box is now measured against its
own ladder - which also exposed that the composer was fitting headlines with one kind
and recording another, so the model now says which ladder it actually used.

## How a page is filled

A row is only as tall as its tallest story, so every shorter neighbour leaves a hole
beneath it. Measured on a real edition that wasted a third of the page area: the copy
would have fitted in eleven pages while the packer produced twenty.

Stories are set **down columns** instead, the way a compositor sets a page:

* eight cursors per page, each at the depth its column has reached;
* each story placed in the shallowest run of columns it spans;
* those columns advance by the story's own depth, so the next story starts exactly
  where they have reached - nothing is left under a shorter story.

Five things make it work, and each was found by measuring rather than reasoning:

1. **Biggest story first.** Bin-packing by size is what leaves the small items free to
   plug the inches at the foot of a page. Editorial order turns the page with three
   inches unused because the next story is five deep.
2. **Continuations wait; they do not turn the page.** A story may not appear twice on
   one page, but turning the page for its continuation stranded everything above it.
   The continuation is deferred and the page carries on.
3. **Gaps get plugged** by a shorter story from further back.
4. **Pages get evened out** - stories move off the fullest pages onto the emptiest,
   never so many that the donor drops below the band, or one hole becomes two.
5. **Every column gets a story.** A column with nothing in it is a white stripe; the
   story above widens to take it.

The last story in each column is then led out to the foot, so a column does not end
where its copy happened to stop.

### Variety on every page

Pages filled purely by score per column inch read flat - every story the same length.
Candidates are banded by length and each slot prefers the band the page does not have
yet, falling back to score when that band is empty:

| Band | Words |
|---|---|
| high | 700+ |
| medium | 350-700 |
| low | 150-350 |
| very low | under 150 |

A page with no long read is better than a page with a hole, so the band is a
preference and never an override.

### "Continued on page N"

A story that runs past the page carries a pointer both ways: **"Continued on page 7"**
in a line reserved below its copy, and **"Continued from page 3"** under the tail's
headline. A long read can split into more than one continuation, so the head points at
the **first** piece and each later piece points at the one before it - a chain the
reader can follow.

The page numbers are derived **after** packing, from where the boxes actually landed.
Written during composition they named pages the story never reached: measured on a
released edition, 62 of 70 pointers sent the reader to the wrong page.

## Fill: measured, recorded, enforced

Ink depth lies. A page can reach the bottom margin while half of it is white, because a
picture slot was reserved and left empty. `paperd fill` measures the thing the reader
sees - for every column, how far down the page the type actually runs.

The numbers are **recorded in the database**, one row per page per edition, and the
database is cached between runs, so every edition leaves a record:

```
$ paperd fill --pdf data/edition.pdf
fill: 18 pages, mean 93.1%, worst page 78.2%, 0 empty column(s)
  recorded 18 page(s) for 2026-12-19
  recent editions:
    2026-12-19  mean  93.1%  worst  78.2%  18 pages  <-- below target
```

The target band is **95-98.5%** with no page under **80%**. The command exits non-zero
outside it, so the workflow refuses to publish a thin paper. The table is created on
demand, so a database cached before the table existed does not break the run.

## What the audits found

Two external reviews of this repository produced findings that were reproduced here and
fixed. They are recorded because each one was a class of bug, not a one-off.

**The packer assumed every photograph was 3:2.** `natural = width_in / 1.5` while the
renderer drew the file's real shape. A portrait picture placed in eight columns
reserved 2.78 in and drew 11.48 in - **8.69 inches** more than its slot - so every story
below it was placed too high. On one released edition 26 of 111 boxes had a picture
taller than its space. `paperd/layout/picture.py` now holds the only picture geometry,
used by the packer and the renderer both, and the renderer crops to the height reserved.

**A page lead was fitted in one font and printed in another.** Headlines were fitted
with the display face for a page lead, but the box was labelled `inner_lead` and the
renderer only knew `lead`, so it printed the serif. Measured in one font, drawn in
another.

**Both continuation pointers were drawn before the copy**, so the copy printed on them.
They are furniture now.

**No box was ever clamped.** The renderer passed `bottom=None` for any box with a story
beneath it, so a box drew at its natural height whatever room it had been given. It now
clamps to the higher of the story below and the room the packer allotted, recorded per
box as `depth_in`.

Together these took a released edition from **131 overlapping text elements to zero**.
The fill number fell when they were fixed - 95.6% to 93.1% - because copy overflowing
its box had been counted as column depth. A column is not 98 percent full when its last
lines are printed over the next headline.

## Design decisions

**SQLite by default, Postgres by env var.** Ingest is a single-writer workload;
one file with WAL is enough and needs no operations. Nothing in the application
layer is SQLite-specific, so `PAPERD_DATABASE_URL=postgresql+psycopg://...`
moves it to Postgres without a code change. SQLite stores naive UTC - the code
normalises on read.

**Conditional GET everywhere.** Every source keeps its `ETag` /
`Last-Modified` in `feed_state`. A 15-minute cron re-downloads almost nothing:
unchanged feeds answer `304` and are recorded as `not_modified`.

**Sources sequential, bodies concurrent.** A 40-feed run from one IP should not
look like a burst, so feeds are fetched one at a time; article pages, spread
over hundreds of hosts, are fetched with a bounded semaphore. Every host is
additionally paced by `PAPERD_PER_HOST_DELAY`.

**Three layers of duplicate detection.** (1) canonical URL - strips `utm_*`,
`fbclid`, AMP/print variants, trailing slashes and `www`, so the same story from
Google News and from the publisher is one row; (2) headline Jaccard overlap -
catches wire copy re-headed by another outlet, including items whose body we
never downloaded; (3) 64-bit SimHash over title + lead, Hamming distance <= 3 -
catches the same story with a new headline and light edits.

**Duplicates are recorded, not deleted.** A second outlet's version is kept with
`duplicate_of_id` set and a row in `duplicate_candidates`. The editorial stage
may prefer the other copy, or print "Also reported by".

**Sections: lead words weigh most, form beats subject.** A keyword in the first
~48 characters of a headline scores 5, elsewhere in the headline 3, in the dek
1.5, in the body 1. The feed's own section adds a prior - 2.5 normally, 4 for an
op-ed feed, and for a newsletter the home section is *authoritative* (an op-ed
about the fiscal deficit is still an op-ed). `section_confidence` records how
much of the decision was real evidence; prior-only placements get 0.3 and should
be treated as unsorted.

**Boilerplate is removed by rule, not by model.** Author bios, "Also read",
newsletter boxes, paywall nags, app promos, tag lists, photo credits, share
blocks and copyright lines are dropped by ~40 patterns plus DOM selectors, and
the count is kept in `raw.boilerplate_removed`. A newspaper column must not end
with a subscription pitch.

**robots.txt is obeyed, not consulted.** `ingest/robots.py` fetches it once per
domain per day and caches it. A `Disallow` is a hard skip - the URL is never
requested and the candidate is recorded with `drop_reason="robots"`, so the gap
is visible instead of mysterious. A `Crawl-delay` becomes that host's minimum
spacing, which is the one thing allowed to slow the pipeline down.

**Feed endpoints are exempt from robots.txt; article pages are not.** A published
RSS/Atom/JSON feed exists to be machine-read, and a blanket `Disallow: /rss` is
aimed at search crawlers — `news.google.com` ships exactly that while publishing
its feeds for aggregators, and obeying it literally removes the entire Google
News layer (576 items/day became 316 when we tried). So feed URLs skip the robots
check while every article page still honours it. `PAPERD_ROBOTS_EXEMPT_FEEDS=0`
restores the strictest reading.

**Two seconds between requests to the same host, plus hard caps.** A fixed pause
is not about the total request count - it is about burst shape. Zero delay with
three concurrent connections reaches roughly 5.6 requests per second at one
publisher, which is the signature of a scraper; two seconds holds it at 0.5 per
second, which is a fast human reader. Measured, 1,500 bodies cost about four
minutes at that spacing, comfortably inside a twenty-minute run, so the slower
rate buys politeness at no cost to the schedule. The caps still apply - 12 in
flight overall, never more than 3 to one host - and `Retry-After` and
`Crawl-delay` override the default whenever a server asks for more.
`PAPERD_PER_HOST_DELAY=0` restores the fast path for a personal edition run once
a day.

**Two commands, two speeds.** `paperd ingest` is the cheap pass: every source,
headline, dek, timestamp, canonical URL, no article pages - 85 s over 68 sources
measured. `paperd bodies` is the expensive pass and walks only the stories marked
`body_status="deferred"`. A publisher that blocks or slows us degrades that stage
alone; the day's candidate list is already on disk and the body pass is
re-runnable without touching a single feed.

**Rights are recorded at ingest and enforced at render.** Every source declares
`rights: full_text | excerpt | headline_link` (default `excerpt`), and every
article row carries the value forward. Ingest still stores what it fetched - it
is a local copy - but stage 6 is what decides whether 120 words or the whole
column reaches the page. `config/suppression.txt` is the takedown list: a
matching URL is never stored, no code change required.

**Every dropped candidate has a reason.** `rejected_items` records one row per
candidate that did not become an article - `duplicate_url`, `duplicate_near`,
`suppressed`, `robots`, `body_unavailable`, `body_too_short`. `paperd rejected`
prints the histogram, because a ranking you disagree with is only debuggable if
you can see what it threw away.

**Images are stored, gated, and not placed in v1.** Ingest records the URL,
width, height, credit and caption from JSON-LD `ImageObject` or `og:` tags. The
layout stage may place a photo only for the page-1 lead and at most two section
leads per edition, and only when it is at least 800 px wide with a sensible
aspect ratio and a credit - no credit means no photo, and we never invent a
caption. That is what a real desk does: agencies require a captioned credit, and
file photos are labelled as such.

**The HTML parser is a swappable backend, bs4 by default.** `htmldom.py` is the
only module that knows a parser exists; it exposes a tiny contract (remove junk,
read meta tags, read text blocks) and `extract.py` writes its rules against that.
`PAPERD_HTML_BACKEND=selectolax` switches to Lexbor, which measures 2.8x faster
on a full article page and 6.9x on feed fragments here (5.1 ms → 1.8 ms and
1.6 ms → 0.23 ms), with byte-identical output on every fixture. bs4 stays the
default because it is more forgiving of the malformed markup Indian CMSs emit; a
missing selectolax install logs a warning and falls back, so a wheel without the
extra still runs.

**Nothing is silently dropped.** A story that cannot be body-fetched is stored
with `body_status=unavailable` and its dek; a URL that cannot be resolved is
stored with `url_status=unresolved`. The editorial stage decides; ingest never
throws away a candidate.

**Google News links are resolved for real.** Google hands out opaque
`news.google.com/rss/articles/CBMi...` URLs. The adapter reads the article page
for `data-n-a-sg`/`data-n-a-ts` and posts the `Fbv4je` RPC to recover the
publisher URL, then caches it on disk - without this, attribution and dedupe
both break. Budget per source is set by `options.resolve_urls`.

**Aggregators are not re-implemented.** Feedly and Inoreader need OAuth; Ground
News has no public API. All three export OPML, so `paperd opml import` is the
supported path and no third-party tokens are stored.

---

## Sources

`config/sources.yaml` - 141 enabled feeds:

* **Primary reporting** (weight 1.3-1.6): 12 The Hindu section feeds including a
  dedicated Odisha feed, **6 The Hindu BusinessLine feeds** (home, economy,
  markets, companies, money & banking, specials), Times of India top stories and
  business, **6 Mint feeds** (news, markets, companies, economy, money, opinion,
  technology), Business Standard top stories and **Today's Paper**, Indian
  Express, Hindustan Times, NDTV, The Wire, Scroll, BBC India, The Guardian
  India, Yahoo News.
* **Premium international** (weight 0.9-1.0, dek-only): 6 **The Economist**
  section feeds (Leaders, Finance & Economics, Business, Asia, International,
  Science & Technology), 4 **Wall Street Journal** feeds (World, Markets, US
  Business, Opinion), 6 **Financial Times** feeds (homepage, World, Markets,
  Companies, Global Economy, Opinion).
* **Google News** (weight 0.8-1.1): India top, Odisha, Odisha government,
  Business, Technology, World, Sport, Explained/Analysis - query- or
  topic-driven, with URL resolution budgets.
* **Bing News**: Odisha, Bhubaneswar, India.
* **GDELT DOC 2.0**: Odisha, India policy/Parliament, India economy.

### Lane A: your own newsletters

Two lanes, as the proposal puts it: **Lane B** is the open web (feeds,
aggregators, GDELT) and **Lane A** is content you already pay for. Lane A has two
adapters, and neither one bypasses anything:

* `kind: imap` reads the newsletter from **your own mailbox** over IMAP. This is
  the recommended path: it is your subscription, it arrives in full, images
  included, and it needs no browser, no scraping and no bot-detection games.
  Credentials come from `PAPERD_IMAP_*` env vars, never from config, and the
  Message-ID is the idempotency key.
* `kind: authed_web` reads a gated page with a cookie **you already hold**
  (`options.cookie_env` or `cookie_file`). It refuses to run unless the source
  declares `rights: personal_only` **and** `options.personal_use: true`.

Both are for a single-reader personal edition, and the code enforces that:

* every article from such a source carries `personal_use = true`;
* `paperd export` **refuses** to write a file containing personal-only articles
  unless you pass `--personal-edition` (or set `PAPERD_PERSONAL_EDITION=1`);
* the edition date is anchored to the 06:00 IST cutoff, so 03:00 on the 18th
  still belongs to the 17th's edition and re-runs overwrite rather than duplicate.

> **Say it once, plainly.** A paid newsletter's terms almost certainly forbid
> automated access and redistribution, even when you are a subscriber, and
> copyright does not care that the edition is personal. This is built for one
> reader who does not distribute it. Whether that is acceptable to each publisher
> is a judgement for you, not a clearance from this software - and I am not a
> lawyer.

### Media

Images are downloaded at ingest, not hotlinked: publisher CDNs move and a broken
image is a printing error. `ingest/media.py` stores each asset under
`data/media/<edition>/`, measures it, and rewrites `body_html` to point at the
local copy. The `media` table keeps `width`, `height`, `caption`, `credit`,
`licence` and `is_chart`. Tracking pixels (1x1, under 2 KB) are skipped; charts
and infographics are flagged so the composer does not crop them like photos.
Placement is gated on real pixels: `MediaStore.placeable()` requires >=800 px, an
aspect ratio of 1.2-2.4, and **a credit** - an uncredited image is not placeable,
which is what a real desk does.

### Coverage on a restricted network

`paperd doctor` answers "why is this source not working" and, more usefully,
"does every source still have a path to content". On a network that refuses
publishers (an egress allowlist, a corporate proxy, a firewall), the direct feed
fails with `connect failed` — nothing to fix in code. So `config/sources.yaml`
carries a top-level `fallbacks:` map naming, for each such source, the aggregator
query that covers it (`site:livemint.com`, `site:economist.com`, ...).

```
coverage: 81/81 sources have a working path (100.0%)
  direct              39
  via fallback        42
  unreachable, no fallback 0
  failing for a fixable reason 0
```

A fallback only counts if the source it points at actually answered in this run,
so the number cannot be gamed. Fallback sources carry `rights: headline_link`:
headline and dek only, which is all an aggregator grants.

A source can also be marked `deferred: true` in config: it is parked on purpose
(no feed URL yet), so `paperd doctor` reports it as `deferred` and never counts it
as a gap to fix.

The same map also expresses "this publication has no feed of its own, its content
arrives through other sources" - the Mint and Indian Express briefings, for
example, are the content of their section feeds. `paperd doctor --all` reports
those with the cause `covered` rather than counting them as missing.

### Premium and paywalled outlets

The Economist, the Wall Street Journal and the Financial Times publish free RSS
feeds, but each item is only a **headline, a one-line summary and a link** - the
article itself sits behind a metered paywall. Those sources therefore carry
`options: {fetch_body: false}`: the pipeline never requests the article page,
because what comes back is a paywall stub, and printing it would be a rights
problem rather than a technical one.

What you get from them is a `body_status` of `skipped` with a dek-length
`body_text`. That is enough for a **briefs column, a world-news ticker or an
"Also in the papers" line**, and not enough for a column. Stage 2 must treat
`word_count` under ~40 as brief material. If you hold a licence for one of these
titles, set `fetch_body: true` (and, for a subscriber cookie, extend `Fetcher`
with the appropriate header) - the code path is otherwise unchanged.

> The WSJ moved its feeds in January 2025. `feeds.a.dj.com/rss/*.xml` still
> loads but serves stories that stopped then; the current addresses are
> `feeds.content.dowjones.io/public/rss/<NAME>` with no `.xml` suffix. This repo
> uses the current ones.

`config/newsletters.yaml` - the 25 newsletters and independent publications from
the brief (The India Cable, The Signal, Scroll, The Quint, The Grey Area,
Anticipating the Unintended, India Inside Out, India: Politics Power & Public
Discourse, Get Down and Shruti, SharpSwarajya, BOOM, IndiaSpend, Article 14, The
Ken, Indian Express Briefing, Reuters Briefing, BBC Briefing, The Morning
Context, Mint Top of the Morning, The India Fix, PRS India, This Is India,
InsightNE, Filter Coffee). Each carries its home section.

> **Fill in the feed URLs.** They are registered with `url: null` and
> `enabled: false` because a publication's feed URL has to be confirmed, not
> guessed. Put in `<publication>.substack.com/feed` (or the custom-domain
> `/feed`), set `enabled: true`, then run `paperd sources verify --all`.

### Adding sources

1. `paperd sources-add --name X --homepage https://... --write` (verifies first), or
2. Edit `config/sources.yaml` (or `newsletters.yaml`) by hand, or
3. `paperd opml import feeds.opml --aggregator feedly`, or
4. `paperd opml import feeds.opml --emit-yaml >> config/sources.yaml`.

Then `paperd init` to register and `paperd sources verify` to confirm.

Per-source options:

| Option | Meaning |
|---|---|
| `fetch_body: false` | Never request the article page (paywalled outlets). The story is stored dek-only. |
| `resolve_urls: N` | Google News only: spend up to N batchexecute calls per run recovering publisher URLs. |
| `query` / `topic` | Google News and GDELT: the search string or topic feed to pull. |
| `maxrecords` / `timespan` / `sort` | GDELT DOC 2.0 query controls. |
| `keep_summary: true` | Google News only: keep the cluster text as the dek (off by default, it is a mash of rival headlines). |

---

## Schema

| Table | Purpose |
|---|---|
| `sources` | One row per fetchable origin: key, kind, url, home section, weight, `preserve_body`, options |
| `articles` | Normalised story: canonical URL (unique), title, dek, author, published_at, section + confidence, topics, word/char count, `body_text`, `body_html`, image, `content_hash`, `simhash`, `duplicate_of_id`, `body_status`, `url_status`, raw JSON |
| `feed_state` | ETag, Last-Modified, last status, error, consecutive failures, totals |
| `ingest_runs` | One row per run: counts, per-source outcome, errors |
| `duplicate_candidates` | Near-duplicate pairs with Hamming distance |
| `stories` | One row per clustered story, with its member articles and a corroboration count |
| `media` | One row per picture: source URL, stored path, dimensions, credit, and whether it passed the strict gate |
| `plan_slots` | Stage 5/6 output: the story placed in each page slot, with its fitted copy |
| `plan_rejections` | Why each story did not make the edition - the reason, not a silent drop |
| `page_fills` | How full each page of each edition actually was, measured from the finished PDF |

---

## Hand-off to stage 2

`paperd export --out data/edition.jsonl` writes one JSON object per line:

```json
{"id": 41, "title": "...", "summary": "...", "body_text": "...", "word_count": 377,
 "section": "odisha", "section_confidence": 0.72, "topics": ["judiciary"],
 "publisher": "The Hindu", "author": "Satyasundar Barik", "url": "...",
 "canonical_url": "...", "image_url": "...", "published_at": "2026-12-17T20:54:33+00:00",
 "fetched_at": "...", "language": "en", "source_key": "hindu-odisha",
 "source_weight": 1.5, "duplicate_of_id": null, "body_status": "fetched"}
```

Stage 2 needs nothing else: no database access, no adapter knowledge.

---

## Configuration

Every value is env-overridable; `.env.example` lists them all with the built-in
defaults.

| Env var | Default | Meaning |
|---|---|---|
| `PAPERD_DATABASE_URL` | `sqlite+pysqlite:///data/paperd.db` | Any SQLAlchemy URL (Postgres: `postgresql+psycopg://...`) |
| `PAPERD_CONFIG_DIR` | `config/` | Where `sources.yaml`, `newsletters.yaml`, `desks.yaml` live |
| `PAPERD_CACHE_DIR` | `data/cache/` | Google News URL resolution cache |
| `PAPERD_USER_AGENT` | `TheNewsBot/0.1 (+repo url)` | Identify your bot; put a real contact here |
| `PAPERD_CONCURRENCY` | `12` | Max concurrent requests overall |
| `PAPERD_PER_HOST_DELAY` | `2.0` | Minimum seconds between requests to one host (0 = fast path, for a personal edition) |
| `PAPERD_MEDIA_DIR` | `data/media/` | Where downloaded photographs are stored |

The edition window is one value - `EXPORT_WINDOW: 24h` in the workflow - and it drives
ingest, cluster and export, so the paper can never be built from a span the fetch did
not cover. A relative window is deliberate: if GitHub starts the run late, a relative
window leaves no gap, while two fixed timestamps would drop the minutes between them.
| `PAPERD_REQUEST_TIMEOUT` | `20` | Seconds |
| `PAPERD_MAX_RETRIES` | `3` | Attempts for 429/5xx and timeouts (connect failures fail fast) |
| `PAPERD_FETCH_BODIES` | `1` | `0` to ingest deks only |
| `PAPERD_BODY_MAX_BYTES` | `2000000` | Truncate oversized pages |
| `PAPERD_SIMHASH_THRESHOLD` | `3` | Hamming distance treated as the same story |
| `PAPERD_MAX_PER_HOST` | `3` | Max simultaneous connections to one host |
| `PAPERD_RESPECT_ROBOTS` | `1` | Obey robots.txt for article pages (Disallow = hard skip, Crawl-delay = spacing) |
| `PAPERD_ROBOTS_EXEMPT_FEEDS` | `1` | Published feeds skip the robots check (set 0 for the strictest reading) |
| `PAPERD_DEFAULT_RIGHTS` | `excerpt` | Rights for a source that does not declare one |
| `PAPERD_FETCH_MEDIA` | `1` | Download images at ingest |
| `PAPERD_MEDIA_DIR` | `data/media` | Where downloaded assets live |
| `PAPERD_IMAP_HOST` / `_PORT` / `_USER` / `_PASSWORD` | - | Lane A mailbox credentials |
| `PAPERD_PERSONAL_EDITION` | `0` | Required before personal-only material may be exported |
| `PAPERD_HTML_BACKEND` | `bs4` | HTML parser: `bs4` (forgiving), `selectolax` (Lexbor, faster), `auto` (selectolax if installed) |
| `PAPERD_LOG_LEVEL` | `INFO` | |

### Scheduling

`.github/workflows/ingest.yml` runs once a day at 06:00 IST and on demand, saves the
database to the Actions cache, and publishes the PDF as a release tagged
`The-News-DD-MM-YY` with 90-day retention. For a real deployment, point the same
command at Postgres and a persistent disk:

```bash
*/15 * * * * cd /srv/the-news && PAPERD_DATABASE_URL=postgresql+psycopg://... paperd ingest --since 3h
```

Watch `feed_state.consecutive_failures` - three in a row means a feed changed its
URL or blocked you.

---

## Testing

```bash
pytest            # 290 tests, offline, no network
```

Fixtures in `tests/fixtures/` are real trimmed feeds (The Hindu, TOI, Google
News, Bing) plus synthetic Substack, GDELT, OPML and a publisher page with a full
set of furniture. The pipeline test drives the real code path through
`httpx.MockTransport` against a real SQLite file, and covers 304 handling,
body fetching, newsletter bodies, wire-copy flagging, dry runs, `--since`, future
timestamps and a failed source not stopping the run.

`test_backends.py` is the contract between the two HTML parsers: the same fixtures
must produce identical column text, identical metadata and identical boilerplate
removal on both, and the bs4 fallback is tested by pretending selectolax is
missing. Every extraction test in `test_extract.py` runs once per installed
backend.

### Continuous integration

| Workflow | Trigger | Does |
|---|---|---|
| `.github/workflows/ci.yml` | push to `main`, every PR, manual | **lint** (ruff error rules + `compileall`), **test** (pytest on 3.11 and 3.12, plus a CLI smoke run of `init`/`sources list`/`desks`), **package** (`python -m build`, artifact) |
| `.github/workflows/ingest.yml` | every 3 hours, manual with `since`/`limit` inputs | restores the database and the Google News resolution cache, runs `ingest`, prints `stats` and `runs`, exports `data/edition.jsonl`, saves the cache and uploads the database + JSONL as artifacts for 14 days |

No secrets are needed: every source is a public feed. To move a deployment to
Postgres, set `PAPERD_DATABASE_URL` as a repository secret and drop the
`upload-artifact` step.

---

## Known limits

Honest list, measured rather than hoped for.

* **103 boxes clip their last paragraph.** The largest remaining defect. With the
  clamp in place, over-allotted copy is clipped at the box's foot instead of printed
  over the story below. The fix is the composer giving a picture story fewer words per
  slot; the gate reports it on every run as a quality finding, not a blocker.
* **Fill is 93.1% mean, not 95%.** The gate's target is 95-98.5%; the current edition
  measures below it, so `paperd fill` fails and the workflow refuses to publish until
  it is raised. That is the gate doing its job.
* **No paywall circumvention.** The ingest fetches what a feed offers and what a
  public page serves; it never logs in, replays a cookie or touches an archive.
  robots.txt *is* obeyed. Confirm you have the right to republish each source before
  printing it - that is an operator decision, and stage 2 records the rights status
  per source. The Economist, WSJ and FT are configured dek-only for exactly this
  reason.
* **25 sources answer 403 from datacenter IPs** (Indian Express, Business Standard,
  most Substacks). They work from a residential connection or via the IMAP lane. Four
  return 404 (`prs-india`, `insight-ne`, `scroll-india-fix`, `common-ground`).
  `paperd doctor` reports coverage by cause rather than pretending.
* **Sandbox egress blocks the picture hosts** (`th-i.thgim.com`, `static.toiimg.com`),
  so photographs can only be fetched on CI or a normal machine. `paperd media` backfills
  anything missed; the run drains up to 2000 stories a pass.
* **Near-duplicate search is in-memory over the last 5 days** (max 5,000 rows). Fine at
  ~1,000 stories/day; beyond that, add SimHash banding or a vector index.
* **The wheel ships no config.** `config/*.yaml` lives in the checkout, not in the
  package: run the CLI from a clone. Without the files the desk classifier falls back to
  its built-in defaults and no sources load - it degrades, it does not crash.
* **English only** in the current taxonomy; the schema has a `language` column and the
  extractor is Unicode-safe, so an Odia edition is a config problem, not a rewrite.
* **Scheduled runs can be late.** GitHub delays cron by up to ~15 minutes at busy times,
  and disables schedules after 60 days of repository inactivity. Any commit re-enables
  it.

## Roadmap

Done, in the order it was built:

1. **Ingest and normalise** - 167 sources, extraction ladder, robots, dedupe.
2. **Cluster, enrich, editorial** - stories, novelty, allocation with a reason per
   rejection.
3. **Copy desk** - house style, fitted to column inches, never trimmed against the
   operator's wishes.
4. **Layout** - column flow, variety mix, continuation chains.
5. **Render** - broadsheet PDF, photographs at 300 dpi, ~6 MB an edition.
6. **Measure, gate, fill** - box fill, blockers, and column depth recorded per edition.
7. **Publishing** - a release every morning at 06:00 IST, 90-day retention.

Next, in the order I would take them:

1. **Stop the clipping.** 103 boxes lose their last paragraph. The composer must give a
   picture story fewer words per slot rather than letting the copy overrun, which is
   also the shortest route to 95% fill.
2. **Fill measurement that counts pictures.** `paperd fill` reads words only, so a
   column filled by a photograph measures as empty. It should count the union of text
   and image intervals per column.
3. **One fill definition.** `qa.measure`, `autofit._page_fill` and `_pack_columns.fill_of`
   still mean three different things. They should all defer to the PDF measurement.
4. **A geometric overlap check in the gate.** Nothing currently measures collisions; an
   edition could publish with text on text and the gate would pass it.
5. **Delete `_pack()`.** The row packer is dead code - nothing calls it - and it carries
   its own copy of the continuation reconciliation, which is how a fix once landed in
   the wrong function.

## License

MIT.
