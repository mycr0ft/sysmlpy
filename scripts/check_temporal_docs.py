#!/usr/bin/env python3
"""Execute every fenced Python block in the temporal documentation.

The docs claim behaviour; this script checks it. Rules:

* Only ```` ```python ```` fences are run.  Other fences are prose.
* Blocks on one page share a namespace and run in document order, so a
  later block may use a name an earlier block defined.
* A line comment `# expect: TEXT` is an assertion: TEXT must appear in
  that block's standard output.  Several `# expect:` lines in one block
  must all appear.
* Any exception escapes and fails the run.  Examples that are supposed to
  fail must catch the exception and print it.

Run from the repository root:

    python scripts/check_temporal_docs.py

Exit status 0 means every documented block behaved as documented.
"""

from __future__ import annotations

import io
import re
import sys
import traceback
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = [
    ROOT / "docs" / "temporal.md",
    ROOT / "docs" / "temporal-tutorial.md",
    ROOT / "docs" / "temporal-howto.md",
]

FENCE = re.compile(r"^```python[ \t]*$", re.MULTILINE)
CLOSE = re.compile(r"^```[ \t]*$", re.MULTILINE)
EXPECT = re.compile(r"^[ \t]*#[ \t]*expect:[ \t]?(.*)$", re.MULTILINE)


def blocks_of(text: str):
    """Yield (line_number, source) for each python fence in *text*."""
    for match in FENCE.finditer(text):
        start = match.end() + 1
        end_match = CLOSE.search(text, start)
        if end_match is None:
            raise SystemExit(
                f"unterminated python fence at line {text.count(chr(10), 0, match.start()) + 1}"
            )
        source = text[start : end_match.start()]
        yield text.count("\n", 0, match.start()) + 1, source


def run_page(path: Path) -> tuple[int, list[str]]:
    text = path.read_text(encoding="utf-8")
    namespace = {"__name__": "__doc__", "__file__": str(path)}
    failures: list[str] = []
    count = 0
    for line, source in blocks_of(text):
        count += 1
        wants = [want.strip() for want in EXPECT.findall(source)]
        buffer = io.StringIO()
        try:
            with redirect_stdout(buffer):
                exec(compile(source, f"{path.name}:{line}", "exec"), namespace)
        except Exception:
            failures.append(
                f"{path.name}:{line}: block raised\n{traceback.format_exc().rstrip()}"
            )
            continue
        printed = buffer.getvalue()
        for want in wants:
            if want not in printed:
                failures.append(
                    f"{path.name}:{line}: documented output missing\n"
                    f"  expected substring: {want!r}\n"
                    f"  actual output:\n{printed.rstrip()}"
                )
    if count == 0:
        failures.append(f"{path.name}: no python blocks found")
    return count, failures


def main() -> int:
    failures: list[str] = []
    total = 0
    for path in DOCS:
        if not path.exists():
            failures.append(f"missing documentation page: {path}")
            continue
        count, page_failures = run_page(path)
        total += count
        failures.extend(page_failures)
    if failures:
        print("\n\n".join(failures), file=sys.stderr)
        print(
            f"\n{len(failures)} problem(s) in the temporal documentation",
            file=sys.stderr,
        )
        return 1
    print(f"every block behaved as documented ({len(DOCS)} pages, {total} blocks)")
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(ROOT / "src"))
    sys.exit(main())
