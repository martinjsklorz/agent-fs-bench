"""Shared helpers: system info, timing, cache dropping and result files. Standard library only."""

from __future__ import annotations

import json
import os
import platform
import shutil
import statistics
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent
RESULTS = ROOT / "results"


def sh(cmd: list[str] | str, cwd: Path | None = None, check: bool = True) -> str:
    """Run a command and return stdout (stripped). Raises on failure if check is set."""
    res = subprocess.run(
        cmd, cwd=cwd, shell=isinstance(cmd, str), text=True,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    if check and res.returncode != 0:
        raise RuntimeError(f"command failed ({res.returncode}): {cmd}\n{res.stderr.strip()}")
    return res.stdout.strip()


def try_sh(cmd: list[str] | str) -> str:
    try:
        return sh(cmd)
    except Exception:
        return ""


def fs_type(path: Path) -> str:
    """File system type of the volume that holds `path`, e.g. apfs, ext4, btrfs, overlay."""
    path = path.resolve()
    if sys.platform == "darwin":
        df = try_sh(["df", str(path)])
        dev = df.splitlines()[-1].split()[0] if df else ""
        for line in try_sh(["mount"]).splitlines():
            # /dev/disk3s5 on /System/Volumes/Data (apfs, local, journaled, nobrowse)
            if line.startswith(dev + " on "):
                return line.split("(", 1)[1].split(",")[0].strip()
        return "unknown"
    return try_sh(["findmnt", "-n", "-o", "FSTYPE", "--target", str(path)]) or try_sh(
        ["stat", "-f", "-c", "%T", str(path)]) or "unknown"


def cpu_model() -> str:
    if sys.platform == "darwin":
        return try_sh(["sysctl", "-n", "machdep.cpu.brand_string"]) or platform.processor()
    try:
        for line in Path("/proc/cpuinfo").read_text().splitlines():
            if line.lower().startswith(("model name", "hardware", "cpu model")):
                return line.split(":", 1)[1].strip()
    except OSError:
        pass
    # ARM Linux (Ampere, Graviton, Neoverse) has no "model name" in /proc/cpuinfo; lscpu knows it
    for line in try_sh(["lscpu"]).splitlines():
        if line.strip().lower().startswith("model name:"):
            return line.split(":", 1)[1].strip()
    return platform.processor() or platform.machine()


def ram_gb() -> float:
    if sys.platform == "darwin":
        b = try_sh(["sysctl", "-n", "hw.memsize"])
        return round(int(b) / 2**30, 1) if b else 0.0
    try:
        for line in Path("/proc/meminfo").read_text().splitlines():
            if line.startswith("MemTotal:"):
                return round(int(line.split()[1]) / 2**20, 1)
    except OSError:
        pass
    return 0.0


def os_name() -> str:
    if sys.platform == "darwin":
        return f"macOS {platform.mac_ver()[0]}"
    try:
        for line in Path("/etc/os-release").read_text().splitlines():
            if line.startswith("PRETTY_NAME="):
                return line.split("=", 1)[1].strip('"')
    except OSError:
        pass
    return platform.platform()


def in_container() -> bool:
    return Path("/.dockerenv").exists() or "docker" in (try_sh(["cat", "/proc/1/cgroup"]) or "")


def system_info(label: str, target: Path) -> dict:
    return {
        "label": label,
        "os": os_name(),
        "kernel": platform.release(),
        "arch": platform.machine(),
        "cpu": cpu_model(),
        "cores": os.cpu_count(),
        "ram_gb": ram_gb(),
        "fs": fs_type(target),
        "target_dir": str(target),
        "container": in_container(),
        "python": platform.python_version(),
        "node": try_sh(["node", "-v"]),
        "npm": try_sh(["npm", "-v"]),
        "git": try_sh(["git", "--version"]).replace("git version ", ""),
    }


RAM_FS = {"tmpfs", "ramfs", "devtmpfs"}


def check_fs(info: dict, allow_ram: bool) -> None:
    """Stop when the target lives in RAM (e.g. /tmp on Debian/Fedora): that measures memory, not a disk."""
    if info["fs"] in RAM_FS and not allow_ram:
        raise SystemExit(
            f"{info['target_dir']} is on {info['fs']} (RAM, not a disk); the numbers would not be comparable.\n"
            "Pick a directory on a real disk, e.g. --dir ~/agent-fs-bench-data or --dir /var/tmp, "
            "or pass --allow-ram-fs if you really want to measure RAM."
        )


def drop_caches() -> bool:
    """Drop the OS file cache for a cold run. Needs passwordless sudo; returns False if not possible."""
    if sys.platform == "darwin":
        cmd = ["sudo", "-n", "purge"]
    else:
        cmd = ["sudo", "-n", "sh", "-c", "sync; echo 3 > /proc/sys/vm/drop_caches"]
    if not shutil.which("sudo"):
        return False
    return subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


class Timer:
    """Collects durations per step over several runs: timer.measure('step', fn)."""

    def __init__(self) -> None:
        self.samples: dict[str, list[float]] = {}

    def measure(self, step: str, fn, *args, **kwargs):
        t0 = time.perf_counter()
        out = fn(*args, **kwargs)
        self.samples.setdefault(step, []).append(time.perf_counter() - t0)
        return out

    def summary(self) -> dict:
        return {
            step: {
                "median": statistics.median(v),
                "min": min(v),
                "max": max(v),
                "runs": len(v),
                "samples": [round(x, 4) for x in v],
            }
            for step, v in self.samples.items()
        }


def write_result(kind: str, info: dict, params: dict, timer: Timer, extra: dict | None = None) -> Path:
    RESULTS.mkdir(exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    slug = "".join(c if c.isalnum() else "-" for c in info["label"].lower()).strip("-")
    path = RESULTS / f"{kind}_{slug}_{stamp}.json"
    data = {"kind": kind, "created": stamp, "system": info, "params": params, "steps": timer.summary()}
    if extra:
        data.update(extra)
    path.write_text(json.dumps(data, indent=2) + "\n")
    return path


def print_summary(timer: Timer) -> None:
    for step, s in timer.summary().items():
        print(f"  {step:<28} median {s['median']:8.3f}s   min {s['min']:8.3f}s   ({s['runs']} runs)")
