#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Tests for model evaluation with instance materialization (gap 4, Phase 1b).

The definition graph is materialized into an instance graph: every typed
feature (``part a : Stage``) gets an instance node that inherits the
features and default values of its declared type, so expression chains
through usages (``vehicle::a.m0``, ``a.engine.turbopump.rpm``) evaluate to
numbers instead of raising :class:`UnknownNameError`.

Covers:
- constants still evaluate without a model scope
- feature chains through typed usages, at package level and in an
  element scope
- nested feature chains (three and four segments)
- defaults inherited from ``:>`` supertypes and overridden by ``:>>``
- instance-level redefinition of a nested part
- multiplicity: a single value is selected, ``[4..4]`` and ``[0..0]``
  cannot be reduced to one value and raise :class:`EvaluationError`
- unknown names still report the available names
"""

import pytest

from sysmlpy import loads
from sysmlpy.evaluator import (
    EvaluationError,
    UnknownNameError,
    collect_values,
    evaluate_expression,
)

# probe4 pilot model: an instance re-bound to another instance, and a
# chain into an instance declared in the same body.
CHAIN_MODEL = """package Rocket {
    public import ScalarValues::*;
    part def Stage {
        attribute m0 : Real = 100.0;
        attribute mf : Real = 40.0;
    }
    part s1 : Stage;
    part s2 : Stage;
    part vehicle {
        part a : Stage = s1;
        attribute total : Real = a.m0 + s2.m0;
    }
}"""

NESTED_MODEL = """package Rocket {
    public import ScalarValues::*;
    part def Pump {
        attribute rpm : Real = 9000.0;
    }
    part def Engine {
        attribute thrust : Real = 250.0;
        part turbopump : Pump;
    }
    part def Stage {
        attribute m0 : Real = 100.0;
        part engine : Engine;
    }
    part vehicle {
        part a : Stage;
        part b : Stage;
        attribute combined : Real = a.m0 + b.m0;
        attribute thrust_total : Real = a.engine.thrust;
    }
}"""

REDEFINITION_MODEL = """package P {
    public import ScalarValues::*;
    part def Base {
        attribute m0 : Real = 100.0;
        attribute mf : Real = 40.0;
    }
    part def Fast :> Base {
        attribute :>> m0 = 250.0;
    }
    part f : Fast;
    part g : Base;
}"""

MULTIPLICITY_MODEL = """package P {
    public import ScalarValues::*;
    part def Stage {
        attribute m0 : Real = 100.0;
    }
    part v {
        part one : Stage[1];
        part many : Stage[4];
        part none : Stage[0];
        attribute single : Real = one.m0;
    }
}"""

INSTANCE_REDEFINITION_MODEL = """package P {
    public import ScalarValues::*;
    part def Pump {
        attribute rpm : Real = 9000.0;
    }
    part def Engine {
        attribute thrust : Real = 250.0;
        part turbopump : Pump;
    }
    part e : Engine {
        part :>> turbopump : Pump {
            attribute :>> rpm = 12000.0;
        }
    }
    part h : Engine;
}"""


# -- constants ---------------------------------------------------------------

def test_constant_expression_without_model():
    assert evaluate_expression("1 + 2 * 3") == 7


def test_constant_expression_against_model():
    assert evaluate_expression("1 + 2 * 3", model=loads(CHAIN_MODEL)) == 7


# -- feature chains ----------------------------------------------------------

def test_usage_chain_from_package_scope():
    model = loads(CHAIN_MODEL)
    assert evaluate_expression("vehicle::a.m0", model=model) == 100.0


def test_usage_chain_through_rebound_instance():
    model = loads(CHAIN_MODEL)
    assert evaluate_expression("vehicle::total", model=model) == 200.0


def test_usage_chain_in_element_scope():
    model = loads(CHAIN_MODEL)
    value = evaluate_expression("a.m0 + s2.m0", model=model,
                               element="Rocket::vehicle")
    assert value == 200.0


def test_instance_default_inherited_from_type():
    model = loads(CHAIN_MODEL)
    value = evaluate_expression("vehicle::a.m0 + vehicle::a.mf", model=model)
    assert value == 140.0


def test_collect_values_includes_instance_chain():
    model = loads(CHAIN_MODEL)
    values = collect_values(model)
    assert values["Rocket::vehicle::total"] == 200.0
    assert values["Rocket::Stage::m0"] == 100.0


# -- nested chains -----------------------------------------------------------

def test_nested_chain_two_levels_deep():
    model = loads(NESTED_MODEL)
    assert evaluate_expression("vehicle::a.engine.thrust", model=model) == 250.0


def test_nested_chain_three_levels_deep():
    model = loads(NESTED_MODEL)
    value = evaluate_expression("a.engine.turbopump.rpm", model=model,
                                element="Rocket::vehicle")
    assert value == 9000.0


def test_nested_chain_from_package_scope():
    model = loads(NESTED_MODEL)
    value = evaluate_expression("vehicle::a.engine.turbopump.rpm", model=model)
    assert value == 9000.0


def test_nested_value_evaluated_in_instance_scope():
    model = loads(NESTED_MODEL)
    assert evaluate_expression("vehicle::combined", model=model) == 200.0
    assert evaluate_expression("vehicle::thrust_total", model=model) == 250.0


def test_chain_into_structure_is_not_a_value():
    model = loads(NESTED_MODEL)
    with pytest.raises(UnknownNameError):
        evaluate_expression("vehicle::a.engine", model=model)


# -- redefined defaults ------------------------------------------------------

def test_redefined_default_overrides_inherited():
    model = loads(REDEFINITION_MODEL)
    assert evaluate_expression("f.m0", model=model) == 250.0


def test_sibling_of_redefinition_keeps_inherited_default():
    model = loads(REDEFINITION_MODEL)
    assert evaluate_expression("g.m0", model=model) == 100.0


def test_non_redefined_feature_inherited_by_redefining_type():
    model = loads(REDEFINITION_MODEL)
    assert evaluate_expression("f.mf", model=model) == 40.0


def test_redefined_and_inherited_defaults_sum():
    model = loads(REDEFINITION_MODEL)
    assert evaluate_expression("f.m0 + g.m0", model=model) == 350.0


# -- instance-level redefinition ---------------------------------------------

def test_instance_redefinition_overrides_nested_default():
    model = loads(INSTANCE_REDEFINITION_MODEL)
    assert evaluate_expression("e.turbopump.rpm", model=model) == 12000.0


def test_unredefined_instance_keeps_nested_default():
    model = loads(INSTANCE_REDEFINITION_MODEL)
    assert evaluate_expression("h.turbopump.rpm", model=model) == 9000.0


def test_instance_keeps_inherited_sibling_feature():
    model = loads(INSTANCE_REDEFINITION_MODEL)
    assert evaluate_expression("e.thrust", model=model) == 250.0


# -- multiplicity ------------------------------------------------------------

def test_multiplicity_one_selects_the_value():
    model = loads(MULTIPLICITY_MODEL)
    assert evaluate_expression("v::single", model=model) == 100.0


def test_multiplicity_one_selects_chain_value():
    model = loads(MULTIPLICITY_MODEL)
    assert evaluate_expression("v::one.m0", model=model) == 100.0


def test_multiplicity_above_one_cannot_select_a_value():
    model = loads(MULTIPLICITY_MODEL)
    with pytest.raises(EvaluationError) as excinfo:
        evaluate_expression("v::many.m0", model=model)
    assert "cannot select a single value" in str(excinfo.value)


def test_multiplicity_zero_selects_nothing():
    model = loads(MULTIPLICITY_MODEL)
    with pytest.raises(EvaluationError) as excinfo:
        evaluate_expression("v::none.m0", model=model)
    assert "no value to select" in str(excinfo.value)


# -- diagnostics -------------------------------------------------------------

def test_unknown_name_lists_available_names():
    model = loads(CHAIN_MODEL)
    with pytest.raises(UnknownNameError) as excinfo:
        evaluate_expression("nosuchfeature", model=model)
    message = str(excinfo.value)
    assert "nosuchfeature" in message
    assert "Rocket" in message
