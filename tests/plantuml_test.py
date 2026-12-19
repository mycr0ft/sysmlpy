#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Tests for the PlantUML generator module.
"""

import pytest
import re

import sysmlpy
from sysmlpy.plantuml import (
    to_plantuml,
    PlantUMLGenerator,
    _get_typedby_name,
    _get_specializes_names,
    _get_redefines_names,
)


class TestPlantUMLGenerator:
    """Tests for the PlantUML generator."""

    def test_basic_structure(self):
        """Test basic model generates valid PlantUML structure."""
        model = sysmlpy.loads("""
        package P {
            part def Wheel;
            part def Vehicle {
                part frontLeft : Wheel;
            }
        }
        """)
        puml = to_plantuml(model)

        assert "@startuml" in puml
        assert "@enduml" in puml
        assert "Wheel" in puml
        assert "Vehicle" in puml
        assert "frontLeft" in puml

    def test_typing_relationship(self):
        """Test that typing relationships are generated."""
        model = sysmlpy.loads("""
        package P {
            part def Wheel;
            part def Vehicle {
                part frontLeft : Wheel;
            }
        }
        """)
        puml = to_plantuml(model)

        assert "--:|>" in puml  # typing arrow
        assert "types" in puml

    def test_specialization_relationship(self):
        """Test that specialization relationships are generated."""
        model = sysmlpy.loads("""
        package P {
            part def RotatingPart;
            part def Wheel :> RotatingPart;
        }
        """)
        puml = to_plantuml(model)

        assert "--|>" in puml  # specialization arrow
        assert "specializes" in puml

    def test_redefinition_relationship(self):
        """Test that redefinition relationships are generated."""
        model = sysmlpy.loads("""
        package P {
            part def Wheel {
                attribute radius;
            }
            part def CarWheel :> Wheel {
                attribute :>> radius;
            }
        }
        """)
        puml = to_plantuml(model)

        assert "--||>" in puml  # redefinition arrow
        assert "redefines" in puml

    def test_composite_containment(self):
        """Test that composite containment is generated."""
        model = sysmlpy.loads("""
        package P {
            part def Vehicle {
                part engine;
                part wheel;
            }
        }
        """)
        puml = to_plantuml(model)

        assert "*--" in puml  # composite diamond

    def test_bw_style(self):
        """Test B&W style generates monochrome output."""
        model = sysmlpy.loads("""
        package P {
            part def Wheel;
        }
        """)
        puml = to_plantuml(model, style="bw")

        assert "skinparam monochrome true" in puml
        assert "<style>" not in puml  # No CSS block in BW mode

    def test_color_style(self):
        """Test color style generates CSS block."""
        model = sysmlpy.loads("""
        package P {
            part def Wheel;
        }
        """)
        puml = to_plantuml(model, style="color")

        assert "<style>" in puml
        assert "RoundCorner" in puml

    def test_legend_included(self):
        """Test that legend is included by default."""
        model = sysmlpy.loads("""
        package P {
            part def Wheel;
        }
        """)
        puml = to_plantuml(model, include_legend=True)

        assert "legend right" in puml
        assert "endlegend" in puml

    def test_legend_excluded(self):
        """Test that legend can be excluded."""
        model = sysmlpy.loads("""
        package P {
            part def Wheel;
        }
        """)
        puml = to_plantuml(model, include_legend=False)

        assert "legend right" not in puml
        assert "endlegend" not in puml

    def test_direction_lr(self):
        """Test left-to-right direction."""
        model = sysmlpy.loads("""
        package P {
            part def Wheel;
        }
        """)
        puml = to_plantuml(model, direction="LR")

        assert "left to right direction" in puml

    def test_direction_tb(self):
        """Test top-to-bottom direction."""
        model = sysmlpy.loads("""
        package P {
            part def Wheel;
        }
        """)
        puml = to_plantuml(model, direction="TB")

        assert "top to bottom direction" in puml

    def test_stereotype_for_definition(self):
        """Test that definitions get correct stereotype."""
        model = sysmlpy.loads("""
        package P {
            part def Wheel;
        }
        """)
        puml = to_plantuml(model)

        assert "part def" in puml

    def test_stereotype_for_usage(self):
        """Test that usages get correct stereotype."""
        model = sysmlpy.loads("""
        package P {
            part def Wheel;
            part def Vehicle {
                part frontLeft : Wheel;
            }
        }
        """)
        puml = to_plantuml(model)

        # frontLeft is a usage, should have "part" stereotype (not "part def")
        assert "part>>" in puml
        assert "part def>>" in puml  # Wheel and Vehicle are definitions

    def test_stereotype_for_portion_kind(self):
        """Test that individual/timeslice/snapshot prefixes appear in stereotype."""
        model = sysmlpy.loads("""
        package P {
            individual part p1;
            part p2;
            individual part p3 : P3 {
                timeslice ts1;
                snapshot ts2;
            }
        }
        """)
        puml = to_plantuml(model)

        assert "<<individual part>>" in puml
        assert "<<part>>" in puml
        # Issue #75: a bare `timeslice ts1;` is the shorthand of
        # `timeslice occurrence ts1`, so the model now carries an
        # Occurrence and the stereotype follows (it said "timeslice
        # part" only because the portion was mistakenly built as a Part).
        assert "<<timeslice occurrence>>" in puml
        assert "<<snapshot occurrence>>" in puml

    def test_multiple_relationships(self):
        """Test complex model with multiple relationship types."""
        model = sysmlpy.loads("""
        package Vehicle {
            part def RotatingPart;
            part def Wheel :> RotatingPart {
                attribute radius;
            }
            part def CarWheel :> Wheel {
                attribute :>> radius;
            }
            part def Vehicle {
                part frontLeft : CarWheel;
                part frontRight : CarWheel;
            }
        }
        """)
        puml = to_plantuml(model)

        # Check all relationship types present
        assert "--:|>" in puml  # typing
        assert "--|>" in puml   # specialization
        assert "--||>" in puml  # redefinition
        assert "*--" in puml    # composite containment

    def test_empty_model(self):
        """Test empty package generates valid PlantUML."""
        model = sysmlpy.loads("""
        package P {
        }
        """)
        puml = to_plantuml(model)

        assert "@startuml" in puml
        assert "@enduml" in puml


class TestHelperFunctions:
    """Tests for helper functions that extract relationships from grammar."""

    def test_get_typedby_name(self):
        """Test extracting typed-by name from grammar."""
        model = sysmlpy.loads("""
        package P {
            part def Wheel;
            part def Vehicle {
                part frontLeft : Wheel;
            }
        }
        """)
        frontLeft = model.find('frontLeft')[0]
        name = _get_typedby_name(frontLeft)
        assert name == 'Wheel'

    def test_get_typedby_name_no_typing(self):
        """Test extracting typed-by name when no typing exists."""
        model = sysmlpy.loads("""
        package P {
            part def Wheel;
        }
        """)
        wheel = model.find('Wheel')[0]
        name = _get_typedby_name(wheel)
        assert name is None

    def test_get_specializes_names(self):
        """Test extracting specialization names from grammar."""
        model = sysmlpy.loads("""
        package P {
            part def RotatingPart;
            part def Wheel :> RotatingPart;
        }
        """)
        wheel = model.find('Wheel')[0]
        names = _get_specializes_names(wheel)
        assert names == ['RotatingPart']

    def test_get_specializes_names_no_specialization(self):
        """Test extracting specialization names when none exist."""
        model = sysmlpy.loads("""
        package P {
            part def Wheel;
        }
        """)
        wheel = model.find('Wheel')[0]
        names = _get_specializes_names(wheel)
        assert names == []

    def test_get_redefines_names(self):
        """Test extracting redefinition names from grammar."""
        model = sysmlpy.loads("""
        package P {
            part def Wheel {
                attribute radius;
            }
            part def CarWheel :> Wheel {
                attribute :>> radius;
            }
        }
        """)
        carwheel = model.find('CarWheel')[0]
        # Find the anonymous redefining attribute
        for child in carwheel.children:
            names = _get_redefines_names(child)
            if names:
                assert 'radius' in names
                break

    def test_get_redefines_names_no_redefinition(self):
        """Test extracting redefinition names when none exist."""
        model = sysmlpy.loads("""
        package P {
            part def Wheel {
                attribute radius;
            }
        }
        """)
        wheel = model.find('Wheel')[0]
        radius = wheel.children[0]
        names = _get_redefines_names(radius)
        assert names == []


class TestPlantUMLFiltering:
    """Tests for the focus/elements filtering features."""

    def test_focus_element(self):
        """Test focusing on a specific element shows only its subtree."""
        model = sysmlpy.loads("""
        package P {
            part def Vehicle {
                part engine;
                part wheel;
            }
            part def OtherThing {
                part something;
            }
        }
        """)
        vehicle = model.find('Vehicle')[0]
        puml = to_plantuml(model, focus=vehicle)

        assert "Vehicle" in puml
        assert "engine" in puml
        assert "wheel" in puml
        assert "OtherThing" not in puml
        assert "something" not in puml

    def test_focus_with_external_relationships(self):
        """Test that external relationships are shown when show_external=True."""
        model = sysmlpy.loads("""
        package P {
            part def Wheel;
            part def Vehicle {
                part frontLeft : Wheel;
            }
        }
        """)
        vehicle = model.find('Vehicle')[0]
        puml = to_plantuml(model, focus=vehicle, show_external=True)

        # Should include Wheel (external) and the typing relationship
        # (legends are opt-in since v0.68.0, so match the real edge)
        assert "Wheel" in puml
        assert ":|>" in puml
        assert "types" in puml

    def test_focus_without_external_relationships(self):
        """Test that external relationships are hidden when show_external=False."""
        model = sysmlpy.loads("""
        package P {
            part def Wheel;
            part def Vehicle {
                part frontLeft : Wheel;
            }
        }
        """)
        vehicle = model.find('Vehicle')[0]
        puml = to_plantuml(model, focus=vehicle, show_external=False, include_legend=False)

        # Should NOT include Wheel or typing relationship
        assert "Wheel" not in puml
        # Check that no typing arrows appear in relationships (not in legend)
        lines = [l for l in puml.split('\n') if not l.strip().startswith('|')]
        rel_lines = [l for l in lines if '--:|>' in l]
        assert len(rel_lines) == 0

    def test_elements_filter(self):
        """Test selecting specific elements."""
        model = sysmlpy.loads("""
        package P {
            part def Wheel;
            part def Axle;
            part def Engine;
        }
        """)
        wheel = model.find('Wheel')[0]
        axle = model.find('Axle')[0]
        puml = to_plantuml(model, elements=[wheel, axle])

        assert "Wheel" in puml
        assert "Axle" in puml
        assert "Engine" not in puml

    def test_elements_filter_shows_relationships(self):
        """Test that relationships between selected elements are shown."""
        model = sysmlpy.loads("""
        package P {
            part def RotatingPart;
            part def Wheel :> RotatingPart;
            part def Engine;
        }
        """)
        wheel = model.find('Wheel')[0]
        rotating = model.find('RotatingPart')[0]
        puml = to_plantuml(model, elements=[wheel, rotating])

        assert "Wheel" in puml
        assert "RotatingPart" in puml
        assert "--|>" in puml  # specialization
        assert "Engine" not in puml

    def test_max_depth(self):
        """Test max_depth limits traversal depth."""
        model = sysmlpy.loads("""
        package P {
            part def Vehicle {
                part engine {
                    part piston;
                }
            }
        }
        """)
        vehicle = model.find('Vehicle')[0]

        # max_depth=1 should only show Vehicle and engine
        puml = to_plantuml(model, focus=vehicle, max_depth=1)
        assert "Vehicle" in puml
        assert "engine" in puml
        assert "piston" not in puml

        # max_depth=2 should show all three
        puml = to_plantuml(model, focus=vehicle, max_depth=2)
        assert "Vehicle" in puml
        assert "engine" in puml
        assert "piston" in puml

    def test_focus_title(self):
        """Test that focus element name appears in title."""
        model = sysmlpy.loads("""
        package P {
            part def Vehicle;
        }
        """)
        vehicle = model.find('Vehicle')[0]
        puml = to_plantuml(model, focus=vehicle)

        assert "Vehicle" in puml.split('title')[1].split('\n')[0]

    def test_elements_title(self):
        """Test that header contains rendering kind and element info."""
        model = sysmlpy.loads("""
        package P {
            part def Wheel;
            part def Axle;
        }
        """)
        wheel = model.find('Wheel')[0]
        axle = model.find('Axle')[0]
        puml = to_plantuml(model, elements=[wheel, axle])

        assert "gv [part def] Wheel" in puml


class TestViewRenderings:
    """Tests for SysML v2 view rendering convenience functions."""

    def test_as_graphical_rendering_basic(self):
        """Graphical rendering produces valid PlantUML."""
        from sysmlpy.plantuml import as_graphical_rendering

        model = sysmlpy.loads("""
        package P {
            part def Engine;
        }
        """)
        puml = as_graphical_rendering(model)

        assert "@startuml" in puml
        assert "@enduml" in puml
        assert "Engine" in puml
        assert "part def" in puml

    def test_as_graphical_rendering_with_focus(self):
        """Graphical rendering with focus shows subtree."""
        from sysmlpy.plantuml import as_graphical_rendering

        model = sysmlpy.loads("""
        package P {
            part def Engine {
                attribute power;
            }
        }
        """)
        engine = model.find('Engine')[0]
        puml = as_graphical_rendering(model, focus=engine)

        assert "Engine" in puml
        assert "power" in puml

    def test_as_tree_diagram_nested_containers(self):
        """Tree diagram uses nested containers for hierarchy."""
        from sysmlpy.plantuml import as_tree_diagram

        model = sysmlpy.loads("""
        package P {
            part def Engine {
                port intake;
                attribute power;
            }
        }
        """)
        puml = as_tree_diagram(model)

        assert "@startuml" in puml
        assert "@enduml" in puml
        # Should have nested structure
        assert "Engine" in puml
        assert "intake" in puml
        assert "power" in puml
        # Check nesting via braces
        assert "{" in puml
        assert "}" in puml

    def test_as_tree_diagram_with_focus(self):
        """Tree diagram with focus shows only subtree."""
        from sysmlpy.plantuml import as_tree_diagram

        model = sysmlpy.loads("""
        package P {
            part def Engine {
                port intake;
            }
            part def Wheel;
        }
        """)
        engine = model.find('Engine')[0]
        puml = as_tree_diagram(model, focus=engine)

        assert "Engine" in puml
        assert "intake" in puml
        # Wheel should not appear when focused on Engine
        assert "Wheel" not in puml

    def test_as_element_table_basic(self):
        """Element table produces tabular output."""
        from sysmlpy.plantuml import as_element_table

        model = sysmlpy.loads("""
        package P {
            part def Engine;
            part myEngine : Engine;
        }
        """)
        puml = as_element_table(model)

        assert "@startuml" in puml
        assert "@enduml" in puml
        assert "Name" in puml and "Type" in puml and "Kind" in puml
        assert "Engine" in puml
        assert "myEngine" in puml
        assert "part def" in puml
        assert "part" in puml

    def test_as_element_table_with_focus(self):
        """Element table with focus shows only subtree elements."""
        from sysmlpy.plantuml import as_element_table

        model = sysmlpy.loads("""
        package P {
            part def Engine {
                attribute power;
                attribute torque;
            }
            part def Wheel;
        }
        """)
        engine = model.find('Engine')[0]
        puml = as_element_table(model, focus=engine)

        assert "Engine" in puml
        assert "power" in puml
        assert "torque" in puml
        # Wheel should not appear
        assert "Wheel" not in puml

    def test_as_textual_notation_basic(self):
        """Textual notation produces indented text in a note."""
        from sysmlpy.plantuml import as_textual_notation

        model = sysmlpy.loads("""
        package P {
            part def Engine {
                port intake;
            }
        }
        """)
        puml = as_textual_notation(model)

        assert "@startuml" in puml
        assert "@enduml" in puml
        assert "note as TextualNotation" in puml
        assert "end note" in puml
        assert "part def Engine" in puml
        assert "port intake" in puml

    def test_as_textual_notation_with_focus(self):
        """Textual notation with focus shows only subtree."""
        from sysmlpy.plantuml import as_textual_notation

        model = sysmlpy.loads("""
        package P {
            part def Engine {
                port intake;
            }
            part def Wheel;
        }
        """)
        engine = model.find('Engine')[0]
        puml = as_textual_notation(model, focus=engine)

        assert "part def Engine" in puml
        assert "port intake" in puml
        assert "Wheel" not in puml

    def test_as_interconnection_diagram_basic(self):
        """Interconnection diagram produces valid PlantUML."""
        from sysmlpy.plantuml import as_interconnection_diagram

        model = sysmlpy.loads("""
        package P {
            part def Engine {
                port intake;
            }
            part myEngine : Engine;
        }
        """)
        puml = as_interconnection_diagram(model)

        assert "@startuml" in puml
        assert "@enduml" in puml
        assert "Interconnection" in puml

    def test_view_renderings_all_start_and_end(self):
        """All view rendering functions produce valid PlantUML delimiters."""
        from sysmlpy.plantuml import (
            as_graphical_rendering,
            as_tree_diagram,
            as_element_table,
            as_textual_notation,
            as_interconnection_diagram,
            as_general_view,
            as_package_view,
        )

        model = sysmlpy.loads("""
        package P {
            part def Engine;
        }
        """)

        for func in [
            as_graphical_rendering,
            as_tree_diagram,
            as_element_table,
            as_textual_notation,
            as_interconnection_diagram,
            as_general_view,
            as_package_view,
        ]:
            puml = func(model)
            assert puml.startswith("@startuml"), f"{func.__name__} missing @startuml"
            assert puml.rstrip().endswith("@enduml"), f"{func.__name__} missing @enduml"


class TestActionFlowView:
    """Tests for the Action Flow View (AFV) rendering."""

    def test_as_action_flow_view_basic(self):
        """Action Flow View produces valid PlantUML structure."""
        from sysmlpy.plantuml import as_action_flow_view

        model = sysmlpy.loads("""
        package P {
            action def A;
            action def B;
        }
        """)
        puml = as_action_flow_view(model)

        assert "@startuml" in puml
        assert "@enduml" in puml
        assert "Action Flow View" in puml
        assert "A" in puml
        assert "B" in puml
        assert "action def" in puml

    def test_as_action_flow_view_with_focus(self):
        """Focus on an action shows only its subtree."""
        from sysmlpy.plantuml import as_action_flow_view

        model = sysmlpy.loads("""
        package P {
            action def A {
                action nested;
            }
            action def OtherAction;
        }
        """)
        action_a = model.find('A')[0]
        puml = as_action_flow_view(model, focus=action_a)

        assert "A" in puml
        assert "nested" in puml
        assert "OtherAction" not in puml

    def test_as_action_flow_view_with_flows(self):
        """Flow connections appear in the diagram."""
        from sysmlpy.plantuml import as_action_flow_view

        model = sysmlpy.loads("""
        package P {
            part def P;
            part def Q;
            action def A { in p : P; out q : Q; }
            action def B { in q : Q; out r : P; }
            action def C {
                action a : A;
                action b : B;
                flow f1 from a.q to b.q;
            }
        }
        """)
        puml = as_action_flow_view(model)

        assert "@startuml" in puml
        assert "action def" in puml
        assert "part def" in puml
        # Flow elements should be present
        assert "f1" in puml or "flow" in puml

    def test_as_action_flow_view_shows_nested_actions(self):
        """Nested actions are rendered."""
        from sysmlpy.plantuml import as_action_flow_view

        model = sysmlpy.loads("""
        package P {
            action def A {
                action a1;
                action a2;
            }
        }
        """)
        puml = as_action_flow_view(model)

        assert "a1" in puml
        assert "a2" in puml
        assert "action def" in puml

    def test_as_action_flow_view_bw_style(self):
        """B&W style produces monochrome output."""
        from sysmlpy.plantuml import as_action_flow_view

        model = sysmlpy.loads("""
        package P {
            action def A;
        }
        """)
        puml = as_action_flow_view(model, style="bw")

        assert "skinparam monochrome true" in puml
        assert "<style>" not in puml

    def test_as_action_flow_view_color_style(self):
        """Color style produces CSS block."""
        from sysmlpy.plantuml import as_action_flow_view

        model = sysmlpy.loads("""
        package P {
            action def A;
        }
        """)
        puml = as_action_flow_view(model, style="color")

        assert "<style>" in puml

    def test_as_action_flow_view_legend(self):
        """Legend is included by default."""
        from sysmlpy.plantuml import as_action_flow_view

        model = sysmlpy.loads("""
        package P {
            action def A;
        }
        """)
        puml = as_action_flow_view(model, include_legend=True)

        assert "Action Flow Legend" in puml or "legend" in puml

    def test_as_action_flow_view_no_legend(self):
        """Legend can be excluded."""
        from sysmlpy.plantuml import as_action_flow_view

        model = sysmlpy.loads("""
        package P {
            action def A;
        }
        """)
        puml = as_action_flow_view(model, include_legend=False)

        assert "legend right" not in puml

    def test_as_action_flow_view_direction_lr(self):
        """Left-to-right direction produces correct output."""
        from sysmlpy.plantuml import as_action_flow_view

        model = sysmlpy.loads("""
        package P {
            action def A;
        }
        """)
        puml = as_action_flow_view(model, direction="LR")

        assert "left to right direction" in puml

    def test_as_action_flow_view_custom_style(self):
        """Custom style lines are appended."""
        from sysmlpy.plantuml import as_action_flow_view

        model = sysmlpy.loads("""
        package P {
            action def A;
        }
        """)
        custom = ["skinparam backgroundColor LightGray"]
        puml = as_action_flow_view(model, custom_style=custom)

        assert "skinparam backgroundColor LightGray" in puml

    def test_as_action_flow_view_auto_include_flows(self):
        """When auto_include_flows is True, flows connected to selected actions are included."""
        from sysmlpy.plantuml import as_action_flow_view

        model = sysmlpy.loads("""
        package P {
            part def X;
            part def Y;
            action def A { out q : X; }
            action def B { in q : X; }
            action def C {
                action a : A;
                action b : B;
                flow f1 from a.q to b.q;
            }
        }
        """)
        action_c = model.find('C')[0]
        puml = as_action_flow_view(model, focus=action_c, auto_include_flows=True)

        assert "C" in puml
        assert "action def" in puml
        # The flow arrow between a and b should be rendered
        assert "E2 --> E3 : flow" in puml

    def test_as_action_flow_view_no_auto_include(self):
        """When auto_include_flows is False, flows are not auto-included."""
        from sysmlpy.plantuml import as_action_flow_view

        model = sysmlpy.loads("""
        package P {
            part def X;
            action def A { out q : X; }
            action def B { in q : X; }
            action def C {
                action a : A;
                action b : B;
                flow f1 from a.q to b.q;
            }
        }
        """)
        action_a = model.find('A')[0]
        puml = as_action_flow_view(model, focus=action_a, auto_include_flows=False)

        assert "A" in puml
        # f1 should not be auto-included since auto_include_flows is False
        # and f1 is not in A's direct subtree
        assert "f1" not in puml


class TestActionFlowControlNodes:
    """Control nodes in the Action Flow View (initial / decision / merge /
    fork / join / final) extracted from action grammar bodies."""

    CONTROL_MODEL = """
    package P {
        part vehicle {
            action cruise {
                first start;
                then warmup;
                then decide;
                if speedOK then engage;
                if low then warmup;
                else done;
                action warmup;
                action engage;
            }
        }
    }
    """

    def _afv(self, text=None, **kw):
        from sysmlpy.plantuml import as_action_flow_view
        return as_action_flow_view(
            sysmlpy.loads(text or self.CONTROL_MODEL), **kw)

    def test_initial_node(self):
        puml = self._afv()
        assert 'circle " " as CN' in puml
        assert "<<initial>>" in puml
        # the initial dot feeds the first chained action
        import re
        m = re.search(r'(CN\d+) \.\.[a-z]*> ', puml)
        assert m, "initial node has no outgoing succession"

    def test_decision_node_hexagon(self):
        puml = self._afv()
        assert 'hexagon "decide"' in puml
        assert "<<decide>>" in puml

    def test_guarded_branch_labels(self):
        puml = self._afv()
        assert ": speedOK" in puml
        assert ": low" in puml

    def test_final_node_done(self):
        puml = self._afv()
        assert 'circle "done"' in puml
        assert "<<final>>" in puml
        assert ": else" in puml

    def test_loop_back_edge(self):
        puml = self._afv()
        # decide -> warmup (low) reuses warmup's action alias, no new node
        assert ": low" in puml
        warmup_alias = re.findall(r'rectangle "warmup" as (E\d+)', puml)
        assert len(warmup_alias) == 1

    def test_merge_node(self):
        text = """
        package P {
            action a1 {
                first start;
                then merge m;
                then act;
                if true then m;
                else done;
                action act;
            }
        }
        """
        puml = self._afv(text)
        assert 'hexagon "m"' in puml
        assert "<<merge>>" in puml
        # guarded edge loops back to the merge node alias
        assert ": true" in puml

    def test_fork_join_nodes(self):
        text = """
        package P {
            action a1 {
                first start;
                then split;
                then act;
                then sync;
                then done;
                fork split;
                join sync;
            }
        }
        """
        puml = self._afv(text)
        assert '<<fork>>' in puml
        assert '<<join>>' in puml

    def test_no_control_chain_when_plain_body(self):
        text = """
        package P {
            action a1 {
                action b;
                action c;
                flow f1 from b to c;
            }
        }
        """
        puml = self._afv(text)
        assert 'circle " " as CN' not in puml   # no initial node declared
        assert 'hexagon "' not in puml
        assert 'circle "done"' not in puml

    def test_no_undeclared_alias_artifacts(self):
        """Every relationship endpoint must be a declared node (grammar-only
        ControlNode children used to leak as anonymous boxes)."""
        puml = self._afv()
        declared = set(re.findall(r'as (E\d+|CN\d+)', puml))
        for line in puml.splitlines():
            m = re.match(r'(E\d+|CN\d+) (?:[^ ]+) (E\d+|CN\d+)', line)
            if m and not line.startswith(("'", "title")):
                assert m.group(1) in declared, f"undeclared src: {line}"
                assert m.group(2) in declared, f"undeclared dst: {line}"

    def test_focus_includes_own_chain(self):
        from sysmlpy.plantuml import as_action_flow_view
        model = sysmlpy.loads(self.CONTROL_MODEL)
        cruise = model.find('cruise')[0]
        puml = as_action_flow_view(model, focus=cruise)
        assert "<<initial>>" in puml
        assert "<<decide>>" in puml
        assert "<<final>>" in puml

    def test_control_chain_succession_arrow_style(self):
        puml = self._afv()
        # control edges use dotted successions, not solid flow arrows
        assert "..>" in puml
        # object flow arrows (--> ) may also appear; control ones are dotted


class TestInterconnectionView:
    """Tests for the Interconnection View (IV) rendering."""

    def test_as_interconnection_view_basic(self):
        """Interconnection View produces valid PlantUML structure."""
        from sysmlpy.plantuml import as_interconnection_view

        model = sysmlpy.loads("""
        package P {
            part def Engine;
            port def FuelPort;
            part myEngine : Engine {
                port fuelIn : FuelPort;
            }
        }
        """)
        puml = as_interconnection_view(model)

        assert "@startuml" in puml
        assert "@enduml" in puml
        assert "Interconnection View" in puml
        assert "Engine" in puml
        assert "FuelPort" in puml

    def test_iv_nests_by_enclosure_not_composition(self):
        """iv conveys containment by nested rectangles, not *-- edges.

        Official InterconnectionView notation shows part nesting by
        enclosure and limits edges to connections/flows.
        """
        from sysmlpy.plantuml import as_interconnection_view

        model = sysmlpy.loads("""
        package System {
            part def Sensor { port output; }
            part def Controller {
                part s : Sensor;
                flow f1 from s.output to s.output;
            }
        }
        """)
        puml = as_interconnection_view(model)
        assert "*--" not in puml, "iv must not draw containment edges"
        assert "--:|>" not in puml, "iv must not draw typing arrows"
        assert "--|>" not in puml, "iv must not draw specialization arrows"
        assert "{" in puml and "}" in puml, "nesting must be enclosure"
        flow_boxes = [l for l in puml.splitlines()
                      if l.strip().startswith("rectangle")
                      and l.strip().endswith("<<flow>>")]
        assert not flow_boxes, "flows are edges, not boxes"

    def test_iv_types_shown_in_labels(self):
        """Usage labels carry their type (name : Type), not --:|> arrows."""
        from sysmlpy.plantuml import as_interconnection_view

        model = sysmlpy.loads("""
        package System {
            part def Sensor { port output; }
            part def Controller {
                part s : Sensor;
            }
        }
        """)
        puml = as_interconnection_view(model)
        assert '"s : Sensor"' in puml

    def test_iv_flow_edges_port_to_port(self):
        """Flows chain through ports: s.output --> p.input, port aliases."""
        from sysmlpy.plantuml import as_interconnection_view

        model = sysmlpy.loads("""
        package System {
            part def Sensor { port output; }
            part def Processor { port input; }
            part def Controller {
                part s : Sensor;
                part p : Processor;
                flow f1 from s.output to p.input;
            }
        }
        """)
        puml = as_interconnection_view(model)
        # the flow edge connects port aliases, not part aliases
        import re
        edge_lines = [l for l in puml.splitlines() if "-->" in l]
        assert edge_lines, "flow edge must be present"
        src, dst = edge_lines[0].split("-->")
        src = src.strip()
        dst = dst.split(":")[0].strip()
        aliases = re.findall(r'as (\S+)', puml)
        port_aliases = set()
        for line in puml.splitlines():
            m = re.search(r'as (P\d+|E\d+)', line)
            if m and "<<port>>" in line:
                port_aliases.add(m.group(1))
        assert src in port_aliases and dst in port_aliases, (
            f"endpoints {src}/{dst} must be port nodes {port_aliases}")
        # and the declared flow name is recovered from the grammar
        assert ": f1" in edge_lines[0]

    def test_iv_connection_edges_render(self):
        """Connection usages render as thick plain lines between ports."""
        from sysmlpy.plantuml import as_interconnection_view

        model = sysmlpy.loads("""
        package Drive {
            part def Engine { port powerOut; }
            part def Wheel { port hubIn; }
            part def Drivetrain {
                part engine : Engine;
                part leftWheel : Wheel;
                connection clutch connect engine.powerOut to leftWheel.hubIn;
            }
        }
        """)
        puml = as_interconnection_view(model)
        assert "-[thickness=3]-" in puml
        assert ": clutch" in puml
    def test_iv_binding_edges_render(self):
        """Binding connectors render between the referenced features."""
        from sysmlpy.plantuml import as_interconnection_view

        model = sysmlpy.loads("""
        package P {
            part paBlackbox {
                port p;
                part A { port p; }
                bind p = A.p;
            }
        }
        """)
        puml = as_interconnection_view(model)
        assert "E2 -[thickness=5]- E4" in puml

    def test_iv_interface_edges_render(self):
        """Interface usages render as thick plain lines between ports."""
        from sysmlpy.plantuml import as_interconnection_view

        model = sysmlpy.loads("""
        package Site {
            part A { port pa; }
            part B { port pb; }
            interface ifAB connect (A.pa, B.pb);
        }
        """)
        puml = as_interconnection_view(model)
        assert "E2 -[thickness=3]- E4 : ifAB" in puml

    def test_iv_named_interface_ends_render(self):
        """Named interface ends resolve to the connected part ports."""
        from sysmlpy.plantuml import as_interconnection_view

        model = sysmlpy.loads("""
        package Site {
            port def Outlet;
            port def DeviceInput;
            part HouseholdGrid { port outlet : Outlet; }
            part Toaster { port power : DeviceInput; }
            interface interf connect
                outlet ::> HouseholdGrid.outlet to
                device ::> Toaster.power;
        }
        """)
        puml = as_interconnection_view(model)
        assert '"outlet : Outlet" as E4 <<port>>' in puml
        assert '"power : DeviceInput" as E6 <<port>>' in puml
        assert "E4 -[thickness=3]- E6 : interf" in puml

    def test_iv_interface_body_ends_render(self):
        """Body-declared interface ends resolve to nested part ports."""
        from sysmlpy.plantuml import as_interconnection_view

        model = sysmlpy.loads("""
        package Site {
            interface def WaterSupply {
                end supplierPort;
                end consumerPort;
            }
            part def WaterTank { port waterOut; }
            part def Brewer { port waterInlet; }
            part def CoffeeMachine {
                part waterTank : WaterTank;
                part brewer : Brewer;
                interface waterLine : WaterSupply {
                    end supplierPort ::> waterTank.waterOut;
                    end consumerPort ::> brewer.waterInlet;
                }
            }
        }
        """)
        puml = as_interconnection_view(model)
        assert '"waterOut" as P1 <<port>>' in puml
        assert '"waterInlet" as P2 <<port>>' in puml
        assert "P1 -[thickness=3]- P2 : waterLine" in puml

    def test_iv_nested_interface_ends_are_scoped_to_containing_part(self):
        """Same-named nested parts must not steal interface endpoints."""
        from sysmlpy.plantuml import as_interconnection_view

        model = sysmlpy.loads("""
        package Site {
            interface def WaterSupply {
                end supplierPort;
                end consumerPort;
            }
            part def WaterTank { port waterOut; }
            part def Brewer { port waterInlet; }
            part def CoffeeMachine {
                part waterTank : WaterTank;
                part brewer : Brewer;
                connect waterTank.waterOut to brewer.waterInlet;
            }
            part def CoffeeMachine2 {
                part waterTank : WaterTank;
                part brewer : Brewer;
                interface waterLine : WaterSupply {
                    end supplierPort ::> waterTank.waterOut;
                    end consumerPort ::> brewer.waterInlet;
                }
            }
        }
        """)
        puml = as_interconnection_view(model)
        assert "P1 -[thickness=3]- P2" in puml
        assert "P3 -[thickness=3]- P4 : waterLine" in puml
        assert "P1 -[thickness=3]- P2 : waterLine" not in puml

    def test_iv_inherited_ports_on_usages(self):
        """Usages expose their typed definition's ports on the host boundary."""
        from sysmlpy.plantuml import as_interconnection_view

        model = sysmlpy.loads("""
        package System {
            part def Sensor { port output; }
            part def Controller {
                part s : Sensor;
            }
        }
        """)
        puml = as_interconnection_view(model)
        # the Sensor definition box is consumed by the usage label
        assert 'rectangle "Sensor" as' not in puml
        # ``port`` is PlantUML's boundary-port syntax; a nested rectangle
        # would place the port wholly inside the usage.
        assert 'port "output" as P1 <<port>>' in puml

    def test_iv_own_ports_use_boundary_syntax_at_each_nesting_level(self):
        """Own ports are boundary ports, including ports of nested parts."""
        from sysmlpy.plantuml import as_interconnection_view

        model = sysmlpy.loads("""
        package System {
            part paBlackbox {
                port p;
                part A { port p; }
            }
        }
        """)
        puml = as_interconnection_view(model)

        assert 'rectangle "paBlackbox"' in puml
        assert 'rectangle "A"' in puml
        assert 'port "p" as' in puml
        assert 'rectangle "p" as' not in puml

    def test_as_interconnection_view_with_focus(self):
        """Focus shows only subtree in interconnection view."""
        from sysmlpy.plantuml import as_interconnection_view

        model = sysmlpy.loads("""
        package P {
            part def Engine {
                port intake;
            }
            part def Wheel;
        }
        """)
        engine = model.find('Engine')[0]
        puml = as_interconnection_view(model, focus=engine)

        assert "Engine" in puml
        assert "intake" in puml
        assert "Wheel" not in puml

    def test_as_interconnection_view_with_elements(self):
        """Element selection works in interconnection view."""
        from sysmlpy.plantuml import as_interconnection_view

        model = sysmlpy.loads("""
        package P {
            part def Engine;
            part def Wheel;
            part def Axle;
        }
        """)
        engine = model.find('Engine')[0]
        wheel = model.find('Wheel')[0]
        puml = as_interconnection_view(model, elements=[engine, wheel])

        assert "Engine" in puml
        assert "Wheel" in puml
        assert "Axle" not in puml

    def test_as_interconnection_view_bw_style(self):
        """B&W style produces monochrome output."""
        from sysmlpy.plantuml import as_interconnection_view

        model = sysmlpy.loads("""
        package P {
            part def Engine;
        }
        """)
        puml = as_interconnection_view(model, style="bw")

        assert "skinparam monochrome true" in puml

    def test_as_interconnection_view_color_style(self):
        """Color style produces CSS block."""
        from sysmlpy.plantuml import as_interconnection_view

        model = sysmlpy.loads("""
        package P {
            part def Engine;
        }
        """)
        puml = as_interconnection_view(model, style="color")

        assert "<style>" in puml

    def test_as_interconnection_view_legend(self):
        """Legend is included by default."""
        from sysmlpy.plantuml import as_interconnection_view

        model = sysmlpy.loads("""
        package P {
            part def Engine;
        }
        """)
        puml = as_interconnection_view(model, include_legend=True)

        assert "Interconnection Legend" in puml

    def test_as_interconnection_view_no_legend(self):
        """Legend can be excluded."""
        from sysmlpy.plantuml import as_interconnection_view

        model = sysmlpy.loads("""
        package P {
            part def Engine;
        }
        """)
        puml = as_interconnection_view(model, include_legend=False)

        assert "legend right" not in puml

    def test_as_interconnection_view_direction(self):
        """Direction parameter works."""
        from sysmlpy.plantuml import as_interconnection_view

        model = sysmlpy.loads("""
        package P {
            part def Engine;
        }
        """)
        puml = as_interconnection_view(model, direction="LR")

        assert "left to right direction" in puml

    def test_as_interconnection_view_custom_style(self):
        """Custom style lines are appended."""
        from sysmlpy.plantuml import as_interconnection_view

        model = sysmlpy.loads("""
        package P {
            part def Engine;
        }
        """)
        custom = ["skinparam backgroundColor LightGray"]
        puml = as_interconnection_view(model, custom_style=custom)

        assert "skinparam backgroundColor LightGray" in puml

    def test_as_interconnection_diagram_legacy_alias(self):
        """The legacy as_interconnection_diagram still works."""
        from sysmlpy.plantuml import as_interconnection_diagram

        model = sysmlpy.loads("""
        package P {
            part def Engine;
        }
        """)
        puml = as_interconnection_diagram(model)

        assert "@startuml" in puml
        assert "@enduml" in puml

    def test_as_interconnection_view_auto_include_connection(self):
        """Auto-include discovers connections between selected features."""
        from sysmlpy.plantuml import as_interconnection_view

        model = sysmlpy.loads("""
        package P {
            part def X;
            part def A {
                port p : X;
                port q : X;
            }
            part def B {
                port r : X;
            }
            part def C {
                part a : A;
                part b : B;
                flow f1 from a.q to b.r;
            }
        }
        """)
        part_c = model.find('C')[0]
        puml = as_interconnection_view(model, focus=part_c,
                                       auto_include_connections=True)

        assert "C" in puml
        # The flow arrow should appear
        assert "flow" in puml

    def test_as_interconnection_view_show_external(self):
        """External relationships are shown with show_external=True."""
        from sysmlpy.plantuml import as_interconnection_view

        model = sysmlpy.loads("""
        package P {
            part def Wheel;
            part def Vehicle {
                part frontLeft : Wheel;
            }
        }
        """)
        vehicle = model.find('Vehicle')[0]
        puml = as_interconnection_view(model, focus=vehicle,
                                       show_external=True)

        assert "Vehicle" in puml
        # Wheel should appear as external reference
        assert "Wheel" in puml


