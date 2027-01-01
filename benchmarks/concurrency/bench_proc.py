"""Process-pool reference over the library corpus, same work as the thread bench.

`parallel.parse_files` warms the parent DFA cache and then forks, so children
inherit the tables copy-on-write instead of each unpickling 80 MB. The serial
column here is the same in-process baseline the thread bench uses, so the two
legs are directly comparable.

Usage: bench_proc.py <n_files> <workers> <rounds>
"""

import resource
import sys
import time
from pathlib import Path

import sysmlpy
from sysmlpy import parallel

LIB = Path(__file__).resolve().parents[2] / "src" / "sysmlpy" / "library"


def one(p):
    t = time.perf_counter()
    sysmlpy.loads(Path(p).read_text()).dump()
    return time.perf_counter() - t


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 58
    workers = int(sys.argv[2]) if len(sys.argv) > 2 else 8
    rounds = int(sys.argv[3]) if len(sys.argv) > 3 else 3
    files = sorted(str(p) for p in LIB.rglob("*.sysml"))[:n]
    gil = getattr(sys, "_is_gil_enabled", lambda: True)()
    print(
        f"python={sys.version.split()[0]} gil={gil} files={len(files)} "
        f"workers={workers} rounds={rounds}"
    )

    # Discard a cold pass first: the first parse triggers load_dfa_cache() (the
    # 81.6 MB install, ~2 s), and forked children inherit the installed tables.
    # If the serial baseline paid that and the pool did not, the speedup would
    # be measuring the cache install, not parallelism.
    t0 = time.perf_counter()
    for f in files:
        one(f)
    print(f"serial cold sweep = {time.perf_counter() - t0:6.2f}s (discarded)")

    t0 = time.perf_counter()
    for f in files:
        one(f)
    serial = time.perf_counter() - t0
    print(f"serial warm sweep = {serial:6.2f}s")

    for r in range(rounds):
        t0 = time.perf_counter()
        res = parallel.parse_files(files, workers=workers, result="dump")
        w = time.perf_counter() - t0
        ok = sum(1 for x in res if x.ok)
        print(
            f"  round {r}: wall={w:6.2f}s ok={ok}/{len(res)} "
            f"speedup={serial / w:4.2f}x"
        )
    self_rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss // 1024
    child_rss = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss // 1024
    print(f"  maxrss self={self_rss}MB children_peak={child_rss}MB")


if __name__ == "__main__":
    main()
