"""Regression tests for issue #62.

``occurrence`` was not a modelled element kind: ``occurrence def EventX;`` and
``occurrence sampleX;`` parsed through the grammar (and so survived ``dump()``)
but produced no public-API member, and a nested ``occurrence tickX;`` inside a
definition body was dropped entirely.
"""

from __future__ import annotations

import sysmlpy

TEMPLATE = """package TrialX {
    occurrence def EventX;
    occurrence sampleX;
    part def DeviceX;
    occurrence def HolderX { occurrence tickX; }
}
"""


def _members(source: str):
    return sysmlpy.loads(source).children[0].children


def test_top_level_occurrence_definition_is_a_member():
    holder = _members(TEMPLATE)[0]
    assert holder.name == "EventX"
    assert isinstance(holder, sysmlpy.Occurrence)
    assert holder.is_definition is True


def test_top_level_occurrence_usage_is_a_member():
    usage = _members(TEMPLATE)[1]
    assert usage.name == "sampleX"
    assert isinstance(usage, sysmlpy.Occurrence)
    assert usage.is_definition is False


def test_sibling_part_definition_is_unaffected():
    device = _members(TEMPLATE)[2]
    assert device.name == "DeviceX"
    assert isinstance(device, sysmlpy.Part)


def test_nested_occurrence_usage_survives_loading():
    holder = _members(TEMPLATE)[3]
    assert holder.name == "HolderX"
    assert [child.name for child in holder.children] == ["tickX"]
    assert isinstance(holder.children[0], sysmlpy.Occurrence)


def test_occurrence_forms_survive_a_dump_round_trip():
    model = sysmlpy.loads(TEMPLATE)
    text = model.dump()
    assert "occurrence def EventX;" in text
    assert "occurrence sampleX;" in text
    assert "occurrence tickX;" in text
    assert sysmlpy.loads(text).children[0].children[1].name == "sampleX"


def test_nested_occurrence_in_a_part_definition_body():
    model = sysmlpy.loads("package TrialX { part def HolderX { occurrence tickX; } }")
    holder = model.children[0].children[0]
    assert [child.name for child in holder.children] == ["tickX"]
    assert isinstance(holder.children[0], sysmlpy.Occurrence)


def test_typed_occurrence_usage_keeps_its_type():
    model = sysmlpy.loads(
        "package TrialX { part def DeviceX; occurrence sampleX : DeviceX; }"
    )
    usage = model.children[0].children[1]
    assert usage.name == "sampleX"
    assert isinstance(usage, sysmlpy.Occurrence)
    assert "DeviceX" in model.dump()


ALLOCATION = """package TrialX {
    occurrence def EventX;
    occurrence sampleX;
    part def DeviceX;
    allocation def MappingX {
        end originX : EventX :>> source;
        end destX : DeviceX :>> target;
    }
}
"""


def test_allocation_end_typed_by_an_occurrence_definition_resolves():
    model = sysmlpy.loads(ALLOCATION)
    assert [child.name for child in model.children[0].children] == [
        "EventX",
        "sampleX",
        "DeviceX",
        "MappingX",
    ]
    assert [
        issue.reference
        for issue in sysmlpy.analyze(model, style_checks=False)
        if issue.code == "ALLOCATION_END_TYPE_UNRESOLVED"
    ] == []


def test_missing_allocation_end_type_is_still_reported():
    model = sysmlpy.loads(
        ALLOCATION.replace("end originX : EventX", "end originX : MissingX")
    )
    assert [
        issue.reference
        for issue in sysmlpy.analyze(model, style_checks=False)
        if issue.code == "ALLOCATION_END_TYPE_UNRESOLVED"
    ] == ["MissingX"]


def test_abstract_occurrence_definition_keeps_its_abstract_keyword():
    model = sysmlpy.loads(
        ALLOCATION.replace("occurrence def", "abstract occurrence def")
    )
    text = model.dump()
    assert "abstract occurrence def EventX;" in text
    assert [child.name for child in model.children[0].children][0] == "EventX"
    assert sysmlpy.loads(text) is not None