class TestStateTransitionView:
    """Tests for the State Transition View (STV) rendering."""

    def test_as_state_transition_view_basic(self):
        """State Transition View produces valid PlantUML structure."""
        from sysmlpy.plantuml import as_state_transition_view

        model = sysmlpy.loads("""
        package P {
            state def SM {
                state Idle;
                state Active;
                transition t1 first Idle then Active;
            }
        }
        """)
        puml = as_state_transition_view(model)

        assert "@startuml" in puml
        assert "@enduml" in puml
        assert "State Transition View" in puml
        assert "Idle" in puml
        assert "Active" in puml
        assert "SM" in puml
        assert 'state "SM"' in puml or "state" in puml

    def test_as_state_transition_view_transition_arrow(self):
        """Transition arrow appears between states."""
        from sysmlpy.plantuml import as_state_transition_view

        model = sysmlpy.loads("""
        package P {
            state def SM {
                state Idle;
                state Active;
                transition t1 first Idle then Active;
            }
        }
        """)
        puml = as_state_transition_view(model)

        assert "--> : t1" in puml or "t1" in puml

    def test_as_state_transition_view_with_focus(self):
        """Focus on a state shows only its subtree."""
        from sysmlpy.plantuml import as_state_transition_view

        model = sysmlpy.loads("""
        package P {
            state def SM {
                state Idle;
                state Active;
                transition t1 first Idle then Active;
            }
            state def OtherSM {
                state X;
            }
        }
        """)
        sm = model.find('SM')[0]
        puml = as_state_transition_view(model, focus=sm)

        assert "SM" in puml
        assert "Idle" in puml
        assert "Active" in puml
        assert "OtherSM" not in puml
        assert "X" not in puml

    def test_as_state_transition_view_bw_style(self):
        """B&W style produces monochrome output."""
        from sysmlpy.plantuml import as_state_transition_view

        model = sysmlpy.loads("""
        package P {
            state def SM;
        }
        """)
        puml = as_state_transition_view(model, style="bw")

        assert "skinparam monochrome true" in puml

    def test_as_state_transition_view_color_style(self):
        """Color style produces CSS block."""
        from sysmlpy.plantuml import as_state_transition_view

        model = sysmlpy.loads("""
        package P {
            state def SM;
        }
        """)
        puml = as_state_transition_view(model, style="color")

        assert "<style>" in puml

    def test_as_state_transition_view_legend(self):
        """Legend is included by default."""
        from sysmlpy.plantuml import as_state_transition_view

        model = sysmlpy.loads("""
        package P {
            state def SM;
        }
        """)
        puml = as_state_transition_view(model, include_legend=True)

        assert "State Transition Legend" in puml

    def test_as_state_transition_view_no_legend(self):
        """Legend can be excluded."""
        from sysmlpy.plantuml import as_state_transition_view

        model = sysmlpy.loads("""
        package P {
            state def SM;
        }
        """)
        puml = as_state_transition_view(model, include_legend=False)

        assert "legend right" not in puml

    def test_as_state_transition_view_direction(self):
        """Direction parameter works."""
        from sysmlpy.plantuml import as_state_transition_view

        model = sysmlpy.loads("""
        package P {
            state def SM;
        }
        """)
        puml = as_state_transition_view(model, direction="LR")

        assert "left to right direction" in puml

    def test_as_state_transition_view_with_elements(self):
        """Element selection works (exact list)."""
        from sysmlpy.plantuml import as_state_transition_view

        model = sysmlpy.loads("""
        package P {
            state def SM {
                state Idle;
                state Active;
            }
            state def OtherSM {
                state X;
            }
        }
        """)
        sm = model.find('SM')[0]
        idle = model.find('Idle')[0]
        active = model.find('Active')[0]
        puml = as_state_transition_view(model, elements=[sm, idle, active])

        assert "SM" in puml
        assert "Idle" in puml
        assert "Active" in puml
        assert "OtherSM" not in puml
        assert "X" not in puml

    def test_as_state_transition_view_custom_style(self):
        """Custom style lines are appended."""
        from sysmlpy.plantuml import as_state_transition_view

        model = sysmlpy.loads("""
        package P {
            state def SM;
        }
        """)
        custom = ["skinparam backgroundColor LightGray"]
        puml = as_state_transition_view(model, custom_style=custom)

        assert "skinparam backgroundColor LightGray" in puml

    def test_as_state_transition_view_multiple_transitions(self):
        """Multiple transitions between states are rendered."""
        from sysmlpy.plantuml import as_state_transition_view

        model = sysmlpy.loads("""
        package P {
            state def SM {
                state Idle;
                state Active;
                state Error;
                transition t1 first Idle then Active;
                transition t2 first Active then Error;
                transition t3 first Error then Idle;
            }
        }
        """)
        puml = as_state_transition_view(model)

        assert "t1" in puml
        assert "t2" in puml
        assert "t3" in puml


