#!/usr/bin/env python3
"""
Synthetic small-file benchmark: what a coding agent does to the file system, without the agent.

Every step uses the same Python code on every OS, so differences come from the kernel, the file
system and the hardware, not from different tools (BSD vs GNU grep, cp, find).

  python3 bench_fs.py --label "Mac mini M4 Pro"            # 20,000 files x 1 KB, 5 runs
  python3 bench_fs.py --label "Hetzner AX42" --dir /mnt/ext4 --runs 7
"""

from __future__ import annotations

import argparse
import fcntl
import os
import shutil
import sys
import tempfile
from pathlib import Path

from common import ROOT, check_fs, Timer, drop_caches, print_summary, system_info, write_result

NEEDLE = b"AGENT_NEEDLE_42"


def file_paths(root: Path, files: int, per_dir: int) -> list[Path]:
    """A tree like a real project: root/dXXX/sYY/fZZZZZ.txt, `per_dir` files per leaf directory."""
    paths = []
    for i in range(files):
        leaf = i // per_dir
        paths.append(root / f"d{leaf // 10:03d}" / f"s{leaf % 10:02d}" / f"f{i:05d}.txt")
    return paths


def payload(i: int, size: int) -> bytes:
    line = f"// file {i}: lorem ipsum dolor sit amet, consectetur adipiscing elit\n".encode()
    data = (line * (size // len(line) + 1))[:size]
    if i % 1000 == 0:  # a few files contain the search term
        data = NEEDLE + data[len(NEEDLE):]
    return data


def create(paths: list[Path], size: int) -> None:
    made = set()
    for i, p in enumerate(paths):
        if p.parent not in made:
            p.parent.mkdir(parents=True, exist_ok=True)
            made.add(p.parent)
        with open(p, "wb") as f:
            f.write(payload(i, size))


def create_fsync(paths: list[Path], size: int, full: bool = False) -> None:
    """Write and flush every file. On macOS plain fsync() does not flush the drive's write cache
    (Linux fsync does); F_FULLFSYNC does, so `full` is the fair comparison to Linux fsync."""
    made = set()
    for i, p in enumerate(paths):
        if p.parent not in made:
            p.parent.mkdir(parents=True, exist_ok=True)
            made.add(p.parent)
        with open(p, "wb") as f:
            f.write(payload(i, size))
            f.flush()
            if full:
                fcntl.fcntl(f.fileno(), fcntl.F_FULLFSYNC)
            else:
                os.fsync(f.fileno())


def stat_all(paths: list[Path]) -> None:
    for p in paths:
        os.lstat(p)


def walk(root: Path) -> int:
    n = 0
    for _, _, files in os.walk(root):
        n += len(files)
    return n


def read_all(paths: list[Path]) -> int:
    total = 0
    for p in paths:
        with open(p, "rb") as f:
            total += len(f.read())
    return total


def search(root: Path) -> int:
    """Walk and read every file looking for NEEDLE, like a grep over the project."""
    hits = 0
    for dirpath, _, files in os.walk(root):
        for name in files:
            with open(os.path.join(dirpath, name), "rb") as f:
                if NEEDLE in f.read():
                    hits += 1
    return hits


def rewrite_atomic(paths: list[Path], every: int) -> None:
    """Edit every n-th file the way editors and agents save: write a temp file, then rename."""
    for p in paths[::every]:
        tmp = p.with_suffix(".tmp")
        tmp.write_bytes(p.read_bytes() + b"// edited\n")
        os.replace(tmp, p)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--label", required=True, help='name of this system in the table, e.g. "Mac Studio M2 Max"')
    ap.add_argument("--dir", type=Path, default=None, help="directory on the volume to test (default: bench-data/ next to this script)")
    ap.add_argument("--files", type=int, default=20_000)
    ap.add_argument("--size", type=int, default=1024, help="bytes per file")
    ap.add_argument("--per-dir", type=int, default=100, help="files per leaf directory")
    ap.add_argument("--fsync-files", type=int, default=2_000)
    ap.add_argument("--allow-ram-fs", action="store_true", help="allow a tmpfs/ramfs target directory")
    ap.add_argument("--runs", type=int, default=5)
    ap.add_argument("--cold", action="store_true",
                    help="drop the OS file cache before the read steps (needs passwordless sudo)")
    args = ap.parse_args()

    base = (args.dir or ROOT / "bench-data").resolve()
    base.mkdir(parents=True, exist_ok=True)
    info = system_info(args.label, base)
    check_fs(info, args.allow_ram_fs)
    print(f"{info['label']}: {info['os']}, {info['cpu']} ({info['cores']} cores), {info['ram_gb']} GB RAM, fs={info['fs']}, dir={base}")

    timer = Timer()
    cold_ok = None
    for run in range(1, args.runs + 1):
        root = Path(tempfile.mkdtemp(prefix="agent-fs-bench-", dir=base))
        paths = file_paths(root / "tree", args.files, args.per_dir)
        try:
            timer.measure("create", create, paths, args.size)
            if args.cold:
                cold_ok = drop_caches()
            timer.measure("stat", stat_all, paths)
            timer.measure("walk", walk, root / "tree")
            timer.measure("read", read_all, paths)
            hits = timer.measure("search", search, root / "tree")
            assert hits == len(range(0, args.files, 1000)), f"search found {hits} hits"
            timer.measure("rewrite (tmp + rename)", rewrite_atomic, paths, 10)
            timer.measure("delete", shutil.rmtree, root / "tree")
            fpaths = file_paths(root / "fsync", args.fsync_files, args.per_dir)
            timer.measure("create + fsync", create_fsync, fpaths, args.size)
            if sys.platform == "darwin":
                shutil.rmtree(root / "fsync")
                timer.measure("create + F_FULLFSYNC (macOS)", create_fsync, fpaths, args.size, True)
        finally:
            shutil.rmtree(root, ignore_errors=True)
        print(f"run {run}/{args.runs} done")

    if args.cold and not cold_ok:
        print("warning: could not drop caches (no passwordless sudo), results are warm-cache")
    params = {k: (str(v) if isinstance(v, Path) else v) for k, v in vars(args).items()}
    params["cache"] = "cold" if args.cold and cold_ok else "warm"
    print_summary(timer)
    print(f"saved {write_result('fs', info, params, timer)}")


if __name__ == "__main__":
    main()
