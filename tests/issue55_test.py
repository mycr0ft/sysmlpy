"""Regression tests for issue #55.

A part usage that subsets another usage inherits the features of that
usage's type, so a nested feature may reference an inherited name without
repeating the type on the enclosing part (SysML v2.0 7.6.1, KerML 1.0
7.3.4.4).
"""

from __future__ import annotations

import sysmlpy

PACKAGE = """package WarehouseX {
    part def CargoX;
    part def ShelfX {
        part parcelsX [*] : CargoX;
    }
    part def StoreX {
        part shelvesX [*] : ShelfX;
        part aisleX{TYPE} {
            part cartonX : CargoX :> {TARGET};
        }
    }
}"""


def _issues(type_clause: str, target: str = "parcelsX") -> list[str]:
    text = PACKAGE.replace("{TYPE}", type_clause).replace("{TARGET}", target)
    model = sysmlpy.loads(text)
    return [i.reference for i in sysmlpy.analyze(model, style_checks=False)]


def test_inherited_feature_resolves_through_subsetting():
    assert _issues(" :> shelvesX") == []


def test_inherited_feature_resolves_with_explicit_type_too():
    assert _issues(" : ShelfX :> shelvesX") == []


def test_misspelled_inherited_feature_is_reported_both_ways():
    assert _issues(" :> shelvesX", "missingX") == ["missingX"]
    assert _issues(" : ShelfX :> shelvesX", "missingX") == ["missingX"]


def test_type_is_inherited_through_a_chain_of_subsettings():
    text = """package ChainX {
    part def CargoX;
    part def ShelfX {
        part parcelsX [*] : CargoX;
    }
    part def StoreX {
        part shelvesX [*] : ShelfX;
        part rowX :> shelvesX;
        part bayX :> rowX {
            part cartonX : CargoX :> parcelsX;
        }
    }
}"""
    model = sysmlpy.loads(text)
    assert [i.reference for i in sysmlpy.analyze(model, style_checks=False)] == []


def test_subsetting_cycle_terminates():
    text = """package CycleX {
    part def CargoX;
    part def HolderX {
        part alphaX :> betaX;
        part betaX :> alphaX;
        part innerX : CargoX;
    }
}"""
    model = sysmlpy.loads(text)
    assert isinstance(sysmlpy.analyze(model, style_checks=False), list)
