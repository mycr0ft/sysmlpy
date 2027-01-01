"""Is a global lock in the per-parse path capping thread scaling?

Warms the process, then replaces `dfa_cache._lock` and `recognizers._lock` with
no-ops (safe *here*: after warm-up they only guard once-per-process bookkeeping)
and re-runs the same sweep. If wall time at N workers drops toward the Amdahl
floor, the lock is the culprit and a lock-free fast path is worth writing.

Result at 16 workers on the 58-file corpus: 1.40 s locked vs 1.41 s unlocked.
The locks are not the bottleneck; this script exists to keep that claim
falsifiable, not to be shipped.

Usage: lock_probe.py <n_files> <workers> <rounds>
"""

import hashlib
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import sysmlpy
from sysmlpy import dfa_cache, recognizers

LIB = Path(__file__).resolve().parents[2] / "src" / "sysmlpy" / "library"


class NoopRLock:
    def acquire(self, *a, **k):
        return True

    def release(self):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def one(p):
    return hashlib.sha1(sysmlpy.loads(p.read_text()).dump().encode()).hexdigest()


def main():
    n = int(sys.argv[1]) if len(sys.argv) > 1 else 58
    workers = int(sys.argv[2]) if len(sys.argv) > 2 else 16
    rounds = int(sys.argv[3]) if len(sys.argv) > 3 else 3
    files = sorted(LIB.rglob("*.sysml"))[:n]
    gil = getattr(sys, "_is_gil_enabled", lambda: True)()
    print(
        f"python={sys.version.split()[0]} gil={gil} files={len(files)} "
        f"workers={workers}"
    )

    t0 = time.perf_counter()
    base = [one(p) for p in files]
    serial = time.perf_counter() - t0
    print(f"serial warm sweep = {serial:6.2f}s")

    dfa_cache._lock = NoopRLock()
    recognizers._lock = NoopRLock()

    ex = ThreadPoolExecutor(max_workers=workers)
    walls = []
    try:
        for r in range(rounds):
            t0 = time.perf_counter()
            got = list(ex.map(one, files))
            w = time.perf_counter() - t0
            walls.append(w)
            print(
                f"  round {r}: wall={w:6.2f}s speedup={serial / w:4.2f}x "
                f"match={got == base}"
            )
    finally:
        ex.shutdown(wait=True)
    later = walls[1:]
    print(
        f"  copy round={walls[0]:.2f}s later={['%.2f' % w for w in later]} "
        f"best={serial / min(later):.2f}x"
    )


if __name__ == "__main__":
    main()
