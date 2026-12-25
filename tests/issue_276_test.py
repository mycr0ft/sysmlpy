"""#276: an action redefining another with ``:>>`` compares equal to it."""

import sysmlpy as sp

MODEL = """
package P {
    action def StepX;
    action def Parent {
        action original : StepX [1];
    }
    action def Child :> Parent {
        action local : StepX [1] :>> original;
        assert constraint eq { local == Parent::original }
        assert constraint ne { local != Parent::original }
        assert constraint selfCheck { local == Child::local }
    }
}
"""


def _verdicts(source):
    model = sp.loads(source)
    return {
        r.qualified_name.split("::")[-1]: r.value
        for r in sp.check_constraints(model).results
    }


def test_redefined_feature_compares_equal_through_supertype():
    verdicts = _verdicts(MODEL)
    assert verdicts["eq"] is True
    assert verdicts["ne"] is False
    assert verdicts["selfCheck"] is True


def test_unredefined_sibling_features_stay_distinct():
    verdicts = _verdicts("""
package P {
    action def StepX;
    action def Plain {
        action x : StepX [1];
        action y : StepX [1];
        assert constraint distinct { x == Plain::y }
        assert constraint distinctNe { x != Plain::y }
    }
}
""")
    assert verdicts["distinct"] is False
    assert verdicts["distinctNe"] is True
