"""Issue #341: a ``:>>`` target with a dotted path must keep every segment.

``ref part probe :>> rack.sensor;`` is parsed as a ``Redefinitions``
member whose first segment lives in
``OwnedRedefinition.redefinedFeature`` while the rest is a sibling
feature chain.  Reading only the first ``QualifiedName`` recorded the
alias ``("rack",)``, so ``probe == rack.sensor`` compared against the
container and answered False.  The ``=`` spelling was never affected
and must stay green.
"""

import sysmlpy as sp

from sysmlpy.evaluator import check_constraints

TEMPLATE = """
package P {
    part def Base { part rack { part sensor; } }
    part def Child :> Base {
        ref part probe :OP: rack.sensor;
        assert constraint target { probe == rack.sensor }
        assert constraint prefix { probe == rack }
    }
}
"""


def _verdicts(op):
    source = TEMPLATE.replace(":OP:", op)
    return [r.value for r in check_constraints(sp.loads(source)).results]


def test_redefinition_records_the_full_dotted_path():
    assert _verdicts(":>>") == [True, False]


def test_value_binding_of_the_same_path_still_works():
    assert _verdicts("=") == [True, False]


def test_redefinition_spelling_agrees_with_the_value_spelling():
    assert _verdicts(":>>") == _verdicts("=")
