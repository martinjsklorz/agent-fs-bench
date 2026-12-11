#!/usr/bin/env python3
"""
Real npm workload: the loop a coding agent runs in a TypeScript project, timed step by step.

The project is workload/package.json + package-lock.json (pinned, ~23,000 files in node_modules)
plus generated sources and tests. `npm ci` runs once online to fill the npm cache; the timed runs
install offline, so the network does not count.

  python3 bench_workload.py --label "Mac mini M4 Pro"
  python3 bench_workload.py --label "Ubuntu 24.04 ext4" --dir /mnt/data --runs 5
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

from common import check_fs, ROOT, Timer, drop_caches, print_summary, sh, system_info, write_result

NEEDLE = "AGENT_NEEDLE_42"
GIT = ["git", "-c", "user.name=bench", "-c", "user.email=bench@example.invalid",
       "-c", "core.fsmonitor=false", "-c", "core.untrackedCache=false", "-c", "gc.auto=0"]
NPM_FLAGS = ["--no-audit", "--no-fund", "--ignore-scripts", "--loglevel=error"]


def generate_sources(project: Path, modules: int, tests: int) -> None:
    """TypeScript modules that import real dependencies, and vitest tests that import the modules."""
    src = project / "src"
    for i in range(modules):
        d = src / f"feature{i // 25:02d}"
        d.mkdir(parents=True, exist_ok=True)
        dep = f'import {{ helper{i - 1} }} from "../feature{(i - 1) // 25:02d}/module{i - 1:03d}";\n' if i else ""
        (d / f"module{i:03d}.ts").write_text(
            'import { z } from "zod";\n'
            'import { chunk } from "lodash-es";\n'
            'import { addDays } from "date-fns";\n'
            f"{dep}"
            f"// {NEEDLE if i % 50 == 0 else 'plain module'}\n"
            f"export const Schema{i} = z.object({{ id: z.number(), name: z.string() }});\n"
            f"export type Item{i} = z.infer<typeof Schema{i}>;\n"
            f"export function helper{i}(items: Item{i}[]): number[][] {{\n"
            f"  const ids = items.map((x) => x.id + {i});\n"
            f"  addDays(new Date(0), {i});\n"
            f"  return chunk(ids, 3);\n"
            "}\n"
        )
    t = project / "tests"
    t.mkdir(exist_ok=True)
    for i in range(tests):
        m = (i * 7) % modules
        (t / f"module{i:03d}.test.ts").write_text(
            'import { describe, expect, it } from "vitest";\n'
            f'import {{ helper{m}, Schema{m} }} from "../src/feature{m // 25:02d}/module{m:03d}";\n'
            f'describe("module {m}", () => {{\n'
            '  it("chunks ids", () => {\n'
            f'    const items = [1, 2, 3, 4].map((id) => Schema{m}.parse({{ id, name: "x" }}));\n'
            f"    expect(helper{m}(items).length).toBe(2);\n"
            "  });\n"
            "});\n"
        )
    (project / "tsconfig.json").write_text(
        '{\n  "compilerOptions": {\n    "target": "ES2022", "module": "ESNext", "moduleResolution": "Bundler",\n'
        '    "strict": true, "skipLibCheck": true, "noEmit": true, "types": ["node"]\n  },\n'
        '  "include": ["src", "tests"]\n}\n'
    )
    (project / "vitest.config.ts").write_text(
        'import { defineConfig } from "vitest/config";\n'
        'export default defineConfig({ test: { include: ["tests/**/*.test.ts"] } });\n'
    )


def clone_cmd(src: Path, dst: Path) -> list[str]:
    """Copy-on-write copy: APFS clonefile on macOS, reflink on Linux (btrfs, xfs; ext4 has none)."""
    if sys.platform == "darwin":
        return ["cp", "-c", "-R", str(src), str(dst)]
    return ["cp", "-R", "--reflink=always", str(src), str(dst)]


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", required=True, help='name of this system in the table, e.g. "Mac Studio M2 Max"')
    ap.add_argument("--dir", type=Path, default=None, help="directory on the volume to test (default: bench-data/ next to this script)")
    ap.add_argument("--allow-ram-fs", action="store_true", help="allow a tmpfs/ramfs target directory")
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--modules", type=int, default=400, help="generated TypeScript modules")
    ap.add_argument("--tests", type=int, default=100, help="generated vitest test files")
    ap.add_argument("--cold", action="store_true",
                    help="drop the OS file cache before every step (needs passwordless sudo)")
    ap.add_argument("--keep", action="store_true", help="keep the project directory afterwards")
    args = ap.parse_args()

    for tool in ("node", "npm", "git"):
        if not shutil.which(tool):
            sys.exit(f"{tool} not found")

    base = (args.dir or ROOT / "bench-data").resolve()
    base.mkdir(parents=True, exist_ok=True)
    info = system_info(args.label, base)
    check_fs(info, args.allow_ram_fs)
    print(f"{info['label']}: {info['os']}, {info['cpu']} ({info['cores']} cores), {info['ram_gb']} GB RAM, fs={info['fs']}, dir={base}")

    work = Path(tempfile.mkdtemp(prefix="agent-fs-workload-", dir=base))
    project = work / "project"
    project.mkdir()
    for f in ("package.json", "package-lock.json"):
        shutil.copy(ROOT / "workload" / f, project / f)
    generate_sources(project, args.modules, args.tests)

    print("warm-up: npm ci online to fill the npm cache (not timed)")
    sh(["npm", "ci", *NPM_FLAGS], cwd=project)
    files = int(sh("find node_modules -type f | wc -l", cwd=project))
    print(f"node_modules: {files} files")

    bin_ = project / "node_modules" / ".bin"
    timer = Timer()
    cold_ok = True
    clone_ok = True

    def step(name: str, fn, *a, **kw):
        nonlocal cold_ok
        if args.cold:
            cold_ok = drop_caches() and cold_ok
        return timer.measure(name, fn, *a, **kw)

    try:
        for run in range(1, args.runs + 1):
            shutil.rmtree(project / ".git", ignore_errors=True)
            step("delete node_modules", shutil.rmtree, project / "node_modules")
            step("npm ci (offline)", sh, ["npm", "ci", "--offline", "--prefer-offline", *NPM_FLAGS], cwd=project)
            # a big repository: node_modules is checked in on purpose, so git has ~23k files to track
            sh([*GIT, "init", "-q"], cwd=project)
            step("git add -A", sh, [*GIT, "add", "-A"], cwd=project)
            step("git commit", sh, [*GIT, "commit", "-q", "-m", "bench"], cwd=project)
            (project / "src" / "feature00" / "module000.ts").write_text("// changed\n", encoding="utf-8")
            step("git status (10x)", lambda: [sh([*GIT, "status", "--porcelain"], cwd=project) for _ in range(10)])
            sh([*GIT, "checkout", "--", "."], cwd=project)
            step("git grep", sh, [*GIT, "grep", "-c", NEEDLE], cwd=project, check=False)
            step("tsc --noEmit", sh, [str(bin_ / "tsc"), "-p", "."], cwd=project)
            step("vitest run", sh, [str(bin_ / "vitest"), "run", "--reporter=dot"], cwd=project)
            copy = work / "copy"
            step("copy project (worktree)", shutil.copytree, project, copy, symlinks=True)
            step("delete copy", shutil.rmtree, copy)
            if clone_ok:
                clone = work / "clone"
                try:
                    step("clone copy (CoW)", sh, clone_cmd(project, clone))
                except RuntimeError as e:
                    clone_ok = False
                    timer.samples.pop("clone copy (CoW)", None)
                    print(f"copy-on-write copy not supported here, skipped: {str(e).splitlines()[-1]}")
                shutil.rmtree(clone, ignore_errors=True)
            print(f"run {run}/{args.runs} done")
    finally:
        if not args.keep:
            shutil.rmtree(work, ignore_errors=True)

    if args.cold and not cold_ok:
        print("warning: could not drop caches (no passwordless sudo), results are warm-cache")
    params = {k: (str(v) if isinstance(v, Path) else v) for k, v in vars(args).items()}
    params["cache"] = "cold" if args.cold and cold_ok else "warm"
    params["node_modules_files"] = files
    params["clone_supported"] = clone_ok
    print_summary(timer)
    print(f"saved {write_result('workload', info, params, timer)}")


if __name__ == "__main__":
    main()
