#!/usr/bin/env python3
"""Regression tests for issue #262: constraint-local names resolve locally.

Two constraints each declaring ``attribute flag`` made the name ambiguous
between the constraint scopes, and with a package-level ``flag`` the
local declaration was ignored and the constraint silently reported the
outer value — a false pass.  Locally-defined names must resolve in the
constraint's own scope first.
"""

import sysmlpy as sp

TWO_LOCAL = """package P {
    assert constraint c { attribute flag = true; flag }
    assert constraint d { attribute flag = false; flag }
}"""

OUTER_AND_LOCAL = """package P {
    attribute flag : Boolean = true;
    assert constraint c { attribute flag = true; flag }
    assert constraint d { attribute flag = false; flag }
}"""

GENUINELY_AMBIGUOUS = """package P {
    part x { attribute g : Boolean = true; }
    part y { attribute g : Boolean = true; }
    assert constraint e { g }
}"""


def _by_name(src):
    results = sp.check_constraints(sp.loads(src)).results
    return {r.qualified_name: r for r in results}


def test_two_local_flags_evaluate_in_their_own_constraint_scope():
    by_name = _by_name(TWO_LOCAL)
    assert (by_name["P::c"].value, by_name["P::c"].error) == (True, None)
    assert (by_name["P::d"].value, by_name["P::d"].error) == (False, None)
    assert by_name["P::c"].passed and by_name["P::d"].failed


def test_package_level_flag_does_not_shadow_a_local():
    by_name = _by_name(OUTER_AND_LOCAL)
    assert (by_name["P::c"].value, by_name["P::c"].error) == (True, None)
    assert (by_name["P::d"].value, by_name["P::d"].error) == (False, None)
    assert by_name["P::d"].failed


def test_control_shared_name_across_instances_still_evaluates():
    """Control: a genuinely shared non-local name still resolves (and an
    unknown name still reports EVALUATION_ERROR with Unknown name)."""
    src = """package P {
    attribute g : Boolean = true;
    assert constraint e { g and g }
}"""
    result = _by_name(src)["P::e"]
    assert (result.value, result.error) == (True, None)
    assert result.passed


def test_control_genuinely_ambiguous_name_still_ambiguous():
    """Control: a name not locally defined and defined in two sibling
    scopes still reports Ambiguous."""
    by_name = _by_name(GENUINELY_AMBIGUOUS)
    result = by_name["P::e"]
    assert result.value is None
    assert "Ambiguous name 'g'" in (result.error or ""), result.error


def test_control_unknown_name_still_reports_unknown():
    src = """package P {
    assert constraint e { zzz }
}"""
    result = _by_name(src)["P::e"]
    assert result.value is None
    assert "Unknown name 'zzz'" in (result.error or "")