class TestGeneralView:
    """Tests for the General View (GV) rendering."""

    def test_as_general_view_basic(self):
        """General View produces valid PlantUML structure."""
        from sysmlpy.plantuml import as_general_view

        model = sysmlpy.loads("""
        package P {
            part def Engine;
            part def Vehicle {
                part frontLeft : Wheel;
            }
            action def Start;
        }
        """)
        puml = as_general_view(model)

        assert "@startuml" in puml
        assert "@enduml" in puml
        assert "General View" in puml
        assert "Engine" in puml
        assert "Vehicle" in puml
        assert "Start" in puml

    def test_as_general_view_element_types(self):
        """General View renders multiple element types."""
        from sysmlpy.plantuml import as_general_view

        model = sysmlpy.loads("""
        package P {
            part def MyPart;
            item def MyItem;
            attribute def MyAttribute;
            port def MyPort;
            action def MyAction;
            state def MyState;
            constraint def MyConstraint;
            requirement def MyReq;
            connection def MyConn;
            flow def MyFlow;
        }
        """)
        puml = as_general_view(model)

        assert "MyPart" in puml
        assert "MyItem" in puml
        assert "MyAttribute" in puml
        assert "MyPort" in puml
        assert "MyAction" in puml
        assert "MyState" in puml
        assert "MyReq" in puml
        assert "MyConn" in puml
        assert "MyFlow" in puml

    def test_as_general_view_with_focus(self):
        """Focus on an element shows its subtree."""
        from sysmlpy.plantuml import as_general_view

        model = sysmlpy.loads("""
        package P {
            part def Engine {
                attribute power;
                attribute torque;
            }
            part def Wheel;
        }
        """)
        engine = model.find('Engine')[0]
        puml = as_general_view(model, focus=engine)

        assert "Engine" in puml
        assert "power" in puml
        assert "torque" in puml
        assert "Wheel" not in puml

    def test_as_general_view_bw_style(self):
        """B&W style produces monochrome output."""
        from sysmlpy.plantuml import as_general_view

        model = sysmlpy.loads("""
        package P {
            part def Engine;
        }
        """)
        puml = as_general_view(model, style="bw")

        assert "skinparam monochrome true" in puml

    def test_as_general_view_color_style(self):
        """Color style produces CSS block."""
        from sysmlpy.plantuml import as_general_view

        model = sysmlpy.loads("""
        package P {
            part def Engine;
        }
        """)
        puml = as_general_view(model, style="color")

        assert "<style>" in puml

    def test_as_general_view_legend(self):
        """Legend is included by default."""
        from sysmlpy.plantuml import as_general_view

        model = sysmlpy.loads("""
        package P {
            part def Engine;
        }
        """)
        puml = as_general_view(model, include_legend=True)

        assert "General View Legend" in puml

    def test_as_general_view_no_legend(self):
        """Legend can be excluded."""
        from sysmlpy.plantuml import as_general_view

        model = sysmlpy.loads("""
        package P {
            part def Engine;
        }
        """)
        puml = as_general_view(model, include_legend=False)

        assert "legend right" not in puml

    def test_as_general_view_direction(self):
        """Direction parameter works."""
        from sysmlpy.plantuml import as_general_view

        model = sysmlpy.loads("""
        package P {
            part def Engine;
        }
        """)
        puml = as_general_view(model, direction="LR")

        assert "left to right direction" in puml

    def test_as_general_view_with_elements(self):
        """Element selection works."""
        from sysmlpy.plantuml import as_general_view

        model = sysmlpy.loads("""
        package P {
            part def Engine;
            part def Wheel;
        }
        """)
        engine = model.find('Engine')[0]
        puml = as_general_view(model, elements=[engine])

        assert "Engine" in puml
        assert "Wheel" not in puml

    def test_as_general_view_custom_style(self):
        """Custom style lines are appended."""
        from sysmlpy.plantuml import as_general_view

        model = sysmlpy.loads("""
        package P {
            part def Engine;
        }
        """)
        custom = ["skinparam backgroundColor LightGray"]
        puml = as_general_view(model, custom_style=custom)

        assert "skinparam backgroundColor LightGray" in puml


