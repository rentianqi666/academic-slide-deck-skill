---
name: academic-slide-deck
description: "Turn a research paper or report into an editable, evidence-mapped academic slide deck: plan the page-level narrative, fill a real template's placeholders, keep every number traceable to its source page, add speaker notes, and export PDF/PNG that are checked for overflow and font substitution. Use when a case supplies a paper plus (optionally) a template and asks for a presentation, 学术汇报, 组会/开题/答辩 slides, a .pptx, or a result.json with output_contract fields. Triggers: 'make a slide deck from this paper', 'academic presentation', 'generate pptx', '讲稿', '汇报', '/input/case.json', 'result.json', 'page-level evidence'. Not for: paper writing, literature review, chart-design algorithms, or editing an arbitrary deck without a source paper."
---

# Academic slide deck (evidence-mapped, template-aware)

Build one talk from one paper, with every page pointing back at where its
content came from. The deck is a real `.pptx` (editable), the previews are a
real PDF/PNG export, and `result.json` records the page-level evidence map,
the render check, and an honest status.

## 1. Run it

```bash
python3 /skills/weekly-skill/scripts/run_all.py \
  --case /input/case.json --task /input/task.md \
  --out /app/output --work /app/work
```

That single command runs probe → extract → fonts → plan → build → render → emit →
verify and prints a summary ending in `"verify": "PASS"`. Everything else in
this file explains what it did and how to intervene.

Useful flags:

| flag | when |
|-|-|
| `--template PATH` | force a specific master `.pptx` (otherwise the case's own template field is used) |
| `--slides N` | force the page count (otherwise the case's slide count, else 10–14 by paper length) |
| `--plan PATH` | rebuild from a plan you edited, instead of re-drafting |
| `--skip-render` | source-only run when no office renderer exists |

## 2. Input: read the case, do not assume it

`/input/case.json` has no fixed schema across cases. `probe.py` therefore walks
every string in the JSON tree, resolves it against `/input`, and classifies by
extension first, key name second. It records the JSON pointer of everything it
decided, so the choice is auditable rather than magic.

| role | how it is found |
|-|-|
| source paper | `.pdf` / `.docx` / `.md` / `.txt` / `.tex` / `.html` under a key like `paper`, `source`, `pdf`, `material` |
| template | `.pptx` / `.potx` under `template`, `master`, `theme`, `模板` |
| starting deck | other `.pptx` under `deck`, `draft`, `starting_deck` |
| figures / tables | image and csv/xlsx paths anywhere in the case |
| constraints | `slide_count`, `audience`, `duration`, `language` and their synonyms |
| output contract | `output_contract`, `outputContract`, `contract`, `required_outputs`, `output_fields`, `交付` (dict, list, or name→description map) |

If the case is unreadable, `probe.py` still writes a brief with the failure
recorded and falls back to scanning `/input`; it never invents a source.

## 3. Output: what lands in `/app/output`

```
/app/output/
├── result.json          # case_id + every output_contract field + status/uncertainty
├── deck.pptx            # editable deck, placeholders inherited from the template
├── deck.pdf             # real export of that pptx
├── preview/slide-NN.png # one PNG per page
├── evidence_map.json    # page -> claim -> bullets -> source page/section/quote
├── SPEAKER_NOTES.md     # the same notes as a standalone rehearsal script
├── build_log.json       # layout used, font sizes, bullets trimmed to fit
├── render_report.json   # page count, fonts, overflow, text-match ratio
├── page_diff.json       # per page: planned text vs text found in the exported PDF
├── verify.json          # the self-check gate (PASS/FAIL per item)
├── REPORT.md            # human-readable summary
├── plan.json / paper.json / brief.json   # intermediate, kept for re-runs
└── versions/v1/manifest.json              # hashes for iteration bookkeeping
```

`result.json` writes every declared contract field **twice** — at the top level
and under `output_contract` — because verifiers differ on which they read. A
field the skill cannot resolve is `null` and listed in
`output_contract_unresolved`; it is never filled with a guess.

## 4. The page logic (`plan.py`)

Each page gets a **role**, a one-line **claim**, 3–5 **bullets**, **speaker
notes**, and **evidence**. The canonical storyline is:

```
title → outline → background(question) → method → [figure] →
results ×N → [analysis] → limits → conclusion → closing
```

Rules the planner follows, in priority order:

1. one claim per page, taken verbatim from a source sentence and shortened at a
   clause boundary (never at a number);
2. results pages are grouped per figure/table caption when the paper has them,
   otherwise in reading order; a thin results section is not spread over four
   pages;
3. the limits page only uses sentences that state a limit or scope; when the
   paper has no limitations section the page is titled "Scope of validity" and
   the notes say it was derived, not quoted;
4. every bullet keeps the locator of the sentence it came from, so
   `evidence_map.json` is a check, not a decoration.

Edit `/app/work/plan.json` and rerun with `--plan /app/work/plan.json` to change
the talk without touching code. This is the recommended way to apply a human or
agent judgement call about what deserves a page.

## 5. Template inheritance (`build.py` + `scripts/decklib`)

The builder never repaints a template. For each role it picks the layout whose
**name and placeholder structure** match (e.g. `Title and Content` for a
bullets page, `Section Header` for the conclusion), then writes content into
that layout's own placeholders, so fonts, colours and geometry are inherited
`slide → layout → master`.

* placeholder geometry is resolved from the layout, then from the master —
  templates often keep it only on the master;
* "vertical", "caption" and other near-miss layouts are scored down, because
  they are the classic cause of a 3-inch-wide talk slide;
* when no template is supplied, a bundled skeleton (six semantic layouts, 16:9)
  is written from plain XML, so the skill still works with zero binary assets;
* the deck is written by `decklib/pure.py` — standard library only, no
  python-pptx dependency — so it runs in a bare image.

## 6. Fidelity: numbers, figures, notes

* **Numbers**: `verify.py` extracts every numeric token from claims and bullets
  and requires it to exist in the source text (or in a figure/table caption).
  `Figure 3`/`Table 2`/section references are excluded from this check. A number
  that cannot be traced fails the gate.
* **Figures**: only real extracted images are placed (embedded bitmaps, or a
  rendered source page when the figure is vector). If nothing can be extracted,
  the page cites the caption and page and the limitation is stated in
  `result.json`; no chart is ever invented.
* **Notes**: every page except the closing gets notes containing the talking
  points plus `Source: page N`.

## 7. Export and render check (`render.py`)

`pptx → pdf → png` through LibreOffice (or any `soffice`/`libreoffice` on PATH),
then three checks that catch the failures this task is scored on:

| check | failure it catches |
|-|-|
| PDF page count == slide count | a page silently dropped by the exporter |
| fonts in the PDF vs fonts the deck asks for | silent substitution / missing CJK font |
| text blocks outside the page box | overflow and clipped text |
| planned text present on the rendered page | content that vanished at export |

No renderer installed? The stage records `status: unavailable`, writes a
schematic SVG per page so the pages are still inspectable, and `result.json`
marks the result `partial` — it does not pretend the PDF exists.

## 8. Failure handling

| situation | behaviour |
|-|-|
| `case.json` missing / invalid JSON | warning recorded, `/input` scanned, pipeline continues if material exists |
| no readable paper | `result.json` written with `status: failed` and the reason; no deck claimed |
| PDF text backend missing | tries `pdftotext`, `pypdf`, `fitz`, `pdfminer` in order, records which one worked |
| template unreadable | falls back to the bundled skeleton and records the substitution |
| text does not fit a placeholder | font step-down, then trailing bullets trimmed; every trim is in `build_log.json` |
| figures cannot be extracted | caption + page citation instead of a fabricated image |
| no office renderer | `partial` status + SVG page cards + explicit limitation |
| contract field unknown | `null` + `output_contract_unresolved` |

## 9. Self-check before you report success

```bash
python3 /skills/weekly-skill/scripts/verify.py --out /app/output --work /app/work
```

Exit code 0 and `"result": "PASS"` mean: the deck opens as an OPC package,
page count matches the plan, every planned page has notes and a source, cited
pages are inside the source, numbers trace back to the paper, previews exist,
and the declared contract fields are present. Fix `plan.json` and rebuild if it
fails; do not report a deck that fails this gate.

## 10. Files

| path | job |
|-|-|
| `scripts/run_all.py` | one-command pipeline, writes `run_summary.json` |
| `scripts/probe.py` | tolerant case reader → `brief.json` |
| `scripts/extract.py` | PDF/text → sections, sentences, captions, numbers → `paper.json` |
| `scripts/fonts.py` | detect installed fonts, write the theme's latin/CJK families → `theme.json` |
| `scripts/plan.py` | narrative plan → `plan.json` |
| `scripts/build.py` | plan + template → `deck.pptx`, `evidence_map.json`, `build_log.json` |
| `scripts/render.py` | export + checks → `deck.pdf`, `preview/*.png`, `render_report.json` |
| `scripts/emit.py` | contract output → `result.json`, `REPORT.md`, version manifest |
| `scripts/verify.py` | gate → `verify.json` |
| `scripts/decklib/pure.py` | standard-library OOXML writer (template or skeleton) |
| `references/` | case schema, template rules, evidence model, troubleshooting |
| `examples/` | a synthetic input and the command that reproduces it |

Runtime needs Python 3.8+ standard library only; `pypdf`/`fitz`/`pdftotext`
improve PDF handling and LibreOffice improves previews, but none of them is
required for a valid result.
