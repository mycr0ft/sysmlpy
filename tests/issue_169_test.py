"""Regression tests for issue #169: ``abstract`` lost on 7 of 8 kinds.

``loads()`` dropped the ``abstract`` keyword for action/allocation/state/
flow usages and attribute/view/metadata definitions. ``viewpoint def`` was
the one kind that already round-tripped. The fixes route each of the
package-level arms through ``_get_occurrence_usage_prefix`` /
``_get_occurrence_definition_prefix`` (which now also falls back to the
plain ``definitionPrefix`` rule for non-occurrence definitions).
"""

import sysmlpy as sp

_CASES = [
    "abstract action a;",
    "abstract allocation a;",
    "abstract attribute def AD;",
    "abstract metadata def M;",
    "abstract state s;",
    "abstract view def V;",
    "abstract viewpoint def VP;",
    "abstract flow f;",
]


def _flat(source):
    return " ".join(sp.loads(source).dump().split())


def test_issue_169_all_kinds_round_trip():
    for inner in _CASES:
        src = "package P { %s }" % inner
        assert _flat(src) == src, src


def test_issue_169_round_trip_is_idempotent():
    for inner in _CASES:
        src = "package P { %s }" % inner
        assert _flat(_flat(src)) == src, src