class TestPackageView:
    """Tests for the Package View rendering."""

    def test_as_package_view_basic(self):
        """Package View produces valid PlantUML structure."""
        from sysmlpy.plantuml import as_package_view

        model = sysmlpy.loads("""
        package P {
            part def Engine;
            package Q {
                part def Wheel;
            }
        }
        """)
        puml = as_package_view(model)

        assert "@startuml" in puml
        assert "@enduml" in puml
        assert "Package View" in puml
        assert "P" in puml
        assert "Q" in puml
        assert "Engine" in puml
        assert "Wheel" in puml

    def test_pv_nests_members_in_packages(self):
        """Package view conveys namespace containment by enclosure.

        Official package notation (pilot VStructure.casePackage):
        packages render as ``package "Name" { members }`` blocks with
        owned members nested inside; containment edges (*--) are not
        drawn.
        """
        from sysmlpy.plantuml import as_package_view

        model = sysmlpy.loads("""
        package Vehicles {
            package Powertrain {
                part def Engine;
            }
            part def Vehicle;
            part myCar : Vehicle;
        }
        """)
        puml = as_package_view(model)
        assert 'package "Vehicles" as' in puml
        assert 'package "Powertrain" as' in puml
        # Powertrain block opens and Engine nests inside it
        assert 'package "Powertrain" as E' in puml
        assert "*--" not in puml, "containment must be enclosure, not edges"
        # members of Vehicles appear inside its block
        lines = puml.splitlines()
        veh_idx = next(i for i, l in enumerate(lines)
                       if 'package "Vehicles"' in l)
        # find the matching close brace of the Vehicles block (depth-aware)
        depth = 0
        close_idx = None
        for i in range(veh_idx, len(lines)):
            depth += lines[i].count("{") - lines[i].count("}")
            if depth == 0:
                close_idx = i
                break
        inside = "\n".join(lines[veh_idx:close_idx])
        assert "Engine" in inside and "Vehicle" in inside and "myCar" in inside

    def test_pv_no_feature_explosion(self):
        """Definitions render as leaf boxes; their features are not
        exploded onto the package view."""
        from sysmlpy.plantuml import as_package_view

        model = sysmlpy.loads("""
        package P {
            part def Engine {
                port intake;
            }
        }
        """)
        puml = as_package_view(model)
        assert '"Engine"' in puml
        assert "intake" not in puml

    def test_pv_typed_member_labels(self):
        """Usages carry name : Type labels on the package view."""
        from sysmlpy.plantuml import as_package_view

        model = sysmlpy.loads("""
        package P {
            part def Vehicle;
            part myCar : Vehicle;
        }
        """)
        puml = as_package_view(model)
        assert '"myCar : Vehicle"' in puml

    def test_pv_typing_edge_between_members(self):
        """Typing arrows between rendered members are kept (unlabeled)."""
        from sysmlpy.plantuml import as_package_view

        model = sysmlpy.loads("""
        package P {
            part def Vehicle;
            part myCar : Vehicle;
        }
        """)
        puml = as_package_view(model)
        assert "--:|>" in puml
        assert " : types" not in puml

    def test_as_package_view_bw_style(self):
        """B&W style produces monochrome output."""
        from sysmlpy.plantuml import as_package_view

        model = sysmlpy.loads("""
        package P {
            part def Engine;
        }
        """)
        puml = as_package_view(model, style="bw")

        assert "skinparam monochrome true" in puml

    def test_as_package_view_color_style(self):
        """Color style produces CSS block."""
        from sysmlpy.plantuml import as_package_view

        model = sysmlpy.loads("""
        package P {
            part def Engine;
        }
        """)
        puml = as_package_view(model, style="color")

        assert "<style>" in puml

    def test_as_package_view_legend(self):
        """Legend is included by default."""
        from sysmlpy.plantuml import as_package_view

        model = sysmlpy.loads("""
        package P {
            part def Engine;
        }
        """)
        puml = as_package_view(model, include_legend=True)

        assert "Package View Legend" in puml

    def test_as_package_view_no_legend(self):
        """Legend can be excluded."""
        from sysmlpy.plantuml import as_package_view

        model = sysmlpy.loads("""
        package P {
            part def Engine;
        }
        """)
        puml = as_package_view(model, include_legend=False)

        assert "legend right" not in puml

    def test_as_package_view_direction(self):
        """Direction parameter works."""
        from sysmlpy.plantuml import as_package_view

        model = sysmlpy.loads("""
        package P {
            part def Engine;
        }
        """)
        puml = as_package_view(model, direction="LR")

        assert "left to right direction" in puml

    def test_as_package_view_custom_style(self):
        """Custom style lines are appended."""
        from sysmlpy.plantuml import as_package_view

        model = sysmlpy.loads("""
        package P {
            part def Engine;
        }
        """)
        custom = ["skinparam backgroundColor LightGray"]
        puml = as_package_view(model, custom_style=custom)

        assert "skinparam backgroundColor LightGray" in puml

    def test_as_package_view_nested_packages(self):
        """Nested packages are rendered as nested rectangles."""
        from sysmlpy.plantuml import as_package_view

        model = sysmlpy.loads("""
        package P {
            part def Engine;
            package Q {
                part def Wheel;
                package R {
                    part def Tire;
                }
            }
        }
        """)
        puml = as_package_view(model)

        assert "P" in puml
        assert "Q" in puml
        assert "R" in puml
        assert "{" in puml
        assert "}" in puml


