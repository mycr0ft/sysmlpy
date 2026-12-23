#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""State-machine simulation tests (Cameo-style MVP, sysmlpy.sim).

Covers: machine extraction (states/initial/transitions incl. shorthand
guards and effects), guarded firing against evaluated model values,
run-to-completion, effect logging + executing assignment effects
(``do x := 5`` flows through ``set_value``), history pseudostates
(shallow and deep), TUI drive, and value overrides.
"""

import pytest

# The whole sim stack extracts machines through boxes_view, which needs
# the private diagramboxes package (pip install -e ~/boxes). Skip the
# module when it is absent — same convention as boxes_view_test.py.
pytest.importorskip("diagramboxes")
# sysmlpy.sim imports the `transitions` package (the `sim` extra) —
# skip the module when it is absent too; a bare import error aborted
# the whole collection whenever only boxes was installed.
pytest.importorskip("transitions")

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import sysmlpy
from sysmlpy.sim import (
    SimulationError,
    StateSimulator,
    build_state_machine,
    run_tui,
)

CRUISE = """
package Sim {
    attribute speed : ScalarValues::Real := 30;
    attribute key : ScalarValues::Boolean := true;

    action def logState;
    action def hold;

    state def Cruise {
        entry; then off;
        state off;
        state engaged;
        state holding;
        state slowing;
        transition engage first off accept Engage when key do logState then engaged;
        transition hold first engaged accept SpeedOK do hold then holding;
        transition slow first holding accept Decel when speed > 40 do logState then slowing;
        transition resume first slowing accept SpeedOK then holding;
        transition stop first holding accept Off when speed <= 5 then off;
        transition cancel first engaged accept Cancel then off;
    }
}
"""


def _sim(text=CRUISE, **kwargs):
    return StateSimulator(sysmlpy.loads(text), **kwargs)


class TestExtraction:
    def test_flat_machine_states_and_initial(self):
        md = build_state_machine(sysmlpy.loads(CRUISE))
        assert md.name == "Cruise"
        assert md.initial == "off"
        assert md.states == ["off", "engaged", "holding", "slowing"]
        assert md.notes == []

    def test_triggers_guards_effects_resolved(self):
        md = build_state_machine(sysmlpy.loads(CRUISE))
        by_name = {t.name: t for t in md.transitions}
        assert by_name["engage"].trigger == "Engage"
        assert by_name["engage"].guard == "key"
        assert by_name["slow"].guard == "speed > 40"
        assert by_name["resume"].trigger == "SpeedOK"
        assert by_name["resume"].guard is None
        # effects resolve from parsed models (``do <ref>`` rides the
        # visitor's EffectBehaviorMember.ownedRelatedElement)
        assert by_name["engage"].effect == "logState"
        assert by_name["hold"].effect == "hold"
        assert by_name["slow"].effect == "logState"
        assert by_name["resume"].effect is None
        assert by_name["stop"].effect is None
        assert by_name["cancel"].effect is None

    def test_completion_transition_has_no_trigger(self):
        model = sysmlpy.loads("""
        package M {
            state def Machine {
                entry; then a;
                state a;
                state b;
                transition done first a then b;
                transition reset first b accept Kick then a;
            }
        }
        """)
        md = build_state_machine(model)
        triggers = {t.name: t.trigger for t in md.transitions}
        assert triggers["reset"] == "Kick"
        assert triggers["done"] is None

    def test_unknown_focus_raises(self):
        with pytest.raises(SimulationError,
                           match="(?i)no state machine named"):
            build_state_machine(sysmlpy.loads(CRUISE), focus="Nope")

    def test_no_machine_raises(self):
        with pytest.raises(SimulationError, match="contains no state"):
            build_state_machine(sysmlpy.loads("package P { part def Q; }"))

    def test_parallel_machine_simulates(self):
        # v0.89.0: the textual ``parallel`` keyword parses
        # (``state def M parallel { ... }``) and the machine simulates
        # as co-active top-level regions.
        model = sysmlpy.loads("""
            package P {
                state def M parallel {
                    state r1 { state a; state b; transition t1 first a accept Go1 then b; }
                    state r2 { state x; state y; transition t2 first x accept Go2 then y; }
                }
            }
            """)
        sim = StateSimulator(model)
        assert sim.state == ("r1.a", "r2.x")
        assert sim.send("Go2") is True
        assert sim.state == ("r1.a", "r2.y")
        assert sim.send("Go1") is True
        assert sim.state == ("r1.b", "r2.y")


class TestFiring:
    def test_initial_state_from_entry_transition(self):
        assert _sim().state == "off"

    def test_send_fires_when_guard_true(self):
        sim = _sim()
        assert sim.send("Engage") is True  # key := true in the model
        assert sim.state == "engaged"

    def test_send_blocked_when_guard_false(self):
        sim = _sim()
        sim.set_value("key", False)
        assert sim.send("Engage") is False
        assert sim.state == "off"
        blocked = sim.log[-1]
        assert blocked.fired is False
        assert blocked.guard == "key"
        assert blocked.guard_ok is False

    def test_send_unknown_trigger(self):
        sim = _sim()
        assert sim.send("Nope") is False
        assert sim.state == "off"
        assert "not a trigger from 'off'" in sim.log[-1].note

    def test_trigger_guard_fallthrough(self):
        """Same trigger from one state with different guards: the
        first guard that holds fires (Cameo-style)."""
        sim = _sim("""
        package F {
            attribute speed : ScalarValues::Real := 70;
            state def M {
                entry; then s;
                state s;
                state fast;
                state slow;
                transition down first s accept Decel when speed > 40 then fast;
                transition crawl first s accept Decel when speed <= 40 then slow;
            }
        }
        """)
        assert sim.send("Decel") is True
        assert sim.state == "fast"
        sim.set_value("speed", 10)
        sim.reset()
        assert sim.send("Decel") is True
        assert sim.state == "slow"

    def test_guard_evaluated_against_model_values(self):
        sim = _sim()
        sim.send("Engage")           # key := true
        sim.send("SpeedOK")          # -> holding
        # speed := 30 in the model: Off (speed <= 5) must NOT fire
        assert sim.send("Off") is False
        sim.set_value("speed", 5)
        assert sim.send("Off") is True
        assert sim.state == "off"

    def test_step_prefers_completion_transition(self):
        sim = _sim("""
        package M {
            state def Machine {
                entry; then a;
                state a;
                state b;
                transition auto first a then b;
                transition by_signal first a accept Go then b;
            }
        }
        """)
        assert sim.step() is True
        assert sim.state == "b"

    def test_step_refuses_signal_transition(self):
        # FUTURE.md item 1 reproducer, verbatim: a step in a state that
        # waits for a message used to fire the message transition as
        # though the message had arrived, then cascade.
        sim = _sim("""
        package P {
            attribute def msg_x;
            state def M {
                entry; then waiting;
                state waiting;
                state done;
                transition t first waiting accept msg_x then done;
            }
        }
        """, focus="M")
        assert sim.state == "waiting"
        assert sim.step() is False
        assert sim.state == "waiting"
        assert sim.log[-1].trigger == "msg_x"   # the log names it
        assert "send()" in sim.log[-1].note
        assert sim.send("msg_x") is True
        assert sim.state == "done"

    def test_step_refuses_signal_even_when_guard_holds(self):
        sim = _sim("""
        package P {
            attribute def msg_x;
            attribute speed : Real = 80;
            state def M {
                entry; then waiting;
                state waiting;
                state done;
                transition t first waiting accept msg_x when speed > 5 then done;
            }
        }
        """, focus="M")
        assert sim.step() is False
        assert sim.state == "waiting"
        assert sim.send("msg_x") is True
        assert sim.state == "done"

    def test_step_fires_time_trigger(self):
        sim = _sim("""
        package M {
            state def Machine {
                entry; then idle;
                state idle;
                state op;
                transition go first idle accept after 30 [s] then op;
            }
        }
        """)
        (transition,) = sim.descriptor.transitions
        assert transition.trigger.startswith("after")
        assert transition.trigger != "s"   # not the unit name
        assert sim.step() is True
        assert sim.state == "op"

    def test_send_does_not_fire_completion_transition(self):
        sim = _sim("""
        package M {
            state def Machine {
                entry; then a;
                state a;
                state b;
                transition auto first a then b;
            }
        }
        """)
        assert sim.send("auto") is False
        assert sim.send("Go") is False
        assert sim.state == "a"

    def test_reset_returns_to_initial(self):
        sim = _sim()
        sim.send("Engage")
        assert sim.state == "engaged"
        sim.reset()
        assert sim.state == "off"
        assert sim.log == []


class TestInspection:
    def test_available_lists_trigger_guard_status(self):
        sim = _sim()
        sim.set_value("key", True)
        avail = sim.available()
        triggers = [a[0] for a in avail]
        assert triggers == ["Engage"]
        assert avail[0][1] == "key"
        assert avail[0][2] is True

    def test_available_shows_false_guard(self):
        sim = _sim()
        sim.set_value("key", False)
        assert sim.available()[0][2] is False

    def test_available_includes_completion_transitions(self):
        sim = _sim("""
        package M {
            state def Machine {
                entry; then a;
                state a;
                state b;
                transition auto first a then b;
            }
        }
        """)
        assert sim.available() == [(None, None, None)]

    def test_set_value_changes_guard_results(self):
        sim = _sim()
        sim.send("Engage")
        sim.send("SpeedOK")          # -> holding
        assert sim.available() == [("Decel", "speed > 40", False),
                                   ("Off", "speed <= 5", False)]
        sim.set_value("speed", 70)
        avail = sim.available()
        assert (avail[0][0], avail[0][2]) == ("Decel", True)
        assert (avail[1][0], avail[1][2]) == ("Off", False)


class TestLogging:
    def test_fired_transition_logged(self):
        sim = _sim()
        sim.send("Engage")
        rec = sim.log[-1]
        assert rec.fired is True
        assert rec.from_state == "off"
        assert rec.trigger == "Engage"
        assert rec.guard == "key"
        assert rec.guard_ok is True
        assert rec.to_state == "engaged"

    def test_effect_logged_when_present(self):
        sim = _sim()
        sim.send("Engage")           # do logState
        assert sim.log[-1].effects == ["logState"]

    def test_effect_send_form_surfaces_as_text(self):
        sim = _sim("""
        package M {
            part def logger;
            state def Machine {
                entry; then a;
                state a;
                state b;
                transition go first a accept Go do send Alert to logger then b;
                transition back first b accept Kick then a;
            }
        }
        """)
        md = sim.descriptor
        effects = {t.name: t.effect for t in md.transitions}
        assert effects["go"] == "send Alert to logger"
        sim.send("Go")
        assert sim.log[-1].effects == ["send Alert to logger"]

    def test_effect_assignment_rendered(self):
        sim = _sim("""
        package M {
            attribute x : ScalarValues::Integer := 0;
            state def Machine {
                entry; then a;
                state a;
                state b;
                transition set1 first a accept Set do x := 5 then b;
                transition back first b accept Kick then a;
            }
        }
        """)
        effects = {t.name: t.effect for t in sim.descriptor.transitions}
        assert effects["set1"] == "x := 5"
        sim.send("Set")
        assert sim.log[-1].effects == ["x := 5"]

    def test_no_effect_logged_when_none(self):
        sim = _sim("""
        package M {
            state def Machine {
                entry; then a;
                state a;
                state b;
                transition go first a accept Kick then b;
            }
        }
        """)
        sim.send("Kick")
        assert sim.log[-1].effects == []


class TestCompositeFlattening:
    def test_flat_machine_has_no_implicit_states(self):
        model = sysmlpy.loads("""
        package M {
            state def VehicleStates {
                entry; then off;
                state off;
                transition off_to_starting first off accept StartSignal then starting;
                state starting;
                transition starting_to_on first starting accept OnSignal then on;
                state on;
                transition on_to_off first on accept OffSignal then off;
            }
        }
        """)
        md = build_state_machine(model)
        assert md.states == ["off", "starting", "on"]
        assert all("implicitly" not in n for n in md.notes)

    def test_transition_into_substate_adds_it_flat(self):
        model = sysmlpy.loads("""
        package M {
            state def Machine {
                entry; then a;
                state a;
                state b {
                    state inner;
                }
                transition go first a accept Go then inner;
            }
        }
        """)
        md = build_state_machine(model)
        # bare-name machine-level references resolve to the substate's
        # qualified name (declared anywhere in the machine)
        assert "b.inner" in md.states
        sim = StateSimulator(model)
        assert sim.send("Go") is True
        assert sim.state == "b.inner"


class TestCompositeRegions:
    """Composite states expand flat with qualified names: entering a
    composite lands in its initial substate, its region runs its own
    transitions, and transitions declared on the composite apply from
    every substate (UML composite transitions)."""

    MODEL = """
    package M {
        attribute key : ScalarValues::Boolean := true;
        state def Machine {
            entry; then a;
            state a;
            transition go first a accept Go then b;
            transition stop first b accept Stop then a;

            state b {
                entry; then warmup;
                state warmup;
                state running;
                transition spin first warmup accept Spun then running;
                transition halt first running accept Halt then warmup;
            }
        }
    }
    """

    def test_expansion_and_entry_point(self):
        md = build_state_machine(sysmlpy.loads(self.MODEL))
        assert md.states == ["a", "b.warmup", "b.running"]
        # 'go' targets the composite -> enters its initial substate
        go = next(t for t in md.transitions if t.name == "go")
        assert go.target == "b.warmup"
        # the note fires when the machine's *initial* state is the
        # composite; a retargeting transition stays silent

    def test_region_transitions_run_inside(self):
        sim = StateSimulator(sysmlpy.loads(self.MODEL))
        assert sim.send("Go") is True
        assert sim.state == "b.warmup"        # entry point
        assert sim.send("Spun") is True
        assert sim.state == "b.running"       # region-internal
        assert sim.send("Halt") is True
        assert sim.state == "b.warmup"

    def test_composite_transition_applies_from_any_substate(self):
        sim = StateSimulator(sysmlpy.loads(self.MODEL))
        sim.send("Go")
        assert sim.send("Stop") is True       # from b.warmup
        assert sim.state == "a"
        sim.send("Go")
        assert sim.send("Spun") is True       # now in b.running
        assert sim.send("Stop") is True       # still exits
        assert sim.state == "a"

    def test_nested_composites_qualify(self):
        model = sysmlpy.loads("""
        package M {
            state def Machine {
                entry; then outer;
                state outer {
                    entry; then o1;
                    state o1;
                    transition dive first o1 accept Dive then deep;
                    state deep {
                        entry; then d1;
                        state d1;
                    }
                }
            }
        }
        """)
        sim = StateSimulator(model)
        assert sim.state == "outer.o1"
        assert sim.send("Dive") is True
        assert sim.state == "outer.deep.d1"

    def test_initial_composite_enters_substate(self):
        model = sysmlpy.loads("""
        package M {
            state def Machine {
                entry; then comp;
                state comp {
                    entry; then c1;
                    state c1;
                    state c2;
                    transition flip first c1 accept Flip then c2;
                }
            }
        }
        """)
        md = build_state_machine(model)
        assert md.initial == "comp.c1"
        assert ("entering composite 'comp' at its initial substate "
                "'comp.c1'") in md.notes
        sim = StateSimulator(model)
        assert sim.state == "comp.c1"
        assert sim.send("Flip") is True
        assert sim.state == "comp.c2"

    def test_parallel_region_inside_composite_simulates(self):
        # v0.89.0: a composite declaring ``parallel`` simulates with
        # co-active regions — each region transitions independently,
        # and a transition out of the composite exits all regions.
        model = sysmlpy.loads("""
            package P {
                state def M {
                    entry; then comp;
                    state comp parallel {
                        state r1 { state a; state b;
                            transition t1 first a accept Go1 then b; }
                        state r2 { state x; state y;
                            transition t2 first x accept Go2 then y; }
                    }
                    state done;
                    transition tOut first comp accept Finish then done;
                }
            }
            """)
        sim = StateSimulator(model)
        assert sim.state == ("comp.r1.a", "comp.r2.x")
        assert sim.send("Go2") is True
        assert sim.state == ("comp.r1.a", "comp.r2.y")
        assert sim.send("Go1") is True
        assert sim.state == ("comp.r1.b", "comp.r2.y")
        assert sim.send("Finish") is True
        assert sim.state == "done"


class TestTUI:
    def test_headless_drive_via_input_func(self):
        lines = iter(["set key=true", "Engage", "q"])
        out = []
        result = run_tui(sysmlpy.loads(CRUISE),
                         input_func=lambda _p="": next(lines),
                         output=out.append)
        assert result.state == "engaged"
        joined = "\n".join(o for o in out if isinstance(o, str))
        assert "current: 'engaged'" in joined

    def test_headless_eof_snapshot(self):
        out = []
        sim = run_tui(sysmlpy.loads(CRUISE),
                      input_func=lambda _p="": None,
                      output=out.append)
        assert sim is not None
        assert sim.state == "off"

    def test_run_tui_reports_simulation_error(self):
        out = []
        result = run_tui(sysmlpy.loads("package P { part def Q; }"),
                         input_func=lambda _p="": None,
                         output=out.append)
        assert result is None
        assert any("contains no state" in o for o in out)


class TestValues:
    def test_values_seed_overrides_model_defaults(self):
        sim = _sim(values={"speed": 70})
        sim.send("Engage")
        sim.send("SpeedOK")  # -> holding
        # Off (speed <= 5) still false, but Decel (speed > 40) now true:
        assert sim.send("Decel") is True

    def test_set_value_updates(self):
        sim = _sim()
        sim.set_value("speed", 70)
        assert sim.values["speed"] == 70


class TestParseValue:
    def test_bool_int_float_str(self):
        from sysmlpy.sim import _parse_value

        assert _parse_value("true") is True
        assert _parse_value("false") is False
        assert _parse_value("5") == 5
        assert _parse_value("70.5") == 70.5
        assert _parse_value(" engaged ") == "engaged"


# ---------------------------------------------------------------------------
# v0.81.0 — Batch 2: executing assignment effects + history pseudostates
# ---------------------------------------------------------------------------

ASSIGN = """
package Sim {
    state def M {
        attribute x : ScalarValues::Integer := 0;
        state s1;
        state s2;
        transition go first s1 accept Go do x := 5 then s2;
        transition back first s2 accept Back when x == 5 then s1;
    }
}
"""

COUNTER = """
package Sim {
    state def M {
        attribute n : ScalarValues::Integer := 0;
        state a;
        state b;
        transition inc first a accept Tick do n := n + 1 then b;
        transition ret first b accept Tock then a;
    }
}
"""

BADASSIGN = """
package Sim {
    state def M {
        attribute x : ScalarValues::Integer := 0;
        state a;
        state b;
        transition bad first a accept Go do x := nope + 1 then b;
    }
}
"""

HISTORY = """
package Sim {
    state def M {
        entry; then C;
        state C {
            entry; then C1;
            state C1;
            state C2;
            state h : HistoryUsage;
            transition deeper first C1 accept Deeper then C2;
        }
        state Outside;
        transition leave first C accept Leave then Outside;
        transition back first Outside accept Return then h;
    }
}
"""

HISTORY_BARE = """
package Sim {
    state def M {
        entry; then C;
        state C {
            entry; then C1;
            state C1;
            state C2;
            h;
            transition deeper first C1 accept Deeper then C2;
        }
        state Outside;
        transition leave first C accept Leave then Outside;
        transition back first Outside accept Return then h;
    }
}
"""

DEEP = """
package Sim {
    state def M {
        entry; then C;
        state C {
            entry; then Inner;
            state Inner {
                entry; then Deep1;
                state Deep1;
                state Deep2;
                transition dive first Deep1 accept Dive then Deep2;
            }
            state h : HistoryUsage;
        }
        state Outside;
        transition leave first Deep2 accept Leave then Outside;
        transition back first Outside accept Return then h;
    }
}
"""


class TestAssignmentEffects:
    def test_assignment_applied_to_values(self):
        sim = StateSimulator(sysmlpy.loads(ASSIGN))
        assert sim.send("Go") is True
        assert sim.values["x"] == 5
        assert sim.log[-1].assignments == (("x", 5),)
        assert "x := 5" in sim.log[-1].effects

    def test_later_guard_sees_assigned_value(self):
        sim = StateSimulator(sysmlpy.loads(ASSIGN))
        sim.send("Go")
        # back has guard x == 5 — only passes because the effect ran
        assert sim.send("Back") is True

    def test_expression_assignment_accumulates(self):
        sim = StateSimulator(sysmlpy.loads(COUNTER))
        sim.send("Tick")
        sim.send("Tock")
        sim.send("Tick")
        assert sim.values["n"] == 2
        assert sim.log[-1].assignments == (("n", 2),)

    def test_failed_assignment_not_applied(self):
        sim = StateSimulator(sysmlpy.loads(BADASSIGN))
        assert sim.send("Go") is True  # fires, effect fails
        assert sim.values["x"] == 0
        rec = sim.log[-1]
        assert rec.assignments == ()
        assert any("not evaluated" in e for e in rec.effects)

    def test_non_assignment_effect_unchanged(self):
        sim = _sim()
        sim.send("Engage")
        rec = sim.log[-1]
        assert rec.effects == ["logState"]
        assert rec.assignments == ()

    def test_reset_clears_nothing_but_state(self):
        sim = StateSimulator(sysmlpy.loads(ASSIGN))
        sim.send("Go")
        sim.reset()
        assert sim.values["x"] == 5  # values survive reset; state does not


class TestHistoryPseudostates:
    def test_marker_not_a_state(self):
        md = build_state_machine(sysmlpy.loads(HISTORY))
        assert "C.h" not in md.states
        assert md.history_markers == {"C.h": "C"}
        assert md.region_defaults["C"] == "C.C1"

    def test_history_resumes_last_substate(self):
        sim = StateSimulator(sysmlpy.loads(HISTORY))
        assert sim.state == "C.C1"
        assert sim.send("Deeper") is True   # -> C.C2
        assert sim.send("Leave") is True    # -> Outside
        assert sim.send("Return") is True   # -> C.C2 via history
        assert sim.state == "C.C2"
        assert sim.log[-1].to_state == "C.C2"
        assert "resumed" in sim.log[-1].note

    def test_history_defaults_without_visit(self):
        sim = StateSimulator(sysmlpy.loads(HISTORY))
        # no Deeper fired: C's last active substate stays its initial
        assert sim.send("Leave") is True
        assert sim.send("Return") is True
        assert sim.state == "C.C1"

    def test_bare_h_form_same_semantics(self):
        sim = StateSimulator(sysmlpy.loads(HISTORY_BARE))
        assert sim.send("Deeper") is True
        assert sim.send("Leave") is True
        assert sim.send("Return") is True
        assert sim.state == "C.C2"

    def test_shallow_vs_deep_history(self):
        shallow = StateSimulator(sysmlpy.loads(DEEP))
        shallow.send("Dive")   # -> C.Inner.Deep2
        shallow.send("Leave")  # -> Outside
        assert shallow.send("Return") is True
        assert shallow.state == "C.Inner.Deep1"  # Inner's initial

        deep = StateSimulator(sysmlpy.loads(DEEP), deep_history=True)
        deep.send("Dive")
        deep.send("Leave")
        assert deep.send("Return") is True
        assert deep.state == "C.Inner.Deep2"  # deepest visited

    def test_reset_clears_history(self):
        sim = StateSimulator(sysmlpy.loads(HISTORY))
        sim.send("Deeper")
        sim.send("Leave")
        sim.reset()
        assert sim.state == "C.C1"
        assert sim._history["C"] == "C.C1"

    def test_untyped_state_named_h_is_a_state(self):
        # ``state h;`` (no HistoryUsage typing) is a real state — the
        # name convention applies to bare *references* only
        text = ("package P { state def M { state h; state S; "
                "transition t first h accept R then S; } }")
        md = build_state_machine(sysmlpy.loads(text))
        assert "h" in md.states
        assert md.history_markers == {}

    def test_boxes_collector_reports_pseudostates(self):
        # boxes_view needs the private diagramboxes package: skip when
        # absent, like boxes_view_test.py (same importorskip convention)
        pytest.importorskip("diagramboxes")
        from sysmlpy import boxes_view

        visit = sysmlpy.load_grammar(sysmlpy.loads(HISTORY).dump())
        machines = boxes_view._collect_state_machine(visit)
        comp = [s for s in machines[0]["states"] if isinstance(s, dict)]
        assert comp[0]["pseudostates"] == [{"name": "h", "kind": "history"}]
        assert "h" not in [x.get("name") for x in comp[0]["states"]]


# --- v0.89.0: parallel regions ---


PARALLEL_LIFECYCLE = """
package P {
    state def M {
        entry; then C;
        state C parallel {
            state r1 { state a1; state a2; transition t1 first a1 then a2; }
            state r2 { state b1; state b2; transition t2 first b1 then b2; }
        }
        state done;
        transition tC first C accept Stop then done;
    }
}
"""


class TestParallelRegions:
    """``parallel`` composites: co-active regions (v0.89.0)."""

    def _sim(self):
        return StateSimulator(sysmlpy.loads(PARALLEL_LIFECYCLE))

    def test_both_regions_active_at_entry(self):
        sim = self._sim()
        assert sim.state == ("C.r1.a1", "C.r2.b1")

    def test_regions_run_to_completion_independently(self):
        sim = self._sim()
        # t1 (completion) fires in r1; RTC then fires t2 in r2
        assert sim.step() is True
        assert sim.state == ("C.r1.a2", "C.r2.b2")

    def test_composite_transition_exits_all_regions(self):
        sim = self._sim()
        sim.step()  # both regions RTC to their second states
        assert sim.send("Stop") is True
        assert sim.state == "done"

    def test_descriptor_records_region_names(self):
        md = build_state_machine(sysmlpy.loads(PARALLEL_LIFECYCLE))
        assert md.parallel_regions == {"C": ("C.r1", "C.r2")}

    def test_trigger_dispatched_to_co_region(self):
        model = sysmlpy.loads("""
            package P {
                state def M {
                    entry; then C;
                    state C parallel {
                        state r1 { state a; transition t1 first a accept Go1 then a; }
                        state r2 { state b; transition t2 first b accept Go2 then b; }
                    }
                    state done;
                    transition tOut first C accept Finish then done;
                }
            }
            """)
        sim = StateSimulator(model)
        # Go2 fires in the co-region while pytransitions tracks r1
        assert sim.send("Go2") is True
        assert sim.state == ("C.r1.a", "C.r2.b")
        assert sim.log[-1].from_state == "C.r2.b"
        # Go1 fires in the primary region
        assert sim.send("Go1") is True
        # an unrelated trigger is rejected
        assert sim.send("Nope") is False

    def test_nested_parallel_inside_parallel(self):
        model = sysmlpy.loads("""
            package P {
                state def M {
                    entry; then Outer;
                    state Outer parallel {
                        state r1 { state a; state a2;
                            transition tp first a accept Tick then a2; }
                        state r2 {
                            state Inner parallel {
                                state x;
                                state y;
                                transition tx first x accept Tock then y;
                            }
                        }
                    }
                    state done;
                    transition tOut first Outer accept Finish then done;
                }
            }
            """)
        sim = StateSimulator(model)
        # Outer's regions: r1 (leaf a) and r2 (its nested parallel
        # Inner enters with both x and y co-active; the primary slot
        # tracks x)
        assert sim.state == ("Outer.r1.a", "Outer.r2.Inner.x",
                             "Outer.r2.Inner.y")
        assert sim.send("Tick") is True
        assert sim.state == ("Outer.r1.a2", "Outer.r2.Inner.x",
                             "Outer.r2.Inner.y")
        assert sim.send("Tock") is True
        assert sim.state == ("Outer.r1.a2", "Outer.r2.Inner.y")
        assert sim.send("Finish") is True
        assert sim.state == "done"

    def test_event_fans_out_to_all_regions(self):
        """F6: one event is delivered to every co-active region (UML
        gives each active region its own copy of the signal), not just
        the first region that can handle it (v0.107.0)."""
        model = sysmlpy.loads("""
            package P {
                state def M {
                    entry; then C;
                    state C parallel {
                        state r1 { state a; state a2;
                            transition t1 first a accept Go then a2; }
                        state r2 { state b; state b2;
                            transition t2 first b accept Go then b2; }
                    }
                    state done;
                    transition tOut first C accept Finish then done;
                }
            }
            """)
        sim = StateSimulator(model)
        assert sim.send("Go") is True
        # BOTH regions advanced on the single event
        assert sim.state == ("C.r1.a2", "C.r2.b2")
        fired = [r for r in sim.log if r.fired]
        assert len(fired) == 2
        assert {r.from_state for r in fired} == {"C.r1.a", "C.r2.b"}

    def test_region_guard_false_does_not_block_another_region(self):
        """F6: a guard-false region logs its refusal but the event
        still dispatches to the other region."""
        model = sysmlpy.loads("""
            package P {
                state def M {
                    entry; then C;
                    attribute gate : ScalarValues::Integer := 1;
                    state C parallel {
                        state r1 { state a; state a2;
                            transition t1 first a accept Go when gate > 1 then a2; }
                        state r2 { state b; state b2;
                            transition t2 first b accept Go when gate <= 1 then b2; }
                    }
                    state done;
                    transition tOut first C accept Finish then done;
                }
            }
            """)
        sim = StateSimulator(model)
        assert sim.send("Go") is True
        # r1's guard is false -> logged, r2 still advances
        assert sim.state == ("C.r1.a", "C.r2.b2")
        guard_false = [r for r in sim.log if r.note == "guard false"]
        assert len(guard_false) == 1
        assert guard_false[0].from_state == "C.r1.a"
        fired = [r for r in sim.log if r.fired]
        assert [r.from_state for r in fired] == ["C.r2.b"]

    def test_step_fans_out_elapsed_time_triggers(self):
        """F6: a run-to-completion step dispatches the clock's time
        event to every region whose ``after`` trigger has elapsed."""
        model = sysmlpy.loads("""
            package P {
                state def M {
                    entry; then C;
                    state C parallel {
                        state r1 { state a; state a2;
                            transition t1 first a accept after 5 [ms] then a2; }
                        state r2 { state b; state b2;
                            transition t2 first b accept after 5 [ms] then b2; }
                    }
                    state done;
                    transition tOut first C accept Finish then done;
                }
            }
            """)
        sim = StateSimulator(model)
        assert sim.step() is True
        assert sim.state == ("C.r1.a2", "C.r2.b2")
        fired = [r for r in sim.log if r.fired]
        assert {r.from_state for r in fired} >= {"C.r1.a", "C.r2.b"}
