"""Regression tests for issue #129 — ``include use case u;`` dropped from
part definitions and part usages.

Three separate gaps combined to lose the inclusion from both the model and
the text:

1. ``_visit_nested_occurrence_usage()`` handled ``useCaseUsage`` but had no
   arm for ``includeUseCaseUsage``, so the node never became a grammar dict.
   (The ``include`` arm added for #89 lives in
   ``_visit_behavior_usage_member()``, which this path never reaches, which
   is why ``use case def B { include use case u; }`` worked.)
2. ``_load_behavior_child()`` had no ``UseCaseUsage`` branch, so any sibling
   member that forced ``_ensure_body()`` to rebuild the body dropped the
   inclusion again.
3. ``UseCase._get_definition()`` wrapped a usage in ``DefinitionElement`` /
   ``DefinitionMember``, so re-serialising the usage produced a
   definition-shaped member.

``use case def`` bodies use a different route and always kept the text.
"""
import sysmlpy


def _norm(text):
    return " ".join(text.split())


def _load_dump_reload(source):
    once = _norm(sysmlpy.loads(source).dump())
    twice = _norm(sysmlpy.loads(once).dump())
    return once, twice


def test_included_use_case_in_part_definition():
    source = "package P { part def B { include use case u; } }"
    model = sysmlpy.loads(source)
    assert [n.name for n in model.find("u")] == ["u"]
    once, twice = _load_dump_reload(source)
    assert once == _norm(source)
    assert twice == once


def test_included_use_case_in_part_usage():
    source = "package P { part b { include use case u; } }"
    model = sysmlpy.loads(source)
    assert [n.name for n in model.find("u")] == ["u"]
    once, twice = _load_dump_reload(source)
    assert once == _norm(source)
    assert twice == once


def test_included_use_case_survives_sibling_attribute_definition():
    source = "package P { part def B { include use case u; attribute x; } }"
    once, twice = _load_dump_reload(source)
    assert once == _norm(source)
    assert twice == once
    assert [n.name for n in sysmlpy.loads(source).find("u")] == ["u"]


def test_included_use_case_survives_sibling_attribute_usage():
    source = "package P { part b { include use case u; attribute x; } }"
    once, twice = _load_dump_reload(source)
    assert once == _norm(source)
    assert twice == once


def test_included_use_case_in_occurrence_and_item_bodies():
    for kind in ("occurrence def", "item def"):
        source = "package P { %s B { include use case u; } }" % kind
        once, twice = _load_dump_reload(source)
        assert once == _norm(source), kind
        assert twice == once, kind


def test_included_use_case_next_to_plain_use_case():
    source = "package P { part def B { include use case u; use case v; } }"
    once, twice = _load_dump_reload(source)
    assert once == _norm(source)
    assert twice == once
    names = [n.name for n in sysmlpy.loads(source).find("u")]
    assert names == ["u"]


def test_included_use_case_reference_form_round_trips():
    source = "package P { part def B { include q; } }"
    once, twice = _load_dump_reload(source)
    assert once == _norm(source)
    assert twice == once


def test_included_use_case_resolves_to_distinct_use_case():
    source = ("package P { package Q { use case u; } "
              "part def B { include use case u; } }")
    model = sysmlpy.loads(source)
    assert len(model.find("u")) == 2
    once, twice = _load_dump_reload(source)
    assert once == _norm(source)
    assert twice == once


def test_included_use_case_has_no_diagnostic():
    source = "package P { part def B { include use case u; } }"
    codes = [i.code for i in
             sysmlpy.analyze(sysmlpy.loads(source), style_checks=False)]
    assert codes == []