class TestTabularView:
    """Tests for the Tabular View (GridView specialization)."""

    def test_as_tabular_view_plantuml(self):
        """Tabular View produces valid PlantUML table."""
        from sysmlpy.plantuml import as_tabular_view

        model = sysmlpy.loads("""
        package P {
            part def Engine;
            part def Wheel;
        }
        """)
        puml = as_tabular_view(model, output_format="plantuml")

        assert "@startuml" in puml
        assert "@enduml" in puml
        assert "Tabular View" in puml
        assert "Engine" in puml
        assert "Wheel" in puml
        assert "Name" in puml
        assert "Type" in puml
        assert "Kind" in puml
        assert "Parent" in puml

    def test_as_tabular_view_markdown(self):
        """Tabular View produces markdown table."""
        from sysmlpy.plantuml import as_tabular_view

        model = sysmlpy.loads("""
        package P {
            part def Engine;
        }
        """)
        md = as_tabular_view(model, output_format="markdown")

        assert "| Name " in md
        assert "| Engine " in md
        assert "| part def " in md
        assert re.search(r"\| :---+\s*\|", md)      # left-align marker

    def test_as_tabular_view_html(self):
        """Tabular View produces HTML table."""
        from sysmlpy.plantuml import as_tabular_view

        model = sysmlpy.loads("""
        package P {
            part def Engine;
        }
        """)
        html = as_tabular_view(model, output_format="html")

        assert "<table" in html
        assert "</table>" in html
        assert "<th>Name</th>" in html
        assert "<td>Engine</td>" in html
        assert "<td>part def</td>" in html

    def test_as_tabular_view_custom_columns(self):
        """Tabular View supports custom column selection."""
        from sysmlpy.plantuml import as_tabular_view

        model = sysmlpy.loads("""
        package P {
            part def Engine;
        }
        """)
        md = as_tabular_view(model, columns=["Name", "Type"], output_format="markdown")

        assert "| Name " in md
        assert "| Type " in md
        assert "| Kind " not in md
        assert "| Engine " in md

    def test_as_tabular_view_with_focus(self):
        """Tabular View with focus shows only subtree."""
        from sysmlpy.plantuml import as_tabular_view

        model = sysmlpy.loads("""
        package P {
            part def Engine {
                attribute power;
            }
            part def Wheel;
        }
        """)
        engine = model.find('Engine')[0]
        md = as_tabular_view(model, focus=engine, output_format="markdown")

        assert "Engine" in md
        assert "power" in md
        assert "Wheel" not in md


