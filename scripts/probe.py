#!/usr/bin/env python3
"""Read an unknown case.json and write a brief the rest of the pipeline can use.

The platform never promises a fixed case schema, so nothing here assumes one:
every string in the JSON tree is a candidate path, and the roles (source paper,
template, starting deck, figures, tables) are decided by extension first and by
key name second.  Everything that was decided is recorded with its JSON pointer,
so a reviewer can check *why* a file was treated as the paper.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys

PATH_KEYS = ("path", "file", "pdf", "pptx", "template", "source", "deck", "paper", "input")
ROLE_BY_EXT = {
    ".pdf": "paper_pdf",
    ".docx": "paper_docx",
    ".md": "paper_text",
    ".txt": "paper_text",
    ".html": "paper_text",
    ".htm": "paper_text",
    ".tex": "paper_tex",
    ".pptx": "deck",
    ".potx": "template",
    ".ppt": "deck",
    ".csv": "table",
    ".tsv": "table",
    ".xlsx": "table",
    ".xls": "table",
    ".png": "figure",
    ".jpg": "figure",
    ".jpeg": "figure",
    ".svg": "figure",
    ".gif": "figure",
    ".webp": "figure",
    ".json": "data",
}

CONTRACT_KEYS = (
    "output_contract", "outputContract", "contract", "outputs_contract",
    "required_outputs", "required_fields", "output_fields", "deliverables",
    "expected_outputs", "交付", "输出契约",
)

COUNT_KEYS = ("slide_count", "slides", "n_slides", "num_slides", "page_count", "pages", "页数")
AUDIENCE_KEYS = ("audience", "audience_type", "听众", "受众")
DURATION_KEYS = ("duration", "duration_minutes", "minutes", "time_limit",
                 "talk_minutes", "时长")
LANG_KEYS = ("language", "lang", "locale", "语言")
TEMPLATE_KEYS = ("template", "master", "theme", "模板")


def sha256(path, limit=None):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
            if limit and fh.tell() > limit:
                break
    return h.hexdigest()


def read_json_tolerant(path):
    """Parse JSON in whatever encoding the case file happens to use."""
    with open(path, "rb") as fh:
        raw = fh.read()
    for enc in ("utf-8-sig", "utf-8", "gb18030", "cp1252", "latin-1"):
        try:
            text = raw.decode(enc)
        except UnicodeDecodeError:
            continue
        stripped = text.strip()
        if not stripped:
            raise ValueError("empty case file")
        try:
            return json.loads(stripped), enc
        except json.JSONDecodeError:
            # tolerate trailing commas and smart quotes, a common hand edit
            cleaned = re.sub(r",\s*([}\]])", r"\1", stripped)
            cleaned = cleaned.replace("\u201c", '"').replace("\u201d", '"')
            cleaned = cleaned.replace("\u2018", "'").replace("\u2019", "'")
            try:
                return json.loads(cleaned), enc + "+cleanup"
            except json.JSONDecodeError:
                continue
    raise ValueError("case.json is not valid JSON in any known encoding")


def walk(node, pointer=""):
    if isinstance(node, dict):
        for key, value in node.items():
            yield from walk(value, f"{pointer}/{key}")
    elif isinstance(node, list):
        for i, value in enumerate(node):
            yield from walk(value, f"{pointer}/{i}")
    else:
        yield pointer, node


def walk_nodes(node, pointer=""):
    """Every node, containers included — a contract is usually a dict."""
    yield pointer, node
    if isinstance(node, dict):
        for key, value in node.items():
            yield from walk_nodes(value, f"{pointer}/{key}")
    elif isinstance(node, list):
        for i, value in enumerate(node):
            yield from walk_nodes(value, f"{pointer}/{i}")


def key_of(pointer):
    return pointer.rsplit("/", 1)[-1].lower()


def norm_contract(value):
    """Normalise every output_contract shape seen in the wild to a name list."""
    fields = []
    if value is None:
        return fields
    if isinstance(value, str):
        for token in re.split(r"[,，;；\s]+", value):
            if token:
                fields.append({"name": token, "description": ""})
    elif isinstance(value, list):
        for item in value:
            if isinstance(item, str):
                fields.append({"name": item, "description": ""})
            elif isinstance(item, dict):
                name = item.get("name") or item.get("field") or item.get("key") or item.get("id")
                if name:
                    fields.append({"name": str(name),
                                   "description": str(item.get("description") or item.get("desc") or "")})
    elif isinstance(value, dict):
        inner = value.get("fields") or value.get("required") or value.get("required_fields")
        if isinstance(inner, (list, dict, str)):
            return norm_contract(inner)
        for key, desc in value.items():
            if key in ("note", "notes", "source", "version"):
                continue
            fields.append({"name": str(key),
                           "description": str(desc) if not isinstance(desc, (dict, list)) else ""})
    return fields


def resolve(raw, case_dir, input_dir):
    if not isinstance(raw, str) or not raw.strip():
        return None
    candidate = raw.strip()
    if len(candidate) > 300 or "\n" in candidate:
        return None
    candidates = [candidate]
    if not os.path.isabs(candidate):
        candidates += [os.path.join(case_dir, candidate), os.path.join(input_dir, candidate)]
        candidates += [os.path.join(case_dir, "input", candidate),
                       os.path.join(input_dir, "input", candidate)]
    for path in candidates:
        if os.path.isfile(path):
            return os.path.abspath(path)
    return None


def first_scalar(case, keys):
    for pointer, value in walk(case):
        if key_of(pointer) in keys and isinstance(value, (str, int, float)) and not isinstance(value, bool):
            text = str(value).strip()
            if text:
                return text, pointer
    return None, None


def main(argv=None):
    ap = argparse.ArgumentParser(description="Probe an unknown /input case.json")
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--task", default=None, help="task.md next to the case file")
    ap.add_argument("--out", default="/app/work/brief.json")
    ap.add_argument("--input-dir", default=None)
    args = ap.parse_args(argv)

    case_path = os.path.abspath(args.case)
    case_dir = os.path.dirname(case_path)
    input_dir = os.path.abspath(args.input_dir or case_dir)
    warnings = []
    case = None
    encoding = None
    error = None
    try:
        case, encoding = read_json_tolerant(case_path)
    except Exception as exc:  # noqa: BLE001 - reported, never fatal
        error = f"{type(exc).__name__}: {exc}"
        warnings.append("case.json could not be parsed; falling back to directory scan")
        case = {}

    files = {}
    seen = set()
    for pointer, value in walk(case):
        path = resolve(value, case_dir, input_dir)
        if not path or path in seen:
            continue
        seen.add(path)
        ext = os.path.splitext(path)[1].lower()
        role = ROLE_BY_EXT.get(ext, "other")
        key = key_of(pointer)
        # key names outrank extensions for the two roles that carry the task
        if role == "deck" and any(t in key for t in TEMPLATE_KEYS) and "template" in key:
            role = "template"
        if role == "paper_text" and key in ("task", "instruction", "prompt"):
            role = "prompt_text"
        files[path] = {
            "path": path,
            "pointer": pointer,
            "role": role,
            "bytes": os.path.getsize(path),
            "sha256": sha256(path),
        }

    # directory scan fallback: /input is the authoritative material root
    for root in (input_dir, case_dir):
        if not os.path.isdir(root):
            continue
        for dirpath, _dirnames, filenames in os.walk(root):
            if "/app/" in dirpath or "node_modules" in dirpath:
                continue
            for name in filenames:
                path = os.path.abspath(os.path.join(dirpath, name))
                if path in files or path == case_path:
                    continue
                ext = os.path.splitext(name)[1].lower()
                if ext not in ROLE_BY_EXT:
                    continue
                files[path] = {
                    "path": path,
                    "pointer": "(directory scan)",
                    "role": ROLE_BY_EXT[ext],
                    "bytes": os.path.getsize(path),
                    "sha256": sha256(path),
                }

    by_role = {}
    for item in files.values():
        by_role.setdefault(item["role"], []).append(item)
    for role in by_role:
        by_role[role].sort(key=lambda item: -item["bytes"])

    paper = None
    for role in ("paper_pdf", "paper_docx", "paper_text", "paper_tex"):
        if by_role.get(role):
            paper = by_role[role][0]
            break
    template = by_role.get("template", [None])[0]
    deck = by_role.get("deck", [None])[0]
    if template is None and deck is not None and deck["pointer"] != "(directory scan)":
        key = key_of(deck["pointer"])
        if any(t in key for t in TEMPLATE_KEYS):
            template, deck = deck, None
    if paper is None:
        # last resort: any .txt/.md that looks like an abstract-length document
        for item in files.values():
            if item["role"] in ("paper_text", "prompt_text") and item["bytes"] > 800:
                paper = item
                warnings.append("paper chosen by size heuristic; no explicit paper field found")
                break

    contract = None
    contract_source = None
    for pointer, value in walk_nodes(case):
        if key_of(pointer) in CONTRACT_KEYS:
            fields = norm_contract(value)
            if fields:
                contract = fields
                contract_source = f"case.json{pointer}"
                break
    if contract is None:
        task_text = ""
        task_path = args.task or os.path.join(case_dir, "task.md")
        if os.path.isfile(task_path):
            task_text = open(task_path, encoding="utf-8", errors="replace").read()
            m = re.search(r"output_contract[^\n]*\n((?:[ \t]*-[^\n]*\n)+)", task_text)
            if m:
                fields = [{"name": line.strip(" -\t"), "description": ""}
                          for line in m.group(1).splitlines() if line.strip(" -\t")]
                if fields:
                    contract = fields
                    contract_source = f"{os.path.basename(task_path)}:output_contract"
                    warnings.append("contract recovered from task.md prose, not from case.json")

    slide_count, count_ptr = first_scalar(case, COUNT_KEYS)
    task_hints = {}
    task_path_for_hints = args.task or os.path.join(case_dir, "task.md")
    if os.path.isfile(task_path_for_hints):
        try:
            task_text = open(task_path_for_hints, encoding="utf-8", errors="replace").read()
        except Exception:  # noqa: BLE001
            task_text = ""
        # only a plain "N 页 / N slides" statement is trusted; "第 N 页" is a reference
        match = re.search(r"(?<!第 )\b(\d{1,2})\s*(?:页幻灯片|页PPT|页|slides?|pages?)\b", task_text)
        if match and 4 <= int(match.group(1)) <= 40:
            task_hints["slide_count"] = int(match.group(1))
            if not slide_count:
                slide_count = int(match.group(1))
                count_ptr = f"{os.path.basename(task_path_for_hints)}:slide_count"
    audience, audience_ptr = first_scalar(case, AUDIENCE_KEYS)
    duration, duration_ptr = first_scalar(case, DURATION_KEYS)
    language, lang_ptr = first_scalar(case, LANG_KEYS)
    case_id = None
    case_id_ptr = None
    for pointer, value in walk(case):
        if key_of(pointer) in ("case_id", "caseid", "case", "id", "sample_id") and isinstance(value, (str, int)):
            case_id, case_id_ptr = str(value), pointer
            break
    title = None
    title_ptr = None
    for pointer, value in walk(case):
        if key_of(pointer) in ("title", "name", "topic") and isinstance(value, str) and len(value) < 200:
            title, title_ptr = value, pointer
            break

    if not case_id:
        case_id = os.path.splitext(os.path.basename(case_path))[0]
        warnings.append("no case_id field; used the case file name")
    if not paper:
        warnings.append("no readable paper/material file found")

    brief = {
        "schema": "academic-slide-brief/v1",
        "case_file": case_path,
        "case_encoding": encoding,
        "case_parse_error": error,
        "case_id": case_id,
        "case_id_pointer": case_id_ptr,
        "title": title,
        "title_pointer": title_ptr,
        "paper": paper,
        "template": template,
        "starting_deck": deck,
        "figures": by_role.get("figure", []),
        "tables": by_role.get("table", []),
        "data_files": by_role.get("data", []),
        "files": sorted(files.values(), key=lambda item: item["path"]),
        "constraints": {
            "slide_count": _as_int(slide_count),
            "slide_count_pointer": count_ptr,
            "audience": audience,
            "audience_pointer": audience_ptr,
            "duration": duration,
            "duration_pointer": duration_ptr,
            "language": language or "zh",
            "language_pointer": lang_ptr,
        },
        "task_hints": task_hints,
        "output_contract": {
            "fields": contract or [],
            "source": contract_source or "none",
            "declared": bool(contract),
        },
        "warnings": warnings,
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(brief, fh, ensure_ascii=False, indent=2)
    print(json.dumps({
        "status": "ok" if paper else "partial",
        "brief": os.path.abspath(args.out),
        "case_id": brief["case_id"],
        "paper": paper["path"] if paper else None,
        "paper_role": paper["role"] if paper else None,
        "template": template["path"] if template else None,
        "starting_deck": deck["path"] if deck else None,
        "figures": len(brief["figures"]),
        "tables": len(brief["tables"]),
        "contract_fields": [f["name"] for f in brief["output_contract"]["fields"]],
        "constraints": brief["constraints"],
        "warnings": warnings,
    }, ensure_ascii=False, indent=2))
    return 0


def _as_int(value):
    if value is None:
        return None
    m = re.search(r"\d+", str(value))
    return int(m.group(0)) if m else None


if __name__ == "__main__":
    sys.exit(main())
