# Concurrency benchmark harnesses

Companion scripts for [docs/concurrency.md](../../docs/concurrency.md). They all
run over the real library corpus (`src/sysmlpy/library/**/*.sysml`, 58 files) and
measure `loads(text).dump()`, so the work matches what a sweep or an LSP
workspace index actually does.

| script | what it measures |
|--------|------------------|
| `bench_steady2.py <n_files> <rounds> <workers> [freeze\|nofreeze]` | thread scaling with the copy round separated from steady state; Amdahl floor, gc delta, RSS |
| `bench_proc.py <n_files> <workers> <rounds>` | process pool with warm-parent-then-fork, same corpus and serial baseline |
| `lock_probe.py <n_files> <workers> <rounds>` | thread sweep with both module RLocks no-op'd, to test whether locks cap scaling |

Protocol, which matters as much as the numbers:

- **Discard the cold round.** Round 0 discovers new prediction states and, for
  threads, pays the per-thread DFA table copy (~1.2-1.9 s per worker). It is the
  *entry fee*, reported on its own line.
- **The process leg discards a cold serial sweep too.** `bench_proc.py` times the
  serial baseline *after* `load_dfa_cache()` has installed the 81.6 MB payload,
  because forked children inherit that install for free. Billing it to serial is
  worth ~+1.5x of phantom speedup at 8-16 workers, and ~+3x on a 6-file corpus.
- **Report median and best, not mean.** One round per run is sometimes 3-5x
  slower (a gen-2 collection over the private tables); a mean hides that and a
  mean of a single round is not a measurement.
- **Compare ratios within a build.** Free-threaded 3.14t serial is ~1.4x faster
  than GIL 3.14 serial on the same corpus, so cross-build ratios mislead.
- **Check `mismatches`/`match=`.** A speedup with a different `dump()` is a bug,
  not a result.

```bash
# from the repo root
poetry run python benchmarks/concurrency/bench_proc.py 58 12 2
poetry run python benchmarks/concurrency/bench_steady2.py 58 5 8

# free-threaded build: install one with `python3.14t -m venv ftvenv` and
# `ftvenv/bin/pip install antlr4-python3-runtime==4.13.2`, then
ftvenv/bin/python benchmarks/concurrency/bench_steady2.py 58 5 8
```

`sys._is_gil_enabled()` is printed on the first line of every run; a build that
reports `gil=True` cannot show thread scaling, whatever the interpreter is called.