class TestDataValueTabularView:
    """Tests for the Data Value Tabular View (GridView specialization)."""

    def test_as_data_value_tabular_view_plantuml(self):
        """Data Value View produces valid PlantUML table."""
        from sysmlpy.plantuml import as_data_value_tabular_view

        model = sysmlpy.loads("""
        package P {
            part def Engine {
                attribute power;
                attribute torque;
            }
        }
        """)
        puml = as_data_value_tabular_view(model, output_format="plantuml")

        assert "@startuml" in puml
        assert "@enduml" in puml
        assert "Data Value" in puml
        assert "Attribute" in puml
        assert "Value" in puml
        assert "Unit" in puml

    def test_as_data_value_tabular_view_markdown(self):
        """Data Value View produces markdown table."""
        from sysmlpy.plantuml import as_data_value_tabular_view

        model = sysmlpy.loads("""
        package P {
            part def Engine {
                attribute power;
                attribute torque;
            }
        }
        """)
        md = as_data_value_tabular_view(model, output_format="markdown")

        assert "| Element " in md
        assert "| Attribute " in md
        assert "| Value " in md
        assert "| Unit " in md
        assert "power" in md
        assert "torque" in md
        assert "Engine" in md

    def test_as_data_value_tabular_view_html(self):
        """Data Value View produces HTML table."""
        from sysmlpy.plantuml import as_data_value_tabular_view

        model = sysmlpy.loads("""
        package P {
            part def Engine {
                attribute power;
            }
        }
        """)
        html = as_data_value_tabular_view(model, output_format="html")

        assert "<table" in html
        assert "</table>" in html
        assert "<th>Value</th>" in html

    def test_as_data_value_tabular_view_only_attributes(self):
        """Data Value View only shows attribute elements."""
        from sysmlpy.plantuml import as_data_value_tabular_view

        model = sysmlpy.loads("""
        package P {
            part def Engine {
                attribute power;
            }
            part def Wheel;
        }
        """)
        md = as_data_value_tabular_view(model, output_format="markdown")

        assert "power" in md
        assert "Wheel" not in md
        assert "Engine" in md

    def test_as_data_value_tabular_view_with_focus(self):
        """Data Value View with focus works."""
        from sysmlpy.plantuml import as_data_value_tabular_view

        model = sysmlpy.loads("""
        package P {
            part def Engine {
                attribute power;
                attribute torque;
            }
            part def Wheel {
                attribute diameter;
            }
        }
        """)
        engine = model.find('Engine')[0]
        md = as_data_value_tabular_view(model, focus=engine, output_format="markdown")

        assert "power" in md
        assert "torque" in md
        assert "diameter" not in md


