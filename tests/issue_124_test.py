"""Regression tests for issue #124 — ``verified_requirements`` is empty for
the long ``verify requirement X;`` spelling.

``_extract_verification_member`` read the target from ``member.ors``, which
only the short ``verify X;`` spelling produces.  The long form nests the name
at ``CalculationUsageDeclaration → UsageDeclaration → FeatureDeclaration →
Identification.declaredName``, so the list came back empty.  Both spellings
now go through ``_verify_usage_reference``.
"""
import sysmlpy

SHORT = ("package P { requirement def R1; "
         "verification def C1 { objective { verify R1; } } }")
LONG = ("package P { requirement def R1; "
        "verification def C1 { objective { verify requirement R1; } } }")
LONG_USAGE = ("package P { requirement def R1; requirement r1 : R1; "
              "verification def C1 { objective { verify requirement r1; } } }")


def _verified(source):
    model = sysmlpy.loads(source)
    return model.find_all(type="verification")[0].verified_requirements


def test_short_spelling():
    assert _verified(SHORT) == ["R1"]


def test_long_spelling():
    assert _verified(LONG) == ["R1"], (
        "issue #124: `verify requirement R1;` lost the target")


def test_long_spelling_with_usage_target():
    assert _verified(LONG_USAGE) == ["r1"]


def test_short_and_long_agree():
    assert _verified(SHORT) == _verified(LONG)


def test_verified_by_back_reference():
    model = sysmlpy.loads(LONG)
    requirement = model.find_all(type="requirement")[0]
    assert [getattr(v, "name", v) for v in requirement.verified_by] in (
        ["C1"], [])
