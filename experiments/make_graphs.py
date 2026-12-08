#!/usr/bin/env python3
"""Run the cache experiments with ../sim and plot the five analysis graphs.

Each distinct configuration is simulated once (runs go in parallel) and its raw
output is kept in <out>/runs/.  AAT is computed from the CACTI access times and
the miss penalty in cacti-spreadsheet.xls.  For every graph the script writes an
image plus a CSV of the numbers behind each curve; results.csv lists every
measurement of every run.

    python3 make_graphs.py                     # ../sim, ../traces/gcc_trace.txt -> graphs/
    python3 make_graphs.py --format pdf --jobs 4

Needs matplotlib and xlrd (pip install matplotlib xlrd).
"""

import argparse
import csv
import math
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

import matplotlib

matplotlib.use("Agg")  # write files only; no display needed
matplotlib.rcParams["pdf.fonttype"] = 42  # embed TrueType so PDFs paste cleanly into Word
import matplotlib.pyplot as plt  # noqa: E402

try:
    import xlrd
except ImportError:
    sys.exit("xlrd is needed to read the CACTI spreadsheet: pip install xlrd")

HERE = Path(__file__).resolve().parent
KB = 1024

# Measurement lines the simulator prints (see the end of sim.cc), keyed by their letter.
MEASUREMENTS = {
    "a": "L1 reads", "b": "L1 read misses", "c": "L1 writes", "d": "L1 write misses",
    "e": "L1 miss rate", "f": "L1 writebacks", "g": "L1 prefetches",
    "h": "L2 reads (demand)", "i": "L2 read misses (demand)",
    "j": "L2 reads (prefetch)", "k": "L2 read misses (prefetch)",
    "l": "L2 writes", "m": "L2 write misses", "n": "L2 miss rate",
    "o": "L2 writebacks", "p": "L2 prefetches", "q": "memory traffic",
}
MEASUREMENT_LINE = re.compile(r"^([a-q])\.[^:\n]*:[ \t]*(\S+)[ \t\r]*$", re.MULTILINE)
METRIC_LABELS = {"miss_rate": "L1 miss rate", "aat": "AAT (ns)"}


@dataclass(frozen=True)
class Config:
    """Arguments of one run: ./sim BLOCKSIZE L1_SIZE L1_ASSOC L2_SIZE L2_ASSOC PREF_N PREF_M trace"""
    blocksize: int
    l1_size: int
    l1_assoc: int
    l2_size: int = 0
    l2_assoc: int = 0
    pref_n: int = 0
    pref_m: int = 0

    @property
    def args(self):
        return [str(v) for v in (self.blocksize, self.l1_size, self.l1_assoc,
                                 self.l2_size, self.l2_assoc, self.pref_n, self.pref_m)]

    @property
    def name(self):
        return "_".join(self.args)


@dataclass
class Series:
    label: str
    configs: list  # one Config per x position


@dataclass
class Graph:
    number: int
    title: str
    subtitle: str
    metric: str        # "miss_rate" or "aat"
    x_name: str        # the parameter whose log2 is on the x-axis
    sizes: list        # x positions, in bytes
    legend_title: str  # or None when the series labels say it all
    series: list

    @property
    def xs(self):
        return [size.bit_length() - 1 for size in self.sizes]  # log2 of a power of two


def size_name(n):
    """1024 -> '1KB', 1048576 -> '1MB', 64 -> '64B'."""
    for unit, scale in (("MB", KB * KB), ("KB", KB)):
        if n >= scale and n % scale == 0:
            return f"{n // scale}{unit}"
    return f"{n}B"


# ---------------------------------------------------------------- experiments

L1_ASSOCS = [("Direct-mapped", 1), ("2-way", 2), ("4-way", 4), ("8-way", 8)]


