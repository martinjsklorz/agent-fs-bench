# agent-fs-bench

Is APFS the bottleneck when you run coding agents on a Mac mini or Mac Studio? This benchmark measures
what an agent does to the file system, on macOS and Linux, and puts the numbers side by side.

Two levels:

1. **`bench_fs.py`**: synthetic small-file test in pure Python (standard library only). Create, stat,
   walk, read, search, rewrite (temp file + rename), delete 20,000 files of 1 KB, plus 2,000 files
   with `fsync` after each write. The same code runs everywhere, so BSD vs GNU tools don't skew it.
2. **`bench_workload.py`**: a real npm project ([`workload/`](workload/), pinned lockfile, ~23,000
   files in `node_modules`) plus generated TypeScript sources and vitest tests. Timed steps:
   `npm ci` (offline, from the npm cache), `git add`/`commit`/`status`/`grep` with `node_modules`
   checked in, `tsc --noEmit`, `vitest run`, copying the project (like a new worktree) and a
   copy-on-write clone (`cp -c` on APFS, `cp --reflink` on btrfs/xfs).

`report.py` turns all result files into one Markdown table.

## Requirements

Python 3.10+, Node.js 20+ with npm, git. Internet for the first `npm ci` (warm-up, not timed).

## Run

On every machine, from this folder:

```sh
python3 bench_fs.py --label "Mac mini M4 Pro"
python3 bench_workload.py --label "Mac mini M4 Pro"
```

or with npm: `npm run bench:fs -- --label "…"` and `npm run bench:workload -- --label "…"`.

Options (both scripts):

| Option | Meaning |
| --- | --- |
| `--label` | Name of the system in the table. Use the same label for both scripts. |
| `--dir` | Directory on the volume to test (default: `bench-data/` next to the scripts, so the volume this folder is on. Don't use `/tmp` on Linux: it is often tmpfs in RAM, which the scripts refuse unless `--allow-ram-fs`). Use it for a second disk, an ext4/btrfs mount, a Docker bind mount, a case-sensitive APFS volume … |
| `--runs` | Repetitions (default 5). The table shows the median. |
| `--cold` | Drop the OS file cache before each step. Needs passwordless sudo (`purge` on macOS, `drop_caches` on Linux); otherwise it warns and stays warm. |

`bench_fs.py` also takes `--files`, `--size`, `--per-dir`, `--fsync-files`; `bench_workload.py` takes
`--modules`, `--tests`, `--keep`.

Each run writes `results/<kind>_<label>_<timestamp>.json` with system info (OS, kernel, CPU, RAM,
file system, Docker yes/no, tool versions), parameters and every sample.

## Table

Copy the `results/*.json` files of all machines into one `results/` folder, then:

```sh
python3 report.py            # German (default), also written to results/RESULTS.md
python3 report.py --lang en
```

Per system label the newest result counts. The fastest system per step is bold; the others show
how many times slower they are.

## Making the comparison fair

- **Hardware first.** A fast internal NVMe against an old SATA disk measures the disk, not the file
  system. Write the disk into the label, or test Linux on comparable hardware.
- **fsync is not the same.** On macOS `fsync()` does not flush the drive's write cache, Linux `fsync()`
  does. `bench_fs.py` therefore also measures `F_FULLFSYNC` on macOS; compare that row with Linux
  `fsync`.
- **Same tools.** Use the same Node.js, npm and git versions where possible (they are in the JSON).
- **Quiet machine.** Close other apps, pause Spotlight/Time Machine or `updatedb`, plug the laptop in.
- **Docker on macOS** runs in a Linux VM: test both a named volume and a bind mount (`--dir`), they
  behave very differently.
- `tsc` and `vitest` are partly CPU-bound; they show what the agent waits for, not the file system alone.
