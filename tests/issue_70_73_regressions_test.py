"""Typing and feature-scope regressions for issues #70, #71, #72 and #73.

The four reports share one root cause family: what a usage *says* about its
type was being narrowed to the first name the grammar happened to expose.
Each section below pins the reported positive cases and, just as important,
the reporter's negative controls: a fix that makes a misspelling resolve is
worse than the original bug, so ``typo``, ``other subtype`` and ``unrelated``
must keep reporting.

#70  ``view testX : LeftX, RightX`` and ``part testX : LeftX : RightX``
     dropped every type but the first.
#71  a ``port def`` written inside a usage body vanished from the model and
     from the dump.
#72  ``port bX : ~BusX`` lost its typing and its conjugation flag.
#73  features inherited over ``:>`` were invisible inside the subtype body.
"""

import pytest

import sysmlpy
from sysmlpy.antlr_parser import parse


def undefined(model):
    """``(element name, reference)`` for every UNDEFINED_SYMBOL report."""
    return [
        (getattr(issue.element, "name", None), issue.reference)
        for issue in sysmlpy.analyze(model, style_checks=False)
        if issue.code == "UNDEFINED_SYMBOL"
    ]


def undefined_refs(model):
    return [
        issue.reference
        for issue in sysmlpy.analyze(model, style_checks=False)
        if issue.code == "UNDEFINED_SYMBOL"
    ]


# ---------------------------------------------------------------- #70


def multiple_typing_source(kind, types, features):
    body = " ".join(f"attribute :>> {name};" for name in features)
    return f"""package DemoX {{
        {kind} def LeftX {{ attribute firstX; }}
        {kind} def RightX {{ attribute secondX; }}
        {kind} testX : {types} {{ {body} }}
    }}"""


@pytest.mark.parametrize(
    "kind, types, features, want",
    [
        ("view", "LeftX, RightX", (), []),
        ("part", "LeftX", ("firstX",), []),
        ("part", "RightX", ("secondX",), []),
        ("part", "LeftX, RightX", ("firstX", "secondX"), []),
        ("part", "RightX, LeftX", ("firstX", "secondX"), []),
        ("part", "LeftX : RightX", ("firstX", "secondX"), []),
        # control: a misspelled type is still undefined, first or second
        ("part", "LeftX, MissingX", ("firstX",), ["MissingX"]),
        # control: a feature no declared type provides is still undefined
        ("part", "LeftX, RightX", ("absentX",), ["absentX"]),
    ],
)
def test_70_multiple_typing(kind, types, features, want):
    source = multiple_typing_source(kind, types, features)
    assert undefined_refs(sysmlpy.loads(source)) == want


def test_70_dump_round_trip():
    source = """package DemoX {
        part def LeftX { attribute firstX; }
        part def RightX { attribute secondX; }
        part testP : LeftX, RightX;
    }"""
    model = sysmlpy.loads(source)
    dumped = model.dump()
    assert "LeftX, RightX" in dumped.replace("\n", " ")
    assert undefined(sysmlpy.loads(dumped)) == []


# ---------------------------------------------------------------- #71


def port_definition_count(tree):
    here = type(tree).__name__ == "PortDefinitionContext"
    return here + sum(
        port_definition_count(child)
        for child in (getattr(tree, "children", None) or [])
    )


def nested_port_source(body):
    return "package DemoX { item def DataX; " + body + " }"


DECL = "port def BusX { out item dataX : DataX; }"
USE = "part nodeX { port pX : BusX; }"


@pytest.mark.parametrize(
    "label, body, want_undef",
    [
        ("package", DECL + USE, []),
        ("part-definition", "part def HostX {" + DECL + USE + "}", []),
        ("part-usage", "part hostX {" + DECL + USE + "}", []),
        ("use-before-declaration", "part hostX {" + USE + DECL + "}", []),
        ("only-member", "part hostX {" + DECL + "}", []),
        ("mixed-members", "part hostX { attribute otherX; " + DECL + USE + "}", []),
        # controls: a misspelled port type, and a declaration scoped to the body
        (
            "typo",
            "part hostX {" + DECL + USE.replace("BusX", "MissingX") + "}",
            ["MissingX"],
        ),
        ("sibling", "part hostX {" + DECL + "}" + USE, ["BusX"]),
    ],
)
def test_71_nested_port_definition_survives(label, body, want_undef):
    source = nested_port_source(body)
    model = sysmlpy.loads(source)
    saved = model.dump()

    assert port_definition_count(parse(source)) == 1, label
    assert len([x for x in model.find("BusX") if x.is_definition]) == 1, label
    assert port_definition_count(parse(saved)) == 1, label
    assert (
        len([x for x in sysmlpy.loads(saved).find("BusX") if x.is_definition]) == 1
    ), label
    assert undefined_refs(model) == want_undef, label


