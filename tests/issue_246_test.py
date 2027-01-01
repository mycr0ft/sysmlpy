"""Regression tests for issue #246: round trip drops a dependency
inside a definition body that carries any sibling member.

The report blamed ``doc``, but doc is incidental: a dependency survives
only as the *sole* member of a definition body.  Any sibling — a usage,
an item, an action, even a doc (the doc makes the rebuilt body
non-empty through the annotation merge) — forces ``Usage._ensure_body``
to rebuild the body from the semantic children plus doc annotations,
and a ``Dependency`` is neither a child nor a doc, so the original
``DefinitionBodyItem`` that carried it was erased whenever the rebuild
ran.

Pin sibling-independence across ``part``/``item``/``action def``
bodies, dep-first orderings, nested definitions with their own
dependencies (no duplication), and the package-scope control that
already worked.
"""

import sysmlpy as sp


def _roundtrip(src):
    return sp.loads(src).dump()


def _count(src, fragment):
    return src.count(fragment)


def test_issue_246_sole_member_survives():
    """Control: dependency as the only member already round-tripped."""
    out = _roundtrip(
        "package P { attribute def T; "
        "part def A { dependency A to B; } part def B; }"
    )
    assert _count(out, "dependency A to B") == 1, out


def test_issue_246_usage_sibling_survives():
    """The defect: a plain usage sibling dropped the dependency
    (the report's doc example, without any doc)."""
    out = _roundtrip(
        "package P { attribute def T; "
        "part def A { part x : T; dependency A to B; } part def B; }"
    )
    assert _count(out, "dependency A to B") == 1, out


def test_issue_246_doc_sibling_survives():
    out = _roundtrip(
        "package P { attribute def T; "
        "part def A { doc /* T */ dependency A to B; } part def B; }"
    )
    assert "/* T */" in out, out
    assert _count(out, "dependency A to B") == 1, out


def test_issue_246_dependency_first_survives():
    """Ordering is not the trigger: dep before the sibling dropped too."""
    out = _roundtrip(
        "package P { attribute def T; "
        "part def A { dependency A to B; part x : T; } part def B; }"
    )
    assert _count(out, "dependency A to B") == 1, out
    assert "part x : T" in out, out


def test_issue_246_item_def_body():
    out = _roundtrip(
        "package P { attribute def T; "
        "item def It { item i : T; dependency A to B; } part def B; }"
    )
    assert _count(out, "dependency A to B") == 1, out
    assert "item i : T" in out, out


def test_issue_246_action_def_body():
    out = _roundtrip(
        "package P { attribute def T; "
        "action def Ac { action act; dependency A to B; } part def B; }"
    )
    assert _count(out, "dependency A to B") == 1, out
    assert "action act" in out, out


def test_issue_246_nested_dependency_not_duplicated():
    """Each definition keeps its own dependency exactly once; the fix
    must not hoist the nested definition's dependency into the outer
    body on top of the children-driven rebuild."""
    out = _roundtrip(
        "package P { attribute def T; "
        "part def A { part x : T; dependency A to B; "
        "part def B { part y : T; dependency B to C; } } part def C; }"
    )
    assert _count(out, "dependency A to B") == 1, out
    assert _count(out, "dependency B to C") == 1, out


def test_issue_246_package_scope_dependency_control():
    """Control: dependency with a doc sibling at package scope already
    survived (the package body has a different rebuild path)."""
    out = _roundtrip(
        "package P { doc /* T */ dependency A to B; " "attribute def T; part def B; }"
    )
    assert "/* T */" in out, out
    assert _count(out, "dependency A to B") == 1, out
