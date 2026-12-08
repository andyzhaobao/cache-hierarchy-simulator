# Cache Hierarchy Simulator with Stream-Buffer Prefetching

A trace-driven simulator for a configurable two-level cache hierarchy, written
in C++. It models set-associative L1 and L2 caches with LRU replacement and a
write-back, write-allocate policy, plus an optional stream-buffer prefetcher
attached to the last-level cache. Given a memory trace, it reports final cache
contents, hit/miss/writeback counts at each level, and total memory traffic.

Everything is parameterized from the command line, so one binary covers
direct-mapped through fully associative caches, L1-only or L1+L2 hierarchies,
and prefetching on or off.

---

## Result

The simulator matches the reference output exactly (cache contents, stream
buffer contents and every counter) on all 13 reference runs it was checked
against:

| Runs | What they exercise |
|---|---|
| 8 baseline runs | L1 only, L1+L2, and each with 1 to 7 stream buffers of depth 1 to 6, on the gcc trace |
| Odd associativity | 64 B blocks, 3.5 KB 7-way L1 |
| Fully associative | 1 KB L1 with 64 ways (a single set) |
| Other workloads | perl (L1 only), vortex (L1+L2), compress (L1 with 8 stream buffers of depth 4) |

Only the printed trace path differed, because the runs were launched with a
full path instead of a bare file name.

Design-space sweeps on the gcc trace (miss rates from the simulator; average
access time (AAT) combines those with CACTI hit times for 45 nm caches and a
fixed memory miss penalty):

| Question | Finding |
|---|---|
| How much do size and associativity matter? | At 1 KB, going from direct-mapped to 8-way cuts the L1 miss rate from 19.35 % to 13.63 %. By 256 KB every organization hits the same 2.58 % floor, which is compulsory misses. |
| What L1 is fastest on its own? | 4-way at 16 to 32 KB, with an AAT of 0.80 ns. Bigger caches miss less, but their slower hit time makes AAT climb back to 1.22 ns at 1 MB. |
| What changes with a 16 KB L2 behind it? | The best L1 becomes a small, direct-mapped 8 KB cache (0.715 ns). With L2 catching misses, a fast hit time matters more than a low miss rate. |
| What block size is best? | It grows with cache size: 32 B for 1 to 4 KB caches, 64 B at 8 KB, and 128 B at 16 to 32 KB. In small caches, large blocks evict useful data. |
| Does a bigger L2 help? | A 64 KB L2 with a 2 KB L1 gives the lowest AAT measured with an L2, 0.708 ns, but the gain over a 16 KB L2 is only about 0.03 ns. |

Prefetching on a microbenchmark that interleaves three sequential streams
(1 KB direct-mapped L1, 16 B blocks, stream buffers of 4 blocks):

| Stream buffers | 0 | 1 | 2 | 3 | 4 |
|---|---|---|---|---|---|
| L1 miss rate | 25.00 % | 25.00 % | 25.00 % | 0.10 % | 0.10 % |

With fewer buffers than streams, the streams keep replacing each other's
buffers before any prefetched block is used (LRU thrashing). Once there is one
buffer per stream, almost every miss is covered.

| Miss rate vs. L1 size | AAT vs. L1 size | AAT with a 16 KB L2 |
|---|---|---|
| ![](experiments/graphs/graph1.png) | ![](experiments/graphs/graph2.png) | ![](experiments/graphs/graph3.png) |
| **Miss rate vs. block size** | **AAT for three L2 sizes** | |
| ![](experiments/graphs/graph4.png) | ![](experiments/graphs/graph5.png) | |

Full data: `experiments/graphs/results.csv` (every measurement of every run),
one CSV per graph, and `experiments/tables/table1.csv`.

---

## Usage

```bash
make
./sim <BLOCKSIZE> <L1_SIZE> <L1_ASSOC> <L2_SIZE> <L2_ASSOC> <PREF_N> <PREF_M> <trace_file>
```

