#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Declared SysML v2 views rendered through boxes (issue #269).

A ``view def`` declares what to show: ``expose`` members pick elements out of
the model, ``filter`` members restrict them, and the ``render`` member names
the diagram kind.  ``as_declared_view_boxes`` follows a ``view`` usage to its
typing, projects the exposed set and hands it to the existing boxes walkers.

Skipped if ``diagramboxes`` is not installed (optional dependency).
"""

from __future__ import annotations

import pytest

boxes = pytest.importorskip("diagramboxes")

import sysmlpy  # noqa: E402
from sysmlpy import boxes_view as bv  # noqa: E402
from sysmlpy.boxes_view import (  # noqa: E402
    as_declared_view_boxes,
    render_declared_view,
    render_declared_view_svg,
    _declared_rendering_kind,
)

VIEWS = """
package Annotations {
    metadata def Internal;
}

package Sensors {
    part def Sensor { attribute range : Real; }
    part def Probe;
}

package Propulsion {
    #Annotations::Internal part def Pump { attribute rate : Real; }
    part def Centrifugal :> Pump;
    part def Valve;
    part def Tank;
    part pump : Pump;
    part tank : Tank;
    connection feed connect pump to tank;
}

package Machine {
    state def VehicleStates {
        entry; then off;
        state off;
        transition off_to_starting first off accept VehicleStartSignal then starting;
        state starting;
        transition starting_to_on first starting then on;
        state on;
    }
    state def Unrelated { state idle; }
}

package Behaviour {
    action def Torque { out torque; }
    action def Inject { in fuel; }
    action def Drive {
        action providePower : Torque;
        action injectFuel : Inject;
        flow providePower.torque to injectFuel.fuel;
    }
}

package Views {
    view def Structural { expose Propulsion::*; render asTreeDiagram; }
    view structural : Structural;

    view def Hierarchy { expose Propulsion::*; render bdd; }
    view hierarchy : Hierarchy;

    view def CrossPackage {
        expose Propulsion::Pump;
        expose Sensors::Sensor;
        render bdd;
    }
    view crossPackage : CrossPackage;

    view def Filtered {
        expose Propulsion::*;
        filter @Annotations::Internal;
        render bdd;
    }
    view filtered : Filtered;

    view def Recursive { expose Propulsion::**; render bdd; }
    view recursive : Recursive;

    view def Wiring { expose Propulsion::pump; render asInterconnectionDiagram; }
    view wiring : Wiring;

    view def MachineView { expose Machine::VehicleStates; render asStateTransitionDiagram; }
    view machineView : MachineView;

    view def ActionView { expose Behaviour::Drive; render asActionFlowDiagram; }
    view actionView : ActionView;

    view def Base { expose Propulsion::Pump; render bdd; }
    view def Inheriting :> Base { expose Sensors::Probe; }
    view inheriting : Inheriting;

    view inline { expose Sensors::Probe; render bdd; }
}
"""

# Views whose declarations cannot be rendered; each raises ValueError.
BROKEN = """
package A {
    part def P;
}

