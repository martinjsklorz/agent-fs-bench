#!/usr/bin/env python3
"""
Build the comparison table from results/*.json (copy the JSON files of all machines into results/).

For every system label and benchmark the newest result counts. Values are medians in seconds; the
fastest system per step is bold, and each other cell shows how many times slower it is.

  python3 report.py                 # German table (default) to stdout and results/RESULTS.md
  python3 report.py --lang en
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

RESULTS = Path(__file__).resolve().parent / "results"

TEXT = {
    "de": {
        "systems": "Systeme",
        "head_sys": ["System", "Betriebssystem", "CPU", "RAM", "Dateisystem", "Docker"],
        "fs": "Kleine Dateien (Python, Median in Sekunden)",
        "workload": "npm-Workload (Median in Sekunden)",
        "step": "Schritt",
        "yes": "ja",
        "no": "nein",
        "params_fs": "{files} Dateien à {size} Byte, Läufe: {runs}, Cache: {cache}",
        "params_wl": "{node_modules_files} Dateien in node_modules, Läufe: {runs}, Cache: {cache}",
        "cache": {"warm": "warm", "cold": "kalt"},
        "missing": "–",
    },
    "en": {
        "systems": "Systems",
        "head_sys": ["System", "OS", "CPU", "RAM", "File system", "Docker"],
        "fs": "Small files (Python, median in seconds)",
        "workload": "npm workload (median in seconds)",
        "step": "Step",
        "yes": "yes",
        "no": "no",
        "params_fs": "{files} files of {size} bytes, runs: {runs}, cache: {cache}",
        "params_wl": "{node_modules_files} files in node_modules, runs: {runs}, cache: {cache}",
        "cache": {"warm": "warm", "cold": "cold"},
        "missing": "–",
    },
}


def load() -> dict[str, dict[str, dict]]:
    """{kind: {label: newest result}}"""
    out: dict[str, dict[str, dict]] = {}
    for f in sorted(RESULTS.glob("*.json")):
        data = json.loads(f.read_text())
        by_label = out.setdefault(data["kind"], {})
        label = data["system"]["label"]
        if label not in by_label or data["created"] > by_label[label]["created"]:
            by_label[label] = data
    return out


def num(x: float, lang: str) -> str:
    s = f"{x:.2f}" if x >= 0.1 else f"{x:.3f}"
    return s.replace(".", ",") if lang == "de" else s


def table(rows: list[list[str]]) -> str:
    head, body = rows[0], rows[1:]
    lines = ["| " + " | ".join(head) + " |", "| " + " | ".join(["---"] * len(head)) + " |"]
    lines += ["| " + " | ".join(r) + " |" for r in body]
    return "\n".join(lines)


def step_table(results: dict[str, dict], t: dict, lang: str) -> str:
    labels = list(results)
    steps: list[str] = []
    for r in results.values():
        steps += [s for s in r["steps"] if s not in steps]
    rows = [[t["step"], *labels]]
    for s in steps:
        vals = {l: results[l]["steps"][s]["median"] for l in labels if s in results[l]["steps"]}
        best = min(vals.values()) if vals else None
        cells = []
        for l in labels:
            if l not in vals:
                cells.append(t["missing"])
            elif vals[l] == best:
                cells.append(f"**{num(vals[l], lang)}**")
            else:
                factor = vals[l] / best if best else 0
                cells.append(f"{num(vals[l], lang)} ({num(factor, lang).rstrip('0').rstrip(',.')}×)")
        rows.append([f"`{s}`", *cells])
    return table(rows)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--lang", choices=["de", "en"], default="de")
    args = ap.parse_args()
    t = TEXT[args.lang]

    data = load()
    if not data:
        raise SystemExit(f"no results in {RESULTS}")

    systems: dict[str, dict] = {}
    for kind in data.values():
        for label, r in kind.items():
            systems.setdefault(label, r["system"])
    rows = [t["head_sys"]]
    for label, s in systems.items():
        rows.append([label, s["os"], f"{s['cpu']} ({s['cores']} Kerne)" if args.lang == "de" else f"{s['cpu']} ({s['cores']} cores)",
                     f"{num(s['ram_gb'], args.lang).rstrip('0').rstrip(',.')} GB", s["fs"],
                     t["yes"] if s.get("container") else t["no"]])
    out = [f"## {t['systems']}", "", table(rows)]

    for kind, title, params in (("fs", t["fs"], t["params_fs"]), ("workload", t["workload"], t["params_wl"])):
        if kind not in data:
            continue
        p = dict(next(iter(data[kind].values()))["params"])
        p["cache"] = t["cache"].get(p.get("cache", "warm"), p.get("cache"))
        out += ["", f"## {title}", "", params.format(**p), "", step_table(data[kind], t, args.lang)]

    md = "\n".join(out) + "\n"
    (RESULTS / "RESULTS.md").write_text(md)
    print(md)


if __name__ == "__main__":
    main()
