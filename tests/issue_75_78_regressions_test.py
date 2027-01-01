"""Regressions for issues #75, #77 and #78.

#75  A bare ``timeslice``/``snapshot`` (the shorthand of ``timeslice
     occurrence``/``snapshot occurrence``, SysML 2.0 7.9.3) loaded as a
     ``Part``, so ``analyze`` applied the part typing rule and reported
     INCOMPATIBLE_PART_DEFINITION for a perfectly legal occurrence portion.
     The reporter's negative controls (a real ``part`` and ``snapshot part``
     typed by an ``occurrence def``) must keep reporting.
#77  Package-level ``item``/``part``/``port`` usages lost their ``= value`` /
     ``:= value`` binding in ``loads()``; the nested spelling was fine.
#78  ``FeatureValue.dump()`` rendered ``:=`` as ``=`` whenever the value was
     not written with the ``default`` keyword, turning an initial value into
     a binding.

The negative controls are part of the fix: a change that stops reporting the
deliberately invalid declarations in these tests is a regression, not a fix.
"""

import pytest

import sysmlpy


def part_definition_refs(model):
    return [
        issue.reference
        for issue in sysmlpy.analyze(model, style_checks=False)
        if issue.code == "INCOMPATIBLE_PART_DEFINITION"
    ]


def portion_kind(element):
    prefix = getattr(element.grammar, "prefix", None)
    kind = getattr(prefix, "portionKind", None)
    return getattr(kind, "kind", None)


# ---------------------------------------------------------------- #75

TIMESLICE_SOURCE = """package ExampleX {
    occurrence def MarkX;
    occurrence def RunX {
        timeslice phaseX [0..*] : RunX {
            snapshot :>> startShot : MarkX;
            snapshot :>> endShot : MarkX;
        }
    }
}"""

PART_CONTROL = """package ExampleX {
    occurrence def MarkX;
    occurrence def RunX { part wrongX : MarkX; }
}"""


def run_shape(source):
    """``(classes, portion kinds)`` of phaseX and its two snapshots."""
    model = sysmlpy.loads(source)
    phase = model.find("RunX")[0].children[0]
    nodes = (phase, *phase.children)
    return [type(node).__name__ for node in nodes], [portion_kind(n) for n in nodes]


@pytest.mark.parametrize(
    "label, source, phrase",
    [
        ("shorthand", TIMESLICE_SOURCE, "timeslice phaseX"),
        (
            "explicit timeslice",
            TIMESLICE_SOURCE.replace("timeslice ", "timeslice occurrence "),
            "timeslice occurrence phaseX",
        ),
        (
            "explicit snapshots",
            TIMESLICE_SOURCE.replace("snapshot ", "snapshot occurrence "),
            "timeslice phaseX",
        ),
        (
            "both explicit",
            TIMESLICE_SOURCE.replace("timeslice ", "timeslice occurrence ").replace(
                "snapshot ", "snapshot occurrence "
            ),
            "timeslice occurrence phaseX",
        ),
    ],
)
def test_portion_shorthand_loads_as_occurrence(label, source, phrase):
    classes, kinds = run_shape(source)
    assert classes == ["Occurrence"] * 3
    assert kinds == ["timeslice", "snapshot", "snapshot"]
    assert part_definition_refs(sysmlpy.loads(source)) == []
    # serialization keeps the portion keyword the model was written with
    dumped = sysmlpy.loads(source).dump()
    assert phrase in dumped
    if phrase == "timeslice phaseX":
        assert "timeslice occurrence" not in dumped
    # classes and portion kinds survive a save/load cycle
    assert run_shape(dumped) == (classes, kinds)


def test_portion_shorthand_keeps_both_snapshot_targets():
    model = sysmlpy.loads(TIMESLICE_SOURCE)
    phase = model.find("RunX")[0].children[0]
    snapshots = [child for child in phase.children]
    assert [getattr(node, "name", None) for node in snapshots] == [None, None]
    assert all(type(node).__name__ == "Occurrence" for node in snapshots)
    # both redefinition members are distinct objects, neither merged away
    assert len({id(node) for node in snapshots}) == 2
    assert [node.grammar.usage.completion.valuepart for node in snapshots] == [
        None,
        None,
    ]


