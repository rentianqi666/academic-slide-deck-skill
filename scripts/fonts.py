#!/usr/bin/env python3
"""Pick fonts the render machine actually has and write them to theme.json.

Declaring `Microsoft YaHei` on a Linux image guarantees a substitution; the
render check would then (correctly) report a font the deck asked for and the
PDF does not carry.  This stage asks fontconfig what exists and chooses from a
preference list, falling back to the built-in defaults when nothing can be
discovered.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys

LATIN = ["Arial", "Liberation Sans", "Helvetica Neue", "Helvetica", "DejaVu Sans",
         "Noto Sans", "FreeSans"]
EA = ["Noto Sans CJK SC", "Source Han Sans SC", "Source Han Sans CN",
      "WenQuanYi Zen Hei", "Microsoft YaHei", "SimHei", "PingFang SC",
      "Noto Sans SC", "Arial Unicode MS", "Droid Sans Fallback"]


def installed_families():
    families = set()
    exe = shutil.which("fc-list")
    if exe:
        try:
            out = subprocess.run([exe, ":", "family"], stdout=subprocess.PIPE,
                                 stderr=subprocess.PIPE, timeout=60, check=False)
            for line in out.stdout.decode("utf-8", "replace").splitlines():
                for name in line.split(","):
                    name = name.strip()
                    if name:
                        families.add(name)
        except Exception:  # noqa: BLE001
            pass
    if not families:
        windows = os.environ.get("WINDIR", r"C:\Windows")
        fonts_dir = os.path.join(windows, "Fonts")
        if os.path.isdir(fonts_dir):
            # a filename is not a family name, but it is enough to know the
            # machine has a CJK-capable face at all
            for name in os.listdir(fonts_dir):
                low = name.lower()
                if low.endswith((".ttf", ".ttc", ".otf")):
                    stem = os.path.splitext(low)[0]
                    families.add(KNOWN_FAMILIES.get(stem, stem))
    return families


KNOWN_FAMILIES = {
    "arial": "Arial", "arialbd": "Arial", "ariali": "Arial", "arialbi": "Arial",
    "simhei": "SimHei", "simsun": "SimSun", "simkai": "KaiTi", "simfang": "FangSong",
    "msyh": "Microsoft YaHei", "msyhbd": "Microsoft YaHei", "msyhl": "Microsoft YaHei",
    "times": "Times New Roman", "timesbd": "Times New Roman",
    "calibri": "Calibri", "calibrib": "Calibri", "segoeui": "Segoe UI",
    "consola": "Consolas", "cour": "Courier New", "courbd": "Courier New",
}


def choose(families, preferences):
    lowered = {name.lower(): name for name in families}
    for wanted in preferences:
        if wanted.lower() in lowered:
            return lowered[wanted.lower()]
    return None


def has_cjk(families):
    for name in families:
        low = name.lower()
        if any(token in low for token in ("noto sans cjk", "source han", "wenquanyi",
                                          "yahei", "simhei", "simsun", "pingfang",
                                          "droid sans fallback", "unifont", "cjk")):
            return True
    return False


def main(argv=None):
    ap = argparse.ArgumentParser(description="Discover usable fonts for the deck theme")
    ap.add_argument("--out", default="/app/work/theme.json")
    args = ap.parse_args(argv)
    families = installed_families()
    latin = choose(families, LATIN)
    ea = choose(families, EA)
    theme = {
        "schema": "academic-slide-theme/v1",
        "source": "fontconfig" if families else "defaults",
        "latin": latin or "Arial",
        "ea": ea or "Microsoft YaHei",
        "dark": "1F3864",
        "accent": "2E75B6",
        "available_families": len(families),
        "cjk_available": has_cjk(families),
        "warnings": ([] if families else ["no font list available; using built-in defaults"])
                    + ([] if (ea or not has_cjk(families)) else
                       ["no preferred CJK family found; falling back to Microsoft YaHei"]),
    }
    os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(theme, fh, ensure_ascii=False, indent=2)
    print(json.dumps({
        "status": "ok", "theme": os.path.abspath(args.out),
        "source": theme["source"], "latin": theme["latin"], "ea": theme["ea"],
        "cjk_available": theme["cjk_available"], "families": len(families),
        "warnings": theme["warnings"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
