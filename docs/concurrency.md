# Concurrency and parallel parsing

What it takes to run `sysmlpy` parse work on more than one core, what we
measured on a 12-core / 24-thread host, and which knob to reach for. Numbers
are from the whole 58-file library corpus (`src/sysmlpy/library/**/*.sysml`),
not a toy model, because small corpora flatter threads in ways that do not
survive real work.

**Short version.** Parse work is CPU-bound and mutable-parser-state-bound, so:

| situation | use | measured |
|-----------|-----|----------|
| Many independent files (CLI sweeps, CI, batch) | `sysmlpy.parallel.parse_files` (process pool, warmed parent then fork) | **7.7x** on 12 workers, 692 MB total, flat in worker count |
| Workers must share one live `Model` graph (long-lived LSP) | threads, free-threaded 3.14t only | **5.3x** at 8 workers, ~4.5 GB |
| Anything on a GIL build (≤3.13, or 3.14 with the GIL on) | processes, never threads | threads are a **0.87x regression** |
| One file, many times | nothing helps: it is one parse | — |

**Supported interpreters.** `sysmlpy` requires Python 3.11 or newer, and CI
runs 3.11 (its floor) with `vermin -t=3.11-` enforcing it. That floor is not a
parallelism constraint: the pool path only needs `mp.get_context(...)` and
`ProcessPoolExecutor(mp_context=..., initializer=...)`, both of which predate
3.11. Below 3.13 there is no free-threaded build, so on the floor the process
pool is the only parallel path.

---

## 1. Why the parse path was not thread-safe

Three independent problems, in the order you hit them.

### 1.1 The generated recognizers mutate class-level tables

The ANTLR-generated `SysMLv2Lexer` / `SysMLv2Parser` hold `atn`,
`decisionsToDFA` and `sharedContextCache` as **class** attributes. Adaptive
prediction writes into them as it runs: `DFA._states` grows, `DFAState`
transitions are added in place. Two threads parsing different files through one
parser class therefore share a mutable decision cache with no lock anywhere in
the runtime.

The obvious "fix" — one shared warm table, more threads — is a data race, not a
performance trick. It shows up as corrupted prediction (wrong parse trees)
long before it shows up as a crash.

### 1.2 The DFA cache published its "loaded" flag too early

`dfa_cache.load_dfa_cache()` set the per-target `load_attempted` flag before the
payload was installed, so a second thread could observe "load attempted",
proceed to parse with empty tables, and race the install. Fixed by holding the
lock across the whole load and publishing the flag last; readers that must wait
block on it (`tests/concurrency_test.py::test_load_flag_published_after_install`).

### 1.3 `antlr_visitor._PARSE_SOURCE` was a module global

This one was the nastiest, because it produced *silently different text* rather
than an exception. `parse_to_dict()` stashed the source text in a module-level
cell and cleared it in `finally`; `_verbatim_text()` slices the original source
out of that cell to reproduce rescued constraint bodies verbatim. Two threads
interleaving `parse_to_dict()` calls meant thread A could slice text out of
thread B's source.

Evidence, before the fix, on the same file parsed 25 times through 8 threads:

```
serial:            12 runs -> 1 distinct dump() signature   (e859501ec426)
threaded:          25 runs -> 7 distinct parse_to_dict hashes,
                               8 distinct dump() hashes
divergence point:  ISQAtomicNuclear.sysml lines 241 / 271 / 354
                   "(a, b)"  vs  "(a,b)"   (rescued quantity expression)
```

After making `_PARSE_SOURCE` a `threading.local()` and having
`parse_to_dict()` restore the previous value instead of clearing it, the same
32-run threaded sweep gives **32/32 identical signatures** on both witnesses
(`ISQAtomicNuclear.sysml`, `ISQBase.sysml`), matching the serial baseline.

A CI determinism gate is only meaningful after this fix: hashing the model dump
is exactly the check that was failing.

---

## 2. The design: per-thread prediction tables

`src/sysmlpy/recognizers.py` (new) supplies recognizer classes built per
thread, memoized in `threading.local()`:

- Share only the immutable `atn` object.
- Per thread: `decisionsToDFA = [DFA(ds, i) for i, ds in enumerate(atn.decisionToState)]`
  and a fresh `PredictionContextCache()`.
- The generated `__init__` resolves these three names through the MRO, so a
  `type("_Sub", (Base,), {...})` subclass with class-level overrides is enough;
  no monkeypatching of `__init__`.
- The **ATN travels with the tables**. `ATNConfig` equality uses ATN state
  identity, so pairing a private DFA with the class ATN breaks prediction
  outright. This was a real regression: shipping the DFA split without carrying
  the ATN took the drift from 7 signatures to **9**.
