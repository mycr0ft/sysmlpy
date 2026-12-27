"""Issue #250: constraint evaluation straight from an existing parse tree.

``check_constraints()`` rebuilds its parser dictionary from the tree the
model already holds (``model.grammar.get_definition()``) instead of
serializing the model and re-running ANTLR.  Programmatic models, and
models whose public tree gained members after parsing, still take the
``dump()`` + re-parse path, so verdicts cannot drift.
"""

import pytest

import sysmlpy as sp
from sysmlpy import evaluator as ev
from sysmlpy.evaluator import check_constraints, collect_values

BASIC = """package Power {
  private import ScalarValues::*;
  attribute base : Real = 2.0;
  attribute limit : Real = 10.0;
  part engine { attribute power : Real = 120.0; }
  calc def double { in x : Real; return : Real = x * 2.0; }
  constraint c1 { double(base) + engine.power <= limit * 30.0 }
  constraint c2 { base > 0.0 }
}
"""

NESTED = """package Outer {
  package Inner {
    private import ScalarValues::*;
    attribute mass : Real = 900.0;
    constraint heavy { mass / 1000.0 > 0.5 }
  }
}
"""

SCALED = """package Scaled {
  private import ScalarValues::*;
  attribute count : Integer = 4;
  attribute unitCost : Real = 2.0;
  calc def total { in n : Integer; in c : Real; return : Real = n * c; }
  constraint budget { total(count, unitCost) <= 9.0 }
}
"""

MODELS = {"basic": BASIC, "nested": NESTED, "scaled": SCALED}


def _verdicts(report):
    return [(r.qualified_name, r.value, r.reason, r.error) for r in report.results]


@pytest.mark.parametrize("name", sorted(MODELS))
def test_tree_path_matches_legacy(name):
    model = sp.loads(MODELS[name])
    tree_report = check_constraints(model)

    original = ev._tree_root_dict
    ev._tree_root_dict = lambda _source: None  # force dump() + re-parse
    try:
        legacy_report = check_constraints(model)
    finally:
        ev._tree_root_dict = original

    assert _verdicts(tree_report) == _verdicts(legacy_report)


def test_parsed_model_never_reparses(monkeypatch):
    model = sp.loads(BASIC)

    def boom(_model):
        raise AssertionError("parsed model went through dump() + re-parse")

    monkeypatch.setattr(ev, "_parse_root_dict", boom)
    report = check_constraints(model)
    assert [r.qualified_name for r in report.results] == ["Power::c1", "Power::c2"]
    assert collect_values(model)["Power::base"] == 2.0


def test_accepts_grammar_tree_package_and_dict():
    model = sp.loads(BASIC)
    package = model.children[0]

    def local(report):
        return [(r.qualified_name.rsplit("::", 1)[-1], r.value) for r in report.results]

    expected = local(check_constraints(model))
    assert local(check_constraints(model.grammar)) == expected
    assert local(check_constraints(ev._model_root_dict(model))) == expected
    assert local(check_constraints(package)) == expected


def test_tree_input_keeps_full_qualified_names():
    model = sp.loads(NESTED)
    report = check_constraints(model.grammar)
    assert [r.qualified_name for r in report.results] == ["Outer::Inner::heavy"]


def test_bindings_apply_on_the_tree_path(monkeypatch):
    model = sp.loads(SCALED)
    monkeypatch.setattr(ev, "_parse_root_dict", lambda _m: 1 / 0)  # tree only

    assert check_constraints(model).results[0].value is True
    flipped = check_constraints(model, bindings={"count": 10})
    assert flipped.results[0].value is False


def test_member_added_after_parsing_falls_back(monkeypatch):
    model = sp.loads(BASIC)
    calls = []
    original = ev._parse_root_dict

    def counting(source):
        calls.append(source)
        return original(source)

    monkeypatch.setattr(ev, "_parse_root_dict", counting)
    model.children[0].children.append(sp.Constraint(name="fresh"))
    report = check_constraints(model)

    assert len(calls) == 1, "a stale tree must fall back to dump() + re-parse"
    assert "fresh" in model.dump()
    assert [r.qualified_name for r in report.results] == ["Power::c1", "Power::c2"]


def test_programmatic_model_still_works():
    model = sp.Model()
    package = sp.Package(name="Prog")
    model.children.append(package)
    attribute = sp.Attribute(name="x")
    attribute.value = 4.0
    package.children.append(attribute)

    assert check_constraints(model).results == []
    assert "package Prog" in model.dump()
    assert model.children[0].children[0].name == "x"


def test_check_constraints_does_not_mutate_the_model():
    model = sp.loads(BASIC)
    before = model.dump()
    check_constraints(model)
    assert model.dump() == before


LIBRARY_MODEL = """package Use {
  private import ScalarValues::*;
  private import Katalog::*;
  part def P { attribute price : Real = priceA; }
  constraint c { priceA > 1.0 }
}
"""

SHORT_NAMED_UNIT = """package Units {
  private import ScalarValues::*;
  private import SI::*;
  attribute <klen> kiloLength : LengthUnit {
    :>> unitConversion : ConversionByPrefix {
      :>> prefix = kilo;
      :>> referenceUnit = m;
    }
  }
  attribute a = 1 [klen];
}
"""


def test_merged_library_namespaces_reach_the_tree_path(tmp_path, monkeypatch):
    (tmp_path / "Katalog.sysml").write_text(
        "package Katalog {\n  attribute priceA : Real = 640;\n}\n", encoding="utf-8")
    model = sp.loads(LIBRARY_MODEL, library=str(tmp_path))

    monkeypatch.setattr(ev, "_parse_root_dict", lambda _m: 1 / 0)  # tree only
    assert collect_values(model)["priceA"] == 640
    assert [r.value for r in check_constraints(model).results] == [True]


def test_short_named_unit_resolves_on_the_tree_path(monkeypatch):
    model = sp.loads(SHORT_NAMED_UNIT)

    monkeypatch.setattr(ev, "_parse_root_dict", lambda _m: 1 / 0)  # tree only
    assert str(collect_values(model)["Units::a"]) == "1000.0 meter"


DUMP_UNREPARSEABLE = """package S {
  attribute def Sig;
  state def Mode {
    state s;
    accept Sig then t;
    state t;
  }
  attribute v : Real = 1.0;
  constraint c { v > 0.0 }
}
"""


def test_a_dump_that_cannot_be_reparsed_no_longer_blocks_the_check(
    monkeypatch,
):
    """The tree-first check must not depend on dump() being reparseable.

    Until #296 the serializer itself dropped the `then` target, so this
    model was the natural fixture.  Now that dump() round-trips, the
    broken serializer is injected instead of relying on that bug.
    """
    model = sp.loads(DUMP_UNREPARSEABLE)
    assert [r.value for r in check_constraints(model).results] == [True]

    monkeypatch.setattr(
        model, "dump", lambda: "package S {\n  state def Mode {\n"
    )
    with pytest.raises(sp.SysMLSyntaxError):
        sp.loads(model.dump())  # the serialized form no longer parses
    assert [r.value for r in check_constraints(model).results] == [True]
