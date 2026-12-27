"""Issue #280 / #289: the constraint resolver ignores imported calcs.

Both issues are one defect: ``check_constraints()`` only made a calc
visible from the namespaces on the caller's own scope chain, so an
explicit or wildcard import never entered the lookup.

* #289 (loud): the imported calc is simply unresolved, so a valid
  constraint reports ``UNSUPPORTED_EVALUATION`` with
  ``Unknown function 'twice'`` even though ``analyze()`` is clean.
* #280 (silent): an imported calc named like a built-in (``ln``) lost
  to the built-in table, so the constraint produced a confident wrong
  verdict with no diagnostic at all.

The fix records imports on the namespace that declares them during the
collector walk and lets ``_lookup_calc()`` treat an imported calc like a
local one, so both spellings and both import forms take one path.
"""

import pytest

import sysmlpy as sp
from sysmlpy import evaluator as ev
from sysmlpy.evaluator import (
    ConstraintReport,
    check_constraints,
)

# Verbatim from issue #289.
TWICE_WILDCARD = """package A {
  calc def twice { in x : ScalarValues::Integer;
                   return y : ScalarValues::Integer = x * 2; }
}
package B {
  private import A::*;
  assert constraint { twice(3) > 5 }
}
"""

TWICE_MEMBERSHIP = """package A {
  calc def twice { in x : ScalarValues::Integer;
                   return y : ScalarValues::Integer = x * 2; }
}
package B {
  private import A::twice;
  assert constraint { twice(3) > 5 }
}
"""

# Verbatim from issue #280 (one call by bare name, one qualified).
FN_TEMPLATE = """
package Tools {
    calc def FN {
        in x : ScalarValues::Integer;
        return y : ScalarValues::Integer = x + 1;
    }
}
package Client {
    private import Tools::FN;
    assert constraint bare { FN(1) == 2 }
    assert constraint qualified { Tools::FN(1) == 2 }
}
"""

# The built-in ``ln`` returns 0 for 1, so a shadowed call to this calc
# body (which adds one) is distinguishable from the built-in answer.
BUMP_SHADOWS_LN = """
package Tools {
    calc def ln {
        in x : ScalarValues::Integer;
        return y : ScalarValues::Integer = x + 1;
    }
}
package Client {
    private import Tools::*;
    assert constraint bare { ln(1) == 2 }
    assert constraint qualified { Tools::ln(1) == 2 }
}
"""


def _verdicts(report):
    assert isinstance(report, ConstraintReport)
    return [(r.value, r.reason) for r in report.results]


def _check(source):
    return _verdicts(check_constraints(sp.loads(source)))


# ---------------------------------------------------------------------------
# (a) an imported calc resolves and evaluates (#289)
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "source", [TWICE_WILDCARD, TWICE_MEMBERSHIP],
    ids=["wildcard", "membership"],
)
def test_imported_calc_resolves(source):
    report = check_constraints(sp.loads(source))
    assert len(report.errored) == 0
    assert len(report.passed) == 1
    assert len(report.failed) == 0
    assert _verdicts(report) == [(True, None)]


def test_reporter_model_analyzes_clean_and_evaluates():
    # The asymmetry that made #289 confusing: analyze() was already
    # import-aware, so only the evaluator disagreed.
    model = sp.loads(TWICE_WILDCARD)
    assert [i.code for i in sp.analyze(model, style_checks=False)] == []
    assert _verdicts(check_constraints(model)) == [(True, None)]


def test_recursive_import_reaches_nested_package():
    source = """package A {
  package Inner {
    calc def twice { in x : ScalarValues::Integer;
                     return y : ScalarValues::Integer = x * 2; }
  }
}
package B {
  private import A::**;
  assert constraint { twice(3) > 5 }
}
"""
    assert _check(source) == [(True, None)]


