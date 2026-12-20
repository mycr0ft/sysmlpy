"""Regression tests for issue #127 — ``frame concern`` dropped from
requirement bodies.

``requirementBodyItem`` admits ``framedConcernMember``, and
``RequirementBodyItem`` already dispatched on the ``FramedConcernMember``
name, but no such grammar class existed and the visitor arm was the literal
comment ``# Check for framedConcernMember (skip for now)``.  ``frame
concern c;`` therefore parsed, vanished from the model, *and* vanished from
``dump()`` with no diagnostic — the silent-text-loss class this issue was
filed about.
"""
import sysmlpy


def _round_trip(source):
    once = sysmlpy.loads(source).dump()
    twice = sysmlpy.loads(once).dump()
    return " ".join(once.split()), " ".join(twice.split())


def test_requirement_definition_keeps_framed_concern():
    source = ("package P {\n"
              "    concern c { subject s; }\n"
              "    requirement def R { frame concern c; }\n"
              "}\n")
    model = sysmlpy.loads(source)
    r = model.find_one("R")
    assert r.framed_concerns == ["c"]
    assert " ".join(model.dump().split()).count("frame concern c;") == 1


def test_requirement_usage_keeps_framed_concern_with_specialization():
    source = ("package P {\n"
              "    concern Safety;\n"
              "    concern c :> Safety;\n"
              "    requirement def RD;\n"
              "    requirement r : RD {\n"
              "        subject s;\n"
              "        frame concern c :> Safety;\n"
              "    }\n"
              "}\n")
    model = sysmlpy.loads(source)
    r = model.find_one("r")
    assert r.framed_concerns == ["c"]
    once = " ".join(model.dump().split())
    assert once.count("frame concern c :> Safety;") == 1
    assert r.subject[0] == "s"


def test_reference_first_framed_concern_round_trips():
    source = ("package P {\n"
              "    concern SafetyConcern;\n"
              "    requirement def R { frame concern :> SafetyConcern; }\n"
              "}\n")
    once = " ".join(sysmlpy.loads(source).dump().split())
    assert once.count("frame concern :> SafetyConcern;") == 1


def test_framed_concern_survives_two_rounds():
    source = ("package P {\n"
              "    concern c { subject s; }\n"
              "    requirement def R {\n"
              "        frame concern c;\n"
              "    }\n"
              "}\n")
    once, twice = _round_trip(source)
    assert once == twice
    assert "frame concern c;" in once


def test_framed_concern_raises_no_diagnostic():
    source = ("package P {\n"
              "    concern c { subject s; }\n"
              "    requirement def R { frame concern c; }\n"
              "}\n")
    model = sysmlpy.loads(source)
    codes = [issue.code for issue in
             sysmlpy.analyze(model, style_checks=False)]
    assert codes == []
