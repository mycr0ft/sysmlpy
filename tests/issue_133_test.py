"""Issue #133: a calculation's ``return`` was evaluated as a member, not a result.

``calc def C { attribute x = 1; return y = 2; }`` evaluated to ``1`` because
the ``ReturnParameterMember`` grammar form was never turned into a result
binding: the loader dropped it, so the evaluator fell back to the last
member expression it could see.  The fix adds the ``ReturnParameterMember``
branch plus ``_return_reference_name()`` so the return member is kept and
its expression is what the calculation evaluates.
"""

import sysmlpy
from sysmlpy.evaluator import evaluate_calculation


def test_return_after_attribute_evaluates_to_two():
    model = sysmlpy.loads("package P { calc def C { attribute x = 1; return y = 2; } }")
    assert evaluate_calculation(model, "C") == 2


def test_return_before_attribute_evaluates_to_two():
    model = sysmlpy.loads("package P { calc def C { return y = 2; attribute x = 1; } }")
    assert evaluate_calculation(model, "C") == 2


def test_bare_return_binds_the_expression():
    model = sysmlpy.loads(
        "package P { private import ScalarValues::*; "
        "calc def C { attribute x = 1; return : Integer = x; } }"
    )
    assert evaluate_calculation(model, "C") == 1


def test_return_member_is_not_reported_as_unresolved():
    model = sysmlpy.loads("package P { calc def C { attribute x = 1; return y = 2; } }")
    codes = [i.code for i in sysmlpy.analyze(model, style_checks=False)]
    assert "UNRESOLVED_EXPRESSION_IDENTIFIER" not in codes


def test_return_member_survives_round_trip():
    src = "package P { calc def C { attribute x = 1; return y = 2; } }"
    model = sysmlpy.loads(src)
    dumped = " ".join(model.dump().split())
    assert "return y = 2;" in dumped
    reloaded = sysmlpy.loads(model.dump())
    assert evaluate_calculation(reloaded, "C") == 2
