"""Issue #293: a redefinition inherits the redefined feature's typing.

``analyze()`` reported ``INCOMPATIBLE_REDEFINITION`` for

    part def Base { part xs : A [0..*]; }
    part def Child :> Base { part ys : B [0..*] :>> xs; }

unless the inherited type was repeated (``ys : A, B :>> xs``).  Redefinition
is a form of subsetting (KerML 1.0 7.3.4.5), so ``ys`` also inherits the
typing contributed by ``xs``; ``deriveFeatureType`` (KerML 1.0, p. 197)
combines the explicit typings with those contributed by subsetted features
and removes redundant supertypes.  The two spellings therefore denote the
same typing and must agree.

Only a *provable* conflict is still reported: a declared type that is a
proper supertype of the redefined type, i.e. a declaration that drops the
inherited typing instead of conjoining with it.
"""

import sysmlpy as sp

_CODE = "INCOMPATIBLE_REDEFINITION"

#: The issue's reproducer, with the redefinition type left as a placeholder.
_ISSUE_293 = """
package P {
    part def A;
    part def B;
    part def Both :> A, B;
    part def Base { part xs : A [0..*]; }
    part def Child :> Base {
        part ys : TYPES [0..*] :>> xs;
        part sample : Both [1] :> ys;
    }
}
"""


def _issues(source, types=None):
    """Every issue ``analyze()`` reports for *source*."""
    if types is not None:
        source = source.replace("TYPES", types)
    return list(sp.analyze(sp.loads(source), style_checks=False))


def _redefinition_issues(source, types=None):
    return [i for i in _issues(source, types) if i.code == _CODE]


def test_issue_293_reproducer_shape_is_clean():
    """The reported model, verbatim: ``B`` alone must not be diagnosed."""
    issues = _redefinition_issues(_ISSUE_293, "B")
    assert issues == [], [i.message for i in issues]


def test_issue_293_inherited_type_is_not_reported():
    """(a) The type inherited from ``xs`` clears the diagnostic."""
    assert _redefinition_issues(_ISSUE_293, "B") == []


def test_issue_293_spellings_agree():
    """(b) ``B``, ``A, B`` and ``B, A`` all describe the same typing."""
    results = {
        types: [(i.code, i.message) for i in _issues(_ISSUE_293, types)]
        for types in ("B", "A, B", "B, A")
    }
    assert results["B"] == results["A, B"] == results["B, A"] == []


def test_issue_293_narrowing_is_accepted():
    """(d) Narrowing to a subtype was and stays conformant."""
    source = """
package P {
    part def A;
    part def Narrow :> A;
    part def Base { part xs : A [0..*]; }
    part def Child :> Base { part ys : Narrow [0..*] :>> xs; }
}
"""
    assert _redefinition_issues(source) == []


def test_issue_293_explicit_supertype_is_still_reported():
    """(c) Negative control: a widening drops the inherited typing."""
    source = """
package P {
    part def A;
    part def Narrow :> A;
    part def Base { part xs : Narrow [0..*]; }
    part def Child :> Base { part ys : A [0..*] :>> xs; }
}
"""
    issues = _redefinition_issues(source)
    assert len(issues) == 1, [i.message for i in issues]
    issue = issues[0]
    assert issue.severity == "error"
    assert issue.reference == "xs"
    assert "'ys'" in issue.message
    assert "'A'" in issue.message and "'Narrow'" in issue.message


def test_issue_293_explicit_supertype_with_compatible_sibling_passes():
    """A widening next to a conforming type still leaves the set covered."""
    source = """
package P {
    part def A;
    part def Narrow :> A;
    part def Base { part xs : Narrow [0..*]; }
    part def Child :> Base { part ys : Narrow, A [0..*] :>> xs; }
}
"""
    assert _redefinition_issues(source) == []


def test_issue_293_untyped_redefinition_stays_clean():
    """A redefinition that declares no type inherits the typing already."""
    source = """
package P {
    part def A;
    part def Base { part xs : A [0..*]; }
    part def Child :> Base { part ys [0..*] :>> xs; }
}
"""
    assert _redefinition_issues(source) == []


def test_issue_293_undefined_target_is_still_reported():
    """The undefined-target diagnostic is untouched by this rule."""
    source = """
package P {
    private import ScalarValues::*;
    part def Base { attribute w : Real; }
    part def Child :> Base { attribute w : Real redefines nothingHere; }
}
"""
    issues = _redefinition_issues(source)
    assert len(issues) == 1, [i.message for i in issues]
    assert "undefined feature" in issues[0].message


def test_issue_293_occurrence_kind_behaves_the_same():
    """The issue reports the same difference for other usage kinds."""
    source = """
package P {
    occurrence def A;
    occurrence def B;
    occurrence def Both :> A, B;
    occurrence def Base { occurrence xs : A [0..*]; }
    occurrence def Child :> Base {
        occurrence ys : TYPES [0..*] :>> xs;
    }
}
"""
    assert _redefinition_issues(source, "B") == []
    assert _redefinition_issues(source, "A, B") == []
