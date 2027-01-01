# Issue #328: same-named requirement definitions in different packages.
#
# ``A::R`` and ``B::R`` each declare a condition named ``limit``; the
# usages ``a : A::R`` and ``b : B::R`` must each receive only their own
# definition's condition.  On 0.119.2 both definitions were keyed by the
# bare last segment ``R``, so every usage inherited both conditions and
# reported a false violation.  The usage rows must also be emitted in a
# stable order.

import sysmlpy

SRC = """\
package A {
    requirement def R {
        attribute n : ScalarValues::Integer;
        require constraint limit { n >= 5 }
    }
    requirement a : A::R { attribute :>> n = 7; }
}
package B {
    requirement def R {
        attribute n : ScalarValues::Integer;
        require constraint limit { n < 5 }
    }
    requirement b : B::R { attribute :>> n = 2; }
}
"""


def _rows():
    return [
        (r.qualified_name, r.expression_text, r.value, r.reason)
        for r in sysmlpy.check_constraints(sysmlpy.loads(SRC)).results
    ]


def test_issue_328_usage_sees_only_its_own_definition():
    usage = {}
    for qname, text, value, reason in _rows():
        if qname.startswith(("A::a::", "B::b::")):
            usage.setdefault(qname, []).append((text, value, reason))
    assert usage == {
        "A::a::limit": [("n >= 5", True, None)],
        "B::b::limit": [("n < 5", True, None)],
    }, usage


def test_issue_328_definition_rows_are_still_reported():
    definition = [
        (q, t, v, r) for q, t, v, r in _rows() if q in ("A::R::limit", "B::R::limit")
    ]
    assert sorted(definition) == [
        ("A::R::limit", "n >= 5", None, "MISSING_INPUT"),
        ("B::R::limit", "n < 5", None, "MISSING_INPUT"),
    ]


def test_issue_328_rows_are_deterministic_across_runs():
    first = _rows()
    assert first == _rows() == _rows() == _rows() == _rows()
