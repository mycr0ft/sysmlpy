"""Regression tests for issue #63.

A ``public import`` re-exports its names through the importing namespace.  The
resolver used to broadcast every public symbol to every sibling package,
ignoring whether the sibling had any import edge at all.
"""

from __future__ import annotations

import sysmlpy

FACADE = """package TypesX {{
    item def RecordX;
}}

package FacadeX {{
    {visibility} import TypesX::*;
}}

package ConsumerX {{
    {clause}
    part def BoxX;
    allocation def LinkX {{
        end firstX : {target} :>> source;
        end secondX : BoxX :>> target;
    }}
}}
"""


def _unresolved(visibility: str, clause: str, target: str):
    model = sysmlpy.loads(
        FACADE.format(visibility=visibility, clause=clause, target=target)
    )
    return [
        issue.reference
        for issue in sysmlpy.analyze(model, style_checks=False)
        if issue.code == "ALLOCATION_END_TYPE_UNRESOLVED"
    ]


def test_public_import_does_not_leak_to_a_sibling_without_an_import_edge():
    assert _unresolved("public", "", "RecordX") == ["RecordX"]


def test_private_import_stays_private():
    assert _unresolved("private", "", "RecordX") == ["RecordX"]


def test_reexport_is_visible_through_an_explicit_import_of_the_facade():
    assert _unresolved("public", "private import FacadeX::*;", "RecordX") == []


def test_qualified_reference_always_resolves():
    assert _unresolved("public", "", "TypesX::RecordX") == []


def test_qualified_reference_to_a_missing_member_is_still_reported():
    assert _unresolved("public", "", "TypesX::MissingX") == ["TypesX::MissingX"]


def test_reexport_follows_import_edges_regardless_of_declaration_order():
    """The facade may be declared after the consumer that imports it."""
    source = """package ConsumerX {
    private import FacadeX::*;
    part def BoxX;
    allocation def LinkX {
        end firstX : RecordX :>> source;
        end secondX : BoxX :>> target;
    }
}

package FacadeX {
    public import TypesX::*;
}

package TypesX {
    item def RecordX;
}
"""
    model = sysmlpy.loads(source)
    assert [
        issue.reference
        for issue in sysmlpy.analyze(model, style_checks=False)
        if issue.code == "ALLOCATION_END_TYPE_UNRESOLVED"
    ] == []


def test_reexport_chain_through_two_facades():
    source = """package TypesX {
    item def RecordX;
}

package MiddleX {
    public import TypesX::*;
}

package FacadeX {
    public import MiddleX::*;
}

package ConsumerX {
    private import FacadeX::*;
    part y : RecordX;
}
"""
    model = sysmlpy.loads(source)
    assert not [
        issue
        for issue in sysmlpy.analyze(model, style_checks=False)
        if issue.code == "UNDEFINED_SYMBOL"
    ]
