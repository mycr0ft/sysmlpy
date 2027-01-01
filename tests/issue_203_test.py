"""Regression test for issue #203: standard features used from an item or
occurrence redefinition (`:>> subitems`, `:>> suboccurrences`, and the
``timeslice``/``snapshot`` shot features) fired ``IMPLICIT_LIBRARY_IMPORT``
unless the definition named its library base explicitly.  ``item def`` and
``occurrence def`` implicitly specialize ``Items::Item`` /
``Occurrences::Occurrence`` (SysML 2.0, Table 31), and the inherited-member
lookup must follow that library lineage — including transitively through a
model definition.  Issue #156 closed the ``part def`` case only.  A
misspelled target must still report ``UNDEFINED_SYMBOL``.
"""

import sysmlpy as sp

_CASES = [
    ("item", "Items::Item", "item p : A :>> subitems;"),
    ("item", "Items::Item", "item p : A :>> subitemz;"),
    ("occurrence", "Occurrences::Occurrence", "occurrence p : A :>> suboccurrences;"),
    (
        "occurrence",
        "Occurrences::Occurrence",
        "timeslice t { snapshot :>> startShot; snapshot :>> endShot; }",
    ),
]


def _issues(text):
    return [
        (i.code, i.reference)
        for i in sp.analyze(sp.loads(text), style_checks=False)
        if i.severity in ("error", "warning")
    ]


def test_issue_203_implied_library_base_clean():
    for kind, base, body in _CASES:
        if "subitemz" in body:
            continue
        for specialization in ("", f" :> {base}"):
            src = f"package P {{ {kind} def A{specialization} {{ {body} }} }}"
            assert _issues(src) == [], src


def test_issue_203_misspelled_target_still_flagged():
    for kind, _base, body in _CASES:
        if "subitemz" not in body:
            continue
        src = f"package P {{ {kind} def A {{ {body} }} }}"
        codes = [code for code, _ref in _issues(src)]
        assert "UNDEFINED_SYMBOL" in codes, codes


def test_issue_203_inherited_through_model_definition():
    assert (
        _issues("package P { item def A; item def B :> A { item q :>> subitems; } }")
        == []
    )
