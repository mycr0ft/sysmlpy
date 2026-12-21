"""Regression tests for issue #167.

The behavior-usage dispatch in ``_visit_nested_occurrence_usage()`` had no
``concernUsage`` arm, so ``concern c;`` nested inside a part definition body
returned ``None`` and was silently dropped, while the same declaration at
package scope survived. The part definition was left with an empty body.
"""

import sysmlpy as sp

_PACKAGE = "package P { concern c; }"
_NESTED = "package P { part def D { concern c; } }"


def _flat(source):
    return " ".join(sp.loads(source).dump().split())


def test_issue_167_package_level_concern_survives():
    assert _flat(_PACKAGE) == _PACKAGE


def test_issue_167_nested_concern_survives():
    assert _flat(_NESTED) == _NESTED


def test_issue_167_nested_round_trip_is_stable():
    assert _flat(_flat(_NESTED)) == _NESTED


_MULTI = "package P { part def D { concern c; part x; } }"
_MULT_MULT = "package P { part def D { concern c [0..*]; part x; } }"


def test_issue_167_concern_survives_with_sibling_member():
    # v0.46.0 regression class: previously the lone member survived only via
    # the retained verbatim body; any second member forced an _ensure_body()
    # rebuild from children, which had no concern child, erasing it.
    assert _flat(_MULTI) == _MULTI
    assert _flat(_flat(_MULTI)) == _MULTI


def test_issue_167_concern_multiplicity_survives_with_sibling_member():
    assert _flat(_MULT_MULT) == _MULT_MULT
    assert _flat(_flat(_MULT_MULT)) == _MULT_MULT


def test_issue_167_nested_concern_is_a_real_model_element():
    model = sp.loads(_MULTI)
    concern = model.find_one("c")
    assert concern is not None
    assert concern.sysml_type == "concern"
    part_def = model.find_one("D")
    assert concern in part_def.children
