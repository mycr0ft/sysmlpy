"""Regression tests for issue #128 — nested ``action def`` members dropped
from part and occurrence bodies.

``actionDefinition`` is a legal bare member of an occurrence body, but
``_load_body_members()`` had arms for ``StateDefinition`` and the usage
forms only.  A bare ``action def A;`` therefore never reached
``p.children``; ``_ensure_body()`` then rebuilt the body from those (empty)
children whenever a sibling usage forced a rebuild, and the whole
declaration disappeared from ``dump()`` even though the output still
parsed.
"""
import sysmlpy


def _norm(text):
    return " ".join(text.split())


def _load_dump_reload(source):
    once = _norm(sysmlpy.loads(source).dump())
    twice = _norm(sysmlpy.loads(once).dump())
    return once, twice


def test_action_definition_survives_usage_sibling():
    source = "package P { part p { action def A; action a : A; } }"
    model = sysmlpy.loads(source)
    assert [n.name for n in model.find("A")] == ["A"]
    once, twice = _load_dump_reload(source)
    assert once == _norm(source)
    assert twice == once


def test_action_definition_alone_is_found():
    model = sysmlpy.loads("package P { part p { action def A; } }")
    assert [n.name for n in model.find("A")] == ["A"]


def test_action_definition_survives_bare_part_sibling():
    source = "package P { part p { action def A; part x; } }"
    once, twice = _load_dump_reload(source)
    assert once == _norm(source)
    assert twice == once
    assert [n.name for n in sysmlpy.loads(source).find("A")] == ["A"]


def test_action_definition_in_occurrence_body():
    source = ("package P { occurrence def B { action def A; "
              "perform action x : A; } }")
    once, twice = _load_dump_reload(source)
    assert once == _norm(source)
    assert twice == once
    assert [n.name for n in sysmlpy.loads(source).find("A")] == ["A"]


def test_action_definition_with_body_content_round_trips():
    source = ("package P { part p { action def A { attribute q; } "
              "action a : A; } }")
    once, twice = _load_dump_reload(source)
    assert once == _norm(source)
    assert twice == once
    assert "attribute q;" in once


def test_action_definition_in_item_body():
    source = "package P { item c { action def A; } }"
    once, twice = _load_dump_reload(source)
    assert once == _norm(source)
    assert twice == once
    assert [n.name for n in sysmlpy.loads(source).find("A")] == ["A"]


def test_nested_action_definition_has_no_diagnostic():
    source = "package P { part p { action def A; action a : A; } }"
    codes = [i.code for i in
             sysmlpy.analyze(sysmlpy.loads(source), style_checks=False)]
    assert codes == []