- Memoization lives in `thread_classes(target)`, which `_make_parser()` calls,
  so every parse path (SysML and KerML) routes through it with no call-site
  changes.
- `dfa_cache._install()` calls `recognizers.invalidate(target)`, which bumps a
  generation counter; already-built parsers rebuild on next use.
- `SYSMLPY_THREAD_DFA_COLD=1` forces the cold path (build tables from scratch)
  for memory-tight embedders that would rather pay CPU than RSS.

The warm-cache payload handed to each thread is the five-tuple
`(parser_dfa, parser_ctx, lexer_dfa, parser_atn, lexer_atn)` from
`dfa_cache.private_tables()`; `save_dfa_cache()` takes exactly one snapshot so
counts and blob cannot straddle an install.

---

## 3. How the numbers were produced

Protocol matters more than the numbers here, because the naive protocol gives
the wrong answer in both directions.

- **Corpus**: all 58 `.sysml` files in `src/sysmlpy/library` (the same files
  `parse.library_all` uses), work per file = `loads(text).dump()`.
- **Builds**: GIL = CPython 3.14.9; free-threaded = 3.14.10 with
  `sys._is_gil_enabled() == False`, antlr4-python3-runtime 4.13.2 on both.
- **Correctness gate**: sha1 of `dump()` per file on every run; any mismatch
  against the serial signature count is `mismatches`, and it must be 0.
- **Warm-up is discarded.** Round 0 (and in practice the round after) discovers
  new prediction states, which inflates serial cost and makes threads look
  artificially good. Steady state is reported as **median and best of rounds
  1..n**, never a mean: one round in a run can be 3x slower than the others.
- **Threads**: one long-lived pool per configuration; round 0 covers per-thread
  table construction, so its cost is the *entry fee*, reported separately.
- **Processes**: warm the parent's DFA cache, then fork, so children inherit the
  populated tables copy-on-write instead of each unpickling 81.6 MB. The
  serial baseline is the *second* sweep too: the first one pays the 2 s / 81.6 MB
  `load_dfa_cache()` install, which forked children get for free — counting it
  would credit the pool with cache installation instead of parallelism (worth
  ~+1.5x at 8-16 workers, ~+3x at 6 files).
- **CPU**: `resource.getrusage(RUSAGE_SELF)`; `par = cpu/wall` is the achieved
  parallelism (meaningless for children, hence the separate
  `RUSAGE_CHILDREN` RSS reading).

---

## 4. Results

### 4.1 First pass, 12 files x 8 workers

| build | serial | threads | processes |
|-------|--------|---------|-----------|
| GIL 3.14.9 | 3.28 s | 24.90 s (0.13x) | 1.20 s (2.90x) |
| 3.14t 3.14.10 | 3.23 s | 14.10 s (0.23x, `par` 2.48) | **0.84 s (3.82x)** |

Threads rss 4,514 MB, `copies: 8`, `class_sets: 8` — each thread's private copy
is ~80 MB, costs ~1.8 s, and adds ~450 MB RSS. The 12-file corpus is also
Amdahl-bound by one large file, so the process numbers here understate the
full-library case below.

The 5.35 s -> 1.20 s process jump is the fork fix: with the default (spawn)
start method every child paid `load_dfa_cache()` — 81.6 MB, ~2.1 s — before its
first task, which made the pool *slower than serial* (0.61x).

### 4.2 Steady state, 58 files — threads on 3.14t

| workers | serial | steady | speedup | efficiency | per file | entry fee | break-even |
|--------:|-------:|-------:|--------:|-----------:|---------:|----------:|-----------:|
| 4 | 8.55 s | 2.23 s | 3.83x | 96% | 38.4 ms | 7.6 s | ~70 files |
| 8 | 8.55 s | 1.60 s | 5.34x | 67% | 27.6 ms | 10.6 s | ~90 files |
| 12 | 8.56 s | 1.48 s | 5.78x | 48% | 25.5 ms | 16.5 s | ~135 files |
| 16 | 8.42 s | 1.40 s | 6.01x | 38% | 24.1 ms | 19.3 s | ~160 files |

"Entry fee" is round 0 minus steady state: the per-thread table construction.
It works out to ~1.2-1.9 s per worker, matching the measured single-copy
unpickle of 1.76 s (parser DFA) + 1.02 s (context cache). "Break-even" is the corpus size at
which the entry fee has been repaid.

Threads therefore do **not** scale past ~8 workers. Going 8 -> 16 buys 13%
(5.34x -> 6.01x) for 5.6 GB more RSS and a 9 s longer start; 12 -> 16 buys 4%
(5.78x -> 6.01x) for 2.1 GB and 3 s. Every extra thread is another private copy
of the prediction tables.

