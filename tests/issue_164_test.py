"""Regression tests for issue #164.

``_visit_non_behavior_body_item()`` handled only annotating elements in its
``DefinitionMemberContext`` branch, so a ``dependency A to B;`` nested in a
``verification def`` body (a ``DefinitionElement`` child) returned ``None``
and the whole statement was deleted. The same dependency at package scope
already survived via ``_visit_definition_element_dict()``.
"""

import sysmlpy as sp

_PACKAGE = (
    "package P { part def B; verification def A; dependency A to B; }")
_NESTED = (
    "package P { part def B; verification def A { dependency A to B; } }")
_NAMED = (
    "package P { part def B; verification def A { dependency d from A to B; } }")


def _flat(source):
    return " ".join(sp.loads(source).dump().split())


def test_issue_164_package_scope_dependency_still_survives():
    assert _flat(_PACKAGE) == _PACKAGE


def test_issue_164_nested_dependency_survives():
    assert _flat(_NESTED) == _NESTED


def test_issue_164_named_nested_dependency_survives():
    assert _flat(_NAMED) == _NAMED


def test_issue_164_nested_round_trip_is_stable():
    assert _flat(_flat(_NESTED)) == _NESTED
