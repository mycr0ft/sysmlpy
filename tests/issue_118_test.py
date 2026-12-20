"""Regression tests for issue #118 — actor/stakeholder members in
requirement bodies.

Issue #105 fixed the case-body ``actor`` path.  The requirement body goes
through a different visitor arm (``_visit_requirement_body_item_dict``),
which skipped ``actorMember``/``stakeholderMember`` entirely, so both
members vanished on load with no diagnostic.  ``stakeholder`` is only
legal in a requirement body per the SysML v2 grammar
(``requirementBodyItem : … | stakeholderMember | …``); ``caseBodyItem``
has no ``stakeholderMember`` alternative.
"""
import sysmlpy


def _round_trip(source):
    once = sysmlpy.loads(source).dump()
    twice = sysmlpy.loads(once).dump()
    return " ".join(once.split()), " ".join(twice.split())


def test_requirement_definition_keeps_actor():
    source = ("package P {\n"
              "    part def Person;\n"
              "    requirement def R { actor e : Person; subject s : Person; }\n"
              "}\n")
    model = sysmlpy.loads(source)
    r = model.find_one("R")
    assert [type(c).__name__ for c in r.children] == ["Actor"]
    assert r.children[0].name == "e"
    assert r.subject == ("s", "Person")
    assert _round_trip(source)[0].count("actor e : Person") == 1


def test_requirement_definition_keeps_stakeholder():
    source = ("package P {\n"
              "    part def Person;\n"
              "    requirement def R { stakeholder boss : Person; }\n"
              "}\n")
    model = sysmlpy.loads(source)
    body = model.find_one("R").children
    assert [type(c).__name__ for c in body] == ["Stakeholder"]
    assert body[0].name == "boss"
    assert _round_trip(source)[0].count("stakeholder boss : Person") == 1


def test_requirement_usage_keeps_actor_and_stakeholder():
    source = ("package P {\n"
              "    part def Person;\n"
              "    requirement def RD;\n"
              "    requirement r : RD {\n"
              "        actor e : Person;\n"
              "        stakeholder boss : Person;\n"
              "        subject s : Person;\n"
              "    }\n"
              "}\n")
    model = sysmlpy.loads(source)
    r = model.find_one("r")
    assert [type(c).__name__ for c in r.children] == ["Actor", "Stakeholder"]
    assert r.subject == ("s", "Person")
    once = _round_trip(source)[0]
    assert once.count("actor e : Person") == 1
    assert once.count("stakeholder boss : Person") == 1


def test_requirement_actor_and_stakeholder_survive_two_rounds():
    source = ("package P {\n"
              "    part def Person;\n"
              "    requirement def R {\n"
              "        actor e : Person;\n"
              "        stakeholder boss : Person;\n"
              "    }\n"
              "}\n")
    once, twice = _round_trip(source)
    assert once == twice
    assert "actor e : Person" in once
    assert "stakeholder boss : Person" in once


def test_requirement_body_members_raise_no_diagnostic():
    source = ("package P {\n"
              "    part def Person;\n"
              "    requirement def R {\n"
              "        actor e : Person;\n"
              "        stakeholder boss : Person;\n"
              "    }\n"
              "}\n")
    model = sysmlpy.loads(source)
    codes = [issue.code for issue in
             sysmlpy.analyze(model, style_checks=False)]
    assert codes == []


def test_use_case_actor_still_kept():
    source = ("package P {\n"
              "    part def Person;\n"
              "    use case def Inspect { actor engineer : Person; }\n"
              "}\n")
    model = sysmlpy.loads(source)
    assert [type(c).__name__ for c in model.find_one("Inspect").children] == [
        "Actor"]
    assert _round_trip(source)[0].count("actor engineer") == 1
