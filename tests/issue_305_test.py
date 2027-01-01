# #305 red gate: a binding connector inside an action/calc/state body.
#
# `bind x = y;` reached children/find() only under a part definition.  Two
# defects, exactly as reported:
#
#   * Action.load_from_grammar() sent NonOccurrenceUsageMember to the
#     parameter and plain-attribute extractors, and a BindingConnector is
#     neither, so it was skipped;
#   * the calc and state loaders hand an already-unwrapped BindingConnector
#     to _load_body_members(), which unwrapped it again (a connector has
#     ``children``) into a list, so the BindingConnector arm never ran.

import pytest

import sysmlpy as sp

OWNERS = ["action def", "action", "calc def", "calc", "state def", "state"]


@pytest.mark.parametrize("kind", ["part def"] + OWNERS)
def test_binding_connector_reaches_the_public_tree(kind):
    m = sp.loads(
        f"package P {{ {kind} A {{ attribute x; attribute y; bind x = y; }} }}"
    )
    a = m.find_one("A")
    assert "bind x = y;" in m.dump()
    direct = a.find(sysml_type="binding", recursive=False)
    assert len(direct) == 1, f"{kind}: connector missing from children"
    assert direct[0].parent is a
    assert len(m.find(sysml_type="binding")) == 1


@pytest.mark.parametrize("kind", ["part def"] + OWNERS)
def test_both_searches_return_the_same_connector(kind):
    m = sp.loads(
        f"package P {{ {kind} A {{ attribute x; attribute y; bind x = y; }} }}"
    )
    a = m.find_one("A")
    direct = a.find(sysml_type="binding", recursive=False)[0]
    total = m.find(sysml_type="binding")[0]
    assert total is direct
    assert type(direct).__name__ == "Binding"
    assert direct.sysml_type == "binding"


@pytest.mark.parametrize("kind", ["part def"] + OWNERS)
def test_binding_survives_a_dump_reload_round_trip(kind):
    m = sp.loads(
        f"package P {{ {kind} A {{ attribute x; attribute y; bind x = y; }} }}"
    )
    again = sp.loads(m.dump())
    a = again.find_one("A")
    assert len(a.find(sysml_type="binding", recursive=False)) == 1, kind
    assert "bind x = y;" in again.dump()


def test_binding_in_a_nested_state_body():
    m = sp.loads(
        "package P { part def Machine { attribute a; attribute b;"
        " state idle { attribute p; attribute q; bind p = q; } } }"
    )
    idle = m.find_one("idle")
    assert len(idle.find(sysml_type="binding", recursive=False)) == 1
    assert len(m.find(sysml_type="binding")) == 1


def test_action_body_keeps_every_binding_in_source_order():
    m = sp.loads(
        "package P { action A { attribute x; attribute y; attribute z;"
        " bind x = y; bind y = z; } }"
    )
    a = m.find_one("A")
    bindings = a.find(sysml_type="binding", recursive=False)
    assert len(bindings) == 2, a.children
    assert len(m.find(sysml_type="binding")) == 2
    names = [type(c).__name__ for c in a.children]
    assert names[-2:] == ["Binding", "Binding"], names
