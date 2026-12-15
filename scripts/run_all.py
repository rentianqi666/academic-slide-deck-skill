#!/usr/bin/env python3
"""One command that turns /input/case.json into /app/output.

    python3 /skills/weekly-skill/scripts/run_all.py \
        --case /input/case.json --task /input/task.md \
        --out /app/output --work /app/work

Each stage is recorded; a failing stage does not hide the others, and a partial
deliverable is always written with an honest status instead of a silent zero.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))


def stage(name, args, allow_fail=False):
    cmd = [sys.executable, os.path.join(HERE, name)] + args
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, encoding="utf-8", errors="replace")
    out = (proc.stdout or "").strip()
    payload = None
    if out:
        try:
            payload = json.loads(out[out.find("{"):])
        except Exception:  # noqa: BLE001
            payload = {"raw": out[-1200:]}
    return {
        "stage": name[:-3],
        "returncode": proc.returncode,
        "ok": proc.returncode == 0 or allow_fail,
        "output": payload,
        "stderr": (proc.stderr or "")[-600:],
    }


def main(argv=None):
    ap = argparse.ArgumentParser(description="Run the whole academic-slide pipeline")
    ap.add_argument("--case", default="/input/case.json")
    ap.add_argument("--task", default=None)
    ap.add_argument("--out", default="/app/output")
    ap.add_argument("--work", default="/app/work")
    ap.add_argument("--template", default=None)
    ap.add_argument("--slides", type=int, default=None)
    ap.add_argument("--plan", default=None, help="use an edited plan instead of drafting one")
    ap.add_argument("--skip-render", action="store_true")
    args = ap.parse_args(argv)

    os.makedirs(args.out, exist_ok=True)
    os.makedirs(args.work, exist_ok=True)
    stages = []

    probe_args = ["--case", args.case, "--out", os.path.join(args.work, "brief.json")]
    if args.task:
        probe_args += ["--task", args.task]
    stages.append(stage("probe.py", probe_args))

    stages.append(stage("extract.py", [
        "--brief", os.path.join(args.work, "brief.json"),
        "--out", os.path.join(args.work, "paper.json"),
        "--work", args.work]))
    extraction_ok = stages[-1]["ok"] and (stages[-1]["output"] or {}).get("status") == "ok"

    if not extraction_ok:
        _write_failure(args, stages, "source material could not be extracted")
        print(json.dumps({"status": "failed", "stage": "extract", "stages": stages},
                         ensure_ascii=False, indent=2)[:4000])
        return 3

    stages.append(stage("fonts.py", ["--out", os.path.join(args.work, "theme.json")],
                        allow_fail=True))

    if args.plan:
        plan_path = args.plan
    else:
        plan_args = ["--brief", os.path.join(args.work, "brief.json"),
                     "--paper", os.path.join(args.work, "paper.json"),
                     "--out", os.path.join(args.work, "plan.json")]
        if args.slides:
            plan_args += ["--slides", str(args.slides)]
        stages.append(stage("plan.py", plan_args))
        plan_path = os.path.join(args.work, "plan.json")

    build_args = ["--plan", plan_path,
                  "--brief", os.path.join(args.work, "brief.json"),
                  "--out", args.out,
                  "--theme", os.path.join(args.work, "theme.json")]
    if args.template:
        build_args += ["--template", args.template]
    stages.append(stage("build.py", build_args))

    deck = os.path.join(args.out, "deck.pptx")
    if not args.skip_render and os.path.isfile(deck):
        stages.append(stage("render.py", ["--deck", deck, "--plan", plan_path,
                                          "--out", args.out], allow_fail=True))
    stages.append(stage("emit.py", ["--out", args.out, "--work", args.work,
                                    "--case", args.case]))
    stages.append(stage("verify.py", ["--out", args.out, "--work", args.work],
                        allow_fail=True))

    verify = next((s for s in stages if s["stage"] == "verify"), {})
    failed = [s["stage"] for s in stages if not s["ok"]]
    verdict = (verify.get("output") or {}).get("result", "UNKNOWN")
    summary = {
        "status": ("success" if verdict == "PASS" and not failed else
                   ("failed" if "extract" in failed or "build" in failed else "partial")),
        "verify": verdict,
        "failed_stages": failed,
        "outputs": {
            "deck_pptx": deck,
            "deck_pdf": os.path.join(args.out, "deck.pdf"),
            "result_json": os.path.join(args.out, "result.json"),
            "evidence_map": os.path.join(args.out, "evidence_map.json"),
            "report": os.path.join(args.out, "REPORT.md"),
            "preview_dir": os.path.join(args.out, "preview"),
        },
        "stages": [{k: s[k] for k in ("stage", "ok", "returncode")} for s in stages],
        "notes": [s["output"] for s in stages if s["stage"] in ("probe", "plan", "build",
                                                                 "render", "verify")],
    }
    with open(os.path.join(args.out, "run_summary.json"), "w", encoding="utf-8") as fh:
        json.dump(summary, fh, ensure_ascii=False, indent=2)
    print(json.dumps(summary, ensure_ascii=False, indent=2)[:6000])
    return 0 if summary["status"] == "success" else 4


def _write_failure(args, stages, reason):
    """Still leave a machine-readable result when the source cannot be read."""
    brief = {}
    path = os.path.join(args.work, "brief.json")
    if os.path.isfile(path):
        try:
            brief = json.load(open(path, encoding="utf-8"))
        except Exception:  # noqa: BLE001
            brief = {}
    result = {
        "schema": "academic-slide-result/v1",
        "case_id": brief.get("case_id"),
        "status": "failed",
        "reason": reason,
        "inputs": {"case_file": brief.get("case_file")},
        "artifacts": [],
        "limitations": ["no deliverable could be produced from the supplied materials"],
        "uncertainty": [],
        "stages": [{k: s[k] for k in ("stage", "ok", "returncode")} for s in stages],
    }
    with open(os.path.join(args.out, "result.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh, ensure_ascii=False, indent=2)


if __name__ == "__main__":
    sys.exit(main())
