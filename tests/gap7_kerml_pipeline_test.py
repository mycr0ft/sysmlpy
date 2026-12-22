#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""KerML notation travelling the Model pipeline (gap 7, PLAN-gaps phase 1c).

The shared ANTLR lexer already tokenizes KerML, but ``classifierDeclaration``
is unreachable from ``packageBodyElement``, so a KerML source used to fail in
``loads()`` before any namespace table, semantic check or evaluation ran.
:func:`sysmlpy.kerml.bridge.to_sysml_text` normalizes declaration heads
(KerML ``class`` -> SysML ``part def``, ``datatype`` -> ``attribute def``,
``feature`` -> ``attribute``, ...) and leaves bodies, typings, default values,
multiplicities and comments byte-for-byte intact.  The ``Model`` load path
applies it only after a ``SysMLSyntaxError``, so SysML notation is untouched.

Gates covered here:

(a) ``loads()`` accepts KerML notation in a pure and in a mixed Model;
(b) KerML-declared units resolve as SysML usage types, ``analyze()`` reports
    no errors for them, and wrong references are still diagnosed;
(c) ``evaluate_expression(expr, model=model)`` reads KerML-declared feature
    values, with plain-constant evaluation unchanged.

Known limit (deliberately not covered): a KerML feature named after a SysML
direction keyword (``feature out : Real;``) cannot be rewritten to
``attribute out`` -- the keyword is rejected in declaration position, and the
identifier would have to be quoted, which changes round-trip text.
"""

import pytest

import sysmlpy
from sysmlpy import analyze, evaluate_expression, loads
from sysmlpy.antlr_parser import SysMLSyntaxError
from sysmlpy.kerml import kerml_units, to_sysml_text


MIXED_KERML_CLASS = """package P {
  class Engine {
    feature power : Real;
  }
  part def Car {
    part e : Engine;
  }
}
"""

PURE_KERML_CLASS = """class Point {
  feature x : Real;
  feature y : Real;
}
"""

KERML_DATATYPE_MODEL = """package P {
  datatype Unit;
  part def Vehicle {
    attribute u : Unit;
  }
}
"""

KERML_WRONG_ATTRIBUTE_TYPE = """package P {
  datatype Unit;
  part def Vehicle {
    attribute u : Nonexistent;
  }
}
"""

KERML_WRONG_QUALIFIED_TYPE = """package P {
  part def Vehicle {
    attribute u : Nope::Thing;
  }
}
"""

KERML_NESTED_CLASS = """package P {
  part def Vehicle {
    class Wheel {
      feature radius : Real;
    }
    part w : Wheel;
  }
}
"""

KERML_VALUES = """package P {
  class Vehicle {
    feature width : Real = 3.0;
    feature height : Real = 2.0;
  }
}
"""

KERML_BEHAVIORS = """package P {
  behavior B {
    step s;
  }
  function F {
    feature result : Real;
  }
}
"""

SYSML_ONLY = """package P {
  attribute def T;
  attribute u : T;
}
"""


def _elements(model):
    """Depth-first walk over every element reachable through ``children``."""
    stack = list(model.children)
    while stack:
        element = stack.pop(0)
        yield element
        stack.extend(getattr(element, "children", []) or [])


def _named(model, name):
    return [e for e in _elements(model) if getattr(e, "name", None) == name]


def _issues(model):
    return list(analyze(model, style_checks=False))


def _errors(model):
    return [(i.code, i.reference) for i in _issues(model) if i.severity != "warning"]


# --------------------------------------------------------------------------
# gate (a): loads() accepts KerML notation, in a pure and in a mixed Model
# --------------------------------------------------------------------------

def test_loads_accepts_kerml_class_at_root():
    model = loads(PURE_KERML_CLASS)
    names = [e.name for e in _elements(model)]
    assert "Point" in names
    # the root-scope KerML source is encapsulated in a synthetic package
    assert model.children
    assert [u.name for u in kerml_units(model)] == ["Point", "x", "y"]


def test_loads_accepts_kerml_class_inside_sysml_package():
    model = loads(MIXED_KERML_CLASS)
    assert isinstance(model.children[0], sysmlpy.Package)
    assert model.children[0].name == "P"
    assert [u.kind for u in kerml_units(model)] == ["class", "feature"]


def test_loads_accepts_kerml_datatype_and_behavior():
    model = loads(KERML_DATATYPE_MODEL)
    assert [e.name for e in _elements(model)] == ["P", "Unit", "Vehicle", "u"]
    model = loads(KERML_BEHAVIORS)
    assert [u.head for u in kerml_units(model)] == [
        "action def",
        "attribute",
        "calc def",
        "attribute",
    ]


def test_kerml_source_still_rejects_broken_notation():
    """The bridge must not turn a syntax error into a silent empty model."""
    with pytest.raises(SysMLSyntaxError):
        loads("package P {\n  class Point {\n    feature x : Real;\n")


# --------------------------------------------------------------------------
# gate (b): KerML units resolve in SysML usage references
# --------------------------------------------------------------------------

def test_kerml_class_types_sysml_part_usage():
    model = loads(MIXED_KERML_CLASS)
    part_e = _named(model, "e")
    assert len(part_e) == 1
    assert part_e[0].typed_by_name == "Engine"
    assert _errors(model) == []


def test_kerml_nested_class_types_sysml_part_usage():
    model = loads(KERML_NESTED_CLASS)
    part_w = _named(model, "w")
    assert len(part_w) == 1
    assert part_w[0].typed_by_name == "Wheel"
    assert _errors(model) == []


def test_kerml_datatype_is_silent_under_analyze():
    model = loads(KERML_DATATYPE_MODEL)
    assert _issues(model) == []


def test_kerml_wrong_reference_is_still_diagnosed():
    model = loads(KERML_WRONG_ATTRIBUTE_TYPE)
    assert ("UNDEFINED_SYMBOL", "Nonexistent") in _errors(model)


def test_kerml_wrong_qualified_reference_is_still_diagnosed():
    model = loads(KERML_WRONG_QUALIFIED_TYPE)
    assert ("UNDEFINED_SYMBOL", "Nope::Thing") in _errors(model)


# --------------------------------------------------------------------------
# gate (c): evaluation over KerML-declared features, constants unchanged
# --------------------------------------------------------------------------

def test_evaluate_kerml_feature_value():
    model = loads(KERML_VALUES)
    assert evaluate_expression("Vehicle::width", model=model) == 3.0


def test_evaluate_kerml_feature_expression():
    model = loads(KERML_VALUES)
    result = evaluate_expression(
        "Vehicle::width * Vehicle::height", model=model
    )
    assert result == pytest.approx(6.0)


def test_evaluate_constants_baseline():
    model = loads(KERML_VALUES)
    assert evaluate_expression("2 + 3 * 4", model=model) == 14


# --------------------------------------------------------------------------
# backward compatibility: SysML notation is not touched by the bridge
# --------------------------------------------------------------------------

def test_sysml_text_is_not_rewritten():
    bridged = to_sysml_text(SYSML_ONLY)
    assert bridged.text == SYSML_ONLY
    assert bridged.units == []


def test_sysml_model_has_no_kerml_units():
    model = loads(SYSML_ONLY)
    assert kerml_units(model) == []
    assert _issues(model) == []
    assert [e.name for e in _elements(model)] == ["P", "T", "u"]
    # dump() re-parses to the same model (notation round-trips unchanged)
    assert loads(model.dump()).dump() == model.dump()
