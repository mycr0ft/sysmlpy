"""Steady-state thread scaling over the library corpus.

Round 0 of a worker pool pays the per-thread DFA table copy, so it is reported
separately as the *entry fee* and excluded from the steady-state statistic.
Rounds are summarised by median and best, not mean: one round in a run is
sometimes 3-5x slower than its neighbours (a full gen-2 collection walking N
private DFA tables), which skews a mean badly.

Also prints the Amdahl floor (the heaviest single file bounds any pool) and the
gc collection delta per round.

Usage: bench_steady2.py <n_files> <rounds> <workers> [freeze|nofreeze]
"""

import gc
import resource
import statistics
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import sysmlpy
from sysmlpy import recognizers

LIB = Path(__file__).resolve().parents[2] / "src" / "sysmlpy" / "library"


def one(p):
    t = time.perf_counter()
    sysmlpy.loads(p.read_text()).dump()
    return time.perf_counter() - t


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 58
    rounds = int(sys.argv[2]) if len(sys.argv) > 2 else 5
    workers = int(sys.argv[3]) if len(sys.argv) > 3 else 8
    freeze = len(sys.argv) > 4 and sys.argv[4] == "freeze"
    files = sorted(LIB.rglob("*.sysml"))[:n]
    gil = getattr(sys, "_is_gil_enabled", lambda: True)()
    print(
        f"python={sys.version.split()[0]} gil={gil} files={len(files)} "
        f"rounds={rounds} workers={workers} freeze={freeze}"
    )

    # Serial reference: the first sweep is reported (cold tables) but the
    # second, warm sweep is the baseline every speedup is measured against.
    t0 = time.perf_counter()
    for p in files:
        one(p)
    print(f"serial cold sweep = {time.perf_counter() - t0:6.2f}s")
    per = {p.name: one(p) for p in files}
    total = sum(per.values())
    top = sorted(per.items(), key=lambda kv: -kv[1])[:3]
    print(
        f"serial warm sweep = {total:6.2f}s   Amdahl floor = {max(per.values()):5.2f}s "
        f"({top[0][0]}) ceiling={total / max(per.values()):.1f}x"
    )
    print("   heaviest:", ", ".join(f"{k}={v:.2f}s" for k, v in top))

    ex = ThreadPoolExecutor(max_workers=workers)
    walls = []
    try:
        for r in range(rounds):
            g = sum(s["collections"] for s in gc.get_stats())
            t0 = time.perf_counter()
            list(ex.map(one, files))
            w = time.perf_counter() - t0
            d = sum(s["collections"] for s in gc.get_stats()) - g
            walls.append(w)
            print(f"  round {r}: wall={w:6.2f}s  gc_collections_delta={d}")
            if r == 0 and freeze:
                gc.collect()
                gc.freeze()
                print("  gc.freeze() after round 0 (private tables become permanent)")
    finally:
        ex.shutdown(wait=True)
    later = walls[1:]
    print(
        f"  copy round = {walls[0]:.2f}s   later rounds = "
        f"{['%.2f' % w for w in later]}"
    )
    print(
        f"  steady median={statistics.median(later):.2f}s min={min(later):.2f}s "
        f"max={max(later):.2f}s  speedup median={total / statistics.median(later):.2f}x "
        f"best={total / min(later):.2f}x"
    )
    print(
        f"  counters={recognizers.stats()['counters']} "
        f"rss_mb={resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024}"
    )


if __name__ == "__main__":
    main()
