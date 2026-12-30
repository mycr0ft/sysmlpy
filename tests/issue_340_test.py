"""Issue #340: ``bind y = x;`` must give ``y`` the value of ``x``.

The grammar parses a binding connector and the parse tree keeps both
ends, but the collector had no handling for ``BindingConnector`` at
all: ``y`` never got a value entry, so ``assert constraint linked {
y == 7 }`` reported ``y`` as an unbound Integer and answered
``MISSING_INPUT`` while ``x == 7`` passed.  A connector is symmetric, so
the reversed spelling has to behave the same way.
"""

import sysmlpy as sp

from sysmlpy.evaluator import check_constraints

BOUND_MODEL = """
package P {
    part def Holder {
        attribute x : ScalarValues::Integer = 7;
        attribute y : ScalarValues::Integer;
        bind y = x;
        assert constraint direct { x == 7 }
        assert constraint linked { y == 7 }
    }
}
"""

REVERSED_MODEL = BOUND_MODEL.replace("bind y = x;", "bind x = y;")


def _results(source):
    return [(r.value, r.reason) for r in check_constraints(sp.loads(source)).results]


def test_binding_connector_lends_the_value():
    assert _results(BOUND_MODEL) == [(True, None), (True, None)]


def test_binding_connector_is_symmetric():
    assert _results(REVERSED_MODEL) == [(True, None), (True, None)]


def test_both_ends_keep_the_binders_own_type():
    model = sp.loads(BOUND_MODEL)
    assert list(sp.analyze(model, style_checks=False)) == []
    assert _results(model.dump()) == [(True, None), (True, None)]
