"""Gap 10 regression: redefinition conformance (Feature.redefinition_compatible).

Before the fix, ``attribute wheels : Real redefines wheels`` over an
``Integer`` inherited feature produced an empty issue list — the analyzer
checked only that the *name* being redefined existed, never that the new
typing conformed.  KerML 7.3.4.5 requires a redefining feature's type to
specialize the redefined feature's type, and the pilot validator reports
``Feature.redefinition_compatible`` for violations.

The probe (``probe10``) below is the reproduction from the gap report;
the surrounding cases pin the decidable/undecidable boundary so the rule
cannot drift into false positives.
"""

import pytest

import sysmlpy as sp

_CODE = "INCOMPATIBLE_REDEFINITION"

_PROBE10 = """
package Probe10 {
    private import ScalarValues::*;

    part def Vehicle {
        attribute wheels : Integer;
    }

    part def BadVehicle :> Vehicle {
        attribute wheels : Real redefines wheels;
    }
}
"""


def _redefinition_issues(source):
    model = sp.loads(source)
    return [issue for issue in sp.analyze(model, library=None) if issue.code == _CODE]


def test_gap10_probe10_type_mismatch_is_reported():
    """The gap-10 reproduction: Real over Integer must be an error."""
    issues = _redefinition_issues(_PROBE10)
    assert len(issues) == 1, [i.message for i in issues]
    issue = issues[0]
    assert issue.severity == "error"
    assert "wheels" in issue.message
    assert "Real" in issue.message and "Integer" in issue.message


def test_gap10_diagnostic_names_both_types_and_target():
    issue = _redefinition_issues(_PROBE10)[0]
    assert issue.reference == "wheels"
    assert "does not conform" in issue.message


def test_gap10_same_type_is_conformant():
    issues = _redefinition_issues("""
package P {
    private import ScalarValues::*;
    part def V { attribute w : Integer; }
    part def W :> V { attribute w : Integer :>> w; }
}
""")
    assert issues == []


def test_gap10_library_subtype_narrows_legally():
    """Integer specializes Real in ScalarValues, so this narrowing is legal."""
    issues = _redefinition_issues("""
package P {
    private import ScalarValues::*;
    part def V { attribute w : Real; }
    part def W :> V { attribute w : Integer :>> w; }
}
""")
    assert issues == []


def test_gap10_library_supertype_widening_is_rejected():
    issues = _redefinition_issues("""
package P {
    private import ScalarValues::*;
    part def V { attribute w : Integer; }
    part def W :> V { attribute w : Real :>> w; }
}
""")
    assert len(issues) == 1


def test_gap10_model_defined_subtype_narrows_legally():
    issues = _redefinition_issues("""
package P {
    part def Base;
    part def Special :> Base;
    part def V { attribute w : Base; }
    part def W :> V { attribute w : Special :>> w; }
}
""")
    assert issues == []


def test_gap10_model_defined_unrelated_type_is_inherited():
    """Unrelated types conjoin with the inherited typing (issue #293).

    Redefinition is a form of subsetting, so ``W::w`` keeps the ``A`` typing
    it inherits from ``V::w`` and effectively becomes an ``A and B``
    feature.  Nothing in the model contradicts that intersection, so the
    rule stays silent; only a widening is a demonstrated conflict.
    """
    issues = _redefinition_issues("""
package P {
    part def A;
    part def B;
    part def V { attribute w : A; }
    part def W :> V { attribute w : B :>> w; }
}
""")
    assert issues == []


def test_gap10_model_defined_widening_is_rejected():
    """The decidable conflict: the declared type drops the inherited one."""
    issues = _redefinition_issues("""
package P {
    part def A;
    part def Special :> A;
    part def V { attribute w : Special; }
    part def W :> V { attribute w : A :>> w; }
}
""")
    assert len(issues) == 1


def test_gap10_qualified_type_names_are_compared():
    issues = _redefinition_issues("""
package P {
    private import ScalarValues::*;
    part def V { attribute w : ScalarValues::Integer; }
    part def W :> V { attribute w : ScalarValues::Real :>> w; }
}
""")
    assert len(issues) == 1


@pytest.mark.parametrize(
    "source",
    [
        # untyped original: nothing to conform to
        """
package P {
    private import ScalarValues::*;
    part def V { attribute w; }
    part def W :> V { attribute w : Real :>> w; }
}
""",
        # untyped redefinition: inherits the original's type
        """
package P {
    private import ScalarValues::*;
    part def V { attribute w : Integer; }
    part def W :> V { attribute w :>> w; }
}
""",
        # both names unresolvable: an UNDEFINED_SYMBOL problem, not this rule
        """
package P {
    part def V { attribute w : Foo; }
    part def W :> V { attribute w : Bar :>> w; }
}
""",
    ],
)
def test_gap10_undecidable_cases_stay_silent(source):
    assert _redefinition_issues(source) == []


def test_gap10_missing_redefine_target_keeps_its_diagnostic():
    """The pre-existing undefined-target diagnostic still fires, once."""
    issues = _redefinition_issues("""
package P {
    private import ScalarValues::*;
    part def W { attribute w : Real redefines nothingHere; }
}
""")
    assert len(issues) == 1
    assert "undefined feature" in issues[0].message


def test_gap10_circular_redefinition_terminates():
    """A specialization cycle must not hang the supertype walk."""
    issues = _redefinition_issues("""
package P {
    private import ScalarValues::*;
    part def A :> B { attribute x : B; }
    part def B :> A { attribute x : A :>> x; }
}
""")
    # The cycle makes either type reachable from the other, so conformance
    # is satisfied; the important part is that analysis returns at all.
    assert issues == []


def test_gap10_self_redefinition_is_not_a_conformance_error():
    issues = _redefinition_issues("""
package P {
    private import ScalarValues::*;
    part def V { attribute w; }
    part def W :> V { attribute w : Real :>> w; }
}
""")
    assert issues == []


def test_gap10_reports_against_nearest_redefining_ancestor():
    """The rule compares with the inherited typing, two levels up if need be."""
    issues = _redefinition_issues("""
package P {
    private import ScalarValues::*;
    part def V { attribute w : Real; }
    part def M :> V { attribute w : Integer :>> w; }
    part def W :> M { attribute w : Real :>> w; }
}
""")
    assert len(issues) == 1
    assert "Integer" in issues[0].message


def test_gap10_strict_mode_raises_on_mismatch():
    model = sp.loads(_PROBE10)
    with pytest.raises(ValueError):
        sp.analyze(model, library=None, strict=True)


def test_gap10_conforming_model_is_strict_clean():
    model = sp.loads("""
package P {
    private import ScalarValues::*;
    part def V { attribute w : Real; }
    part def W :> V { attribute w : Integer :>> w; }
}
""")
    sp.analyze(model, library=None, strict=True)