### 4.3 Steady state, 58 files — process pool on 3.14t

| workers | serial | steady | speedup | efficiency | parent RSS | children peak |
|--------:|-------:|-------:|--------:|-----------:|-----------:|--------------:|
| 8 | 8.53 s | 1.32 s | 6.46x | 81% | 694 MB | 452 MB |
| 12 | 8.46 s | 1.09 s | 7.74x | 65% | 692 MB | 452 MB |
| 16 | 8.45 s | 1.07 s | 7.89x | 49% | 692 MB | 451 MB |
| 24 | 8.40 s | 1.14 s | 7.46x | 31% | 692 MB | 453 MB |

Steady state is the median of three rounds on one long-lived pool; best single
rounds were 1.32 s / 1.07 s / 1.03 s / 1.13 s. The `serial` column is a
post-`load_dfa_cache()` sweep — the 2 s install is measured separately and
excluded, otherwise the pool looks faster than it is because forked children
inherit an install the baseline already paid for. Getting that wrong is worth
about +1.5x of phantom speedup at 8-16 workers and +3x at 6 files.

The plateau is 12-16 workers, i.e. the physical core count: 16 is 2% ahead of 12,
inside the run-to-run spread, and 24 (SMT only) is measurably worse (7.46x vs
7.74x). Going 12 -> 24 halves efficiency for no gain.
Memory is **flat** across worker counts because forked children share the tables
copy-on-write: 24 workers cost the same 692 MB as 8. The 4.5x at 8 workers on the
GIL build (§4.4) shows the pool is not a free-threading trick — it just needs
cores.

### 4.4 GIL build, 58 files

| workers | serial | threads | processes |
|--------:|-------:|--------:|-----------|
| 8 | 12.40 s | 14.33 s (0.87x) | 2.75 s (4.5x) |

Threads on a GIL build are a straight loss even in steady state: eight private
tables that cannot run in parallel. Note the serial baseline differs from the
3.14t run (12.40 s vs 8.46 s) — compare ratios within a build, not across. The
process leg loses more here (4.5x vs 7.7x at the same worker count): with the GIL
off the children also run the interpreter ~1.45x faster, so processes get both
free-threading and core scaling. Memory tells the same story: the thread run held
4,514 MB total, against a 616 MB parent and 592 MB peak per child for the pool,
because eight workers meant eight private copies of the tables and the pool
meant none.

### 4.5 What is *not* the bottleneck

- **Locks.** The per-parse path takes ~5 `RLock` acquisitions (`dfa_cache._tstate`
  -> `maybe_save`, `recognizers._tstate`). Replacing both module locks with a
  no-op lock *after warm-up* changed the 16-worker steady state from 1.40 s to
  1.41 s. Within noise: a lock-free fast path is not worth writing.
- **GC.** A single round is sometimes 3-5x slower than its neighbours, at every
  worker count, and `gc.freeze()` does not remove it. That is one full
  generation-2 collection walking N private DFA tables, not contention. It is
  why we report median/best rather than mean; it does not affect throughput
  materially over a sweep.
- **The visitor, the model builder, dump()**. All serial-bound, all measured at
  the same per-file cost threaded and serial.

### 4.6 Reading the efficiency cliff

Per-thread private tables are mandatory for correctness (§1.1), and that is
what costs the scaling:

```
workers   private tables (N x ~80 MB)   efficiency, threads   efficiency, processes
    4                320 MB                    96%                      -
    8                640 MB                    67%                     81%
   12                960 MB                    48%                     65%
   16              1,280 MB                    38%                     49%
   24              1,920 MB                     -                      31%
```

Efficiency falls exactly as that random-access footprint grows past the last
level cache. Processes hold their lead far longer because they share **one**
copy of the tables via fork/COW — the same total state, addressed once — though
they are not immune: past 12 workers they are adding SMT siblings that contend
for the same cache. That is the whole reason the process answer wins on both
throughput and memory, and it is not fixable by tuning thread counts.

---

## 5. Recommendations

1. **Default to the process pool for independent files.** `parse_files()` with
   `workers=default_workers()` (physical-core scale, capped at 12) reaches 7.7x
   at 12 workers, 7.9x at 16 (2% ahead, inside the noise band), 7.5x at 24.
   Per-file failures come back in `FileResult.error` instead of aborting a sweep.
2. **Warm the parent, then fork.** Already the default in
   `parallel._pool_context()`; it only forks when the process is single-threaded
   (a fork with a live thread clones a lock nobody will release). A threaded
   caller gets an explicit `spawn` context instead of the interpreter default,
   so children start clean and each pays `load_dfa_cache()` (~2.1 s) through the
   pool's initializer. On 3.14 the default is `forkserver`, which starts its
   server by forking the caller — the same hazard, one process removed.
