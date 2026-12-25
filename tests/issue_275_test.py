"""#275: a visible model calculation must shadow a same-named built-in."""

import sysmlpy as sp

MODEL = """
package P {
    calc def ln {
        in x : ScalarValues::Integer;
        return y : ScalarValues::Integer = x + 1;
    }
    assert constraint bare { ln(1) == 0 }
    assert constraint qualified { P::ln(1) == 0 }
}
"""


def _verdicts(source):
    model = sp.loads(source)
    return {
        r.qualified_name.split("::")[-1]: r.value
        for r in sp.check_constraints(model).results
    }


def test_local_calc_shadows_builtin_for_bare_call():
    assert _verdicts(MODEL) == {"bare": False, "qualified": False}


def test_builtin_still_used_without_model_declaration():
    assert _verdicts("package P { assert constraint logcheck { ln(1) == 0 } }") == {
        "logcheck": True
    }


def test_renamed_calc_is_evaluated_the_same_either_spelling():
    assert _verdicts(MODEL.replace("ln", "bump")) == {
        "bare": False,
        "qualified": False,
    }
