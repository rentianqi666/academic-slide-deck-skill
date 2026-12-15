#!/usr/bin/env python3
"""Draft the page-level narrative plan from paper.json.

Output = plan.json: one entry per page with
  role      narrative job of the page (title / background / method / results ...)
  layout    semantic layout the builder should look for in the template
  claim     the one thing the audience should remember from this page
  bullets   short talking points, each still pointing at its source sentence
  notes     speaker notes (what to say, and where it comes from)
  evidence  [{kind, section, page, quote, numbers}] — the page-level gold standard
  figures   [{path, label, caption}] — only real extracted visuals, never invented

The plan is plain JSON so an agent or a human can edit it and rebuild; nothing
downstream re-derives content on its own.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys

ROLE_LAYOUT = {
    "title": "title",
    "outline": "bullets",
    "background": "bullets",
    "method": "bullets",
    "figure": "title-only",
    "results": "bullets",
    "analysis": "two-content",
    "limitations": "bullets",
    "conclusion": "section",
    "closing": "closing",
}

ROLE_LABEL = {
    "title": ("封面", "Title"),
    "outline": ("汇报主线", "Outline"),
    "background": ("研究问题", "Question"),
    "method": ("方法", "Method"),
    "figure": ("结构图", "Figure"),
    "results": ("结果", "Results"),
    "analysis": ("分析", "Analysis"),
    "limitations": ("适用边界", "Limits"),
    "conclusion": ("结论", "Conclusion"),
    "closing": ("致谢", "Thanks"),
}

NOISE_RE = re.compile(
    r"(equal contribution|corresponding author|we thank|acknowledg|"
    r"designed, implemented|countless|arxiv|doi\.org|https?://|©|all rights reserved|"
    r"under review|preprint|@\w+\.|致谢|通讯作者|同等贡献)", re.IGNORECASE)
RESULT_HINT = re.compile(
    r"(achiev|outperform|improve|score|accuracy|error|bleu|f1|result|perform|reach|"
    r"reduc|increas|gain|state[- ]of[- ]the[- ]art)|(?:达到|提升|降低|优于|结果)", re.IGNORECASE)
PROBLEM_HINT = re.compile(
    r"(challeng|problem|difficult|however|barrier|expensive|hard to|unable|"
    r"problematic|issue|bottleneck)|(?:问题|挑战|难以|瓶颈|限制)", re.IGNORECASE)
LIMIT_HINT = re.compile(
    r"(?:\b(?:limit(?:ed|ation|ations)?|caveat|only|restrict(?:ed|ion)?|assum\w*|depend\w*|"
    r"cannot|not yet|future work|further work|remain\w*|unknown|open question|"
    r"we leave|not addressed)\b)|(?:局限|不足|仅|尚未|有待)", re.IGNORECASE)
SCOPE_HINT = re.compile(
    r"(?:\b(?:only|solely|restrict\w*|assum\w*|require\w*|limited to|in this (?:work|paper)|"
    r"for (?:the )?(?:translation|classification|regression|detection) tasks?|"
    r"we do not|does not|cannot)\b)|(?:仅|只|限于|假设|本文)", re.IGNORECASE)
FUTURE_HINT = re.compile(
    r"(?:\b(?:plan to|will (?:extend|investigate|explore|apply)|future|further|next step|"
    r"future work)\b)|(?:尚未|未来|下一步|有待)", re.IGNORECASE)
ANALYSIS_HINT = re.compile(
    r"(because|suggest|indicat|implies|explain|due to|we believe|as a result|"
    r"consistent with)|(?:因此|说明|表明|原因|这意味)", re.IGNORECASE)
METHOD_HINT = re.compile(
    r"(we (use|employ|apply|train|compute|define|introduce|propose|design)|"
    r"consists? of|is composed of|architecture|layer|module|algorithm|"
    r"我们(采用|使用|提出|设计))|(?:由.*组成|结构|模块)", re.IGNORECASE)
SECTION_NUMBER_RE = re.compile(r"^\s*\d+(?:\.\d+)*\.?\s+")


def cjk_ratio(text):
    if not text:
        return 0.0
    return len(re.findall(r"[\u4e00-\u9fff]", text)) / max(1, len(text))


def number_tokens(text):
    return re.findall(r"(?<![\w.])[-+]?\d+(?:[.,]\d+)*(?:[eE][-+]?\d+)?%?(?![\w])", text or "")


def tidy(sentence):
    text = re.sub(r"\s+", " ", sentence or "").strip()
    text = SECTION_NUMBER_RE.sub("", text)
    text = re.sub(r"\s+([,.;:!?，。；：！？])", r"\1", text)
    return text


def junk_sentence(text):
    """Reject extraction debris before it can become a bullet."""
    # CJK carries roughly twice the information per character; a 29-character
    # Chinese sentence is a full claim, not debris.
    min_chars = 14 if cjk_ratio(text) > 0.4 else 30
    if len(text) < min_chars:
        return True
    if re.match(r"^(figure|table|图|表)\s*\d", text, re.IGNORECASE):
        return True
    if re.search(r"[∗†‡]", text):
        return True
    if re.search(r"@\w|\.com\b|\.edu\b|\.org\b", text):
        return True
    if re.match(r"^[\w\s]*\([^)]*\)\s*=", text):   # a displayed equation
        return True
    if text.count("(") != text.count(")"):
        return True
    letters = sum(1 for c in text if c.isalpha())
    if letters / max(1, len(text)) < 0.55:
        return True
    first = text[0]
    if first.islower() and not re.match(r"^[a-z]+[A-Z]", text):
        return True
    return False


def shorten(text, max_chars):
    text = tidy(text)
    if len(text) <= max_chars:
        return text
    window = text[:max_chars + 24]
    best = None
    for pattern in (r"[；;]", r"[，,]", r"\s(?:and|but|which|that|while|whereas|because)\s",
                    r"\s(?:并且|但是|而|其中|从而|以及)\s"):
        for match in re.finditer(pattern, window):
            if match.start() >= max_chars * 0.5:
                best = match.start()
    if best:
        return text[:best].rstrip(" ,;，；") + "…"
    return text[:max_chars].rstrip(" ,;，；") + "…"


class SentencePool:
    """All sentences of the paper with locators, filtered and scored on demand."""

    def __init__(self, paper):
        self.items = []
        for si, section in enumerate(paper.get("sections") or []):
            if section["name"] in ("references", "ack", "front"):
                continue
            for para in section.get("paras") or []:
                for si2, sentence in enumerate(para.get("sentences") or []):
                    text = tidy(sentence)
                    floor = 10 if cjk_ratio(text) > 0.4 else 25
                    if len(text) < floor or NOISE_RE.search(text) or junk_sentence(text):
                        continue
                    self.items.append({
                        "section": section["name"],
                        "page": para["page"],
                        "order": (si, para.get("paragraph", 0), si2),
                        "text": text,
                    })
        self.used = set()

    def select(self, names=None, hint=None, k=5, min_len=30, max_len=320,
               exclude_numbers=False, prefer=None, require_hint=False, early=False,
               bonus=None):
        candidates = []
        for item in self.items:
            if names and item["section"] not in names:
                continue
            key = item["text"][:70].lower()
            if key in self.used:
                continue
            length = len(item["text"])
            limit = max(8, int(min_len * 0.45)) if cjk_ratio(item["text"]) > 0.4 else min_len
            if length < limit or length > max_len:
                continue
            if exclude_numbers and re.search(r"\d", item["text"]):
                continue
            matched = bool(hint and hint.search(item["text"]))
            if require_hint and not matched:
                continue
            score = 0.0
            if matched:
                score += 4
            if prefer and prefer.match(item["text"]):
                score += 3
            if bonus and bonus.search(item["text"]):
                score += 2
            if re.search(r"\d", item["text"]):
                score += 2
            if length <= 200:
                score += 1
            score -= item["order"][0] * (0.6 if early else 0.05)
            candidates.append((score, item))
        candidates.sort(key=lambda row: (-row[0], row[1]["order"]))
        chosen = []
        for _score, item in candidates:
            if len(chosen) >= k:
                break
            key = item["text"][:70].lower()
            if key in self.used:
                continue
            prefix = item["text"][:26].lower()
            if any(other["text"][:26].lower() == prefix for other in chosen):
                continue
            self.used.add(key)
            chosen.append(item)
        chosen.sort(key=lambda item: item["order"])
        return chosen


def classify_captions(paper):
    method_figs, result_figs = [], []
    for cap in paper.get("caption_list") or []:
        if cap.get("kind") != "figure":
            continue
        text = (cap.get("text") or "").lower()
        if re.search(r"(architect|framework|overview|pipeline|diagram|structure|"
                     r"workflow|schematic|结构|框架|流程|示意)", text):
            method_figs.append(cap)
        else:
            result_figs.append(cap)
    return method_figs, result_figs


def pick_title(paper, brief):
    STOP = {"of", "the", "is", "are", "and", "for", "in", "on", "to", "with", "a", "an",
            "all", "you", "need", "we", "via", "without", "from", "by", "at", "as", "that",
            "this", "how", "why", "what", "when", "does", "do", "can", "not"}

    def clean(candidate):
        candidate = (candidate or "").strip(" ·—-")
        if not (8 <= len(candidate) <= 190):
            return None
        if NOISE_RE.search(candidate) or re.search(r"(microsoft word|untitled|\.doc\b|\.tex\b)", candidate, re.IGNORECASE):
            return None
        return candidate

    explicit = clean(brief.get("title") or "")
    if explicit and not explicit.lower().endswith((".pdf", ".json", ".md", ".txt")):
        return explicit
    meta = clean((paper.get("meta") or {}).get("title") or "")
    if meta:
        return meta
    front = next((s for s in paper.get("sections") or [] if s["name"] == "front"), None)
    runs = []
    run_flags = []
    if front:
        tokens = re.split(r"\s+", front.get("text") or "")
        current = []
        for token in tokens:
            bare = token.strip(".,;:()[]\"'")
            if re.search(r"[∗†‡@]", token):
                # a footnote marker attaches to the author it follows: the token
                # just before it is the given name, which is not part of the title
                if len(current) >= 2:
                    runs.append(current)
                    run_flags.append(True)
                current = []
                continue
            capitalised = bool(re.fullmatch(r"[A-Z][A-Za-z0-9'’\-]*", bare))
            small = bare.lower() in STOP and bare[:1].isupper()
            if capitalised or small:
                current.append(bare)
                continue
            if len(current) >= 2:
                runs.append(current)
                run_flags.append(False)
            current = []
        if len(current) >= 2:
            runs.append(current)
            run_flags.append(False)
    cleaned_runs = []
    for run, flagged in zip(runs, run_flags):
        if flagged and len(run) > 3:
            run = run[:-1]      # drop the given name that precedes the marker
        cleaned_runs.append(run)
    runs = cleaned_runs
    best = None
    for run in runs:
        cutoff = len(run)
        for i, token in enumerate(run):
            if re.search(r"[∗†‡@]", token):
                cutoff = max(2, i - 1)
                break
        candidate = " ".join(run[:cutoff]).strip()
        if 10 <= len(candidate) <= 170 and (best is None or len(candidate) > len(best)):
            best = candidate
    if best:
        return best
    return os.path.splitext(os.path.basename(paper.get("paper") or "deck"))[0]


def pick_authors(paper, title=""):
    front = next((s for s in paper.get("sections") or [] if s["name"] == "front"), None)
    if not front:
        return ""
    text = front.get("text") or ""
    # prefer a comma separated author list ("A. Vaswani, N. Shazeer, ...")
    for match in re.finditer(r"((?:[A-Z][a-z]+(?:\s+[A-Z]\.)?\s+[A-Z][a-z]+)(?:,\s*[A-Z][a-z]+(?:\s+[A-Z]\.)?\s+[A-Z][a-z]+)+)", text):
        candidate = match.group(1)
        if 8 <= len(candidate) <= 140 and not NOISE_RE.search(candidate) and candidate not in title:
            return candidate
    # a titled name block right after the title is the second best signal
    idx = text.find(title[:40]) if title else -1
    window = text[idx + len(title):idx + len(title) + 220] if idx >= 0 else ""
    match = re.search(r"([A-Z][a-z]+(?:\s+[A-Z]\.)?\s+[A-Z][a-z]+)\s+(?:[∗†‡]|\d|,)", window)
    if match and match.group(1) not in title:
        return match.group(1)
    return ""


def build_notes(items, is_zh, label, caption=None):
    if not items:
        return "本页仅作过渡。" if is_zh else "Transition page."
    lead = (f"这一页是「{label}」：" if is_zh else f"This page covers {label}: ")
    parts = [lead + item["text"] for item in items[:3]]
    if caption:
        parts.append(("图注：" if is_zh else "Caption: ") + (caption.get("text") or "")[:200])
    pages = sorted({item["page"] for item in items})
    parts.append((f"原文位置：第 {', '.join(map(str, pages))} 页。" if is_zh
                  else f"Source: page {', '.join(map(str, pages))}."))
    return "\n".join(parts)


def evidence_of(items, kind="section"):
    out = []
    for item in items:
        out.append({
            "kind": kind,
            "section": item["section"],
            "page": item["page"],
            "quote": item["text"][:400],
            "numbers": number_tokens(item["text"])[:8],
        })
    return out


def replenish(pool, items, k=3, **kwargs):
    """Top a page back up to k points after the claim sentence was removed."""
    if len(items) >= k:
        return items
    return items + pool.select(k=k - len(items), **kwargs)


def figure_slide(pool, caption, is_zh, max_chars, rel=lambda p: p):
    bullets = pool.select(k=3, hint=METHOD_HINT, max_len=260)
    if not bullets:
        bullets = pool.select(k=3, max_len=260)
    evidence = [{
        "kind": caption["kind"], "section": "figure", "page": caption.get("page"),
        "quote": (caption.get("text") or "")[:300],
        "numbers": number_tokens(caption.get("text", ""))[:6],
    }] + evidence_of(bullets)
    figures = []
    if caption.get("file") and os.path.exists(caption["file"]):
        figures.append({"path": rel(caption["file"]), "label": caption["label"],
                        "caption": (caption.get("text") or "")[:240]})
    return bullets, evidence, figures


def build_plan(paper, brief, slide_count=None, base_dir=None):
    """``base_dir`` makes figure paths relative so a plan stays portable."""
    def rel(path):
        if not path or not base_dir:
            return path
        try:
            return os.path.relpath(path, base_dir)
        except Exception:  # noqa: BLE001
            return path

    corpus = " ".join((s.get("text") or "")[:1500] for s in (paper.get("sections") or [])[:4])
    lang = ((brief.get("constraints") or {}).get("language") or "").lower()
    if not lang or lang in ("auto", "unknown", "zh-cn", ""):
        lang = "zh" if cjk_ratio(corpus) > 0.25 else "en"
    is_zh = lang.startswith("zh")
    max_chars = 76 if is_zh else 148
    claim_chars = 28 if is_zh else 74

    if not slide_count:
        slide_count = (brief.get("constraints") or {}).get("slide_count")
    if not slide_count:
        chars = paper.get("chars") or 0
        slide_count = 10 if chars < 12000 else (12 if chars < 26000 else 14)
    slide_count = max(6, min(int(slide_count), 24))

    pool = SentencePool(paper)
    method_figs, result_figs = classify_captions(paper)
    slides = []
    title = pick_title(paper, brief)
    authors = pick_authors(paper, title)

    # 1. title
    slides.append({
        "no": 1, "role": "title", "layout": ROLE_LAYOUT["title"],
        "claim": title[:110],
        "subtitle": (authors + (" · 学术汇报" if is_zh else " · Research talk")).strip(" ·"),
        "bullets": [],
        "notes": (("开场一句话说明主题：%s。随后按问题、方法、结果、边界、结论展开。" % title[:70])
                  if is_zh else
                  ("Open with the one-line topic: %s, then move through question, method, "
                   "results, limits and conclusion." % title[:90])),
        "evidence": [{"kind": "front", "section": "front", "page": 1,
                      "quote": title[:200], "numbers": []}],
        "figures": [],
    })

    # 2. outline
    storyline = []
    if pool.select(names=["introduction", "abstract", "related"], k=1):
        storyline.append("background")
    if pool.select(names=["method"], k=1):
        storyline.append("method")
    storyline.append("results")
    if any(ANALYSIS_HINT.search(item["text"]) for item in pool.items
           if item["section"] in ("discussion", "results")):
        storyline.append("analysis")
    storyline.append("limitations")
    storyline.append("conclusion")
    pool.used.clear()
    if slide_count >= 8:
        slides.append({
            "no": len(slides) + 1, "role": "outline", "layout": ROLE_LAYOUT["outline"],
            "claim": "汇报主线" if is_zh else "Talk outline",
            "bullets": [f"{i + 1}. {ROLE_LABEL[r][0] if is_zh else ROLE_LABEL[r][1]}"
                        for i, r in enumerate(storyline)],
            "notes": (("全篇 %d 页，主线是「问题—方法—结果—边界—结论」。" % slide_count)
                      if is_zh else
                      (f"{slide_count} pages along question, method, results, limits, conclusion.")),
            "evidence": [], "figures": [],
        })

    # 3. background: the problem, not the numbers
    bg = pool.select(names=["introduction"], k=4, hint=PROBLEM_HINT, max_len=300)
    if len(bg) < 3:
        bg += pool.select(names=["abstract"], k=4 - len(bg), max_len=300,
                          exclude_numbers=True)
    if bg:
        bg = replenish(pool, bg, 3, max_len=300)
        claim_text = shorten(bg[0]["text"], claim_chars)
        slides.append({
            "no": len(slides) + 1, "role": "background", "layout": ROLE_LAYOUT["background"],
            "claim": claim_text,
            # the sentence used as the claim is not repeated as a bullet
            "bullets": [shorten(item["text"], max_chars) for item in bg[1:]],
            "notes": build_notes(bg, is_zh, "研究问题" if is_zh else "the question"),
            "evidence": evidence_of(bg),
            "figures": [],
        })

    # 4. method (+ its architecture figure)
    method = pool.select(names=["method"], k=5, hint=METHOD_HINT, max_len=300)
    if method:
        method = replenish(pool, method, 3, max_len=300, hint=METHOD_HINT)
        claim_text = shorten(method[0]["text"], claim_chars)
        slides.append({
            "no": len(slides) + 1, "role": "method", "layout": ROLE_LAYOUT["method"],
            "claim": claim_text,
            "bullets": [shorten(item["text"], max_chars) for item in method[1:]],
            "notes": build_notes(method, is_zh, "方法" if is_zh else "the method"),
            "evidence": evidence_of(method),
            "figures": [],
        })
        if method_figs and method_figs[0].get("file") and slide_count >= 10:
            cap = method_figs[0]
            bullets, evidence, figures = figure_slide(
                pool, cap, is_zh, max_chars, rel)
            slides.append({
                "no": len(slides) + 1, "role": "figure", "layout": ROLE_LAYOUT["figure"],
                "claim": (cap.get("text") or "")[:claim_chars * 2],
                "bullets": [shorten(item["text"], max_chars) for item in bullets[:2]],
                "notes": build_notes(bullets, is_zh, "结构图" if is_zh else "the figure", cap),
                "evidence": evidence,
                "figures": figures,
            })

    # 5. results pages
    fixed_after = 4 if pool.items else 2  # limits + conclusion + closing + slack
    remaining = slide_count - len(slides) - fixed_after
    want = max(2, min(4, remaining))
    result_sentences = [item for item in pool.items if item["section"] == "results"]
    if len(result_sentences) < 9:
        want = min(want, 2)   # a thin results section must not be spread over four pages
    metric_hint = re.compile(r"(table|figure|bleu|accuracy|f1|score|error|speed|cost)", re.IGNORECASE)
    blocks = []
    result_caps = result_figs[:want]
    per_block = max(2, min(4, 12 // max(1, want)))
    for i in range(want):
        cap = result_caps[i] if i < len(result_caps) else None
        bullets = pool.select(names=["results"], k=per_block, hint=RESULT_HINT,
                              max_len=280, bonus=metric_hint)
        if len(bullets) < 2:
            bullets += pool.select(k=per_block - len(bullets), hint=RESULT_HINT,
                                   max_len=280, names=["abstract"], bonus=metric_hint,
                                   require_hint=True)
        if not bullets and not cap:
            break
        bullets = replenish(pool, bullets, 2, hint=RESULT_HINT, max_len=280)
        blocks.append({"caption": cap, "bullets": bullets})
    for block in blocks:
        bullets, cap = block["bullets"], block["caption"]
        claim_source = bullets[0]["text"] if bullets else (cap or {}).get("text", "")
        evidence = evidence_of(bullets)
        figures = []
        if cap:
            evidence.insert(0, {
                "kind": cap["kind"], "section": "results", "page": cap.get("page"),
                "quote": (cap.get("text") or "")[:300],
                "numbers": number_tokens(cap.get("text", ""))[:6],
            })
            if cap.get("file") and os.path.exists(cap["file"]):
                figures.append({"path": rel(cap["file"]), "label": cap["label"],
                                "caption": (cap.get("text") or "")[:240]})
        slides.append({
            "no": len(slides) + 1, "role": "results", "layout": ROLE_LAYOUT["results"],
            "claim": shorten(claim_source, claim_chars),
            "bullets": [shorten(item["text"], max_chars) for item in bullets[1:]],
            "notes": build_notes(bullets, is_zh, "结果" if is_zh else "the results", cap),
            "evidence": evidence,
            "figures": figures,
        })

    # 6. analysis (only when the paper actually argues something)
    # only sentences that actually interpret a result belong on this page,
    # so the limits page keeps the sentences that state a condition
    analysis = pool.select(names=["discussion", "results"], k=3,
                           hint=ANALYSIS_HINT, max_len=300, require_hint=True)
    if analysis and len(slides) + 3 <= slide_count + 1:
        slides.append({
            "no": len(slides) + 1, "role": "analysis", "layout": ROLE_LAYOUT["analysis"],
            "claim": "为什么会有这些结果" if is_zh else "Why these results hold",
            "bullets": [shorten(item["text"], max_chars) for item in analysis],
            "notes": build_notes(analysis, is_zh, "分析" if is_zh else "the analysis"),
            "evidence": evidence_of(analysis),
            "figures": [],
        })

    # 7. limits — honest, and openly labelled when the paper states none
    limits = pool.select(names=["limitations", "discussion"], k=3,
                         hint=LIMIT_HINT, max_len=300, require_hint=True)
    declared = any(item["section"] == "limitations" for item in limits)
    if not limits:
        limits = pool.select(names=["limitations", "discussion"], k=2, max_len=300)
        declared = False
    if not limits:
        limits = pool.select(names=["conclusion", "discussion"], k=2, max_len=300,
                             hint=FUTURE_HINT, require_hint=True)
        declared = False
    if not limits:
        limits = pool.select(names=["method", "results"], k=2, max_len=300,
                             hint=SCOPE_HINT, require_hint=True)
        declared = False
    if limits:
        note = build_notes(limits, is_zh, "适用边界" if is_zh else "the limits")
        if not declared:
            note += ("\n论文没有单列局限性小节；以上为原文中可直接核对的适用条件，"
                     "其余风险按不确定处理。" if is_zh else
                     "\nThe paper has no dedicated limitations section; the points above are "
                     "conditions stated verbatim, other risks stay marked uncertain.")
        slides.append({
            "no": len(slides) + 1, "role": "limitations", "layout": ROLE_LAYOUT["limitations"],
            "claim": ("限制与不确定" if declared else "适用边界") if is_zh else
                     ("Limits and uncertainty" if declared else "Scope of validity"),
            "bullets": [shorten(item["text"], max_chars) for item in limits],
            "notes": note,
            "evidence": evidence_of(limits),
            "figures": [],
        })

    # 8. conclusion
    concl = pool.select(names=["conclusion"], k=3, max_len=300, early=True)
    if not concl:
        concl = pool.select(k=3, hint=RESULT_HINT, max_len=300)
    if concl:
        slides.append({
            "no": len(slides) + 1, "role": "conclusion", "layout": ROLE_LAYOUT["conclusion"],
            "claim": "结论" if is_zh else "Conclusion",
            "bullets": [shorten(item["text"], max_chars) for item in concl],
            "notes": build_notes(concl, is_zh, "结论" if is_zh else "the conclusion"),
            "evidence": evidence_of(concl),
            "figures": [],
        })

    slides.append({
        "no": len(slides) + 1, "role": "closing", "layout": ROLE_LAYOUT["closing"],
        "claim": "谢谢，欢迎提问" if is_zh else "Thank you — questions",
        "bullets": [],
        "notes": (("留出提问时间。每页主张与数字都能在原文对应页码找到，图表编号沿用论文编号。")
                  if is_zh else
                  ("Leave time for questions. Every claim and number on a page can be checked "
                   "against the cited source page; figure numbers follow the paper.")),
        "evidence": [], "figures": [],
    })

    # fill towards the requested page count with further evidence pages
    insert_at = next((i for i, s in enumerate(slides) if s["role"] == "limitations"),
                     next((i for i, s in enumerate(slides) if s["role"] == "conclusion"),
                          max(0, len(slides) - 1)))
    while len(slides) < slide_count:
        extra = (pool.select(names=["results", "method", "discussion"], k=3,
                             hint=RESULT_HINT, max_len=300,
                             bonus=re.compile(r"(table|figure)", re.I))
                 or pool.select(names=["results", "method", "discussion"], k=3, max_len=300))
        if not extra:
            break
        slides.insert(insert_at, {
            "no": 0, "role": "results", "layout": ROLE_LAYOUT["results"],
            "claim": shorten(extra[0]["text"], claim_chars),
            "bullets": [shorten(item["text"], max_chars) for item in extra],
            "notes": build_notes(extra, is_zh, "结果" if is_zh else "the results"),
            "evidence": evidence_of(extra),
            "figures": [],
        })
        insert_at += 1

    for i, slide in enumerate(slides):
        slide["no"] = i + 1
    for slide in slides:
        if slide["role"] == "outline":
            slide["notes"] = (("全篇 %d 页，主线是「问题—方法—结果—边界—结论」。" % len(slides))
                              if is_zh else
                              (f"{len(slides)} pages along question, method, results, "
                               "limits, conclusion."))
    roles = [s["role"] for s in slides]
    coverage = {
        "main_line": [s["no"] for s in slides if s["role"] in
                      ("background", "method", "results", "conclusion")],
        "page_structure": [s["no"] for s in slides],
        "figure_citation": [s["no"] for s in slides if s.get("figures")],
        "narration": [s["no"] for s in slides if (s.get("notes") or "").strip()],
        "template": "layout chosen per role: " + ", ".join(
            sorted({s["layout"] for s in slides})),
        "export": "render stage writes PDF + PNG per page and re-checks text",
    }
    return {
        "schema": "academic-slide-plan/v1",
        "case_id": brief.get("case_id"),
        "language": lang,
        "slide_count": len(slides),
        "target_slide_count": slide_count,
        "audience": (brief.get("constraints") or {}).get("audience"),
        "duration": (brief.get("constraints") or {}).get("duration"),
        "storyline": [{"role": r, "zh": ROLE_LABEL[r][0], "en": ROLE_LABEL[r][1]}
                      for r in roles if r in ROLE_LABEL],
        "coverage": coverage,
        "slides": slides,
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="Draft the page-level narrative plan")
    ap.add_argument("--brief", default="/app/work/brief.json")
    ap.add_argument("--paper", default="/app/work/paper.json")
    ap.add_argument("--out", default="/app/work/plan.json")
    ap.add_argument("--slides", type=int, default=None)
    args = ap.parse_args(argv)
    brief = json.load(open(args.brief, encoding="utf-8")) if os.path.isfile(args.brief) else {}
    paper = json.load(open(args.paper, encoding="utf-8")) if os.path.isfile(args.paper) else {}
    if not paper:
        print(json.dumps({"status": "failed", "reason": "paper.json missing"}, ensure_ascii=False))
        return 2
    plan = build_plan(paper, brief, args.slides,
                      base_dir=os.path.dirname(os.path.abspath(args.out)))
    os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(plan, fh, ensure_ascii=False, indent=2)
    print(json.dumps({
        "status": "ok",
        "plan": os.path.abspath(args.out),
        "language": plan["language"],
        "slides": plan["slide_count"],
        "roles": [s["role"] for s in plan["slides"]],
        "with_figures": sum(1 for s in plan["slides"] if s["figures"]),
        "evidence_items": sum(len(s["evidence"]) for s in plan["slides"]),
        "coverage": plan["coverage"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
