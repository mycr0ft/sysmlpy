"""Issue #297: the anonymous namespace is duplicated for package-less sources.

``loads()`` wraps a source that has no package in a synthetic root
``Package`` whose ``name`` is ``None``.  The root grammar already carries
that package as its member, but a nameless child can never match its own
member by name, so ``_append_merged_members()`` merged the same body a
second time and one element collected both ``__anon1::X`` and
``__anon2::X``.  The ``dump()`` + re-parse path never duplicated, so the
tree path has to agree with it.
"""

import pathlib

import pytest

import sysmlpy as sp
from sysmlpy import evaluator as ev
from sysmlpy.evaluator import check_constraints, collect_values

SIMPLE = pathlib.Path(__file__).parent / "sysmlv2" / "simpletests"

# ``Model.load()`` refuses a source whose first word is a definition
# keyword unless it carries the ``XPECT`` header, which is how the
# package-less files under tests/sysmlv2 begin.
HEADER = '// XPECT noErrors ---> ""\n'

PACKAGE_LESS = HEADER + """action def DecisionTest {
  attribute x : ScalarValues::Integer = 1;
}
"""

PACKAGE_LESS_TWO = HEADER + """action def A {
  attribute x : ScalarValues::Integer = 1;
}
action def B {
  attribute y : ScalarValues::Integer = 2;
}
"""

PACKAGED = """package P {
  private import ScalarValues::*;
  action def A { attribute x : Integer = 1; }
  action def B { attribute x : Integer = 2; }
}
"""

NAMELESS_ELEMENTS = """package Q {
  private import ScalarValues::*;
  action def A {
    attribute x : Integer = 1;
    constraint { x > 0 }
  }
  action def B {
    attribute y : Integer = 2;
    constraint { y > 0 }
  }
}
"""


def _values(model, monkeypatch, tree):
    """Collect values through one path only, never through the fallback."""
    if tree:
        # Nothing may reach the dump() + re-parse path.
        monkeypatch.setattr(ev, "_parse_root_dict", lambda _m: 1 / 0)
    else:
        monkeypatch.setattr(ev, "_tree_root_dict", lambda _m: None)
    values = collect_values(model)
    monkeypatch.undo()
    return values


def _namespaces(values):
    """The anonymous namespace prefixes reached by the collected keys."""
    return sorted({key.split("::")[0] for key in values
                   if key.startswith("__anon")})


@pytest.mark.parametrize("source", [PACKAGE_LESS, PACKAGE_LESS_TWO])
def test_package_less_source_has_one_anonymous_namespace(source,
                                                         monkeypatch):
    model = sp.loads(source)
    # The synthetic root package is nameless; that is the trigger.
    assert [getattr(child, "name", None) for child in model.children] == [None]

    tree = _values(model, monkeypatch, tree=True)
    legacy = _values(model, monkeypatch, tree=False)

    assert _namespaces(tree) == ["__anon1"]
    assert not [key for key in tree if key.startswith("__anon2")]
    assert sorted(tree) == sorted(legacy)


def test_a_package_less_body_keeps_every_member(monkeypatch):
    """Guarding the nameless child must not drop a sibling definition."""
    values = _values(sp.loads(PACKAGE_LESS_TWO), monkeypatch, tree=True)
    assert {"__anon1::A::x", "__anon1::B::y"} <= set(values)


@pytest.mark.parametrize(
    "name", ["DecisionTest.sysml", "ControlNodeTest.sysml"])
def test_the_corpus_files_keep_their_member_count(name, monkeypatch):
    source = (SIMPLE / name).read_text(encoding="utf-8")
    model = sp.loads(source)

    tree = _values(model, monkeypatch, tree=True)
    legacy = _values(model, monkeypatch, tree=False)
    assert sorted(tree) == sorted(legacy)

    # One member in, one member out: the tree must not gain a copy of the
    # body, and it must not lose the member the grammar holds either.
    tree_dict = ev._tree_root_dict(model)
    grammar_dict = model.grammar.get_definition()
    tree_members = len(tree_dict["ownedRelationship"])
    grammar_members = len(grammar_dict["ownedRelationship"])
    assert tree_members == grammar_members
    assert len(_namespaces(tree)) == len(_namespaces(legacy)) <= 1


def test_nameless_elements_are_still_reported(monkeypatch):
    """Two unnamed constraints in two scopes stay two reported results."""
    model = sp.loads(NAMELESS_ELEMENTS)
    monkeypatch.setattr(ev, "_parse_root_dict", lambda _m: 1 / 0)
    results = check_constraints(model).results
    assert [result.value for result in results] == [True, True]
    names = [result.qualified_name for result in results]
    assert len(set(names)) == 2


def test_same_named_members_in_different_scopes_are_both_kept(monkeypatch):
    values = _values(sp.loads(PACKAGED), monkeypatch, tree=True)
    assert {"P::A::x", "P::B::x"} <= set(values)
    assert _namespaces(values) == []