def test_imported_calc_usable_inside_nested_usage():
    source = """package A {
  calc def twice { in x : ScalarValues::Integer;
                   return y : ScalarValues::Integer = x * 2; }
}
package B {
  private import A::*;
  part p {
    assert constraint { twice(3) > 5 }
  }
}
"""
    assert _check(source) == [(True, None)]


# ---------------------------------------------------------------------------
# (b) an imported calc wins over a same-named built-in (#280)
# ---------------------------------------------------------------------------


def test_imported_calc_preferred_over_builtin():
    report = check_constraints(sp.loads(BUMP_SHADOWS_LN))
    assert len(report.errored) == 0
    assert _verdicts(report) == [(True, None), (True, None)]


def test_imported_calc_is_not_silently_replaced_by_builtin():
    # ``ln(1)`` is 0.0 as a built-in and 2 as the imported calc.  The
    # constraint must not report a confident pass for the built-in
    # answer, and it must not report one either: ``ln(1) == 0`` has to
    # evaluate to False because the model calc answers the call.
    source = """
package Tools {
    calc def ln {
        in x : ScalarValues::Integer;
        return y : ScalarValues::Integer = x + 1;
    }
}
package Client {
    private import Tools::*;
    assert constraint shadowed { ln(1) == 0 }
}
"""
    report = check_constraints(sp.loads(source))
    assert _verdicts(report) == [(False, None)]
    assert len(report.failed) == 1


@pytest.mark.parametrize("name", ["bump", "ln"])
def test_reporter_model_resolves_both_names(name):
    assert _check(FN_TEMPLATE.replace("FN", name)) == [
        (True, None), (True, None)]


# ---------------------------------------------------------------------------
# (c) negative control: a built-in with no import still resolves
# ---------------------------------------------------------------------------


def test_builtin_without_import_still_resolves():
    source = """package C {
    assert constraint { ln(1) == 0 }
    assert constraint { abs(-3) == 3 }
    assert constraint { log10(100) == 2 }
}
"""
    report = check_constraints(sp.loads(source))
    assert len(report.errored) == 0
    assert _verdicts(report) == [(True, None), (True, None), (True, None)]


def test_unrelated_package_calc_stays_out_of_scope():
    # No import: the calc in Tools must not capture the bare call
    # (issue #255's rule, still enforced).
    source = """
package Tools {
    calc def twice { in x : ScalarValues::Integer;
                     return y : ScalarValues::Integer = x * 2; }
}
package Client {
    assert constraint { twice(3) > 5 }
}
"""
    report = check_constraints(sp.loads(source))
    assert _verdicts(report) == [(None, "UNSUPPORTED_EVALUATION")]
    assert "Unknown function 'twice'" in report.results[0].error


def test_imported_non_calc_member_does_not_leak_calcs():
    source = """
package A {
  attribute k = 2;
  calc def twice { in x : ScalarValues::Integer;
                   return y : ScalarValues::Integer = x * 2; }
}
package B {
  private import A::k;
  assert constraint { twice(3) > 5 }
}
"""
    assert _check(source) == [(None, "UNSUPPORTED_EVALUATION")]


def test_local_calc_still_shadows_builtin_without_import():
    # Issue #275 precedence must survive the import change.
    source = """
package P {
    calc def ln { in x : ScalarValues::Integer;
                  return y : ScalarValues::Integer = x + 7; }
    assert constraint { ln(1) == 8 }
}
"""
    assert _check(source) == [(True, None)]


# ---------------------------------------------------------------------------
# both evaluator input paths agree (#250 tree path vs dump + re-parse)
# ---------------------------------------------------------------------------


def test_tree_and_reparse_paths_agree(monkeypatch):
    for source in (TWICE_WILDCARD, BUMP_SHADOWS_LN):
        model = sp.loads(source)
        tree = _verdicts(check_constraints(model))
        monkeypatch.setattr(ev, "_tree_root_dict", lambda _s: None)
        reparse = _verdicts(check_constraints(model))
        monkeypatch.undo()
        assert tree == reparse == [(True, None)] * len(tree)