def test_71_reloaded_structure_keeps_members():
    model = sysmlpy.loads(nested_port_source("part hostX {" + DECL + USE + "}"))
    reloaded = sysmlpy.loads(model.dump())
    hosts = reloaded.find("hostX")
    assert hosts
    bus = [
        child for child in hosts[0].children if getattr(child, "name", None) == "BusX"
    ]
    assert bus, "BusX is not a child of hostX after reload"
    assert "dataX" in [getattr(child, "name", None) for child in bus[0].children]


# ---------------------------------------------------------------- #72

LIBRARY = "package NetX { port def BusX; }"


def conjugated_source(roots, local, name):
    return f"""{roots}
        package DemoX {{
            {local}
            part def NodeX {{
                port aX : {name};
                port bX : ~{name};
            }}
        }}"""


@pytest.mark.parametrize(
    "label, roots, local, name, want",
    [
        ("local", "", "port def BusX;", "BusX", []),
        ("quoted", "", "port def 'Data Bus';", "'Data Bus'", []),
        ("explicit", LIBRARY, "private import NetX::BusX;", "BusX", []),
        ("wildcard", LIBRARY, "private import NetX::*;", "BusX", []),
        ("qualified", LIBRARY, "", "NetX::BusX", []),
        # controls: a library port definition without an import, and an
        # undeclared one, are reported as written, conjugation operator included
        ("no import", LIBRARY, "", "BusX", [("aX", "BusX"), ("bX", "~BusX")]),
        ("undeclared", "", "", "MissingX", [("aX", "MissingX"), ("bX", "~MissingX")]),
    ],
)
def test_72_conjugated_port_typing(label, roots, local, name, want):
    model = sysmlpy.loads(conjugated_source(roots, local, name))
    before = sorted(undefined(model))
    assert before == want, label

    saved = model.dump()
    assert ("~" + name) in saved, label
    assert sorted(undefined(sysmlpy.loads(saved))) == before, label


@pytest.mark.parametrize("round_trip", [False, True])
def test_72_conjugation_flag(round_trip):
    model = sysmlpy.loads("""package DemoX {
        port def BusX;
        part def NodeX {
            port aX : BusX;
            port bX : ~BusX;
        }
    }""")
    if round_trip:
        model = sysmlpy.loads(model.dump())
    node = model.find("NodeX")[0]
    ports = {
        port.name: port
        for port in node.children
        if getattr(port, "name", None) in ("aX", "bX")
    }
    assert set(ports) == {"aX", "bX"}
    assert ports["aX"].typed_by_name == "BusX"
    assert bool(ports["aX"].conjugated) is False
    assert ports["bX"].typed_by_name == "BusX"
    assert bool(ports["bX"].conjugated) is True


# ---------------------------------------------------------------- #73

WAREHOUSE = """package WarehouseX {
    part def CargoX;
    part def ShelfX { part parcelsX [*] : CargoX; }
    part def ColdShelfX :> ShelfX { part coldBinsX [*] : CargoX; }
    part def StoreX { part shelvesX [*] : ShelfX; }
    part def ChilledX :> StoreX { part : ColdShelfX :>> shelvesX; }
    part def ExtendedX :> StoreX {
        part :>> shelvesX { part extraBinsX [*] : CargoX; }
    }
    part def DepotX BASE {
        LOCAL
        part aisleX TYPING :> shelvesX {
            part cartonX : CargoX :> TARGET;
        }
    }
}"""


@pytest.mark.parametrize(
    "label, base, member, typing, local, want",
    [
        ("direct", "", "parcelsX", "", "part shelvesX [*] : ShelfX;", []),
        ("inherited", ":> StoreX", "parcelsX", "", "", []),
        ("explicit", ":> StoreX", "parcelsX", ": ShelfX", "", []),
        # the nearest redefinition decides the feature's type
        ("narrowed type", ":> ChilledX", "coldBinsX", "", "", []),
        # a redefinition may add members of its own
        ("added member", ":> ExtendedX", "extraBinsX", "", "", []),
        # a usage may declare the feature itself
        ("local declaration", "", "parcelsX", "", "part shelvesX [*] : ShelfX;", []),
        # controls
        ("typo", ":> StoreX", "missingX", "", "", ["missingX"]),
        ("other subtype", ":> StoreX", "coldBinsX", "", "", ["coldBinsX"]),
        ("unrelated", "", "parcelsX", "", "", ["shelvesX", "parcelsX"]),
    ],
)
def test_73_inherited_feature_scope(label, base, member, typing, local, want):
    source = (
        WAREHOUSE.replace("BASE", base)
        .replace("LOCAL", local)
        .replace("TYPING", typing)
        .replace("TARGET", member)
    )
    assert undefined_refs(sysmlpy.loads(source)) == list(want), label
