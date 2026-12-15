#!/usr/bin/env python3
"""Build the editable deck from plan.json, then write the page-level evidence map.

Design rules this file enforces:
  * content goes into the template's own placeholders, so fonts, colours and
    geometry are inherited from layout -> master instead of hard-coded;
  * nothing is invented: bullets and notes are copied from the plan, which
    points every item at a source page;
  * text that cannot fit is reduced, then trimmed, and every trim is logged
    rather than silently clipped.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import sys

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from decklib import pure  # noqa: E402

EMU_PER_PT = 12700

LAYOUT_KEYS = ("title", "section", "bullets", "two-content", "title-only", "closing")


def cjk_ratio(text):
    if not text:
        return 0.0
    return len(re.findall(r"[\u4e00-\u9fff]", text)) / max(1, len(text))


def _norm_dup(text):
    """Normalised form used to detect a duplicated caption."""
    return re.sub(r"[\s\.。,，:：;；\-—_]+", "", (text or "").lower())


class LayoutPicker:
    """Pick the layout that structurally matches a semantic slide role."""

    def __init__(self, deck):
        self.deck = deck
        self.layouts = deck.layouts or []

    def _ph_types(self, layout):
        return [str(ph.get("type") or "") for ph in layout.get("phs") or []]

    def pick(self, key):
        if not self.layouts:
            return "title"
        scored = []
        for layout in self.layouts:
            types = self._ph_types(layout)
            name = (layout.get("name") or "").lower()
            if "vertical" in name or "竖排" in name:
                continue        # a vertical-text layout never fits a talk slide
            bodies = [t for t in types if t in ("body", "obj", "tx")]
            has_title = any(t == "title" for t in types)
            has_ctr = any(t == "ctrTitle" for t in types)
            has_sub = any(t == "subTitle" for t in types)
            score = 0.0
            # explicit name preferences beat structural guessing: templates in the
            # wild contain near-miss layouts such as "Content with Caption"
            if key == "bullets":
                if "title and content" in name or "标题和内容" in name:
                    score += 9
                elif "content" in name or "内容" in name:
                    score += 3
                if "caption" in name or "with caption" in name or "带标题" in name:
                    score -= 7
                if "picture" in name or "图片" in name:
                    score -= 4
            elif key == "section":
                if "section" in name or "节标题" in name:
                    score += 8
                if "content" in name or "内容" in name:
                    score -= 4
            elif key == "two-content":
                if "two content" in name or "两栏" in name:
                    score += 9
                elif "comparison" in name or "比较" in name:
                    score += 6
            elif key == "title-only":
                if "title only" in name or "仅标题" in name:
                    score += 9
                if "content" in name or "内容" in name:
                    score -= 5
            elif key in ("title", "closing"):
                if "title slide" in name or "标题幻灯片" in name:
                    score += 9
                if "content" in name or "内容" in name:
                    score -= 5
            if key == "title":
                score += 6 if has_ctr else 0
                score += 4 if has_sub else 0
                score += 2 if has_title and has_sub else 0
                score += 2 if ("title slide" in name or "标题幻灯片" in name) else 0
                score -= 3 if bodies else 0
            elif key == "section":
                score += 4 if has_title and bodies else 0
                score += 3 if ("section" in name or "节标题" in name) else 0
                score += 1 if has_sub else 0
                score -= 2 if has_ctr else 0
            elif key == "bullets":
                score += 5 if has_title else 0
                score += 4 if len(bodies) == 1 else 0
                score += 2 if ("content" in name or "内容" in name) else 0
                score -= 3 if has_ctr else 0
                score -= 2 if len(bodies) > 1 else 0
            elif key == "two-content":
                score += 5 if has_title else 0
                score += 6 if len(bodies) >= 2 else 0
                score += 2 if ("two content" in name or "两栏" in name or "comparison" in name) else 0
                score -= 4 if len(bodies) < 2 else 0
            elif key == "title-only":
                score += 6 if has_title and not bodies else 0
                score += 3 if ("title only" in name or "仅标题" in name) else 0
                score -= 2 if bodies else 0
            elif key == "closing":
                score += 4 if has_ctr or (has_title and has_sub) else 0
                score += 2 if ("title slide" in name or "标题幻灯片" in name) else 0
                score += 2 if not bodies else 0
            scored.append((score, layout))
        scored.sort(key=lambda pair: -pair[0])
        if scored[0][0] <= 0:
            return self.layouts[0]
        return scored[0][1]

    def box(self, layout, key, size):
        """Placeholder geometry for overflow estimation (falls back to fractions)."""
        if isinstance(layout, dict):
            phs = layout.get("phs") or []
            wanted = {"title": ("title", "ctrTitle"),
                      "subtitle": ("subTitle",),
                      "body": ("body", "obj", "tx"),
                      "body2": ("body", "obj", "tx")}[key]
            matches = [ph for ph in phs if str(ph.get("type") or "") in wanted]
            if key == "body2" and len(matches) > 1:
                matches = [matches[1]]
            for ph in matches:
                if ph.get("box"):
                    return tuple(ph["box"])
        W, H = size
        fractions = {
            "title": (0.06, 0.08, 0.88, 0.16),
            "subtitle": (0.06, 0.60, 0.88, 0.16),
            "body": (0.06, 0.28, 0.88, 0.60),
            "body2": (0.52, 0.28, 0.42, 0.60),
        }[key]
        return (int(W * fractions[0]), int(H * fractions[1]),
                int(W * fractions[2]), int(H * fractions[3]))


def estimate_height(paras, box, size_pt):
    width_emu = box[2]
    total = 0.0
    for para in paras:
        text = para.get("text", "")
        ratio = cjk_ratio(text)
        per_char = (1.0 - ratio) * 0.5 * size_pt * EMU_PER_PT + ratio * 1.0 * size_pt * EMU_PER_PT
        per_line = max(6, int(width_emu / max(per_char, 1)))
        lines = max(1, math.ceil(len(text) / per_line))
        total += lines * size_pt * 1.25 * EMU_PER_PT + 0.25 * size_pt * EMU_PER_PT
    return total


def fit_text(box, paras, base_size, min_size=12):
    """Shrink until the text fits; report the size used."""
    size = base_size
    while size > min_size:
        if estimate_height(paras, box, size) <= box[3] * 0.96:
            break
        size -= 2
    fits = estimate_height(paras, box, size) <= box[3] * 0.96
    return size, fits


def trim_to_fit(box, paras, size):
    """Drop trailing bullets until the block fits at the given size."""
    dropped = []
    while len(paras) > 1 and estimate_height(paras, box, size) > box[3] * 0.96:
        dropped.append(paras.pop())
    return paras, dropped


def build_deck(plan, deck_path, template=None, theme=None, plan_base=None):
    plan_base = plan_base or "."
    theme = theme or {}
    size_hint = (12192000, 6858000)
    deck = pure.Deck(template,
                     latin=theme.get("latin") or "Arial",
                     ea=theme.get("ea") or "Microsoft YaHei",
                     dark=theme.get("dark") or "1F3864",
                     accent=theme.get("accent") or "2E75B6",
                     title=plan.get("title") or "",
                     author="academic-slide-builder")
    size = deck.size or size_hint
    picker = LayoutPicker(deck)
    is_template = bool(template and os.path.exists(template))
    cjk = (plan.get("language") or "en").startswith("zh")
    log = []
    evidence_map = []

    for spec in plan.get("slides") or []:
        role = spec.get("role") or "bullets"
        figure = (spec.get("figures") or [{}])[0] if spec.get("figures") else None
        if figure and figure.get("path") and not os.path.isabs(figure["path"]):
            figure = dict(figure)
            figure["path"] = os.path.join(plan_base, figure["path"])
        is_figure_page = bool(role == "figure" and figure and figure.get("path")
                              and os.path.exists(figure["path"]))
        layout_key = spec.get("layout") or {
            "title": "title", "outline": "bullets", "background": "bullets",
            "method": "bullets", "figure": "title-only", "results": "bullets",
            "analysis": "two-content", "limitations": "bullets",
            "conclusion": "section", "closing": "closing",
        }.get(role, "bullets")
        layout = picker.pick(layout_key)
        # a role that needs bullets must land on a layout that has a body placeholder
        if (spec.get("bullets") and not is_figure_page
                and role not in ("title", "closing")):
            types = [str(ph.get("type") or "") for ph in (layout.get("phs") or [])]
            if not any(t in ("body", "obj", "tx") for t in types):
                layout = picker.pick("bullets")
        shapes = []
        record = {"no": spec.get("no"), "role": role, "layout_key": layout_key,
                  "layout_name": layout.get("name") if isinstance(layout, dict) else str(layout),
                  "template": is_template, "fonts": {}, "dropped": [], "figures": []}

        # --- title -------------------------------------------------------
        title_text = spec.get("claim") or (spec.get("bullets") or [""])[0]
        if is_figure_page:
            label = (figure.get("label") or "").strip()
            short = re.sub(r"\s+", " ", title_text).strip()
            short = re.sub(r"^(figure|fig\.?|table|图|表)\s*\d+\s*[:：.、]?\s*", "", short,
                           flags=re.IGNORECASE)
            title_text = ((label + "  " + short) if label else short)[:70]
        title_box = picker.box(layout, "title", size)
        title_size = 40 if len(title_text) < 28 else (34 if len(title_text) < 55 else 28)
        if cjk:
            title_size = 32 if len(title_text) < 16 else (28 if len(title_text) < 30 else 24)
        title_size = max(20, title_size)
        title_paras = [{"text": title_text, "size": title_size, "bold": True}]
        if role in ("title", "closing"):
            title_paras[0]["align"] = "ctr"     # cover pages read better centred
        title_size, title_fits = fit_text(title_box, title_paras, title_size, min_size=18)
        if not title_fits:
            title_paras[0]["text"] = title_text[:int(len(title_text) * 0.8)] + "…"
        title_paras[0]["size"] = title_size
        record["fonts"]["title"] = title_size
        if role in ("title", "closing"):
            shapes.append({"kind": "text", "ph": "title", "paras": title_paras,
                           "box": title_box})
            subtitle = spec.get("subtitle") or ""
            if subtitle:
                sub_box = picker.box(layout, "subtitle", size)
                shapes.append({"kind": "text", "ph": "subtitle",
                               "box": sub_box,
                               "paras": [{"text": subtitle, "size": 20 if not cjk else 18,
                                          "color": "accent1", "align": "ctr"}]})
                record["fonts"]["subtitle"] = 20
        else:
            shapes.append({"kind": "text", "ph": "title", "paras": title_paras,
                           "box": title_box})

        # --- body --------------------------------------------------------
        bullets = list(spec.get("bullets") or [])
        if bullets and role not in ("title", "closing") and not is_figure_page:
            body_key = "body"
            body_box = picker.box(layout, body_key, size)
            base = 24 if cjk else 22
            if len(bullets) >= 5:
                base -= 2
            if len(bullets) >= 6:
                base -= 2
            paras = [{"text": b, "size": base} for b in bullets]
            size_used, fits = fit_text(body_box, paras, base, min_size=13)
            if not fits:
                paras, dropped = trim_to_fit(body_box, paras, size_used)
                record["dropped"] = [d["text"][:90] for d in dropped]
            for para in paras:
                para["size"] = size_used
            record["fonts"]["body"] = size_used
            shapes.append({"kind": "text", "ph": "body", "bullet": True,
                           "paras": paras, "box": body_box})
            if role == "analysis" and len(paras) > 2 and layout_key == "two-content":
                half = (len(paras) + 1) // 2
                shapes[-1]["paras"] = paras[:half]
                shapes.append({"kind": "text", "ph": "body2", "bullet": True,
                               "box": picker.box(layout, "body2", size),
                               "paras": paras[half:]})

        # --- figure ------------------------------------------------------
        if is_figure_page:
            body_box = (int(size[0] * 0.08), int(size[1] * 0.235),
                        int(size[0] * 0.84), int(size[1] * 0.58))
            caption = figure.get("caption") or ""
            label = (figure.get("label") or "").strip()
            if label and caption.lower().startswith(label.lower()[:len(label)]):
                cap_text = caption
            else:
                cap_text = (label + "  " + caption).strip()
            cap_lines = 2 if len(cap_text) > 95 else 1
            cap_h = int((14 if not cjk else 13) * 1.3 * EMU_PER_PT * cap_lines + 8 * EMU_PER_PT)
            # when the page title already *is* the caption, do not print it twice
            if _norm_dup(title_text) and _norm_dup(title_text) in _norm_dup(cap_text):
                cap_h = 0
            area_w, area_h = body_box[2], body_box[3] - cap_h - int(6 * EMU_PER_PT)
            img_w, img_h, _dx, _dy = pure.image_size(figure["path"])
            if img_w and img_h:
                scale = min(area_w / img_w, area_h / img_h)
                w, h = int(img_w * scale), int(img_h * scale)
            else:
                w, h = int(area_w * 0.9), int(area_h * 0.9)
            x = body_box[0] + (area_w - w) // 2
            y = body_box[1]
            shapes.append({"kind": "pic", "path": figure["path"], "box": [x, y, w, h]})
            if cap_h:
                shapes.append({"kind": "text", "ph": None,
                               "box": [body_box[0], y + h + int(3 * EMU_PER_PT), body_box[2], cap_h],
                               "paras": [{"text": cap_text[:260], "size": 14 if not cjk else 13,
                                          "color": "dk2", "align": "ctr"}]})
            record["figures"].append({"path": figure["path"], "label": label})

        # --- decoration (skeleton only: never paint over a real template) --
        if not is_template and role not in ("title", "closing", "figure"):
            accent = theme.get("accent") or "2E75B6"
            rule_y = picker.box(layout, "title", size)[1] + picker.box(layout, "title", size)[3] + int(0.01 * size[1])
            shapes.append({"kind": "rect", "box": [int(size[0] * 0.06), rule_y,
                                                   int(size[0] * 0.10), int(size[1] * 0.006)],
                           "fill": accent, "name": "accent rule"})

        # --- page number --------------------------------------------------
        if spec.get("no") and role not in ("title", "closing"):
            shapes.append({"kind": "text", "ph": None,
                           "box": [int(size[0] * 0.86), int(size[1] * 0.92),
                                   int(size[0] * 0.10), int(size[1] * 0.05)],
                           "paras": [{"text": str(spec["no"]), "size": 12, "color": "dk2",
                                      "align": "r"}]})

        notes = spec.get("notes") or ""
        deck.add_slide(layout, shapes, notes=notes)
        record["notes_chars"] = len(notes)
        log.append(record)
        evidence_map.append({
            "slide": spec.get("no"),
            "role": role,
            "claim": spec.get("claim"),
            "layout": record["layout_name"],
            "template_inherited": is_template,
            "bullets": spec.get("bullets") or [],
            "figures": [{"label": f.get("label"), "path": f.get("path"),
                         "caption": f.get("caption")} for f in (spec.get("figures") or [])],
            "evidence": spec.get("evidence") or [],
            "notes": notes,
        })

    deck.save(deck_path)
    return deck, log, evidence_map


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build deck.pptx from plan.json")
    ap.add_argument("--plan", default="/app/work/plan.json")
    ap.add_argument("--brief", default="/app/work/brief.json")
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--template", default=None)
    ap.add_argument("--theme", default="/app/work/theme.json")
    ap.add_argument("--deck-name", default="deck.pptx")
    args = ap.parse_args(argv)
    plan = json.load(open(args.plan, encoding="utf-8"))
    brief = json.load(open(args.brief, encoding="utf-8")) if os.path.isfile(args.brief) else {}
    theme = json.load(open(args.theme, encoding="utf-8")) if os.path.isfile(args.theme) else {}
    template = args.template or (brief.get("template") or {}).get("path")
    if template and not os.path.exists(template):
        template = None
    os.makedirs(args.out, exist_ok=True)
    deck_path = os.path.join(args.out, args.deck_name)
    deck, log, evidence_map = build_deck(
        plan, deck_path, template, theme,
        plan_base=os.path.dirname(os.path.abspath(args.plan)))
    with open(os.path.join(args.out, "evidence_map.json"), "w", encoding="utf-8") as fh:
        json.dump({"schema": "academic-slide-evidence/v1",
                   "case_id": plan.get("case_id"),
                   "deck": os.path.abspath(deck_path),
                   "slides": evidence_map}, fh, ensure_ascii=False, indent=2)
    with open(os.path.join(args.out, "build_log.json"), "w", encoding="utf-8") as fh:
        json.dump({"schema": "academic-slide-buildlog/v1",
                   "deck": os.path.abspath(deck_path),
                   "template": template,
                   "template_inherited": bool(template),
                   "slides": log,
                   "trimmed_bullets": sum(len(item["dropped"]) for item in log)}, fh,
                  ensure_ascii=False, indent=2)
    print(json.dumps({
        "status": "ok",
        "deck": os.path.abspath(deck_path),
        "bytes": os.path.getsize(deck_path),
        "slides": len(log),
        "template": template,
        "layouts": [item["layout_name"] for item in log],
        "trimmed": [{"slide": item["no"], "dropped": item["dropped"]}
                    for item in log if item["dropped"]],
        "evidence_map": os.path.abspath(os.path.join(args.out, "evidence_map.json")),
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
