#!/usr/bin/env python3
"""Export the deck and check the export, not just the source file.

Pipeline: pptx -> pdf (office renderer) -> png per page (poppler or PyMuPDF),
then three checks that catch the classic export failures:
  * page count differs from slide count          -> export lost/added pages
  * fonts in the PDF differ from the deck's      -> silent font substitution
  * a text block outside the page box            -> overflow / clipping

If no renderer exists the script says so instead of pretending: status
"unavailable", with the reason recorded for result.json.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile


def run(cmd, timeout=300, env=None):
    try:
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              timeout=timeout, env=env, check=False)
        return proc.returncode, proc.stdout.decode("utf-8", "replace"), proc.stderr.decode("utf-8", "replace")
    except Exception as exc:  # noqa: BLE001
        return 127, "", str(exc)


def find_soffice():
    env = os.environ.get("SOFFICE_PATH")
    if env and os.path.exists(env):
        return env
    for name in ("soffice", "libreoffice", "soffice.bin"):
        path = shutil.which(name)
        if path:
            return path
    candidates = [
        "/usr/bin/soffice", "/usr/lib/libreoffice/program/soffice",
        "/opt/libreoffice/program/soffice", "/snap/bin/libreoffice",
        "/Applications/LibreOffice.app/Contents/MacOS/soffice",
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
    ]
    for glob_root in ("/opt", "/usr/lib"):
        if os.path.isdir(glob_root):
            for entry in sorted(os.listdir(glob_root)):
                if entry.startswith("libreoffice"):
                    candidates.append(os.path.join(glob_root, entry, "program", "soffice"))
    for candidate in candidates:
        if os.path.exists(candidate):
            return candidate
    return None


def convert_to_pdf(soffice, pptx_path, outdir):
    os.makedirs(outdir, exist_ok=True)
    profile = tempfile.mkdtemp(prefix="lo-profile-")
    env = dict(os.environ)
    env["HOME"] = profile
    env.setdefault("SAL_USE_VCLPLUGIN", "svp")
    try:
        profile_uri = pathlib.Path(profile).as_uri()
    except Exception:  # noqa: BLE001
        profile_uri = "file://" + profile.replace("\\", "/")
    cmd = [soffice, "--headless", "--norestore", "--nolockcheck", "--nologo",
           f"-env:UserInstallation={profile_uri}",
           "--convert-to", "pdf:impress_pdf_Export", "--outdir", outdir, pptx_path]
    code, out, err = run(cmd, timeout=420, env=env)
    if code != 0:
        # older builds do not know the filter name
        code, out, err = run([soffice, "--headless", "--norestore", "--nolockcheck",
                              "--nologo", f"-env:UserInstallation={profile_uri}",
                              "--convert-to", "pdf", "--outdir", outdir, pptx_path],
                             timeout=420, env=env)
    pdf = os.path.join(outdir, os.path.splitext(os.path.basename(pptx_path))[0] + ".pdf")
    return (pdf if os.path.exists(pdf) else None), code, (out + "\n" + err)[-2000:]


def pdf_pages_text(pdf):
    exe = shutil.which("pdftotext")
    if exe:
        code, out, _err = run([exe, "-layout", "-enc", "UTF-8", pdf, "-"])
        if code == 0:
            return out.split("\f")
    try:
        import fitz
        doc = fitz.open(pdf)
        return [page.get_text("text") for page in doc]
    except Exception:  # noqa: BLE001
        pass
    try:
        from pypdf import PdfReader
        return [(page.extract_text() or "") for page in PdfReader(pdf).pages]
    except Exception:  # noqa: BLE001
        return None


def pdf_to_png(pdf, outdir, dpi=110):
    os.makedirs(outdir, exist_ok=True)
    made = []
    exe = shutil.which("pdftoppm")
    if exe:
        code, _out, _err = run([exe, "-png", "-r", str(dpi), pdf, os.path.join(outdir, "slide")])
        if code == 0:
            made = sorted(os.path.join(outdir, name) for name in os.listdir(outdir)
                          if name.startswith("slide") and name.endswith(".png"))
            if made:
                return made
    magick = shutil.which("magick") or shutil.which("convert")
    if magick:
        stem = os.path.join(outdir, "slide")
        code, _out, _err = run([magick, "-density", str(dpi), pdf, f"{stem}-%02d.png"])
        if code == 0:
            made = sorted(os.path.join(outdir, name) for name in os.listdir(outdir)
                          if name.startswith("slide") and name.endswith(".png"))
            if made:
                return made
    try:
        import fitz
        doc = fitz.open(pdf)
        for i, page in enumerate(doc, start=1):
            path = os.path.join(outdir, f"slide-{i:02d}.png")
            page.get_pixmap(dpi=dpi).save(path)
            made.append(path)
    except Exception:  # noqa: BLE001
        pass
    return made


def pdf_fonts(pdf):
    exe = shutil.which("pdffonts")
    if exe:
        code, out, _err = run([exe, pdf])
        if code == 0:
            fonts = []
            for line in out.splitlines()[2:]:
                parts = line.split()
                if parts:
                    fonts.append(parts[0])
            return sorted(set(fonts))
    try:
        from pypdf import PdfReader
        fonts = set()
        reader = PdfReader(pdf)
        for page in reader.pages:
            resources = page.get("/Resources") or {}
            font_dict = resources.get("/Font") or {}
            try:
                font_dict = font_dict.get_object()
            except Exception:  # noqa: BLE001
                pass
            for key in list(getattr(font_dict, "keys", lambda: [])()):
                try:
                    entry = font_dict[key].get_object()
                    name = entry.get("/BaseFont")
                    if name:
                        fonts.add(str(name))
                except Exception:  # noqa: BLE001
                    continue
        if fonts:
            return sorted(fonts)
    except Exception:  # noqa: BLE001
        pass
    try:
        import fitz
        fonts = set()
        for page in fitz.open(pdf):
            for font in page.get_fonts(full=True):
                fonts.add(font[3])
        return sorted(fonts)
    except Exception:  # noqa: BLE001
        return None


def pdf_text_blocks(pdf):
    """Bounding boxes of text blocks, used for the overflow check."""
    try:
        import fitz
    except Exception:  # noqa: BLE001
        return None
    blocks = []
    try:
        doc = fitz.open(pdf)
        for pno, page in enumerate(doc, start=1):
            rect = page.rect
            for block in page.get_text("blocks"):
                x0, y0, x1, y1, text = block[0], block[1], block[2], block[3], block[4]
                blocks.append({"page": pno, "x0": x0, "y0": y0, "x1": x1, "y1": y1,
                               "page_w": rect.width, "page_h": rect.height,
                               "text": (text or "").strip()[:80]})
    except Exception:  # noqa: BLE001
        return None
    return blocks


def normalise(text):
    return re.sub(r"\s+", "", text or "").lower()


def write_page_diff(outdir, plan, texts):
    """Per-page diff: what the plan asked for vs what the export actually shows.

    The rubric asks for a page-by-page diff that a reviewer can follow; comparing
    planned text with the exported page text is the only diff that survives a
    font change, so it is written next to the previews.
    """
    rows = []
    slides = plan.get("slides") or []
    for spec, page_text in zip(slides, texts or []):
        expected = [spec.get("claim") or ""] + [b for b in (spec.get("bullets") or [])]
        for figure in spec.get("figures") or []:
            if figure.get("caption"):
                expected.append(figure["caption"])
        page_norm = normalise(page_text)
        missing = [item for item in expected
                   if item and normalise(item)[:24] and normalise(item)[:24] not in page_norm]
        rows.append({
            "slide": spec.get("no"),
            "role": spec.get("role"),
            "expected_items": len([item for item in expected if item]),
            "missing": missing[:8],
            "missing_count": len(missing),
            "complete": not missing,
        })
    diff = {
        "schema": "academic-slide-page-diff/v1",
        "deck": plan.get("case_id"),
        "note": "expected = plan claim + bullets + figure captions; actual = text layer of "
                "the exported PDF page",
        "slides": rows,
        "incomplete": [row["slide"] for row in rows if not row["complete"]],
    }
    with open(os.path.join(outdir, "page_diff.json"), "w", encoding="utf-8") as fh:
        json.dump(diff, fh, ensure_ascii=False, indent=2)
    return diff


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(description="Render and verify the exported deck")
    ap.add_argument("--deck", default="/app/output/deck.pptx")
    ap.add_argument("--plan", default="/app/work/plan.json")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--dpi", type=int, default=110)
    args = ap.parse_args(argv)

    deck = os.path.abspath(args.deck)
    plan = json.load(open(args.plan, encoding="utf-8")) if os.path.isfile(args.plan) else {}
    report = {
        "schema": "academic-slide-render/v1",
        "deck": deck,
        "status": "unavailable",
        "pdf": None, "png": [], "pages": None, "slide_count": len(plan.get("slides") or []),
        "fonts": None, "font_checks": {}, "overflow": [], "text_match": {},
        "tools": {}, "warnings": [], "log_tail": "",
    }
    if not os.path.exists(deck):
        report["warnings"].append("deck missing")
        json.dump(report, open(os.path.join(args.out, "render_report.json"), "w",
                               encoding="utf-8"), ensure_ascii=False, indent=2)
        print(json.dumps({"status": "failed", "reason": "deck missing"}, ensure_ascii=False))
        return 2

    soffice = find_soffice()
    report["tools"]["soffice"] = soffice
    report["tools"]["pdftoppm"] = shutil.which("pdftoppm")
    report["tools"]["pdftotext"] = shutil.which("pdftotext")
    report["tools"]["pymupdf"] = _has_module("fitz")
    report["tools"]["pypdf"] = _has_module("pypdf")

    if not soffice:
        report["warnings"].append(
            "no office renderer found (soffice/libreoffice); PDF/PNG preview not produced")
        _write_svg_fallback(plan, args.out)
        report["status"] = "unavailable"
        _dump(report, args.out)
        print(json.dumps({"status": "unavailable", "reason": report["warnings"][-1]},
                         ensure_ascii=False))
        return 0

    pdf, code, log = convert_to_pdf(soffice, deck, args.out)
    report["log_tail"] = log[-1200:]
    if not pdf:
        report["warnings"].append(f"office conversion failed (exit {code})")
        _write_svg_fallback(plan, args.out)
        _dump(report, args.out)
        print(json.dumps({"status": "failed", "reason": "conversion failed",
                          "log_tail": report["log_tail"]}, ensure_ascii=False))
        return 3

    report["pdf"] = pdf
    texts = pdf_pages_text(pdf)
    report["pages"] = len(texts) if texts is not None else None
    pngs = pdf_to_png(pdf, os.path.join(args.out, "preview"), dpi=args.dpi)
    report["png"] = pngs
    report["fonts"] = pdf_fonts(pdf)
    blocks = pdf_text_blocks(pdf)
    if blocks:
        bad = []
        for block in blocks:
            if (block["x0"] < -2 or block["y0"] < -2
                    or block["x1"] > block["page_w"] + 2 or block["y1"] > block["page_h"] + 2):
                bad.append(block)
        report["overflow"] = bad[:20]

    if texts is not None and plan.get("slides"):
        matches = 0
        per_slide = []
        for spec, page_text in zip(plan["slides"], texts):
            claim = normalise(spec.get("claim"))
            body = normalise(" ".join(spec.get("bullets") or []))
            page_norm = normalise(page_text)
            hit_claim = bool(claim) and claim[:24] in page_norm
            hit_body = sum(1 for b in (spec.get("bullets") or [])
                           if normalise(b)[:18] and normalise(b)[:18] in page_norm)
            ok = hit_claim or hit_body >= 1
            matches += 1 if ok else 0
            per_slide.append({"slide": spec.get("no"), "claim_on_page": hit_claim,
                              "bullets_on_page": hit_body, "ok": ok})
        report["text_match"] = {"matched": matches, "total": len(per_slide),
                                "ratio": round(matches / max(1, len(per_slide)), 3),
                                "slides": per_slide}

    if report["pages"] is not None and plan.get("slides"):
        if report["pages"] != len(plan["slides"]):
            report["warnings"].append(
                f"page count {report['pages']} != slide count {len(plan['slides'])}")
    if report["fonts"]:
        expected = _expected_fonts(deck)
        missing = [f for f in expected if not any(f.lower() in got.lower() for got in report["fonts"])]
        report["font_checks"] = {"expected": expected, "in_pdf": report["fonts"],
                                 "not_embedded": missing}
        if missing:
            report["warnings"].append(f"font(s) substituted or missing: {missing}")
    if report["overflow"]:
        report["warnings"].append(f"{len(report['overflow'])} text block(s) outside the page box")
    if report["text_match"].get("ratio") is not None and report["text_match"]["ratio"] < 0.98:
        report["warnings"].append(
            f"only {report['text_match']['ratio']:.0%} of pages carry their planned text")

    if texts is not None and plan.get("slides"):
        diff = write_page_diff(args.out, plan, texts)
        report["page_diff"] = {"incomplete": diff["incomplete"],
                               "pages": len(diff["slides"])}
        if diff["incomplete"]:
            report["warnings"].append(
                "page text differs from the plan on slides " + ", ".join(map(str, diff["incomplete"])))

    report["status"] = "ok" if not report["warnings"] else "partial"
    _dump(report, args.out)
    print(json.dumps({
        "status": report["status"],
        "pdf": pdf,
        "pages": report["pages"],
        "png": len(pngs),
        "fonts": report["fonts"],
        "text_match": report["text_match"].get("ratio"),
        "overflow": len(report["overflow"]),
        "warnings": report["warnings"],
    }, ensure_ascii=False, indent=2))
    return 0


def _has_module(name):
    try:
        __import__(name)
        return True
    except Exception:  # noqa: BLE001
        return False


def _expected_fonts(deck):
    """Fonts the deck actually needs: theme latin, plus theme ea only if CJK text exists."""
    import zipfile
    fonts = set()
    has_cjk = False
    try:
        with zipfile.ZipFile(deck) as zf:
            names = zf.namelist()
            for name in names:
                if not name.startswith("ppt/slides/slide"):
                    continue
                text = zf.read(name).decode("utf-8", "replace")
                if re.search(r"[\u4e00-\u9fff]", text):
                    has_cjk = True
                for match in re.finditer(r'typeface="([^"+][^"]*)"', text):
                    fonts.add(match.group(1))
            for name in names:
                if not name.startswith("ppt/theme/theme"):
                    continue
                text = zf.read(name).decode("utf-8", "replace")
                for block in re.finditer(r"<a:(majorFont|minorFont)>(.*?)</a:\1>", text, re.S):
                    body = block.group(2)
                    latin = re.search(r'<a:latin typeface="([^"]*)"', body)
                    ea = re.search(r'<a:ea typeface="([^"]*)"', body)
                    if latin and latin.group(1):
                        fonts.add(latin.group(1))
                    if has_cjk and ea and ea.group(1):
                        fonts.add(ea.group(1))
    except Exception:  # noqa: BLE001
        return []
    return sorted(fonts)


def _write_svg_fallback(plan, outdir):
    """When no renderer exists, still leave a page-by-page schematic to inspect."""
    cards = os.path.join(outdir, "preview_svg")
    os.makedirs(cards, exist_ok=True)
    for spec in plan.get("slides") or []:
        title = _esc(spec.get("claim") or "")
        bullets = "".join(
            f'<text x="40" y="{150 + i * 34}" font-size="18" fill="#243447">• {_esc(b[:90])}</text>'
            for i, b in enumerate((spec.get("bullets") or [])[:7]))
        svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="960" height="540" '
               f'viewBox="0 0 960 540"><rect width="960" height="540" fill="#ffffff"/>'
               f'<text x="40" y="70" font-size="28" font-weight="bold" fill="#1F3864">{title}</text>'
               f'<rect x="40" y="86" width="120" height="4" fill="#2E75B6"/>'
               f'{bullets}</svg>')
        with open(os.path.join(cards, f"slide-{spec.get('no', 0):02d}.svg"), "w",
                  encoding="utf-8") as fh:
            fh.write(svg)


def _esc(text):
    return (str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))


def _dump(report, outdir):
    os.makedirs(outdir, exist_ok=True)
    with open(os.path.join(outdir, "render_report.json"), "w", encoding="utf-8") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    sys.exit(main())
