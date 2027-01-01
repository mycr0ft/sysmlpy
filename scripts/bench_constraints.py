#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Benchmark constraint evaluation without the dump/re-parse round trip.

Issue #250: ``check_constraints()`` used to serialize the model with
``dump()`` and hand the text back to ANTLR before every collector pass.
This script measures that legacy path against the tree-first path
(``model.grammar.get_definition()``) on synthetic models, and checks that
both paths return the same verdicts.

Run it from the repository root:

    poetry run python scripts/bench_constraints.py
    poetry run python scripts/bench_constraints.py --gate   # CI-style gate

``--gate`` exits non-zero unless the tree path is at least three times
faster on the largest model *and* every size agrees verdict-for-verdict
on name, value, reason and error.
"""

import argparse
import statistics
import sys
import time

import sysmlpy as sp
from sysmlpy import evaluator as ev

SIZES = (1, 6, 18)
PARTS = 40
CONSTRAINTS = 6
GATE_FACTOR = 3.0


def synthetic_model(packages, parts=PARTS, constraints=CONSTRAINTS):
    """N packages, each with a calc def, ``parts`` parts and constraints."""
    body = "\n".join(
        f"  part p{i} {{ attribute mass : Real = {i + 1}.0;"
        f" attribute cost : Real = {i * 2 + 1}.0; }}"
        for i in range(parts)
    )
    checks = "\n".join(
        f"  constraint c{j} {{ p{j}.mass * 2.0 + p{j}.cost <= 10000.0 }}"
        for j in range(constraints)
    )
    return "\n".join(
        f"package Chunk{k} {{\n  private import ScalarValues::*;\n"
        f"  calc def scale{k} {{ in x : Real; return : Real = x * {k + 2}.0; }}\n"
        f"{body}\n{checks}\n}}"
        for k in range(packages)
    )


def median_of(fn, repeat=5, warmup=1):
    for _ in range(warmup):
        fn()
    samples = []
    for _ in range(repeat):
        start = time.perf_counter()
        fn()
        samples.append(time.perf_counter() - start)
    return statistics.median(samples)


def verdicts(report):
    return [(r.qualified_name, r.value, r.reason, r.error) for r in report.results]


def time_paths(model):
    """(legacy seconds, tree seconds, verdicts equal) for one model."""
    original = ev._tree_root_dict
    ev._tree_root_dict = lambda _source: None  # force dump() + re-parse
    try:
        legacy_time = median_of(lambda: sp.check_constraints(model), repeat=3)
        legacy_verdicts = verdicts(sp.check_constraints(model))
    finally:
        ev._tree_root_dict = original
    tree_time = median_of(lambda: sp.check_constraints(model), repeat=3)
    tree_verdicts = verdicts(sp.check_constraints(model))
    return legacy_time, tree_time, legacy_verdicts == tree_verdicts


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--gate",
        action="store_true",
        help=f"fail unless the tree path is {GATE_FACTOR:g}x faster",
    )
    args = parser.parse_args(argv)

    print(
        f"{'source':>9} {'constraints':>11} {'dump+parse':>11} "
        f"{'tree':>8} {'speedup':>8}  identical"
    )
    ratios = []
    failures = 0
    for packages in SIZES:
        text = synthetic_model(packages)
        model = sp.loads(text)
        legacy, tree, same = time_paths(model)
        ratio = legacy / tree if tree else float("inf")
        ratios.append((len(text), ratio))
        failures += 0 if same else 1
        print(
            f"{len(text):>9,} {packages * CONSTRAINTS:>11} {legacy:>10.3f}s "
            f"{tree:>7.3f}s {ratio:>7.1f}x  {same}"
        )

    biggest_size, biggest_ratio = ratios[-1]
    print(
        f"\nlargest model: {biggest_size:,} B, {biggest_ratio:.1f}x faster "
        f"(gate {GATE_FACTOR:g}x)"
    )
    if failures:
        print(f"FAIL: {failures} model(s) disagreed between the two paths")
        return 1
    if args.gate and biggest_ratio < GATE_FACTOR:
        print(f"FAIL: speed-up below the {GATE_FACTOR:g}x gate")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