| Argument | Meaning |
|---|---|
| `BLOCKSIZE` | Block size in bytes (power of two), shared by both levels |
| `L1_SIZE`, `L1_ASSOC` | L1 capacity in bytes and associativity |
| `L2_SIZE`, `L2_ASSOC` | L2 capacity and associativity; `L2_SIZE = 0` means no L2 |
| `PREF_N` | Number of stream buffers; `0` disables prefetching |
| `PREF_M` | Blocks held by each stream buffer |
| `trace_file` | One access per line: `r <hex address>` or `w <hex address>` |

Example, a 32 B block, 1 KB 2-way L1, 12 KB 6-way L2, with 7 stream buffers of
6 blocks:

```bash
./sim 32 1024 2 12288 6 7 6 gcc_trace.txt
```

Benchmark traces are not included in this repository. To reproduce the
sweeps, put `gcc_trace.txt`, `streams_trace.txt` and the CACTI timing
spreadsheet (`cacti-spreadsheet.xls`) in `traces/` and run:

```bash
python3 experiments/make_graphs.py --jobs 8   # writes experiments/graphs/*.png and *.csv
python3 experiments/make_table.py             # writes experiments/tables/table1.csv
```

The graph script needs `matplotlib` and `xlrd`. Each configuration is simulated
once, in parallel, and any point that cannot be computed (for example, a cache
with no CACTI entry) is reported and left off the plot instead of failing
silently.

---

## Design

### Cache levels

Each level is a `cache` object holding a vector of sets. Each set is a
`std::deque` ordered from LRU (front) to MRU (back), so:

- a hit moves the block to the back of its deque,
- a miss in a full set evicts from the front,
- a new block is pushed to the back.

Levels are chained through a `nextCache` pointer. A miss in L1 allocates the
block locally and issues a read to L2, and evicting a dirty block issues a
write to the next level. That gives write-back, write-allocate behavior at
every level without special cases, and the same code handles one or two
levels.

### Stream-buffer prefetcher

The prefetcher sits at the lowest cache level (L2 if present, otherwise L1).
Each stream buffer is stored as just the block address at its head, since a
buffer always holds `PREF_M` consecutive blocks starting there. The buffers
live in a deque that is kept in LRU order.

- **Cache miss, buffer hit:** the block is served from the buffer instead of
  memory (no demand miss counted). The buffer advances past the hit, prefetches
  enough blocks to refill, and becomes MRU.
- **Cache miss, buffer miss:** the LRU buffer is replaced by a new stream
  starting at the next block, and `PREF_M` blocks are prefetched.
- **Cache hit, buffer hit:** the buffer still advances, so it stays ahead of a
  stream that is being served from the cache.

Storing only the head address makes a buffer lookup a range check and keeps
the prefetcher's state to `PREF_N` integers.

### Reported measurements

Per level: reads, read misses, writes, write misses, miss rate, writebacks and
prefetches. Memory traffic is counted as the last level's demand misses plus
its writebacks plus its prefetches.

---

## Repository layout

```
sim.cc                 Command-line parsing, trace loop, statistics output
sim.h                  cache and prefetcher classes
Makefile               Builds ./sim with g++ -O3
experiments/make_graphs.py   Parallel design-space sweep, AAT model and plots
experiments/make_table.py    Prefetching experiment
experiments/graphs/          Plots (PNG) and the data behind them (CSV)
experiments/tables/          Prefetching results (CSV)
docs/design-notes.md   Planning notes written before implementation
```

The `main()` scaffold (argument parsing and trace reading) came from the
assignment starter code. The cache and prefetcher models, statistics, sweep
scripts and analysis are my own.

---

## Notes

Developed as coursework for ECE 563 (Fall 2026) at NC State University. If you
are currently enrolled in this course, submitting this work as your own is an
academic integrity violation.
