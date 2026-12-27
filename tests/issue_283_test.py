"""#283: the declared type is independent of :>> ordering in a redefinition."""

import sysmlpy as sp

SOURCE = """
package P {
    part def Leaf;
    part def Box { part child : Leaf; }
    part def Base { part holder : Box; }
    part def Derived :> Base {
        part SPEC;
        assert constraint direct { holder istype Box }
        assert constraint chain { holder.child istype Leaf }
        assert constraint wrong { holder istype Leaf }
        assert constraint wrong2 { holder.child istype Box }
    }
}
"""

REDEFINED = """
package P {
    part def Leaf;
    part def Box { part child : Leaf; }
    part def Base { part holder : Box; }
    part def Derived :> Base {
        part renamed :>> holder;
        assert constraint same { renamed istype Box }
        assert constraint chained { renamed.child istype Leaf }
    }
}
"""

SPECS = (":>> holder : Box", ": Box :>> holder")


def _results(source, spec=""):
    model = sp.loads(source.replace("SPEC", spec))
    return {
        r.qualified_name.split("::")[-1]: r
        for r in sp.check_constraints(model).results
    }


def test_specialization_order_does_not_change_declared_type():
    for spec in SPECS:
        results = _results(SOURCE, spec)
        assert results["direct"].value is True, (spec, results["direct"].error)
        assert results["chain"].value is True, (spec, results["chain"].error)


def test_both_spellings_give_the_same_verdicts():
    verdicts = []
    for spec in SPECS:
        verdicts.append(
            {name: r.value for name, r in _results(SOURCE, spec).items()}
        )
    assert verdicts[0] == verdicts[1], verdicts


def test_istype_still_rejects_a_non_supertype():
    for spec in SPECS:
        results = _results(SOURCE, spec)
        assert results["wrong"].value is False, (spec, results["wrong"].value)
        assert results["wrong2"].value is False, (
            spec, results["wrong2"].value)


def test_redefinition_without_type_keeps_redefined_type():
    results = _results(REDEFINED)
    assert results["same"].value is True, results["same"].error
    assert results["chained"].value is True, results["chained"].error