def _matrix_cell(md, row_name, col_name):
    """Return a Relationship Matrix View cell from its markdown table.

    The header carries the row-label column ("" first cell) and each
    data row starts with the element name in that column, so header
    and row splits line up: column j in the header is cell j in a
    data row (v0.96.0 matrix structure).
    """
    lines = [l for l in md.splitlines() if l.startswith("|")]
    header = [c.strip() for c in lines[0].split("|")]
    for l in lines[2:]:
        cells = [c.strip() for c in l.split("|")]
        if cells[1] == row_name:
            return cells[header.index(col_name)]
    return ""


class TestRelationshipMatrixView:
    """Tests for the Relationship Matrix View (GridView specialization)."""

    def test_as_relationship_matrix_view_plantuml(self):
        """Relationship Matrix View produces valid PlantUML salt matrix."""
        from sysmlpy.plantuml import as_relationship_matrix_view

        model = sysmlpy.loads("""
        package P {
            part def Engine;
            part def Wheel;
        }
        """)
        puml = as_relationship_matrix_view(model, output_format="plantuml")

        assert "@startuml" in puml
        assert "@enduml" in puml
        assert "Relationship Matrix" in puml
        assert "Engine" in puml
        assert "Wheel" in puml

    def test_as_relationship_matrix_view_markdown(self):
        """Relationship Matrix View produces markdown table."""
        from sysmlpy.plantuml import as_relationship_matrix_view

        model = sysmlpy.loads("""
        package P {
            part def Engine {
                attribute power;
            }
            part def Wheel;
        }
        """)
        md = as_relationship_matrix_view(model, output_format="markdown")

        assert "| Engine " in md
        assert "| Wheel " in md
        assert "| power " in md

    def test_as_relationship_matrix_view_html(self):
        """Relationship Matrix View produces HTML table."""
        from sysmlpy.plantuml import as_relationship_matrix_view

        model = sysmlpy.loads("""
        package P {
            part def Engine {
                attribute power;
            }
            part def Wheel;
        }
        """)
        html = as_relationship_matrix_view(model, output_format="html")

        assert "<table" in html
        assert "</table>" in html
        assert "relationship-matrix-view" in html

    def test_as_relationship_matrix_view_shows_allocation(self):
        """``allocate from to;`` lands as an A cell (v0.92.0)."""
        from sysmlpy.plantuml import as_relationship_matrix_view

        model = sysmlpy.loads("""
        package P {
            part ecu;
            action processSignal;
            allocate processSignal to ecu;
        }
        """)
        md = as_relationship_matrix_view(model, output_format="markdown")

        assert "| processSignal " in md
        assert "| ecu " in md
        # The A sits in the ecu column of the processSignal row.
        assert "A" in _matrix_cell(md, "processSignal", "ecu")

    def test_as_relationship_matrix_view_nary_allocation(self):
        """N-ary ``allocate (X, Y, Z);`` marks all written-order pairs."""
        from sysmlpy.plantuml import as_relationship_matrix_view

        model = sysmlpy.loads("""
        package P {
            part x;
            part y;
            part z;
            allocate (x, y, z);
        }
        """)
        md = as_relationship_matrix_view(model, output_format="markdown")

        for row_name, col_name in (("x", "y"), ("x", "z"), ("y", "z")):
            assert "A" in _matrix_cell(md, row_name, col_name)

    def test_as_relationship_matrix_view_shows_satisfy(self):
        """``satisfy <req> by <part>;`` lands as a check cell (v0.93.0)."""
        from sysmlpy.plantuml import as_relationship_matrix_view

        model = sysmlpy.loads("""
        package P {
            requirement MaxMass;
            part myCar {
                satisfy MaxMass by myCar;
            }
        }
        """)
        md = as_relationship_matrix_view(model, output_format="markdown")

        assert "| MaxMass " in md
        assert "| myCar " in md
        assert "\u2713" in _matrix_cell(md, "myCar", "MaxMass")

    def test_as_relationship_matrix_view_satisfy_defaults_to_enclosing(self):
        """``satisfy <req>;`` without ``by`` uses the enclosing usage."""
        from sysmlpy.plantuml import as_relationship_matrix_view

        model = sysmlpy.loads("""
        package P {
            requirement MaxMass;
            part myCar {
                satisfy MaxMass;
            }
        }
        """)
        md = as_relationship_matrix_view(model, output_format="markdown")

        assert "\u2713" in _matrix_cell(md, "myCar", "MaxMass")

    def test_as_relationship_matrix_view_shows_verify(self):
        """``verify <req>;`` in a verification case lands as a V cell."""
        from sysmlpy.plantuml import as_relationship_matrix_view

        model = sysmlpy.loads("""
        package P {
            requirement crashWorthiness;
            verification def CrashTest {
                objective obj1 { verify crashWorthiness; }
            }
        }
        """)
        md = as_relationship_matrix_view(model, output_format="markdown")

        assert "| CrashTest " in md
        assert "V" in _matrix_cell(md, "CrashTest", "crashWorthiness")

    def test_as_relationship_matrix_view_verify_qualified_ref(self):
        """Qualified ``verify P::req;`` resolves to the last segment."""
        from sysmlpy.plantuml import as_relationship_matrix_view

        model = sysmlpy.loads("""
        package P {
            requirement crashWorthiness;
            verification def CrashTest;
            verification crashTest1 : CrashTest {
                objective obj2 { verify P::crashWorthiness; }
            }
        }
        """)
        md = as_relationship_matrix_view(model, output_format="markdown")

        assert "V" in _matrix_cell(md, "crashTest1", "crashWorthiness")

    def test_as_relationship_matrix_view_shows_connection(self):
        """``connect a to b;`` lands as an N cell between the parts."""
        from sysmlpy.plantuml import as_relationship_matrix_view

        model = sysmlpy.loads("""
        package P {
            part eng {
                port p1;
            }
            part ecu {
                port p2;
            }
            connection c1 connect eng.p1 to ecu.p2;
        }
        """)
        md = as_relationship_matrix_view(model, output_format="markdown")

        assert "N" in _matrix_cell(md, "eng", "ecu")

    def test_as_relationship_matrix_view_row_type_filter(self):
        """Row type filter limits row elements."""
        from sysmlpy.plantuml import as_relationship_matrix_view

        model = sysmlpy.loads("""
        package P {
            part def Engine;
            action def Start;
        }
        """)
        md = as_relationship_matrix_view(model, row_type="part", output_format="markdown")

        assert "Engine" in md
        assert "Start" not in md

    def test_as_relationship_matrix_view_shows_containment(self):
        """Relationship Matrix shows composite containment."""
        from sysmlpy.plantuml import as_relationship_matrix_view

        model = sysmlpy.loads("""
        package P {
            part def Engine {
                attribute power;
            }
        }
        """)
        md = as_relationship_matrix_view(model, output_format="markdown")

        # Engine contains power (composite = C)
        assert "C" in md

    def test_as_relationship_matrix_view_with_focus(self):
        """Relationship Matrix with focus works."""
        from sysmlpy.plantuml import as_relationship_matrix_view

        model = sysmlpy.loads("""
        package P {
            part def Engine {
                attribute power;
            }
        }
        """)
        engine = model.find('Engine')[0]
        md = as_relationship_matrix_view(model, focus=engine, output_format="markdown")

        assert "Engine" in md
        assert "power" in md
        assert "Wheel" not in md

class TestSequenceView:
    """Tests for as_sequence_view."""

    def test_as_sequence_view_basic(self):
        """Sequence View produces basic PlantUML output."""
        from sysmlpy.plantuml import as_sequence_view

        model = sysmlpy.loads("""
        package P {
            part def Engine;
            part def Wheel;
        }
        """)
        puml = as_sequence_view(model)

        assert "@startuml" in puml
        assert "@enduml" in puml
        assert "Sequence View" in puml
        assert "participant" in puml

    def test_as_sequence_view_title_with_focus(self):
        """Sequence View title includes focus name."""
        from sysmlpy.plantuml import as_sequence_view

        model = sysmlpy.loads("""
        package P { action def MyAction; }
        """)
        focus = model.find('MyAction')[0]
        puml = as_sequence_view(model, focus=focus)

        assert "sv [action def] MyAction [Sequence View]" in puml

    def test_as_sequence_view_custom_style(self):
        """Sequence View accepts custom style."""
        from sysmlpy.plantuml import as_sequence_view

        model = sysmlpy.loads("""
        package P { part def A; part def B; }
        """)
        custom = ["skinparam monochrome false"]
        puml = as_sequence_view(model, custom_style=custom)

        assert "skinparam monochrome false" in puml


