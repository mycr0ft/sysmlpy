"""Regression test for issue #209: equality of two references to the same
action.

``==`` and ``===`` are both declared over ``Anything [0..1]`` in the
bundled library (``BaseFunctions.kerml``), so comparing occurrences is
type-legal.  The evaluator only knew how to compare values, so both
operators failed identically on a reference feature::

    action original [1];
    ref action sameAction [1] = original;
    assert constraint { sameAction == original }   # "is a structure"

Two references that resolve to the same occurrence instance now compare
equal under ``==`` and ``===``, distinct occurrences stay unequal, and
value equality (and every unevaluable case) is unchanged.
"""

import sysmlpy as sp

# The reporter's repro.
_REPRO = """
package P {{
    action def Host {{
        action original [1];
        ref action sameAction [1] = original;
        assert constraint {{ {expression} }}
    }}
}}
"""


def _result(expression, text=_REPRO):
    results = sp.check_constraints(sp.loads(text.format(expression=expression))).results
    assert len(results) == 1, [r.expression_text for r in results]
    return results[0]


def test_issue_209_equal_sign_on_same_occurrence():
    r = _result("sameAction == original")
    assert (r.value, r.error) == (True, None)


def test_issue_209_triple_equal_on_same_occurrence():
    r = _result("sameAction === original")
    assert (r.value, r.error) == (True, None)


def test_issue_209_triple_not_equal_on_same_occurrence():
    r = _result("sameAction !== original")
    assert (r.value, r.error) == (False, None)


def test_issue_209_distinct_occurrences_stay_unequal():
    """Negative control: a different action is not the same occurrence."""
    r = _result(
        "mirror == separate",
        """
    package P {{
        action def Host {{
            action separate [1];
            action primary [1];
            ref action mirror [1] = primary;
            assert constraint {{ {expression} }}
        }}
    }}
    """,
    )
    assert (r.value, r.error) == (False, None)


def test_issue_209_unknown_name_stays_unevaluable():
    """Negative control: an unresolvable reference is not an identity."""
    r = _result("sameAction == this.missing")
    assert r.value is None
    assert r.error is not None


def test_issue_209_value_equality_unchanged():
    """Negative control: plain ``==`` on values keeps its behaviour."""
    equal = _result(
        "p == p",
        """
    package P {{
        part q {{
            attribute p = 1;
            attribute r = 2;
            assert constraint {{ {expression} }}
        }}
    }}
    """,
    )
    assert (equal.value, equal.error) == (True, None)
    unequal = _result(
        "p == r",
        """
    package P {{
        part q {{
            attribute p = 1;
            attribute r = 2;
            assert constraint {{ {expression} }}
        }}
    }}
    """,
    )
    assert (unequal.value, unequal.error) == (False, None)