@pytest.mark.parametrize(
    "label, source",
    [
        ("part", PART_CONTROL),
        ("snapshot part", PART_CONTROL.replace("part wrongX", "snapshot part wrongX")),
    ],
)
def test_occurrence_definition_is_still_not_a_part_type(label, source):
    model = sysmlpy.loads(source)
    assert part_definition_refs(model) == ["MarkX"]
    # an explicit `part` (or `snapshot part`) keyword still loads as Part
    assert [type(child).__name__ for child in model.find("RunX")[0].children] == [
        "Part"
    ]


# ---------------------------------------------------------------- #77


@pytest.mark.parametrize("kind", ["item", "part", "port"])
def test_package_level_usage_keeps_binding_value(kind):
    source = f"package Demo {{ {kind} x; {kind} y = x; }}"
    model = sysmlpy.loads(source)
    (y,) = model.find("y")
    assert y.grammar.usage.completion.valuepart is not None
    first = model.dump()
    second = sysmlpy.loads(first).dump()
    assert "".join(first.split()) == "".join(source.split())
    assert "".join(second.split()) == "".join(source.split())


@pytest.mark.parametrize("kind", ["item", "part", "port"])
def test_package_level_usage_keeps_initial_value(kind):
    source = f"package Demo {{ {kind} x; {kind} y := x; }}"
    dumped = sysmlpy.loads(source).dump()
    assert ":= x" in dumped


@pytest.mark.parametrize("kind", ["item", "part", "port"])
def test_sole_member_binding_survives_qualified_value(kind):
    source = f"package Lib {{ {kind} x; }}\npackage Demo {{ {kind} y = Lib::x; }}"
    dumped = sysmlpy.loads(source).dump()
    assert "= Lib::x" in dumped
    assert "= Lib::x" in sysmlpy.loads(dumped).dump()


@pytest.mark.parametrize("kind", ["item", "part", "port"])
def test_nested_usage_binding_still_kept(kind):
    """Control: the nested spelling already worked before #77."""
    source = f"package Demo {{ part def Holder {{ {kind} x; {kind} y = x; }} }}"
    assert "".join(sysmlpy.loads(source).dump().split()) == "".join(source.split())


@pytest.mark.parametrize("kind", ["item", "part", "port"])
def test_valueless_usage_stays_valueless(kind):
    """Control: no empty value part is synthesized for a bare declaration."""
    source = f"package Demo {{ {kind} x; {kind} y; }}"
    model = sysmlpy.loads(source)
    (y,) = model.find("y")
    assert y.grammar.usage.completion.valuepart is None
    assert "".join(model.dump().split()) == "".join(source.split())


# ---------------------------------------------------------------- #78

VALUE_FORMS = [
    (":= 0", "count := 0;"),
    ("= 0", "count = 0;"),
    ("default = 0", "count default = 0;"),
    ("default := 0", "count default := 0;"),
]


@pytest.mark.parametrize("kind", ["attribute", "item", "part", "port", "ref"])
@pytest.mark.parametrize("body, expected", VALUE_FORMS)
def test_feature_value_operator_survives_two_saves(kind, body, expected):
    source = f"package Demo {{ part def Counter {{ {kind} count {body}; }} }}"
    first = sysmlpy.loads(source).dump()
    second = sysmlpy.loads(first).dump()
    for text in (first, second):
        flat = " ".join(text.split())
        assert f"{kind} {expected}" in flat


def test_initial_value_flag_survives_reload():
    source = "package Demo { part def Counter { attribute count := 0; } }"

    def flags(text):
        model = sysmlpy.loads(text)
        (count,) = model.find("count")
        value = count.grammar.usage.completion.valuepart.relationships[0]
        return value.isInitial, value.isEqual, value.isDefault, model.dump()

    first = flags(source)
    assert first[:3] == (True, False, False)
    second = flags(first[3])
    assert second[:3] == (True, False, False)
    assert ":= 0" in second[3]