class TestCaseView:
    """Tests for as_case_view."""

    def test_as_case_view_basic(self):
        """Case View produces basic PlantUML output."""
        from sysmlpy.plantuml import as_case_view

        model = sysmlpy.loads("""
        package P {
            part def Driver;
            action def StartEngine;
        }
        """)
        puml = as_case_view(model)

        assert "@startuml" in puml
        assert "@enduml" in puml
        assert "Case View" in puml

    def test_as_case_view_title_with_focus(self):
        """Case View title includes focus name."""
        from sysmlpy.plantuml import as_case_view

        model = sysmlpy.loads("""
        package P { action def MyCase; }
        """)
        focus = model.find('MyCase')[0]
        puml = as_case_view(model, focus=focus)

        assert "gv [action def] MyCase [Case View]" in puml

    def test_as_case_view_custom_style(self):
        """Case View accepts custom style."""
        from sysmlpy.plantuml import as_case_view

        model = sysmlpy.loads("""
        package P { part def Ext; action def DoSomething; }
        """)
        custom = ["skinparam monochrome false"]
        puml = as_case_view(model, custom_style=custom)

        assert "skinparam monochrome false" in puml


class TestBrowserView:
    """Tests for as_browser_view."""

    def test_as_browser_view_basic(self):
        """Browser View produces basic PlantUML WBS output."""
        from sysmlpy.plantuml import as_browser_view

        model = sysmlpy.loads("""
        package P {
            part def Wheel;
            part def Vehicle {
                part frontLeft : Wheel;
            }
        }
        """)
        puml = as_browser_view(model)

        assert "@startwbs" in puml
        assert "@endwbs" in puml
        assert "Browser View" in puml
        assert "«package»" in puml or "<<package>>" in puml
        assert "Wheel" in puml
        assert "Vehicle" in puml
        assert "frontLeft" in puml

    def test_as_browser_view_hierarchy(self):
        """Browser View preserves tree structure."""
        from sysmlpy.plantuml import as_browser_view

        model = sysmlpy.loads("""
        package Outer {
            package Inner {
                part def Widget;
            }
        }
        """)
        puml = as_browser_view(model)

        # Check hierarchy markers — deeper nesting = more asterisks
        lines = [l for l in puml.splitlines() if l.strip().startswith(('*', ' ', 'skinparam', '@', 'title'))]
        # Find the WBS items (asterisk lines)
        wbs_lines = [l for l in lines if l.startswith('*')]
        assert len(wbs_lines) >= 3  # root + Outer + Inner + Widget

        # Outer and Inner should both be present
        assert "Outer" in puml
        assert "Inner" in puml
        assert "Widget" in puml

    def test_as_browser_view_focus(self):
        """Browser View with focus shows only focused element subtree."""
        from sysmlpy.plantuml import as_browser_view

        model = sysmlpy.loads("""
        package P {
            part def FocusPart;
            part def OtherPart;
        }
        """)
        focus = model.find('FocusPart')[0]
        puml = as_browser_view(model, focus=focus)

        assert "FocusPart" in puml
        assert "OtherPart" not in puml

    def test_as_browser_view_style_color(self):
        """Browser View supports color style."""
        from sysmlpy.plantuml import as_browser_view

        model = sysmlpy.loads("""
        package P { part def A; }
        """)
        puml = as_browser_view(model, style="color")

        assert "@startwbs" in puml
        # Color mode should not have monochrome
        assert "monochrome true" not in puml

    def test_as_browser_view_custom_style(self):
        """Browser View accepts custom style."""
        from sysmlpy.plantuml import as_browser_view

        model = sysmlpy.loads("""
        package P { part def A; }
        """)
        custom = ["skinparam BackgroundColor #FFFF00"]
        puml = as_browser_view(model, custom_style=custom)

        assert "skinparam BackgroundColor #FFFF00" in puml

    def test_as_browser_view_empty_model(self):
        """Browser View handles minimal model gracefully."""
        from sysmlpy.plantuml import as_browser_view

        model = sysmlpy.loads("package Empty {}")
        puml = as_browser_view(model)

        assert "@startwbs" in puml
        assert "@endwbs" in puml
        assert "Empty" in puml

    def test_as_browser_view_with_elements(self):
        """Browser View with specific elements list."""
        from sysmlpy.plantuml import as_browser_view

        model = sysmlpy.loads("""
        package P {
            part def A;
            part def B;
        }
        """)
        a = model.find('A')[0]
        b = model.find('B')[0]
        puml = as_browser_view(model, elements=[a, b])

        assert "A" in puml
        assert "B" in puml
        assert "bv [part def] A [Browser View]" in puml


class TestOfficialNotationV067:
    """Official SysML v2 notation fidelity (v0.67.0 — Goal 6).

    Ground truth: org.omg.sysml.plantuml (SysML2PlantUMLStyle) and the
    OMG "Intro to the SysML v2 Language — Graphical Notation" figures.
    """

    MODEL = """
    package V {
        part def Engine { attribute power : Real; }
        part def Drivetrain { attribute ratio : Real; }
        part engine: Engine;
        part drivetrain: Drivetrain;
        connection clutch connect engine to drivetrain;
    }
    """

    STATE_MODEL = """
    package P {
        state def SM {
            state Idle;
            state Running {
                state Spinning;
                state Stopped;
            }
            transition t1 first Idle then Running;
            transition Running then Idle;
            transition Running then Stopped;
        }
    }
    """

    def test_arrow_styles_match_official(self):
        """Edge encodings match the official reference implementation."""
        from sysmlpy.plantuml import ARROW_STYLES
        assert ARROW_STYLES["typing"] == "--:|>"
        assert ARROW_STYLES["specialization"] == "--|>"
        assert ARROW_STYLES["redefinition"] == "--||>"
        assert ARROW_STYLES["connector"] == "-[thickness=3]-"
        assert ARROW_STYLES["binding"] == "-[thickness=5]-"
        assert ARROW_STYLES["allocation"] == "-[thickness=5,dotted]->"
        assert ARROW_STYLES["send_action"] == "..>>"
        assert ARROW_STYLES["accept_action"] == "<<.."
        assert ARROW_STYLES["variant"] == "+---"
        assert ARROW_STYLES["objective"] == "-->>"
        assert ARROW_STYLES["metadata"] == "..@"
        assert ARROW_STYLES["succession_flow"] == "..>"

    def test_extract_connections(self):
        """Connector endpoints survive parsing (was a parse stub)."""
        from sysmlpy.plantuml import _extract_connections
        model = sysmlpy.loads(self.MODEL)
        conns = _extract_connections(model)
        assert conns == [(['engine'], ['drivetrain'], 'clutch')]

    def test_gv_connection_edges(self):
        """General View renders connections as thick plain lines."""
        model = sysmlpy.loads(self.MODEL)
        puml = sysmlpy.as_general_view(model, auto_include_connections=True)
        assert "-[thickness=3]-" in puml
        assert ": clutch" in puml

    def test_gv_connections_off_by_default(self):
        """Connection edges are opt-in for backwards compatibility."""
        model = sysmlpy.loads(self.MODEL)
        puml = sysmlpy.as_general_view(model)
        assert "thickness=3]- E" not in puml.replace(
            "Connection: -[thickness=3]-", "")

    def test_gv_legend_updated(self):
        """Legend reflects official edge encodings (opt-in since v0.68.0)."""
        model = sysmlpy.loads(self.MODEL)
        puml = sysmlpy.as_general_view(model, include_legend=True)
        assert "Binding (==): -[thickness=5]-" in puml
        assert "Connection: -[thickness=3]-" in puml
        assert "Accept Action: <<.." in puml
        assert "Variant: +---" in puml
        # old encodings are gone
        assert "thickness=4" not in puml
        assert "thickness=2" not in puml

    def test_stv_nested_states(self):
        """Composite states render as nested state blocks (official)."""
        puml = sysmlpy.as_state_transition_view(
            sysmlpy.loads(self.STATE_MODEL))
        assert 'state "SM" as' in puml
        assert 'state "Running" as' in puml
        # nesting braces present: Running contains Spinning/Stopped
        assert 'state "Spinning" as' in puml
        assert '}' in puml

    def test_stv_containment_not_fake_transitions(self):
        """Hierarchy is nesting, not transition arrows (v0.67.0)."""
        puml = sysmlpy.as_state_transition_view(
            sysmlpy.loads(self.STATE_MODEL))
        # the composite edges must not appear as transition arrows
        lines = puml.splitlines()
        # transitions: Idle->Running (t1), Running->Idle, Running->Stopped
        trans_lines = [l for l in lines if l.strip().startswith("E")
                       and "-->" in l and "[*]" not in l]
        # exactly 3 transitions, no part->state containment arrows
        assert len(trans_lines) == 3

    def test_stv_initial_and_final_markers(self):
        puml = sysmlpy.as_state_transition_view(
            sysmlpy.loads(self.STATE_MODEL))
        assert "[*] -->" in puml          # initial marker
        assert "--> [*]" in puml          # final marker (Stopped)

    def test_stv_legend_updated(self):
        puml = sysmlpy.as_state_transition_view(
            sysmlpy.loads(self.STATE_MODEL), include_legend=True)
        assert "Composite states: nested state blocks" in puml
        assert "Containment: simple arrow" not in puml