3. **Threads only when the workers must share in-memory model objects** (an LSP
   server holding one `Model`, incremental re-analysis over a shared symbol
   table). Then: free-threaded build, **≤8 workers**, budget **~600 MB per
   worker** and **~1.5 s per worker** of start-up, expect **~5x**, and start the
   pool once at server start, not per request.
4. **Never run parse threads on a GIL build.** Guard on
   `sys._is_gil_enabled()` if a codepath wants to choose for itself; 0.87x is
   worse than serial and the failure is silent.
5. **Do not raise process workers past the physical core count.** 24 workers on
   12 cores is measurably slower (7.46x vs 7.74x) and only lengthens start-up.
6. **Never share `decisionsToDFA` or `sharedContextCache` between threads.**
   Sharing the immutable `atn` is fine; sharing either mutable table is a data
   race that corrupts prediction. If a worker needs a parser, give it
   `recognizers.thread_classes()`.
7. **Gate determinism in CI, not just pass/fail.**
   `parallel.dump_hashes(paths)` returns `{path: {algo: hexdigest}}`; the serial
   map and the pool map must be identical. That is the check that would have
   caught *both* the `_PARSE_SOURCE` drift and the ATN-identity mistake.

Sizing, at 58 library files per sweep (≈150 ms/file serial):

| corpus size | process pool | threads (3.14t) |
|-------------|--------------|-----------------|
| < 10 files | skip the pool, `workers=1` | never |
| 10-90 files | 8 workers | 4 workers, if you must |
| 90-500 files | 12 workers | 8 workers |
| > 500 files | 12 workers, batch by directory | 8 workers, long-lived pool |

Below ~10 files the pool's fixed start-up (per-child `load_dfa_cache()` unless
the parent forked warm) dominates; the thread column's entry fee (§4.2) moves
its break-even much higher, ~70-160 files.

---

## 6. Reproducing

```bash
# process pool over the whole library (the recommendation); the scripts live
# in the repo so the protocol above is reproducible
poetry run python benchmarks/concurrency/bench_proc.py 58 12 3

# threads: entry fee, steady state, efficiency. Use a free-threaded build
# (3.14t, sys._is_gil_enabled() == False) -- on a GIL build this measures
# interpreter contention, not the design.
PYTHONPATH=src /path/to/3.14t/python benchmarks/concurrency/bench_steady2.py 58 5 8 nofreeze

# lock attribution: same sweep with both module RLocks no-op'd, and the
# gc.freeze() switch for the collection hiccups in section 4.5
PYTHONPATH=src /path/to/3.14t/python benchmarks/concurrency/bench_steady2.py 58 4 16 freeze
PYTHONPATH=src /path/to/3.14t/python benchmarks/concurrency/lock_probe.py 58 16 4

# the CI gate
poetry run pytest tests/concurrency_test.py tests/dfa_cache_test.py -q
```

`benchmarks/concurrency/README.md` lists what each script measures and the four
protocol rules that make the numbers comparable (discard the cold round, median
not mean, ratios within one build, `match=`/`ok=` must agree).

`tests/concurrency_test.py` (10 tests) covers: threaded dump equals serial,
threaded visitor dict equals serial, `_PARSE_SOURCE` isolation and restore,
per-thread table identity, secondary threads never touching class tables,
install invalidation, load-flag publication order, process pool equals serial,
and per-file error reporting.

Machine: 12 cores / 24 threads, Debian 13, 188 GiB RAM, warm persistent DFA cache
(81.6 MB, `~/.cache/sysmlpy/dfa-<key>.pkl`). Absolute times move with the host;
the ratios and the efficiency cliff did not.

---

## 7. Open items

- **Lazy per-thread copy.** Building the private tables at `_make_parser()`
  makes start-up scale with thread count (the entry fee in §4.2). Copying on
  first adaptive prediction instead would cut it to near zero for workers that
  never predict, at the cost of putting an ~1.8 s stall inside the first parse.
  Not implemented; would remove the break-even column entirely.
- **Shared read-only base + private overlay.** The real fix for both memory and
  entry fee, but it needs the runtime to tolerate a COW decision table — not
  achievable from outside antlr4 4.13.
- **Fork safety in embedders.** Jupyter/LSP hosts that already hold threads take
  the spawn path and pay 2.1 s per child. A persistent pool created at startup
  amortizes it; we have not measured that shape.
- **Free-threaded CPU inflation.** 3.14t reported 35.03 s CPU for 14.10 s wall
  in the first pass (biased reference counting). Throughput is real, but
  energy/cgroup budgets should assume ~2.5x CPU per unit of work.
