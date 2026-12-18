"""Issue #53: view definitions and view usages lost their features and types.

Three places in ``semantic.py`` assumed ``grammar.definition`` (for
definitions) and ``grammar.usage`` (for usages).  Occurrence definitions such
as ``ViewDefinition`` and usages such as ``ViewUsage`` carry ``declaration``
and ``body`` on the grammar object itself, so a ``view def`` appeared
featureless, its supertypes were dropped, and the declared type of a
``view`` usage could not be recovered for feature-chain resolution.
"""

from sysmlpy import analyze, loads

VIEW_USAGE_REDEFINITION = """
package P {
    private import ScalarValues::Boolean;
    view def Layout {
        attribute enabled : Boolean default true;
    }
    view panel : Layout {
        attribute :>> enabled default false;
    }
}
"""

VIEW_DEF_INHERITANCE = """
package P {
    private import ScalarValues::Boolean;
    view def Base {
        attribute visible : Boolean default true;
    }
    view def Derived :> Base {
        attribute :>> visible default false;
    }
}
"""

BAD_REDEFINITION = VIEW_USAGE_REDEFINITION.replace(
    ":>> enabled", ":>> nosuch")


def codes(source):
    return sorted((issue.code, issue.reference)
                  for issue in analyze(loads(source), style_checks=False))


def test_view_usage_may_redefine_its_type_feature():
    assert codes(VIEW_USAGE_REDEFINITION) == []


def test_view_definition_inherits_and_redefines():
    assert codes(VIEW_DEF_INHERITANCE) == []


def test_view_definition_supertypes_are_indexed():
    from sysmlpy.semantic import SymbolTable

    model = loads(VIEW_DEF_INHERITANCE)
    derived = model.find("Derived")[0]
    table = SymbolTable()
    table.build_from_model(model, [])
    assert table._extract_supertypes(derived.grammar) == ["Base"]
    base = model.find("Base")[0]
    assert table._extract_features(base.grammar) == {"visible"}


def test_redefining_a_missing_feature_is_still_reported():
    assert codes(BAD_REDEFINITION) == [("UNDEFINED_SYMBOL", "nosuch")]


def test_view_definition_dump_is_stable():
    model = loads(VIEW_USAGE_REDEFINITION)
    assert loads(model.dump()).dump() == model.dump()
