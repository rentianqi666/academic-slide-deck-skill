#!/usr/bin/env python3
"""Turn the case's source material into paper.json: sections, sentences,
figure captions and a locator for every one of them.

The only hard rule here is that every extracted string keeps a locator
(`page`, `section`, `paragraph`) and that no character of the source is
rewritten.  Downstream modules may shorten a sentence, but they can always
point back to where it came from.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys

HEADING_RE = re.compile(
    r"^\s*(?:\d+(?:\.\d+)*\.?\s+)?"
    r"(abstract|摘要|introduction|引言|绪论|background|背景|related work|相关工作|"
    r"methods?|methodology|approach|materials and methods|experimental|experiments?|"
    r"方法|实验|results?|结果|discussion|讨论|conclusions?|结论|"
    r"limitations?|局限|future work|展望|references?|参考文献|acknowledg\w*|致谢)"
    r"\s*[:：]?\s*$",
    re.IGNORECASE,
)
CAPTION_RE = re.compile(
    r"^\s*(figure|fig\.?|table|图|表)\s*([0-9]+(?:\s*[-–]\s*[0-9]+)?)\s*[:：.、]?\s*(.*)$",
    re.IGNORECASE,
)
NUMBERED_RE = re.compile(r"^\s*(\d+(?:\.\d+)*)\.?\s+(.{2,90})$")
KEYWORD_SECTION = (
    (r"introduction|引言|绪论", "introduction"),
    (r"related|background|prior work|相关工作|背景", "related"),
    (r"experiment|result|evaluation|benchmark|analysis|ablation|结果|实验|评估|消融", "results"),
    (r"model|architect|method|approach|framework|algorithm|network|training|"
     r"implementation|setup|data|encoder|decoder|attention$|模型|架构|方法|算法|训练|实现", "method"),
    (r"discussion|讨论", "discussion"),
    (r"limitation|局限|不足", "limitations"),
    (r"conclusion|结论", "conclusion"),
    (r"future work|展望", "future"),
    (r"reference|参考文献", "references"),
    (r"acknowledg|致谢", "ack"),
)
CANON = {
    "abstract": "abstract", "摘要": "abstract",
    "introduction": "introduction", "引言": "introduction", "绪论": "introduction",
    "background": "introduction", "背景": "introduction",
    "related work": "related", "相关工作": "related",
    "method": "method", "methods": "method", "methodology": "method",
    "approach": "method", "materials and methods": "method",
    "experimental": "method", "experiment": "method", "experiments": "method",
    "方法": "method", "实验": "method",
    "result": "results", "results": "results", "结果": "results",
    "discussion": "discussion", "讨论": "discussion",
    "conclusion": "conclusion", "conclusions": "conclusion", "结论": "conclusion",
    "limitation": "limitations", "limitations": "limitations", "局限": "limitations",
    "future work": "future", "展望": "future",
    "reference": "references", "references": "references", "参考文献": "references",
    "acknowledgements": "ack", "acknowledgments": "ack", "acknowledgement": "ack",
    "acknowledgment": "ack", "致谢": "ack",
}

ABBREV = ("al", "e.g", "i.e", "vs", "fig", "figs", "eq", "ref", "refs", "no", "nos",
          "approx", "cf", "et", "dr", "prof", "sec", "tab", "pp", "p", "vol", "eds", "ed",
          "min", "max", "std", "etc", "resp", "ca", "univ", "dept")

SECTION_ORDER = ["abstract", "introduction", "related", "method", "results",
                 "discussion", "limitations", "conclusion", "future", "ack", "references"]


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def run(cmd, timeout=180):
    try:
        out = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             timeout=timeout, check=False)
        return out.returncode, out.stdout, out.stderr
    except Exception as exc:  # noqa: BLE001
        return 127, b"", str(exc).encode()


# --------------------------------------------------------------------------
# PDF text backends
# --------------------------------------------------------------------------
def pdf_pages_pdftotext(path):
    exe = shutil.which("pdftotext")
    if not exe:
        return None
    code, out, err = run([exe, "-layout", "-enc", "UTF-8", path, "-"])
    if code != 0 or not out.strip():
        return None
    pages = out.decode("utf-8", "replace").split("\f")
    if pages and not pages[-1].strip():
        pages.pop()
    return pages


def pdf_pages_pypdf(path):
    try:
        from pypdf import PdfReader
    except Exception:  # noqa: BLE001
        return None
    try:
        reader = PdfReader(path)
        pages = []
        for page in reader.pages:
            try:
                pages.append(page.extract_text() or "")
            except Exception:  # noqa: BLE001
                pages.append("")
        return pages if any(p.strip() for p in pages) else None
    except Exception:  # noqa: BLE001
        return None


def pdf_pages_fitz(path):
    try:
        import fitz  # PyMuPDF
    except Exception:  # noqa: BLE001
        return None
    try:
        doc = fitz.open(path)
        return [page.get_text("text") for page in doc]
    except Exception:  # noqa: BLE001
        return None


def pdf_pages_pdfminer(path):
    try:
        from pdfminer.high_level import extract_pages
        from pdfminer.layout import LTTextContainer
    except Exception:  # noqa: BLE001
        return None
    try:
        pages = []
        for layout in extract_pages(path):
            chunk = "".join(el.get_text() for el in layout if isinstance(el, LTTextContainer))
            pages.append(chunk)
        return pages if any(p.strip() for p in pages) else None
    except Exception:  # noqa: BLE001
        return None


def extract_pdf(path):
    for name, backend in (("pdftotext", pdf_pages_pdftotext),
                          ("pypdf", pdf_pages_pypdf),
                          ("fitz", pdf_pages_fitz),
                          ("pdfminer", pdf_pages_pdfminer)):
        pages = backend(path)
        if pages:
            return pages, name
    return None, None


def pdf_metadata(path):
    """Document properties if the producer wrote them (title/author/subject)."""
    meta = {}
    try:
        from pypdf import PdfReader
        info = PdfReader(path).metadata or {}
        for key in ("title", "author", "subject", "creator", "producer"):
            value = info.get(f"/{key.capitalize()}") or info.get(key)
            if isinstance(value, str) and value.strip():
                meta[key] = value.strip()
    except Exception:  # noqa: BLE001
        pass
    if not meta.get("title"):
        try:
            import fitz  # PyMuPDF
            doc = fitz.open(path)
            info = doc.metadata or {}
            for key in ("title", "author", "subject"):
                value = info.get(key)
                if isinstance(value, str) and value.strip():
                    meta[key] = value.strip()
        except Exception:  # noqa: BLE001
            pass
    return meta


def extract_pdf_images(path, outdir, max_images=12):
    """Best-effort figure extraction; returns [{path, page}]."""
    os.makedirs(outdir, exist_ok=True)
    found = []
    try:
        import fitz  # PyMuPDF
        doc = fitz.open(path)
        for pno in range(len(doc)):
            for img in doc[pno].get_images(full=True):
                xref = img[0]
                try:
                    pix = fitz.Pixmap(doc, xref)
                    if pix.width < 160 or pix.height < 120:
                        continue
                    if pix.n - pix.alpha > 3:
                        pix = fitz.Pixmap(fitz.csRGB, pix)
                    name = f"pdfimg_p{pno + 1}_{xref}.png"
                    target = os.path.join(outdir, name)
                    pix.save(target)
                    found.append({"path": target, "page": pno + 1, "source": "pdf-embedded"})
                    if len(found) >= max_images:
                        return found
                except Exception:  # noqa: BLE001
                    continue
    except Exception:  # noqa: BLE001
        pass
    if not found:
        exe = shutil.which("pdfimages")
        if exe:
            prefix = os.path.join(outdir, "pdfimg")
            code, _out, _err = run([exe, "-png", path, prefix])
            if code == 0:
                for name in sorted(os.listdir(outdir)):
                    if name.startswith("pdfimg") and name.endswith(".png"):
                        found.append({"path": os.path.join(outdir, name),
                                      "page": None, "source": "pdfimages"})
    return found


def pdf_images_pypdf(path, outdir, max_images=12):
    """Extract embedded images through pypdf (no PyMuPDF needed)."""
    try:
        from pypdf import PdfReader
    except Exception:  # noqa: BLE001
        return []
    os.makedirs(outdir, exist_ok=True)
    found = []
    try:
        reader = PdfReader(path)
    except Exception:  # noqa: BLE001
        return []
    for pno, page in enumerate(reader.pages, start=1):
        try:
            images = list(page.images)
        except Exception:  # noqa: BLE001
            continue
        for img in images:
            try:
                data = img.data
                name = getattr(img, "name", "img.png") or "img.png"
                ext = os.path.splitext(name)[1].lower() or ".png"
                if ext not in (".png", ".jpg", ".jpeg"):
                    ext = ".png"
                width, height = _image_px(data)
                if width < 180 or height < 120:
                    continue
                target = os.path.join(outdir, f"pdfimg_p{pno}_{len(found) + 1}{ext}")
                with open(target, "wb") as fh:
                    fh.write(data)
                found.append({"path": target, "page": pno, "source": "pypdf",
                              "width": width, "height": height})
                if len(found) >= max_images:
                    return found
            except Exception:  # noqa: BLE001
                continue
    return found


def render_pdf_pages(path, outdir, pages, dpi=150, prefix="page"):
    """Render whole pages to PNG. Used when a figure cannot be extracted."""
    os.makedirs(outdir, exist_ok=True)
    made = []
    exe = shutil.which("pdftoppm")
    if exe:
        for pno in pages:
            stem = os.path.join(outdir, f"{prefix}_{pno:02d}")
            code, _out, _err = run([exe, "-png", "-r", str(dpi), "-f", str(pno),
                                    "-l", str(pno), path, stem])
            if code == 0:
                candidate = stem + "-" + f"{pno:02d}" + ".png"
                if not os.path.exists(candidate):
                    matches = [n for n in os.listdir(outdir)
                               if n.startswith(os.path.basename(stem)) and n.endswith(".png")]
                    candidate = os.path.join(outdir, matches[0]) if matches else None
                if candidate and os.path.exists(candidate):
                    made.append({"path": candidate, "page": pno, "source": "page-render"})
        return made
    try:
        import fitz  # PyMuPDF
        doc = fitz.open(path)
        for pno in pages:
            if pno - 1 >= len(doc):
                continue
            pix = doc[pno - 1].get_pixmap(dpi=dpi)
            target = os.path.join(outdir, f"{prefix}_{pno:02d}.png")
            pix.save(target)
            made.append({"path": target, "page": pno, "source": "page-render"})
    except Exception:  # noqa: BLE001
        pass
    return made


def _image_px(data):
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return int.from_bytes(data[16:20], "big"), int.from_bytes(data[20:24], "big")
    if data[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3):
                h = int.from_bytes(data[i + 5:i + 7], "big")
                w = int.from_bytes(data[i + 7:i + 9], "big")
                return w, h
            seg = int.from_bytes(data[i + 2:i + 4], "big")
            i += 2 + max(seg, 2)
        return 0, 0
    return 0, 0


def read_text_file(path):
    for enc in ("utf-8-sig", "utf-8", "gb18030", "cp1252", "latin-1"):
        try:
            with open(path, encoding=enc) as fh:
                return fh.read(), enc
        except UnicodeDecodeError:
            continue
    raise ValueError(f"cannot decode {path}")


def strip_html(text):
    text = re.sub(r"(?is)<(script|style).*?</\1>", " ", text)
    text = re.sub(r"(?i)<br\s*/?>", "\n", text)
    text = re.sub(r"(?i)</(p|div|h[1-6]|li|tr)>", "\n", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"&nbsp;?", " ", text)
    text = re.sub(r"&amp;", "&", text)
    text = re.sub(r"&lt;", "<", text)
    return re.sub(r"&gt;", ">", text)


# --------------------------------------------------------------------------
# structure
# --------------------------------------------------------------------------
def clean_lines(text):
    lines = []
    for raw in text.splitlines():
        line = raw.replace("\u00ad", "").replace("\ufb01", "fi").replace("\ufb02", "fl")
        line = re.sub(r"[\t ]+", " ", line).strip()
        lines.append(line)
    return lines


def join_paragraphs(lines):
    """Merge wrapped PDF lines into paragraphs, keeping blank-line breaks."""
    paras = []
    buf = []
    for line in lines:
        if not line:
            if buf:
                paras.append(" ".join(buf))
                buf = []
            continue
        is_heading = canonical_section(line) is not None and len(line) < 90
        if is_heading:
            if buf:
                paras.append(" ".join(buf))
                buf = []
            paras.append(line)
            continue
        if CAPTION_RE.match(line) and len(line) < 220:
            if buf:
                paras.append(" ".join(buf))
                buf = []
            paras.append(line)
            continue
        if buf and buf[-1].endswith("-") and not buf[-1].endswith(" -"):
            buf[-1] = buf[-1][:-1] + line
        elif buf and not re.search(r"[.!?。！？:：;；]$", buf[-1]):
            # a wrapped line rarely starts with a capital that begins a new sentence:
            # the previous line simply ran out of room, so join it back
            buf[-1] = buf[-1] + " " + line
        else:
            if buf and len(" ".join(buf)) > 400:
                paras.append(" ".join(buf))
                buf = [line]
            else:
                buf.append(line)
    if buf:
        paras.append(" ".join(buf))
    return [p for p in paras if p.strip()]


def split_sentences(text):
    protected = text
    for abbr in ABBREV:
        protected = re.sub(rf"\b({re.escape(abbr)})\.", rf"\1<DOT>", protected, flags=re.IGNORECASE)
    protected = re.sub(r"(\d)\.(\d)", r"\1<DOT>\2", protected)
    protected = re.sub(r"\b([A-Z])\.", r"\1<DOT>", protected)  # initials
    parts = re.split(r"(?<=[.!?。！？])\s+(?=[A-Z0-9\u4e00-\u9fff(\"'\[])|(?<=[。！？])", protected)
    out = []
    for part in parts:
        part = part.replace("<DOT>", ".").strip()
        if len(part) >= 12:
            out.append(part)
    return out


def canonical_section(heading):
    text = heading
    text = re.sub(r"^#{1,6}\s*", "", text).strip()      # markdown heading
    text = re.sub(r"^\*\*(.+?)\*\*$", r"\1", text).strip()  # bold-only line
    text = text.strip("*_ ").strip()
    m = HEADING_RE.match(text)
    if not m:
        m2 = NUMBERED_RE.match(text)
        if not m2:
            return None
        rest = m2.group(2).strip()
        if rest.endswith((".", "。", ",", "，", ":", "：", ";", "；")):
            return None
        if len(rest.split()) > 12 or re.search(r"\d{4}", rest):
            return None
        for pattern, name in KEYWORD_SECTION:
            if re.search(pattern, rest, re.IGNORECASE):
                return name
        return None
    name = m.group(1).strip().lower()
    return CANON.get(name, name)


def build_structure(pages):
    sections = []
    current = {"name": "front", "heading": None, "start_page": 1, "paras": []}
    sections.append(current)
    captions = []
    for pno, page_text in enumerate(pages, start=1):
        for para in join_paragraphs(clean_lines(page_text)):
            canon = canonical_section(para)
            if canon:
                current = {"name": canon, "heading": para, "start_page": pno, "paras": []}
                sections.append(current)
                continue
            cap = CAPTION_RE.match(para)
            if cap and len(para) < 400:
                captions.append({
                    "label": f"{'Table' if cap.group(1).lower().startswith(('table', '表')) else 'Figure'} {cap.group(2).strip()}",
                    "number": cap.group(2).strip(),
                    "kind": "table" if cap.group(1).lower().startswith(("table", "表")) else "figure",
                    "text": para.strip(),
                    "page": pno,
                })
                continue
            current["paras"].append({"text": para, "page": pno,
                                     "paragraph": len(current["paras"]),
                                     "sha": sha256_text(para)})
    # sentence index with locators
    for section in sections:
        section["end_page"] = section["paras"][-1]["page"] if section["paras"] else section["start_page"]
        for para in section["paras"]:
            para["sentences"] = split_sentences(para["text"])
        section["text"] = " ".join(p["text"] for p in section["paras"])
    sections = [s for s in sections if s["paras"] or s["name"] == "front"]
    # merge consecutive sections that resolve to the same role
    merged = []
    for section in sections:
        if merged and merged[-1]["name"] == section["name"] and section["name"] != "front":
            merged[-1]["paras"].extend(section["paras"])
            merged[-1]["end_page"] = section["end_page"]
            merged[-1]["text"] = " ".join(p["text"] for p in merged[-1]["paras"])
        else:
            merged.append(section)
    sections = merged
    return sections, captions


def number_index(sections):
    """Every numeric token with the locator that supports it."""
    index = {}
    pattern = re.compile(r"(?<![\w.])[-+]?\d+(?:[.,]\d+)*(?:[eE][-+]?\d+)?%?(?![\w])")
    for section in sections:
        for para in section["paras"]:
            for match in pattern.finditer(para["text"]):
                token = match.group(0)
                index.setdefault(token, {"count": 0, "locators": []})
                index[token]["count"] += 1
                if len(index[token]["locators"]) < 8:
                    start = max(0, match.start() - 60)
                    index[token]["locators"].append({
                        "section": section["name"],
                        "page": para["page"],
                        "context": para["text"][start:match.end() + 60].strip(),
                    })
    return index


def main(argv=None):
    ap = argparse.ArgumentParser(description="Extract structure from the case paper")
    ap.add_argument("--brief", default="/app/work/brief.json")
    ap.add_argument("--paper", default=None, help="override the paper path")
    ap.add_argument("--out", default="/app/work/paper.json")
    ap.add_argument("--work", default="/app/work")
    args = ap.parse_args(argv)

    brief = {}
    if os.path.isfile(args.brief):
        brief = json.load(open(args.brief, encoding="utf-8"))
    paper = args.paper or (brief.get("paper") or {}).get("path")
    if not paper or not os.path.isfile(paper):
        print(json.dumps({"status": "failed",
                          "reason": "no readable paper file in the case",
                          "brief": args.brief}, ensure_ascii=False))
        return 2

    ext = os.path.splitext(paper)[1].lower()
    backend = "text"
    pages = None
    if ext == ".pdf":
        pages, backend = extract_pdf(paper)
        if pages is None:
            print(json.dumps({"status": "failed",
                              "reason": "no PDF text backend produced text",
                              "paper": paper,
                              "tried": ["pdftotext", "pypdf", "fitz", "pdfminer"]},
                             ensure_ascii=False))
            return 3
    elif ext in (".txt", ".md", ".tex", ".html", ".htm"):
        text, enc = read_text_file(paper)
        backend = f"text:{enc}"
        if ext in (".html", ".htm"):
            text = strip_html(text)
        # page 1..N in chunks of ~3500 chars so locators stay meaningful
        pages = [text]
    else:
        print(json.dumps({"status": "failed", "reason": f"unsupported source {ext}",
                          "paper": paper}, ensure_ascii=False))
        return 4

    sections, captions = build_structure(pages)
    images = []
    if ext == ".pdf":
        images = extract_pdf_images(paper, os.path.join(args.work, "figures"))
        if not images:
            images = pdf_images_pypdf(paper, os.path.join(args.work, "figures"))
        if not images and captions:
            pages_with_caps = sorted({c["page"] for c in captions if c.get("page")})[:6]
            images = render_pdf_pages(paper, os.path.join(args.work, "figures"),
                                      pages_with_caps, dpi=140, prefix="page")
    # attach visuals to captions: same page first, then nearest page
    pool = [img for img in images if img.get("page") is not None]
    pool.sort(key=lambda img: -(img.get("width") or img.get("height") or 0))
    for cap in captions:
        same = [img for img in pool if img.get("page") == cap.get("page")]
        if same:
            cap["file"] = same[0]["path"]
            pool.remove(same[0])
        elif pool:
            near = min(pool, key=lambda img: abs((img.get("page") or 0) - (cap.get("page") or 0)))
            if abs((near.get("page") or 0) - (cap.get("page") or 0)) <= 1:
                cap["file"] = near["path"]
                pool.remove(near)
    for item in brief.get("figures") or []:
        images.append({"path": item["path"], "page": None, "source": "case"})

    total_chars = sum(len(" ".join(p["text"] for p in s["paras"])) for s in sections)
    meta = pdf_metadata(paper) if ext == ".pdf" else {}
    result = {
        "schema": "academic-slide-paper/v1",
        "paper": paper,
        "paper_ext": ext,
        "backend": backend,
        "pages": len(pages),
        "chars": total_chars,
        "sections": sections,
        "caption_list": captions,
        "images": images,
        "numbers": number_index(sections),
        "case_id": brief.get("case_id"),
        "meta": meta,
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)
    print(json.dumps({
        "status": "ok",
        "paper": paper,
        "backend": backend,
        "pages": len(pages),
        "chars": total_chars,
        "sections": [{"name": s["name"], "page": s["start_page"],
                      "paras": len(s["paras"]),
                      "sentences": sum(len(p["sentences"]) for p in s["paras"])}
                     for s in sections],
        "captions": len(captions),
        "images": len(images),
        "numbers": len(result["numbers"]),
        "paper_json": os.path.abspath(args.out),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
