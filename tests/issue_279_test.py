"""#279: an unrelated same-named action must not break identity."""

import sysmlpy as sp

SOURCE = """
package P {
    action def Base { action original [1]; }
    EXTRA
    action def Child :> Base {
        action local [1] :>> original;
        assert constraint eq { local == Base::original }
        assert constraint ne { local != Base::original }
    }
}
"""

OTHER = "action def Other { action original [1]; }"

PIN = """
package P {
    action def Base { action original [1]; }
    action def Other { action original [1]; }
    action def Child :> Base {
        action local [1] :>> original;
        assert constraint same { local == Base::original }
        assert constraint other { local == Other::original }
        assert constraint distinct { Base::original != Other::original }
    }
}
"""

DEEP = """
package P {
    action def Base { action original [1]; }
    action def Other { action original [1]; }
    action def Mid :> Base { }
    action def Child :> Mid {
        action local [1] :>> original;
        assert constraint eq { local == Base::original }
        assert constraint ne { local != Base::original }
    }
}
"""


def _results(extra):
    model = sp.loads(SOURCE.replace("EXTRA", extra))
    return {
        r.qualified_name.split("::")[-1]: r
        for r in sp.check_constraints(model).results
    }


def _checked(source):
    model = sp.loads(source)
    results = {
        r.qualified_name.split("::")[-1]: r
        for r in sp.check_constraints(model).results
    }
    return results, sp.analyze(model)


def test_unrelated_action_does_not_shadow_redefinition_target():
    results = _results(OTHER)
    assert results["eq"].value is True, results["eq"].error
    assert results["ne"].value is False, results["ne"].error


def test_reported_model_raises_no_false_diagnostic():
    # (a) analysis already accepted both models; it must keep doing so.
    for extra in ("", OTHER):
        source = SOURCE.replace("EXTRA", extra)
        results, issues = _checked(source)
        assert results["eq"].value is True, results["eq"].error
        assert results["ne"].value is False, results["ne"].error
        assert issues == [], source


def test_genuine_redefinition_still_resolves():
    # (b) the plain model is the regression guard for #276.
    results = _results("")
    assert results["eq"].value is True, results["eq"].error
    assert results["ne"].value is False, results["ne"].error


def test_redefinition_target_follows_the_whole_supertype_chain():
    results, issues = _checked(DEEP)
    assert results["eq"].value is True, results["eq"].error
    assert results["ne"].value is False, results["ne"].error
    assert issues == []


def test_same_named_features_in_distinct_scopes_stay_distinct():
    # (c) pin: `local` redefines Base's feature only; Other's feature
    # shares the name but not the identity, and neither do the two
    # definitions' features with each other.
    results, issues = _checked(PIN)
    assert results["same"].value is True, results["same"].error
    assert results["other"].value is False, results["other"].error
    assert results["distinct"].value is True, results["distinct"].error
    assert issues == []
