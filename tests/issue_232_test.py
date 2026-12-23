"""Regression test for issue #232: comparing unbound attributes must be
undecidable, not a wrong fact.

An unbound scalar attribute was wrapped as an ``_Occurrence`` (the #209
route) and ``==`` then compared identities, so a requirement constraint
over unbound attributes reported plain pass/fail facts:

    a == b  with no bindings   ->  False    (nonsense: nothing binds)
    a != b with no bindings    ->  True     (worse)

Chosen semantics: an operand that is an unbound attribute (typed, no
value, no instance reference) makes the comparison undecidable — an
unknown verdict, aligned with #227's verdict vocabulary.  With real
values the comparison behaves exactly as before.
"""

import sysmlpy as sp

# The reporter's repro.
_REPRO = """
package P { requirement def R {
    attribute a : ScalarValues::Integer;
    attribute b : ScalarValues::Integer;
    require constraint { %(expr)s } } }
"""


def _result(expression, bindings):
    results = sp.check_constraints(
        sp.loads(_REPRO % {"expr": expression}),
        bindings=bindings).results
    assert len(results) == 1, [r.expression_text for r in results]
    return results[0]


def test_issue_232_unbound_equality_is_undecidable():
    r = _result("a == b", {})
    assert r.value is None
    assert r.error is not None
    assert "undecidable" in r.error


def test_issue_232_bound_equality_still_decides():
    r = _result("a == b", {"a": 1, "b": 1})
    assert (r.value, r.error) == (True, None)


def test_issue_232_bound_inequality_still_decides():
    """Control: satisfied and unsatisfied values keep their verdicts."""
    r = _result("a == b", {"a": 1, "b": 2})
    assert (r.value, r.error) == (False, None)


def test_issue_232_same_reference_stays_identity_true():
    r = _result("a == a", {})
    assert (r.value, r.error) == (True, None)


def test_issue_232_unbound_vs_value_unknown():
    r = _result("a == 1", {})
    assert r.value is None
    assert r.error is not None
    # Issue #243 rewrote the one-sided diagnostic: name the missing
    # value instead of calling the feature an "occurrence".
    assert "unbound Integer" in r.error
    assert "no value" in r.error


def test_issue_232_unbound_vs_value_inequality_unknown_too():
    r = _result("a != 1", {})
    assert r.value is None
    assert r.error is not None
    assert "unbound Integer" in r.error