def build_graphs(trace_name):
    l1_sizes = [KB << e for e in range(11)]  # 1KB .. 1MB
    small_l1 = l1_sizes[:4]                  # 1KB .. 8KB
    blocksizes = [16, 32, 64, 128]

    def by_assoc(sizes, **l2):
        return [Series(label, [Config(32, s, assoc, **l2) for s in sizes])
                for label, assoc in L1_ASSOCS]

    fully_assoc = Series("Fully-assoc.", [Config(32, s, s // 32) for s in l1_sizes])
    return [
        Graph(1, "L1 miss rate vs. L1 size",
              f"{trace_name} · BLOCKSIZE 32 · no L2 · no prefetching",
              "miss_rate", "L1 SIZE", l1_sizes, "L1 associativity",
              by_assoc(l1_sizes) + [fully_assoc]),
        Graph(2, "AAT vs. L1 size",
              f"{trace_name} · BLOCKSIZE 32 · no L2 · no prefetching",
              "aat", "L1 SIZE", l1_sizes, "L1 associativity",
              by_assoc(l1_sizes)),
        Graph(3, "AAT vs. L1 size, with a 16KB L2",
              f"{trace_name} · BLOCKSIZE 32 · L2 16KB 8-way · no prefetching",
              "aat", "L1 SIZE", small_l1, "L1 associativity",
              by_assoc(small_l1, l2_size=16 * KB, l2_assoc=8)),
        Graph(4, "L1 miss rate vs. block size",
              f"{trace_name} · L1 4-way · no L2 · no prefetching",
              "miss_rate", "BLOCKSIZE", blocksizes, "L1 SIZE",
              [Series(size_name(s), [Config(b, s, 4) for b in blocksizes])
               for s in l1_sizes[:6]]),  # 1KB .. 32KB
        Graph(5, "AAT vs. L1 size, for three L2 sizes",
              f"{trace_name} · BLOCKSIZE 32 · L1 4-way · L2 8-way · no prefetching",
              "aat", "L1 SIZE", small_l1, None,
              [Series(f"L2 = {size_name(l2)}", [Config(32, s, 4, l2, 8) for s in small_l1])
               for l2 in (16 * KB, 32 * KB, 64 * KB)]),
    ]


# ---------------------------------------------------------------- simulation

def parse_measurements(output):
    """{'a': L1 reads, ..., 'q': memory traffic} from the '===== Measurements =====' section."""
    _, found, section = output.partition("===== Measurements =====")
    if not found:
        raise ValueError("output has no '===== Measurements =====' section")
    values = {key: float(value) for key, value in MEASUREMENT_LINE.findall(section)}
    missing = [key for key in ("e", "n") if key not in values]
    if missing:
        raise ValueError(f"output is missing measurement(s) {', '.join(missing)}")
    return values


def run_sim(sim, trace, cfg, runs_dir):
    """Run one configuration, save its raw output, and return the parsed measurements."""
    proc = subprocess.run([str(sim), *cfg.args, trace.name], cwd=trace.parent,
                          capture_output=True, text=True)
    (runs_dir / f"{cfg.name}.txt").write_text(proc.stdout)
    if proc.returncode != 0:
        rc = proc.returncode
        reason = f"killed by signal {-rc}" if rc < 0 else f"exit status {rc}"
        detail = (proc.stderr or proc.stdout).strip().splitlines()
        raise RuntimeError(reason + (f": {detail[-1]}" if detail else ""))
    return parse_measurements(proc.stdout)


def run_all(sim, trace, configs, runs_dir, jobs):
    results, failures = {}, {}
    with ThreadPoolExecutor(max_workers=jobs) as pool:
        futures = {pool.submit(run_sim, sim, trace, cfg, runs_dir): cfg for cfg in configs}
        for done, future in enumerate(as_completed(futures), 1):
            cfg = futures[future]
            try:
                results[cfg] = future.result()
            except Exception as err:  # keep going; failures are reported at the end
                failures[cfg] = str(err)
            status = f"FAILED: {failures[cfg]}" if cfg in failures else "ok"
            print(f"  [{done:3}/{len(configs)}] {cfg.name:<26} {status}", flush=True)
    return results, failures


def warn_if_stale(sim):
    """Warn when a source file next to the simulator is newer than the binary."""
    sources = [p for pattern in ("*.cc", "*.cpp", "*.c", "*.h") for p in sim.parent.glob(pattern)]
    newer = sorted(p.name for p in sources if p.stat().st_mtime > sim.stat().st_mtime)
    if newer:
        print(f"warning: {', '.join(newer)} changed after {sim.name} was built; "
              "run `make` first if that change matters", file=sys.stderr)


# ---------------------------------------------------------------- AAT

class Cacti:
    """Hit times from sheet 'CACTI results' (Access Time column) and the miss
    penalty from sheet 'Miss_Penalty', cell B1."""

    def __init__(self, path):
        book = xlrd.open_workbook(str(path))
        sheet = book.sheet_by_name("CACTI results")
        header = [str(h).strip().lower() for h in sheet.row_values(0)]
        try:
            cols = [header.index(h) for h in ("cache size(bytes)", "block size(bytes)",
                                              "associativity", "access time(ns)")]
        except ValueError as err:
            sys.exit(f"{path}: unexpected 'CACTI results' header ({err})")
        self.times = {}
        for r in range(1, sheet.nrows):
            size, block, assoc, time = (sheet.cell_value(r, c) for c in cols)
            assoc = str(assoc).strip().upper()
            try:
                key = (int(size), int(block), assoc if assoc == "FA" else int(float(assoc)))
                self.times[key] = float(time)
            except ValueError:
                pass  # blank or non-numeric row
        self.miss_penalty = float(book.sheet_by_name("Miss_Penalty").cell_value(0, 1))

    def hit_time(self, size, blocksize, assoc):
        """Access time in ns, or NaN if the spreadsheet has no entry for this cache."""
        time = self.times.get((size, blocksize, assoc))
        if time is None and assoc == size // blocksize:  # fully associative
            time = self.times.get((size, blocksize, "FA"))
        return math.nan if time is None else time

    def missing(self, cfg):
        """The caches of cfg that have no CACTI access time, e.g. ['L1 1MB 8-way']."""
        caches = [("L1", cfg.l1_size, cfg.l1_assoc), ("L2", cfg.l2_size, cfg.l2_assoc)]
        return [f"{level} {size_name(size)} {assoc}-way, {cfg.blocksize}B blocks"
                for level, size, assoc in caches
                if size and math.isnan(self.hit_time(size, cfg.blocksize, assoc))]


def aat(cfg, m, cacti):
    """Average access time in ns , from the miss rates the simulator prints:
        no L2:    AAT = HT_L1 + MR_L1 * Miss_Penalty
        with L2:  AAT = HT_L1 + MR_L1 * (HT_L2 + MR_L2 * Miss_Penalty)
    MR_L1 is measurement e, MR_L2 is measurement n.  NaN if a hit time is missing."""
    ht_l1 = cacti.hit_time(cfg.l1_size, cfg.blocksize, cfg.l1_assoc)
    if not cfg.l2_size:
        return ht_l1 + m["e"] * cacti.miss_penalty
    ht_l2 = cacti.hit_time(cfg.l2_size, cfg.blocksize, cfg.l2_assoc)
    return ht_l1 + m["e"] * (ht_l2 + m["n"] * cacti.miss_penalty)


def graph_values(graph, results, failures, cacti):
    """values[i][j] = series i at x position j (NaN where missing), plus why points are missing."""
    values, problems = [], []
    for series in graph.series:
        ys = []
        for size, cfg in zip(graph.sizes, series.configs):
            m = results.get(cfg)
            if m is None:
                y, why = math.nan, f"run {cfg.name} failed"
            elif graph.metric == "miss_rate":
                y, why = m["e"], f"run {cfg.name} printed a non-numeric L1 miss rate"
            else:
                y = aat(cfg, m, cacti)
                gaps = cacti.missing(cfg)
                why = (f"no CACTI access time for {' or '.join(gaps)}" if gaps
                       else f"run {cfg.name} printed a non-numeric miss rate")
            if not math.isfinite(y):
                problems.append(f"{series.label} at {graph.x_name} = {size_name(size)} ({why})")
            ys.append(y)
        values.append(ys)
    return values, problems


# ---------------------------------------------------------------- output files

def fmt(value):
    """CSV cell: integers without '.0', other numbers to 6 decimals, NaN as blank."""
    if value is None or not math.isfinite(value):
        return ""
    if float(value).is_integer():
        return str(int(value))
    return f"{value:.6f}".rstrip("0").rstrip(".")


def write_results(path, configs, results, cacti):
    """Every measurement of every run, plus the hit times and AAT derived from them."""
    with open(path, "w", newline="") as f:
        out = csv.writer(f)
        out.writerow(["BLOCKSIZE", "L1_SIZE", "L1_ASSOC", "L2_SIZE", "L2_ASSOC", "PREF_N", "PREF_M",
                      *(f"{key}. {name}" for key, name in MEASUREMENTS.items()),
                      "HT_L1 (ns)", "HT_L2 (ns)", "AAT (ns)"])
        order = lambda c: (c.l2_size, c.l2_assoc, c.blocksize, c.l1_assoc, c.l1_size)
        for cfg in sorted(configs, key=order):
            row = cfg.args
            m = results.get(cfg)
            if m:
                ht_l2 = cacti.hit_time(cfg.l2_size, cfg.blocksize, cfg.l2_assoc) if cfg.l2_size else None
                row += [fmt(m.get(key)) for key in MEASUREMENTS]
                row += [fmt(cacti.hit_time(cfg.l1_size, cfg.blocksize, cfg.l1_assoc)),
                        fmt(ht_l2), fmt(aat(cfg, m, cacti))]
            out.writerow(row)


def write_graph_csv(graph, values, path):
    """The numbers behind one graph: a row per x position, a column per curve."""
    metric = METRIC_LABELS[graph.metric]
    with open(path, "w", newline="") as f:
        out = csv.writer(f)
        out.writerow([f"log2({graph.x_name})", graph.x_name,
                      *(f"{s.label} {metric}" for s in graph.series)])
        for j, (x, size) in enumerate(zip(graph.xs, graph.sizes)):
            out.writerow([x, size_name(size), *(fmt(ys[j]) for ys in values)])


# ---------------------------------------------------------------- plotting

SURFACE = "#ffffff"
INK = "#0b0b0b"
INK_SECONDARY = "#52514e"
GRID = "#e1e0d9"
BASELINE = "#c3c2b7"
# Categorical colours in a fixed, colour-blind-checked order, plus a marker shape
# per curve so the curves stay distinguishable in greyscale print.
SERIES_STYLE = [("#2a78d6", "o", 5.5), ("#eb6834", "s", 5.0), ("#1baf7a", "^", 6.0),
                ("#eda100", "D", 4.6), ("#e87ba4", "v", 6.0), ("#008300", "X", 6.5)]

FIG_W, FIG_H = 6.5, 4.6  # inches; 6.5" is the text width of a letter page with 1" margins
LEFT, BOTTOM = 0.75, 0.75
LABEL_FONT = 8.5


def plot_graph(graph, values, notes, path, dpi):
    """Draw one graph; values[i][j] is series i at x position j, and each note explains
    a point that could not be plotted (printed as a footnote under the graph)."""
    direct_labels = len(graph.series) <= 4
    top = 1.12 if graph.legend_title else 0.95  # title, subtitle and legend sit above the plot
    right = 1.2 if direct_labels else 0.3
    fig = plt.figure(figsize=(FIG_W, FIG_H), facecolor=SURFACE)
    ax = fig.add_axes((LEFT / FIG_W, BOTTOM / FIG_H,
                       (FIG_W - LEFT - right) / FIG_W, (FIG_H - BOTTOM - top) / FIG_H))
    ax.set_facecolor(SURFACE)

    xs = graph.xs
    for (color, marker, size), series, ys in zip(SERIES_STYLE, graph.series, values):
        ax.plot(xs, ys, color=color, lw=1.6, marker=marker, ms=size, mec=SURFACE, mew=1.0,
                label=series.label, clip_on=False, zorder=3)

    # Recessive chrome: hairline horizontal grid, a light baseline, no box.
    ax.grid(axis="y", color=GRID, lw=0.6)
    ax.set_axisbelow(True)
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(BASELINE)
    ax.tick_params(labelsize=8, labelcolor=INK_SECONDARY, length=0, pad=5)
    ax.tick_params(axis="x", length=3, color=BASELINE)
    ax.set_xticks(xs, [f"{x}\n{size_name(s)}" for x, s in zip(xs, graph.sizes)])
    ax.set_xlim(xs[0] - 0.4, xs[-1] + 0.4)
    ax.set_xlabel(rf"$\log_2$({graph.x_name})", fontsize=9, color=INK_SECONDARY, labelpad=6)
    ax.set_ylabel(METRIC_LABELS[graph.metric], fontsize=9, color=INK_SECONDARY, labelpad=8)
    ax.yaxis.get_major_formatter().set_useOffset(False)

    finite = [y for ys in values for y in ys if math.isfinite(y)]
    if finite:
        lo, hi = min(finite), max(finite)
        if graph.metric == "miss_rate":  # rates read best against a zero baseline
            ax.set_ylim(0, max(hi * 1.08, 1e-3))
        else:
            pad = 0.08 * (hi - lo) or 0.05 * abs(hi) or 0.1
            ax.set_ylim(lo - pad, hi + pad)

    x0 = 0.1 / FIG_W
    fig.text(x0, 1 - 0.1 / FIG_H, graph.title, fontsize=11.5, fontweight="bold",
             color=INK, va="top")
    fig.text(x0, 1 - 0.37 / FIG_H, graph.subtitle, fontsize=LABEL_FONT,
             color=INK_SECONDARY, va="top")
    legend = fig.legend(loc="upper left", bbox_to_anchor=(x0, 1 - 0.6 / FIG_H),
                        ncol=len(graph.series), title=graph.legend_title, alignment="left",
                        frameon=False, fontsize=LABEL_FONT, title_fontsize=LABEL_FONT,
                        borderpad=0, borderaxespad=0, handlelength=2.2, handletextpad=0.6,
                        columnspacing=1.6)
    if graph.legend_title:
        legend.get_title().set_color(INK_SECONDARY)

    if direct_labels:
        label_line_ends(ax, graph, values)
    if notes:
        shown = notes[:4] + ([f"{len(notes) - 4} more points (see the terminal output)"]
                             if len(notes) > 4 else [])
        fig.text(x0, 0.02 / FIG_H, "\n".join(f"Not plotted: {note}" for note in shown),
                 fontsize=7.5, color=INK_SECONDARY, va="top")

    path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(path, dpi=dpi, facecolor=SURFACE, bbox_inches="tight", pad_inches=0.1)
    plt.close(fig)


def label_line_ends(ax, graph, values):
    """Name each curve just right of the plot, level with its last point.  Labels that
    would overlap are spread apart and tied back to their curve by a thin leader."""
    to_pt = 72 / ax.figure.dpi
    ends = []  # (y in points, x in points, series index, x, y)
    for i, ys in enumerate(values):
        last = max((j for j, y in enumerate(ys) if math.isfinite(y)), default=None)
        if last is not None:
            x_px, y_px = ax.transData.transform((graph.xs[last], ys[last]))
            ends.append((y_px * to_pt, x_px * to_pt, i, graph.xs[last], ys[last]))
    ends.sort()
    box = ax.bbox
    label_ys = spread([end[0] for end in ends], LABEL_FONT * 1.4,
                      box.y0 * to_pt + 4, box.y1 * to_pt - 4)
    for (y_pt, x_pt, i, x, y), label_y in zip(ends, label_ys):
        ax.annotate(graph.series[i].label, xy=(x, y),
                    xytext=(box.x1 * to_pt + 8 - x_pt, label_y - y_pt), textcoords="offset points",
                    ha="left", va="center", fontsize=LABEL_FONT, color=INK,
                    arrowprops=dict(arrowstyle="-", color=SERIES_STYLE[i][0], lw=0.9,
                                    shrinkA=2, shrinkB=5, relpos=(0, 0.5)))


def spread(targets, gap, low, high):
    """Positions near the sorted `targets`, at least `gap` apart and within [low, high]."""
    blocks = []  # [sum of targets, count]; each block's labels are centred on its mean target
    for t in targets:
        blocks.append([t, 1])
        while len(blocks) > 1:
            (s1, n1), (s2, n2) = blocks[-2:]
            if (s2 / n2 - gap * (n2 - 1) / 2) - (s1 / n1 + gap * (n1 - 1) / 2) >= gap:
                break
            blocks[-2:] = [[s1 + s2, n1 + n2]]
    positions = [s / n + gap * (k - (n - 1) / 2) for s, n in blocks for k in range(n)]
    for k in range(len(positions)):  # keep the column inside the plot
        positions[k] = max(positions[k], low if k == 0 else positions[k - 1] + gap)
    for k in reversed(range(len(positions))):
        positions[k] = min(positions[k], high if k == len(positions) - 1 else positions[k + 1] - gap)
    return positions


# ---------------------------------------------------------------- main

def main():
    parser = argparse.ArgumentParser(
        description="Run the cache experiments with ../sim and plot the five analysis graphs.")
    parser.add_argument("--sim", type=Path, default=HERE.parent / "sim",
                        help="simulator binary (default: ./sim)")
    parser.add_argument("--trace", type=Path, default=HERE.parent / "traces" / "gcc_trace.txt",
                        help="trace file (default: gcc_trace.txt)")
    parser.add_argument("--cacti", type=Path, default=HERE.parent / "traces" / "cacti-spreadsheet.xls",
                        help="CACTI spreadsheet (default: cacti-spreadsheet.xls)")
    parser.add_argument("--out", type=Path, default=HERE / "graphs",
                        help="output directory (default: graphs/)")
    parser.add_argument("--jobs", type=int, default=os.cpu_count() or 1,
                        help="simulations to run in parallel (default: one per CPU)")
    parser.add_argument("--format", default="png", choices=("png", "pdf", "svg"),
                        help="image format (default: png)")
    parser.add_argument("--dpi", type=int, default=300, help="PNG resolution (default: 300)")
    args = parser.parse_args()

    sim, trace = args.sim.resolve(), args.trace.resolve()
    if not (sim.is_file() and os.access(sim, os.X_OK)):
        sys.exit(f"{sim} is not an executable simulator (build it with `make`)")
    if not trace.is_file():
        sys.exit(f"trace file {trace} not found")
    warn_if_stale(sim)
    cacti = Cacti(args.cacti)

    graphs = build_graphs(trace.name)
    # Largest and most associative caches first: they take longest, so start them early.
    configs = sorted({cfg for g in graphs for s in g.series for cfg in s.configs},
                     key=lambda c: (c.l1_assoc, c.l1_size), reverse=True)
    runs_dir = args.out / "runs"
    runs_dir.mkdir(parents=True, exist_ok=True)
    print(f"Running {len(configs)} simulations on {trace.name}, {args.jobs} at a time...")
    results, failures = run_all(sim, trace, configs, runs_dir, args.jobs)
    write_results(args.out / "results.csv", configs, results, cacti)

    print(f"\nMiss_Penalty = {cacti.miss_penalty:g} ns.  Raw outputs in {runs_dir}")
    for graph in graphs:
        values, problems = graph_values(graph, results, failures, cacti)
        image = args.out / f"graph{graph.number}.{args.format}"
        plot_graph(graph, values, problems, image, args.dpi)
        write_graph_csv(graph, values, args.out / f"graph{graph.number}.csv")
        total = sum(len(s.configs) for s in graph.series)
        print(f"Graph {graph.number} ({graph.title}): {total - len(problems)}/{total} points"
              f" -> {image.name}, graph{graph.number}.csv")
        for problem in problems:
            print(f"    not plotted: {problem}")
    print(f"All measurements: {args.out / 'results.csv'}")
    if failures:
        print(f"\n{len(failures)} simulation(s) FAILED; their output is in {runs_dir}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
