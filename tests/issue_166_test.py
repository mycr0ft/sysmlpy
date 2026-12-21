"""Regression tests for issue #166.

A package-level default reference usage (``r : T;`` in package scope) had no
``defaultReferenceUsage`` arm in ``_visit_usage_element_dict()`` — only the
nested form inside a definition body was visited — so the whole declaration
was silently deleted on load. The explicit ``ref`` form at the same scope was
already handled.
"""

import sysmlpy as sp

_NESTED = "package P { part def T; part def D { r : T; } }"
_PACKAGE = "package P { part def T; r : T; }"


def _flat(source):
    return " ".join(sp.loads(source).dump().split())


def test_issue_166_nested_default_reference_survives():
    assert _flat(_NESTED) == _NESTED


def test_issue_166_package_level_default_reference_survives():
    assert _flat(_PACKAGE) == _PACKAGE


def test_issue_166_package_level_round_trip_is_stable():
    assert _flat(_flat(_PACKAGE)) == _PACKAGE
