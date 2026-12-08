#!/usr/bin/env python3
"""Run the prefetching experiment with ../sim: L1 miss rate for each prefetch configuration.

L1 1KB direct-mapped, BLOCKSIZE 16, no L2, on the streams microbenchmark, with
PREF_N = 0 (prefetching disabled), 1, 2, 3, 4 stream buffers of PREF_M = 4 blocks.
Prints the table, writes it to <out>/table1.csv, and keeps each run's raw output
in <out>/runs/.

    python3 make_table.py      # ../sim, ../traces/streams_trace.txt -> tables/
"""

import argparse
import csv
import os
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent

BLOCKSIZE, L1_SIZE, L1_ASSOC = 16, 1024, 1
PREF_NS, PREF_M = [0, 1, 2, 3, 4], 4

MISS_RATE_LINE = re.compile(r"^e\.[^:\n]*:[ \t]*(\S+)", re.MULTILINE)


def l1_miss_rate(output):
    """Measurement e (L1 miss rate) from the '===== Measurements =====' section."""
    _, found, section = output.partition("===== Measurements =====")
    match = MISS_RATE_LINE.search(section) if found else None
    if not match:
        raise ValueError("output has no 'e. L1 miss rate' line under '===== Measurements ====='")
    return float(match.group(1))


def run_sim(sim, trace, pref_n, runs_dir):
    """Run one prefetch configuration, save its raw output, and return the L1 miss rate."""
    args = [str(v) for v in (BLOCKSIZE, L1_SIZE, L1_ASSOC, 0, 0, pref_n, PREF_M)]
    proc = subprocess.run([str(sim), *args, trace.name], cwd=trace.parent,
                          capture_output=True, text=True)
    (runs_dir / f"{'_'.join(args)}.txt").write_text(proc.stdout)
    if proc.returncode != 0:
        rc = proc.returncode
        reason = f"killed by signal {-rc}" if rc < 0 else f"exit status {rc}"
        detail = (proc.stderr or proc.stdout).strip().splitlines()
        raise RuntimeError(reason + (f": {detail[-1]}" if detail else ""))
    return l1_miss_rate(proc.stdout)


def warn_if_stale(sim):
    """Warn when a source file next to the simulator is newer than the binary."""
    sources = [p for pattern in ("*.cc", "*.cpp", "*.c", "*.h") for p in sim.parent.glob(pattern)]
    newer = sorted(p.name for p in sources if p.stat().st_mtime > sim.stat().st_mtime)
    if newer:
        print(f"warning: {', '.join(newer)} changed after {sim.name} was built; "
              "run `make` first if that change matters", file=sys.stderr)


def main():
    parser = argparse.ArgumentParser(
        description="Run the prefetching experiment with ../sim and tabulate the L1 miss rates.")
    parser.add_argument("--sim", type=Path, default=HERE.parent / "sim",
                        help="simulator binary (default: ./sim)")
    parser.add_argument("--trace", type=Path, default=HERE.parent / "traces" / "streams_trace.txt",
                        help="trace file (default: microbenchmark/streams_trace.txt)")
    parser.add_argument("--out", type=Path, default=HERE / "tables",
                        help="output directory (default: tables/)")
    args = parser.parse_args()

    sim, trace = args.sim.resolve(), args.trace.resolve()
    if not (sim.is_file() and os.access(sim, os.X_OK)):
        sys.exit(f"{sim} is not an executable simulator (build it with `make`)")
    if not trace.is_file():
        sys.exit(f"trace file {trace} not found")
    warn_if_stale(sim)
    runs_dir = args.out / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)

    rows, failed = [], 0
    for pref_n in PREF_NS:
        label = f"({pref_n}, {PREF_M})" + (" - prefetching disabled" if pref_n == 0 else "")
        try:
            rate = f"{run_sim(sim, trace, pref_n, runs_dir):.4f}"
        except Exception as err:  # keep going; the row is marked FAILED
            print(f"PREF_N = {pref_n}: FAILED: {err}")
            rate, failed = "", failed + 1
        rows.append((label, rate))

    header = ("(PREF_N, PREF_M)", "L1 miss rate")
    width = max(len(row[0]) for row in [header, *rows])
    print(f"\nPrefetch table: {trace.name} · L1 {L1_SIZE // 1024}KB direct-mapped"
          f" · BLOCKSIZE {BLOCKSIZE} · no L2\n")
    print(f"{header[0]:<{width}}  {header[1]}")
    print(f"{'-' * width}  {'-' * len(header[1])}")
    for label, rate in rows:
        print(f"{label:<{width}}  {rate or 'FAILED':>{len(header[1])}}")

    with open(args.out / "table1.csv", "w", newline="") as f:
        out = csv.writer(f)
        out.writerow(header)
        out.writerows(rows)
    print(f"\nSaved {args.out / 'table1.csv'}.  Raw outputs in {runs_dir}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
