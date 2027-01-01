"""TODO F5: nested ``state def`` bodies must survive the ANTLR visitor.

``state def M { state def C { ... } }`` used to drop the nested
definition entirely: ``_visit_non_behavior_body_item``'s
DefinitionMemberContext branch handled only dependency and annotating
elements, so the whole member fell off the end (``return None``) and the
nested state stayed out of the visit tree, ``Model.dump()``,
``children``/``find()`` and the state-machine collector.  The visitor
now emits the nested definition as StateBodyItem -> DefinitionMember ->
DefinitionElement -> StateDefinition (v0.96.1 def-body shape) and
``State.load_from_grammar`` dispatches DefinitionMember into the shared
``_load_body_members`` build.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import sysmlpy

SRC = """package P {
    state def M {
        state def C {
            state a;
            state b;
            transition tC first a then b;
        }
        state s0;
        transition tGo first s0 accept T_M then s1;
        state s1;
    }
}"""


def _definition_dicts(tree, kind, declared_name):
    """Collect element dicts ``{name: <kind>, declaration: {...declaredName}}``."""
    out = []

    def walk(node):
        if isinstance(node, dict):
            if node.get("name") == kind and isinstance(node.get("declaration"), dict):
                ident = node["declaration"].get("identification") or {}
                if ident.get("declaredName") == declared_name:
                    out.append(node)
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(tree)
    return out


def _body_items(definition):
    parts = definition["body"]["part"]
    if isinstance(parts, dict):
        parts = [parts]
    items = []
    for part in parts:
        items.extend(part["item"])
    return items


def test_visitor_dict_keeps_nested_state_definition():
    tree = sysmlpy.load_grammar(SRC)
    outer = _definition_dicts(tree, "StateDefinition", "M")
    assert outer, "state def M missing from the visit dict"
    nested = []
    for item in _body_items(outer[0]):
        if item.get("name") != "StateBodyItem":
            continue
        for member in item.get("ownedRelationship") or []:
            if member.get("name") != "DefinitionMember":
                continue
            for element in member.get("ownedRelatedElement") or []:
                inner_defs = element.get("ownedRelatedElement")
                if isinstance(inner_defs, dict):
                    inner_defs = [inner_defs]
                for inner in inner_defs or []:
                    if (
                        isinstance(inner, dict)
                        and inner.get("name") == "StateDefinition"
                    ):
                        nested.append(inner)
    names = [n["declaration"]["identification"]["declaredName"] for n in nested]
    assert names == ["C"], names
    inner_names = []
    for item in _body_items(nested[0]):
        for member in item.get("ownedRelationship") or []:
            inner_names.append(member.get("name"))
    # the nested body keeps its own members (a / b / tC) — the
    # exact content F5 reported as lost
    assert inner_names.count("BehaviorUsageMember") == 2, inner_names
    assert "TransitionUsageMember" in inner_names, inner_names


def test_nested_def_in_model_children_and_find():
    model = sysmlpy.loads(SRC)
    m = model.find_one("M")
    assert m is not None
    assert "C" in [c.name for c in m.children]
    assert len(model.find("C")) == 1
    c = model.find_one("C")
    assert [ch.name for ch in c.children] == ["a", "b"]
    assert [t.name for t in c.transitions] == ["tC"]
    # the outer machine's own members are untouched
    assert [t.name for t in m.transitions] == ["tGo"]


def test_dump_keeps_nested_def_and_round_trips():
    model = sysmlpy.loads(SRC)
    dump = model.dump()
    compact = "".join(dump.split())
    assert "statedef" in compact
    assert "statedefC" in compact
    assert "transitiontCfirstathenb" in compact
    assert "transitiontGofirsts0acceptT_Mthens1" in compact
    # the dumped text re-parses to the same model (fixed point)
    again = sysmlpy.loads(dump)
    c = again.find_one("C")
    assert c is not None
    assert [ch.name for ch in c.children] == ["a", "b"]
    assert [t.name for t in c.transitions] == ["tC"]


def test_usage_container_holds_nested_def():
    model = sysmlpy.loads(
        "package P { state def M { state u1 { state def C { state a; } } } }"
    )
    u1 = model.find_one("u1")
    assert u1 is not None
    assert [c.name for c in u1.children] == ["C"]
    c = model.find_one("C")
    assert [ch.name for ch in c.children] == ["a"]


def test_outer_machine_unaffected():
    model = sysmlpy.loads(SRC)
    try:
        from sysmlpy.sim import build_state_machine, SimulationError
    except ImportError:
        pytest.skip("sim extra (transitions) is not installed")
    md = build_state_machine(model, focus="M")
    assert md.name == "M"
    assert md.states == ["s0", "s1"]
    by_name = {t.name: t for t in md.transitions}
    assert by_name["tGo"].trigger == "T_M"


def test_sim_machine_from_nested_state_def():
    model = sysmlpy.loads(SRC)
    try:
        from sysmlpy.sim import build_state_machine
    except ImportError:
        pytest.skip("sim extra (transitions) is not installed")
    md = build_state_machine(model, focus="C")
    assert md.name == "C"
    assert md.states == ["a", "b"]
    assert [t.name for t in md.transitions] == ["tC"]


def test_sim_nested_parallel_state_def():
    # F5's composite intent: a def-form parallel composite nested in a
    # state def simulates as co-active regions (the usage-form twin of
    # v0.89.0's ``state def M parallel`` lives in sim_test).
    model = sysmlpy.loads("""
        package P {
            state def M {
                state def C parallel {
                    state r1 { state a; state b; transition t1 first a accept Go1 then b; }
                    state r2 { state x; state y; transition t2 first x accept Go2 then y; }
                }
            }
        }
    """)
    try:
        from sysmlpy.sim import StateSimulator
    except ImportError:
        pytest.skip("sim extra (transitions) is not installed")
    sim = StateSimulator(model, focus="C")
    assert sim.state == ("r1.a", "r2.x")
    assert sim.send("Go2") is True
    assert sim.state == ("r1.a", "r2.y")
    assert sim.send("Go1") is True
    assert sim.state == ("r1.b", "r2.y")
