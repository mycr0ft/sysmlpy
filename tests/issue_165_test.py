"""Regression tests for issue #165.

``_make_constraint_usage_dict()`` hardcoded ``valuepart: None`` even when the
parsed ``constraintUsageDeclaration`` carried a ``valuePart``, and
``CalculationUsageDeclaration.dump()`` joined declaration and value part with
no separator. Together they made ``constraint y : C = x`` come back as
``constraint y : C;`` (load-time data loss) and, once the value survived,
as ``constraint y : C= x;`` (glued output).
"""

import sysmlpy as sp


def _flat(source):
    return " ".join(sp.loads(source).dump().split())


_BINDING = (
    "package P { constraint def C { true } "
    "constraint x : C; constraint y : C = x; }"
)
_DEFAULT = (
    "package P { constraint def C { true } "
    "constraint x : C; constraint y : C default x; }"
)


def test_issue_165_binding_survives_load_dump():
    assert _flat(_BINDING) == _BINDING


def test_issue_165_default_survives_load_dump():
    assert _flat(_DEFAULT) == _DEFAULT


def test_issue_165_round_trip_is_stable_after_fix():
    for source in (_BINDING, _DEFAULT):
        assert _flat(_flat(source)) == source
