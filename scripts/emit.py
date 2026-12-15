#!/usr/bin/env python3
"""Assemble result.json (the verifier-facing contract) and REPORT.md.

The platform asks for "result.json with all original output_contract fields and
case_id".  Case files in the wild either declare a contract or not, so:
  * every declared field is written twice — at the top level and under
    `output_contract` — because readers differ on which one they look at;
  * a field this skill cannot resolve is set to null and listed in
    `output_contract_unresolved` instead of being filled with a guess.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import sys
from datetime import datetime, timezone


def sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def load(path, default=None):
    if path and os.path.isfile(path):
        try:
            return json.load(open(path, encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return default
    return default


def artifact_entry(path, kind):
    return {
        "path": os.path.abspath(path),
        "kind": kind,
        "bytes": os.path.getsize(path),
        "sha256": sha256(path),
        "exists": True,
    }


def collect_artifacts(outdir):
    wanted = [
        ("deck.pptx", "editable_presentation"),
        ("deck.pdf", "rendered_pdf"),
        ("evidence_map.json", "page_evidence_map"),
        ("build_log.json", "build_log"),
        ("render_report.json", "render_report"),
        ("page_diff.json", "page_diff"),
        ("SPEAKER_NOTES.md", "speaker_notes_markdown"),
        ("plan.json", "narrative_plan"),
        ("paper.json", "extracted_source"),
        ("brief.json", "input_brief"),
        ("theme.json", "theme"),
        ("REPORT.md", "human_report"),
    ]
    found = []
    for name, kind in wanted:
        path = os.path.join(outdir, name)
        if os.path.isfile(path):
            found.append(artifact_entry(path, kind))
    preview = os.path.join(outdir, "preview")
    if os.path.isdir(preview):
        for name in sorted(os.listdir(preview)):
            if name.lower().endswith(".png"):
                found.append(artifact_entry(os.path.join(preview, name), "page_preview"))
    svg = os.path.join(outdir, "preview_svg")
    if os.path.isdir(svg) and not any(a["kind"] == "page_preview" for a in found):
        for name in sorted(os.listdir(svg)):
            if name.lower().endswith(".svg"):
                found.append(artifact_entry(os.path.join(svg, name), "page_preview_svg"))
    return found


def semantic_values(plan, paper, brief, render, evidence, artifacts, status="success"):
    deck = next((a for a in artifacts if a["kind"] == "editable_presentation"), None)
    pdf = next((a for a in artifacts if a["kind"] == "rendered_pdf"), None)
    pngs = [a for a in artifacts if a["kind"] in ("page_preview", "page_preview_svg")]
    slides = plan.get("slides") or []
    return {
        "case_id": brief.get("case_id") or plan.get("case_id"),
        "title": (slides[0].get("claim") if slides else None) or plan.get("title"),
        "deck": deck["path"] if deck else None,
        "deck_path": deck["path"] if deck else None,
        "pptx": deck["path"] if deck else None,
        "presentation": deck["path"] if deck else None,
        "pdf": pdf["path"] if pdf else None,
        "export_pdf": pdf["path"] if pdf else None,
        "preview": [p["path"] for p in pngs],
        "previews": [p["path"] for p in pngs],
        "slides": slides,
        "slide_count": len(slides),
        "outline": [{"no": s.get("no"), "role": s.get("role"), "claim": s.get("claim")}
                    for s in slides],
        "speaker_notes": {str(s.get("no")): s.get("notes") for s in slides},
        "notes": {str(s.get("no")): s.get("notes") for s in slides},
        "speaker_notes_file": next(
            (a["path"] for a in artifacts if a["kind"] == "speaker_notes_markdown"), None),
        "page_roles": [{"slide": s.get("no"), "role": s.get("role")} for s in slides],
        "evidence": evidence.get("slides") if evidence else None,
        "evidence_map": evidence.get("slides") if evidence else None,
        "citations": evidence.get("slides") if evidence else None,
        "sources": evidence.get("slides") if evidence else None,
        "render": render,
        "render_report": render,
        "qc": render,
        "quality": {"render_status": render.get("status"),
                    "pages": render.get("pages"),
                    "fonts": render.get("fonts"),
                    "text_match": (render.get("text_match") or {}).get("ratio")},
        "language": plan.get("language"),
        "audience": plan.get("audience"),
        "duration": plan.get("duration"),
        "status": status,
        "run_status": status,
        "case_status": status,
    }


def map_contract(fields, values):
    resolved, unresolved = {}, []
    for field in fields or []:
        name = field.get("name") if isinstance(field, dict) else str(field)
        if not name:
            continue
        key = name.strip()
        if key in values and values[key] is not None:
            resolved[name] = values[key]
            continue
        lowered = key.lower()
        match = None
        for candidate, value in values.items():
            if value is None:
                continue
            if lowered == candidate or lowered.replace("-", "_") == candidate:
                match = value
                break
        if match is None:
            for pattern, candidate in (
                (("slide", "deck", "ppt", "page"), "slides"),
                (("note", "speaker", "讲稿"), "speaker_notes"),
                (("evidence", "source", "citation", "证据", "定位"), "evidence"),
                (("pdf",), "pdf"),
                (("preview", "png", "render", "导出"), "previews"),
                (("status", "state"), "status"),
                (("summary", "abstract", "概述"), None),
                (("limit", "局限"), None),
            ):
                if any(token in lowered for token in pattern) and candidate:
                    match = values.get(candidate)
                    break
        if match is None:
            unresolved.append(name)
        else:
            resolved[name] = match
    return resolved, unresolved


def write_report(outdir, plan, paper, render, evidence, errors):
    slides = plan.get("slides") or []
    lines = [
        f"# {slides[0].get('claim') if slides else 'Presentation'}",
        "",
        f"- case: `{plan.get('case_id')}`",
        f"- pages: **{len(slides)}**",
        f"- language: `{plan.get('language')}`",
        f"- template: `{(render or {}).get('template') or 'built-in skeleton'}`",
        f"- render: `{(render or {}).get('status')}`"
        f" ({len((render or {}).get('png') or [])} PNG previews)",
        "",
        "## Page plan and evidence",
        "",
        "| # | role | claim | source pages |",
        "|-|-|-|-|",
    ]
    for slide in slides:
        pages = sorted({e.get("page") for e in (slide.get("evidence") or []) if e.get("page")})
        claim = (slide.get("claim") or "").replace("|", "/")[:90]
        lines.append(f"| {slide.get('no')} | {slide.get('role')} | {claim} | "
                     f"{', '.join(map(str, pages)) or '—'} |")
    lines += ["", "## Checks", ""]
    checks = {
        "pages == planned slides": (render or {}).get("pages") == len(slides),
        "every page has speaker notes": all((s.get("notes") or "").strip() for s in slides),
        "every content page cites a source": all(
            (s.get("evidence") or []) for s in slides if s.get("role") not in ("title", "closing", "outline")),
        "render status": (render or {}).get("status"),
        "text match ratio": ((render or {}).get("text_match") or {}).get("ratio"),
        "render warnings": (render or {}).get("warnings"),
        "build/verify errors": errors,
    }
    for key, value in checks.items():
        lines.append(f"- **{key}**: {value}")
    sections = paper.get("sections") or []
    if sections:
        lines += ["", "## Source structure", ""]
        for section in sections:
            lines.append(f"- `{section['name']}` p.{section.get('start_page')}"
                         f"–{section.get('end_page')} ({len(section.get('paras') or [])} paragraphs)")
    path = os.path.join(outdir, "REPORT.md")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return path


def write_speaker_notes(outdir, plan):
    """A standalone script, so the talk can be rehearsed without opening the deck."""
    slides = plan.get("slides") or []
    lines = ["# Speaker notes", "",
             f"- case: `{plan.get('case_id')}`",
             f"- pages: {len(slides)}", ""]
    for slide in slides:
        title = (slide.get("claim") or "").replace("\n", " ")
        lines.append(f"## {slide.get('no')}. {title}")
        lines.append("")
        role = slide.get("role")
        lines.append(f"*role: {role}*")
        lines.append("")
        notes = (slide.get("notes") or "").strip()
        lines.append(notes if notes else "(no notes)")
        pages = sorted({e.get("page") for e in (slide.get("evidence") or []) if e.get("page")})
        if pages:
            lines.append("")
            lines.append("Evidence: page " + ", ".join(map(str, pages)))
        lines.append("")
    path = os.path.join(outdir, "SPEAKER_NOTES.md")
    with open(path, "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    return path


def snapshot(outdir, version="v1"):
    """Keep a small, hash-only version record so iterations stay comparable."""
    vdir = os.path.join(outdir, "versions", version)
    os.makedirs(vdir, exist_ok=True)
    manifest = {"version": version,
                "created_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
                "files": {}}
    for name in ("deck.pptx", "deck.pdf", "evidence_map.json", "plan.json", "render_report.json"):
        path = os.path.join(outdir, name)
        if os.path.isfile(path):
            manifest["files"][name] = {"sha256": sha256(path), "bytes": os.path.getsize(path)}
    with open(os.path.join(vdir, "manifest.json"), "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=2)
    return manifest


def main(argv=None):
    ap = argparse.ArgumentParser(description="Emit result.json and REPORT.md")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--version", default="v1")
    args = ap.parse_args(argv)

    os.makedirs(args.out, exist_ok=True)
    brief = load(os.path.join(args.work, "brief.json"), {})
    paper = load(os.path.join(args.work, "paper.json"), {})
    plan = load(os.path.join(args.work, "plan.json"), {})
    evidence = load(os.path.join(args.out, "evidence_map.json"), {})
    render = load(os.path.join(args.out, "render_report.json"), {})
    build_log = load(os.path.join(args.out, "build_log.json"), {})
    page_diff = load(os.path.join(args.out, "page_diff.json"), {})
    verify = load(os.path.join(args.out, "verify.json"), {})

    # keep the intermediate JSON next to the deliverables so a reviewer can rerun
    for name in ("brief.json", "paper.json", "plan.json", "theme.json"):
        src = os.path.join(args.work, name)
        if os.path.isfile(src):
            shutil.copyfile(src, os.path.join(args.out, name))

    notes_path = write_speaker_notes(args.out, plan)
    artifacts = collect_artifacts(args.out)
    notes_present = all((s.get("notes") or "").strip() for s in (plan.get("slides") or []))
    status = "success"
    if not artifacts or not plan.get("slides"):
        status = "failed"
    elif render and render.get("status") in ("unavailable", "failed"):
        status = "partial"
    elif (verify or {}).get("result") == "FAIL":
        status = "partial"
    elif build_log.get("trimmed_bullets"):
        status = "success"

    uncertainty = []
    limitations = []
    if (render or {}).get("status") != "ok":
        limitations.append("Export preview is not fully verified: "
                           + "; ".join((render or {}).get("warnings") or ["renderer unavailable"]))
    if not (brief.get("output_contract") or {}).get("declared"):
        uncertainty.append("The case file declared no output_contract; a default field set "
                           "is emitted and marked as such.")
    if build_log.get("trimmed_bullets"):
        uncertainty.append(f"{build_log['trimmed_bullets']} bullet(s) were trimmed to fit the "
                           "page box; see build_log.json for exactly which.")
    if (verify or {}).get("result") == "FAIL":
        uncertainty.append("Self-check reported failures: "
                           + json.dumps((verify or {}).get("failures") or [])[:400])
    if not paper.get("images"):
        limitations.append("No figure image could be extracted from the source; figure pages "
                           "cite the caption and page instead of showing a fabricated picture.")
    limitations.append("Narrative judgements (what to keep, page order) are produced by rules in "
                       "plan.py and are reviewable in plan.json; they are not a substitute for the "
                       "author's judgement.")

    values = semantic_values(plan, paper, brief, render, evidence, artifacts, status)
    values["page_diff"] = page_diff or None
    contract_fields = ((brief.get("output_contract") or {}).get("fields") or [])
    resolved, unresolved = map_contract(contract_fields, values)

    result = {
        "schema": "academic-slide-result/v1",
        "case_id": brief.get("case_id") or plan.get("case_id"),
        "status": status,
        "status_detail": {
            "deliverable": "editable deck + rendered previews + page evidence map",
            "notes_present": notes_present,
            "render_status": (render or {}).get("status"),
            "self_check": (verify or {}).get("result"),
        },
        "inputs": {
            "case_file": brief.get("case_file"),
            "paper": (brief.get("paper") or {}).get("path"),
            "template": (brief.get("template") or {}).get("path"),
            "starting_deck": (brief.get("starting_deck") or {}).get("path"),
            "paper_sha256": (brief.get("paper") or {}).get("sha256"),
        },
        "artifacts": artifacts,
        "deliverables": {
            "deck_pptx": values["deck"],
            "deck_pdf": values["pdf"],
            "previews": values["previews"],
            "evidence_map": os.path.abspath(os.path.join(args.out, "evidence_map.json")),
            "report": os.path.abspath(os.path.join(args.out, "REPORT.md")),
        },
        "slide_plan": plan,
        "evidence_map": evidence.get("slides"),
        "render": render,
        "page_diff": page_diff,
        "versions": snapshot(args.out, args.version),
        "checks": (verify or {}).get("checks"),
        "uncertainty": uncertainty,
        "limitations": limitations,
        "warnings": (brief.get("warnings") or []),
        "output_contract": resolved,
        "output_contract_unresolved": unresolved,
        "output_contract_source": (brief.get("output_contract") or {}).get("source"),
    }
    result["deliverables"]["speaker_notes"] = notes_path
    result.update({name: value for name, value in resolved.items()
                   if name not in result})
    if "status" in resolved:
        result["status"] = resolved["status"]

    report_path = write_report(args.out, plan, paper, render, evidence,
                               (verify or {}).get("failures") or [])
    result["deliverables"]["report"] = report_path
    with open(os.path.join(args.out, "result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)
    print(json.dumps({
        "status": status,
        "result": os.path.abspath(os.path.join(args.out, "result.json")),
        "report": report_path,
        "artifacts": len(artifacts),
        "contract_fields": len(resolved),
        "unresolved": unresolved,
        "uncertainty": len(uncertainty),
        "limitations": len(limitations),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
