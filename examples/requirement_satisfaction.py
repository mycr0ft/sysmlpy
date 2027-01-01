"""Requirement satisfaction, one result per usage.

Run from the repository root::

    python examples/requirement_satisfaction.py
"""

from pathlib import Path

import sysmlpy as sp

MODEL = Path(__file__).with_suffix(".sysml")


def main():
    model = sp.loads(MODEL.read_text())
    report = sp.check_constraints(model)
    width = max(len(r.qualified_name) for r in report.results)
    for result in report.results:
        verdict = result.value
        if verdict is True:
            state = "satisfied"
        elif verdict is False:
            state = "violated"
        else:
            state = result.reason or "unknown"
        print(f"{result.qualified_name:<{width}}  {state}")
    satisfied = [r for r in report.results if r.value is True]
    violated = [r for r in report.results if r.value is False]
    print(
        f"\n{len(satisfied)} satisfied, {len(violated)} violated, "
        f"{len(report.results) - len(satisfied) - len(violated)} unknown"
    )


if __name__ == "__main__":
    main()
