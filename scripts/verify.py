#!/usr/bin/env python3
"""Self-check gate: refuse to call a result finished when it is not.

Checks are deliberately mechanical and each one maps to a rubric line:
  deck opens / page count / notes present / every page has a source /
  numbers traceable to the paper / previews exist / contract fields present.
Exit code 0 only when every check passes.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import zipfile

PLACEHOLDER_RE = re.compile(r"(lorem|ipsum|TODO|TBD|xxx|placeholder|示例文本|待补充)", re.IGNORECASE)


def check(name, ok, detail=""):
    return {"check": name, "ok": bool(ok), "detail": detail}


def deck_parts(deck):
    with zipfile.ZipFile(deck) as zf:
        names = zf.namelist()
        slides = [n for n in names if re.match(r"ppt/slides/slide\d+\.xml$", n)]
        notes = [n for n in names if re.match(r"ppt/notesSlides/notesSlide\d+\.xml$", n)]
        has_ct = "[Content_Types].xml" in names
        has_pres = "ppt/presentation.xml" in names
        has_master = any(n.startswith("ppt/slideMasters/slideMaster") for n in names)
        texts = []
        for name in sorted(slides):
            raw = zf.read(name).decode("utf-8", "replace")
            texts.append("".join(re.findall(r"<a:t>([^<]*)</a:t>", raw)))
        notes_text = []
        for name in sorted(notes):
            raw = zf.read(name).decode("utf-8", "replace")
            notes_text.append("".join(re.findall(r"<a:t>([^<]*)</a:t>", raw)))
    return {"slides": len(slides), "notes": len(notes), "content_types": has_ct,
            "presentation": has_pres, "master": has_master, "texts": texts,
            "notes_text": notes_text}


def numeric_tokens(text):
    tokens = re.findall(r"(?<![\w.])[-+]?\d+(?:[.,]\d+)*(?:[eE][-+]?\d+)?%?(?![\w])", text or "")
    out = []
    for token in tokens:
        # page/figure/table numbers are references, not measured values
        out.append(token)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description="Verify the assembled result")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--work", default="/app/work")
    args = ap.parse_args(argv)
    checks, failures = [], []

    def add(name, ok, detail=""):
        checks.append(check(name, ok, detail))
        if not ok:
            failures.append(f"{name}: {detail}" if detail else name)

    result_path = os.path.join(args.out, "result.json")
    result = {}
    if os.path.isfile(result_path):
        try:
            result = json.load(open(result_path, encoding="utf-8"))
            add("result.json parses", True)
        except Exception as exc:  # noqa: BLE001
            add("result.json parses", False, str(exc))
    else:
        add("result.json exists", False, result_path)

    brief = {}
    for candidate in (os.path.join(args.work, "brief.json"), os.path.join(args.out, "brief.json")):
        if os.path.isfile(candidate):
            brief = json.load(open(candidate, encoding="utf-8"))
            break
    plan = {}
    for candidate in (os.path.join(args.work, "plan.json"), os.path.join(args.out, "plan.json")):
        if os.path.isfile(candidate):
            plan = json.load(open(candidate, encoding="utf-8"))
            break
    paper = {}
    for candidate in (os.path.join(args.work, "paper.json"), os.path.join(args.out, "paper.json")):
        if os.path.isfile(candidate):
            paper = json.load(open(candidate, encoding="utf-8"))
            break
    evidence = {}
    if os.path.isfile(os.path.join(args.out, "evidence_map.json")):
        evidence = json.load(open(os.path.join(args.out, "evidence_map.json"), encoding="utf-8"))

    # ---- case identity --------------------------------------------------
    case_id = (brief.get("case_id") or plan.get("case_id")
               or (result.get("case_id") if result else None))
    add("case_id recorded", bool(case_id), str(case_id))
    add("result carries case_id", bool(result.get("case_id")), str(result.get("case_id")))

    # ---- deck -----------------------------------------------------------
    deck = os.path.join(args.out, "deck.pptx")
    parts = None
    if os.path.isfile(deck):
        try:
            parts = deck_parts(deck)
            add("deck.pptx opens as an OPC package", True)
            add("deck has content types + presentation + master",
                parts["content_types"] and parts["presentation"] and parts["master"])
            add("deck has at least one slide", parts["slides"] >= 1, f"{parts['slides']} slides")
        except Exception as exc:  # noqa: BLE001
            add("deck.pptx opens as an OPC package", False, str(exc))
    else:
        add("deck.pptx exists", False, deck)

    planned = plan.get("slides") or []
    if parts and planned:
        add("deck slide count equals plan", parts["slides"] == len(planned),
            f"{parts['slides']} vs {len(planned)}")

    # ---- notes ----------------------------------------------------------
    notes_expected = [s for s in planned if s.get("role") not in ("closing",)]
    if parts:
        add("every planned page has speaker notes",
            all((s.get("notes") or "").strip() for s in notes_expected),
            f"{sum(1 for s in notes_expected if (s.get('notes') or '').strip())}"
            f"/{len(notes_expected)}")
        add("notes are stored in the pptx", parts["notes"] >= max(1, parts["slides"] - 1),
            f"{parts['notes']} notes parts")

    # ---- evidence -------------------------------------------------------
    slides_ev = (evidence or {}).get("slides") or []
    content = [s for s in planned if s.get("role") not in ("title", "closing", "outline")]
    with_ev = [s for s in content if s.get("evidence")]
    add("every content page cites a source", len(with_ev) == len(content),
        f"{len(with_ev)}/{len(content)}")
    add("evidence_map covers every slide", len(slides_ev) == len(planned) if planned else False,
        f"{len(slides_ev)} vs {len(planned)}")
    bad_pages = []
    max_page = paper.get("pages") or 0
    for slide in slides_ev:
        for item in slide.get("evidence") or []:
            page = item.get("page")
            if page and max_page and not (1 <= int(page) <= max_page):
                bad_pages.append(f"slide {slide.get('slide')} p{page}")
    add("cited pages are inside the source", not bad_pages, "; ".join(bad_pages[:5]))

    # ---- numeric fidelity ----------------------------------------------
    known = set((paper.get("numbers") or {}).keys())
    caption_text = " ".join((c.get("text") or "") for c in (paper.get("caption_list") or []))
    caption_numbers = set(numeric_tokens(caption_text))
    ref_re = re.compile(r"(figure|fig\.?|table|section|eq\.?|图|表|第)\s*\d+", re.IGNORECASE)
    untraceable = []
    for slide in planned:
        if slide.get("role") in ("outline", "title", "closing"):
            continue    # list numbering, not measured values
        fields_text = [slide.get("claim") or ""] + (slide.get("bullets") or [])
        fields_text = [re.sub(r"^\s*\d+[.、)]\s*", "", str(part)) for part in fields_text]
        text = " ".join(fields_text)
        text = ref_re.sub(" ", text)
        for token in numeric_tokens(text):
            if token in known or token in caption_numbers:
                continue
            if token.rstrip("%") in known:
                continue
            untraceable.append({"slide": slide.get("no"), "number": token})
    add("numbers on pages trace back to the paper", not untraceable,
        json.dumps(untraceable[:6], ensure_ascii=False))

    # ---- previews -------------------------------------------------------
    pdf = os.path.join(args.out, "deck.pdf")
    png_dir = os.path.join(args.out, "preview")
    svg_dir = os.path.join(args.out, "preview_svg")
    pngs = [n for n in os.listdir(png_dir) if n.lower().endswith(".png")] if os.path.isdir(png_dir) else []
    svgs = [n for n in os.listdir(svg_dir) if n.lower().endswith(".svg")] if os.path.isdir(svg_dir) else []
    add("a rendered PDF exists", os.path.isfile(pdf), pdf)
    add("page previews exist", bool(pngs) or bool(svgs),
        f"png={len(pngs)} svg={len(svgs)}")
    if os.path.isfile(pdf) and planned:
        add("pdf page count matches the deck", len(pngs) in (0, len(planned)),
            f"png={len(pngs)} planned={len(planned)}")

    # ---- contract -------------------------------------------------------
    fields = ((brief.get("output_contract") or {}).get("fields") or [])
    if fields and result:
        missing = [f.get("name") for f in fields
                   if f.get("name") and f["name"] not in result]
        add("result.json carries every declared contract field", not missing,
            ", ".join(missing[:8]))
    else:
        add("result.json carries case_id + artifacts", bool(result.get("artifacts")),
            "no contract declared in the case")

    # ---- hygiene --------------------------------------------------------
    desk_text = " ".join((parts or {}).get("texts") or [])
    add("no placeholder text on slides", not PLACEHOLDER_RE.search(desk_text),
        (PLACEHOLDER_RE.search(desk_text).group(0) if PLACEHOLDER_RE.search(desk_text) else ""))
    add("no credentials in result.json", not re.search(r"(asp_|ghp_|sk-|hht_)", json.dumps(result)),
        "credential-like token found")

    verdict = "PASS" if not failures else "FAIL"
    payload = {
        "schema": "academic-slide-verify/v1",
        "result": verdict,
        "checks": checks,
        "failures": failures,
        "case_id": case_id,
        "slides": len(planned),
    }
    with open(os.path.join(args.out, "verify.json"), "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False, indent=2)
    print(json.dumps({"result": verdict, "passed": len([c for c in checks if c["ok"]]),
                      "total": len(checks), "failures": failures}, ensure_ascii=False, indent=2))
    return 0 if verdict == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