package V {
    view def Unknown { expose A::*; render asSequenceDiagram; }
    view unknown : Unknown;

    view def NoRender { expose A::*; }
    view noRender : NoRender;

    view def BadFilter { expose A::*; filter x > 0; render bdd; }
    view badFilter : BadFilter;

    view bare;
    view typedPart : P;
    view typedViewUsage : unknown;
}
"""


@pytest.fixture(scope="module")
def model():
    return sysmlpy.loads(VIEWS)


@pytest.fixture(scope="module")
def broken():
    return sysmlpy.loads(BROKEN)


def _names(diagram):
    return [n.name for n in diagram.nodes]


class TestExposureSet:
    """``expose`` members decide which elements reach the diagram."""

    def test_namespace_wildcard_projects_all_members(self, model):
        names = set(_names(as_declared_view_boxes(model, "structural")))
        assert names == {"Pump", "Centrifugal", "Valve", "Tank", "pump", "tank", "feed"}

    def test_wildcard_excludes_other_packages(self, model):
        names = _names(as_declared_view_boxes(model, "structural"))
        for outside in ("Sensor", "Probe", "VehicleStates", "Drive", "idle"):
            assert outside not in names

    def test_membership_expose_projects_only_that_element(self, model):
        names = set(_names(as_declared_view_boxes(model, "crossPackage")))
        assert names == {"Pump", "Sensor"}
        assert "Centrifugal" not in names

    def test_expose_across_packages(self, model):
        sensor = model.find("Sensor")[0]
        assert sensor.parent.name == "Sensors"
        assert "Sensor" in _names(as_declared_view_boxes(model, "crossPackage"))

    def test_recursive_expose_walks_nested_members(self, model):
        names = set(_names(as_declared_view_boxes(model, "recursive")))
        assert {"Pump", "Centrifugal"} <= names
        assert "rate" in names  # nested attribute of Pump
        assert "rate" not in set(_names(as_declared_view_boxes(model, "hierarchy")))

    def test_filter_keeps_only_annotated_members(self, model):
        names = _names(as_declared_view_boxes(model, "filtered"))
        assert names == ["Pump"]
        assert "Valve" not in names and "Centrifugal" not in names

    def test_filter_narrows_without_widening(self, model):
        exposed = set(_names(as_declared_view_boxes(model, "hierarchy")))
        filtered = set(_names(as_declared_view_boxes(model, "filtered")))
        assert filtered < exposed


class TestViewResolution:
    """A ``view`` usage resolves to the ``view def`` it types."""

    def test_usage_and_definition_agree(self, model):
        via_usage = _names(as_declared_view_boxes(model, "structural"))
        via_def = _names(as_declared_view_boxes(model, "Structural"))
        assert via_usage == via_def

    def test_usage_body_without_typing_is_accepted(self, model):
        assert _names(as_declared_view_boxes(model, "inline")) == ["Probe"]

    def test_view_def_inherits_exposes_from_its_supertype(self, model):
        names = set(_names(as_declared_view_boxes(model, "inheriting")))
        assert names == {"Pump", "Probe"}  # Pump from Base, Probe own

    def test_string_model_input_matches_loaded_model(self, model):
        assert _names(as_declared_view_boxes(VIEWS, "crossPackage")) == _names(
            as_declared_view_boxes(model, "crossPackage")
        )


class TestRenderingDispatch:
    """The ``render`` member picks the walker; bdd is built here."""

    def test_bdd_boxes_carry_stereotype_and_compartments(self, model):
        d = as_declared_view_boxes(model, "crossPackage")
        pump = next(n for n in d.nodes if n.name == "Pump")
        assert pump.stereotypes == ["part def"]
        assert pump.attributes == ["+ rate : Real"]

    def test_bdd_generalization_edge_between_projected_definitions(self, model):
        d = as_declared_view_boxes(model, "hierarchy")
        edges = [(e.source.name, e.target.name) for e in d.edges]
        assert ("Centrifugal", "Pump") in edges

    def test_generalization_absent_when_supertype_not_exposed(self, model):
        d = as_declared_view_boxes(model, "crossPackage")
        assert d.edges == []

    def test_tree_rendering_uses_tree_walker(self, model):
        names = _names(as_declared_view_boxes(model, "structural"))
        assert "feed" in names  # the connection is a member too

    def test_state_transition_rendering_projects_states_and_transitions(self, model):
        d = as_declared_view_boxes(model, "machineView")
        assert sorted(_names(d)) == ["off", "on", "starting"]
        labels = {(e.source.name, e.target.name): e.label for e in d.edges}
        assert labels[("off", "starting")] == "VehicleStartSignal"

    def test_state_transition_ignores_unexposed_machine(self, model):
        assert "idle" not in _names(as_declared_view_boxes(model, "machineView"))

    def test_action_flow_rendering_projects_actions(self, model):
        d = as_declared_view_boxes(model, "actionView")
        names = _names(d)
        assert "providePower : Torque" in names
        assert "injectFuel : Inject" in names
        assert [(e.source.name, e.target.name) for e in d.edges] == [
            ("providePower : Torque", "injectFuel : Inject")
        ]

    def test_interconnection_rendering_prunes_unexposed_parts(self, model):
        d = as_declared_view_boxes(model, "wiring")
        assert _names(d) == ["pump : Pump"]
        assert d.edges == []  # feed reached the unexposed tank

    def test_interconnection_walker_would_show_both_parts(self, model):
        raw = bv.as_interconnection_view_boxes(model)
        assert {n.name for n in raw.nodes} == {"pump : Pump", "tank : Tank"}

    @pytest.mark.parametrize(
        "rendering,kind",
        [
            ("bdd", "block"),
            ("asBlockDefinitionDiagram", "block"),
            ("tree", "block"),
            ("general", "block"),
            ("g", "block"),
            ("stv", "state"),
            ("asStateTransitionDiagram", "state"),
            ("iv", "interconnection"),
            ("asInterconnectionDiagram", "interconnection"),
            ("afv", "action"),
            ("asActionFlowDiagram", "action"),
        ],
    )
    def test_rendering_names_map_to_kinds(self, rendering, kind):
        assert _declared_rendering_kind(rendering) == kind


class TestErrors:
    """Bad views fail loudly instead of rendering something else."""

    def test_unknown_rendering_names_the_rendering(self, broken):
        with pytest.raises(ValueError) as excinfo:
            as_declared_view_boxes(broken, "unknown")
        assert "asSequenceDiagram" in str(excinfo.value)

    def test_unknown_rendering_lists_supported_kinds(self, broken):
        with pytest.raises(ValueError) as excinfo:
            as_declared_view_boxes(broken, "unknown")
        message = str(excinfo.value)
        assert "state transition" in message and "block definition" in message

    def test_missing_view_lists_available_views(self, broken):
        with pytest.raises(ValueError) as excinfo:
            as_declared_view_boxes(broken, "ghost")
        message = str(excinfo.value)
        assert "No view named 'ghost'" in message
        assert "bare" in message

    def test_view_without_render_member(self, broken):
        with pytest.raises(ValueError, match="no render member"):
            as_declared_view_boxes(broken, "noRender")

    def test_usage_typing_a_part_definition(self, broken):
        with pytest.raises(ValueError, match="not a view def"):
            as_declared_view_boxes(broken, "typedPart")

    def test_usage_typing_another_view_usage(self, broken):
        with pytest.raises(ValueError, match="not a view def"):
            as_declared_view_boxes(broken, "typedViewUsage")

    def test_usage_without_typing_or_body(self, broken):
        with pytest.raises(ValueError, match="does not type a view def"):
            as_declared_view_boxes(broken, "bare")

    def test_non_metadata_filter_expression_is_rejected(self, broken):
        with pytest.raises(ValueError, match="Unsupported filter expression"):
            as_declared_view_boxes(broken, "badFilter")


class TestFrameAndProvenance:
    """Composed diagrams are stamped with view provenance (plan M2)."""

    def test_frame_labels_the_declared_view(self, model):
        d = as_declared_view_boxes(model, "hierarchy")
        f = d.frame
        assert f is not None
        assert f.kind == "bdd" and f.element_kind == "view"
        assert f.element_name == "Hierarchy"
        assert f.diagram_name == "hierarchy : Hierarchy"

    def test_frame_kind_follows_the_render_member(self, model):
        assert as_declared_view_boxes(model, "wiring").frame.kind == "ibd"
        assert as_declared_view_boxes(model, "machineView").frame.kind == "stm"
        assert as_declared_view_boxes(model, "actionView").frame.kind == "act"

    def test_frame_survives_pruning(self, model):
        d = as_declared_view_boxes(model, "wiring")
        assert d.frame.kind == "ibd"
        names = _names(d)
        assert any(n.startswith("pump") for n in names)
        assert not any(n.startswith("tank") for n in names)

    def test_expose_members_are_recorded_as_notes(self, model):
        texts = [c.text for c in as_declared_view_boxes(model, "Base").comments]
        assert any("expose Propulsion::Pump" in t for t in texts)

    def test_filter_members_are_recorded_as_notes(self, model):
        texts = [c.text for c in as_declared_view_boxes(model, "filtered").comments]
        assert any("expose" in t for t in texts)
        assert any("filter @Annotations::Internal" in t for t in texts)


class TestConveniences:
    """The string-returning wrappers and the package-level exports."""

    def test_render_declared_view_returns_text(self, model):
        text = render_declared_view(model, "hierarchy")
        assert isinstance(text, str) and text.strip()

    def test_render_declared_view_svg_returns_svg(self, model):
        svg = render_declared_view_svg(model, "hierarchy")
        assert isinstance(svg, str)
        assert svg.lstrip().startswith("<") and "svg" in svg[:200]

    def test_entry_points_are_exported_from_the_package(self):
        assert sysmlpy.as_declared_view_boxes is bv.as_declared_view_boxes
        assert sysmlpy.render_declared_view is bv.render_declared_view
        assert sysmlpy.render_declared_view_svg is bv.render_declared_view_svg
