# Temporal model: occurrence extents, clocks, and the temporal kernel
# functions (#287 ``Clocks::TimeOf``, #295 ``OccurrenceFunctions::isDuring``).
#
# Every question here is undecidable from the model text, so the contract
# has two halves: with a bound ``Timeline`` the predicates answer from the
# recorded facts, and without one they report a missing input (never a
# false verdict).  The negative controls at the bottom pin the second half.

import json

import pytest

import sysmlpy as sp
from sysmlpy import (
    Clock,
    Extent,
    Instant,
    MissingTemporalContext,
    TemporalError,
    Timeline,
    check_constraints,
    collect_values,
    evaluate_expression,
)

SRC = """package Mission {
  part def Vehicle;
  part rover : Vehicle;
  part scan : Vehicle;

  constraint roverRunning {
    doc /* the rover runs for the whole scan */
    isDuring(Mission::scan, Mission::rover)
  }
  constraint wrongWay {
    isDuring(Mission::rover, Mission::scan)
  }
  constraint scanStarted {
    TimeOf(Mission::scan) > 0.0
  }
  constraint noClockBound {
    DurationOf(Mission::scan) > 1.0
  }
}"""


def _model():
    return sp.loads(SRC)


def _reasons(model, timeline=None):
    report = check_constraints(model, timeline=timeline)
    return {r.qualified_name: r for r in report.results}


def _timeline():
    tl = Timeline()
    tl.set_occurrence("Mission::rover", 50.0, 500.0)
    tl.set_occurrence("Mission::scan", 100.0, 160.0)
    return tl


# -- clocks and instants ------------------------------------------------


def test_clock_reads_numbers_and_rejects_others():
    clock = Clock("mission", "s")
    assert clock.instant(3).value == 3.0
    assert clock.instant(3.5).clock == clock
    with pytest.raises(TemporalError):
        clock.instant("noon")


def test_instant_arithmetic_keeps_the_clock():
    left = Instant(10.0, Clock("mission", "s"))
    right = Instant(4.0, Clock("mission", "s"))
    assert (left - right) == 6.0
    assert (left + 5.0).value == 15.0
    assert left > right and right < left


def test_instant_across_clocks_without_conversion_is_missing_context():
    with pytest.raises(MissingTemporalContext):
        Instant(1.0, Clock("a", "s")) - Instant(0.0, Clock("b", "s"))


# -- extents ------------------------------------------------------------


def test_extent_reports_ongoing_and_duration():
    extent = Extent(Instant(10.0), Instant(14.0))
    assert not extent.ongoing
    assert extent.duration == 4.0
    running = Extent(Instant(10.0))
    assert running.ongoing
    assert running.duration is None


def test_extent_rejects_end_before_start():
    with pytest.raises(TemporalError):
        Extent(Instant(10.0), Instant(9.0))


# -- timeline bookkeeping ----------------------------------------------


def test_timeline_records_ends_and_forgets_occurrences():
    tl = Timeline()
    tl.set_occurrence("P::a", 1.0)
    assert tl.extent("P::a").ongoing
    tl.end_occurrence("P::a", 5.0)
    assert tl.extent("P::a").duration == 4.0
    tl.remove_occurrence("P::a")
    assert "P::a" not in tl and len(tl) == 0


def test_timeline_end_before_start_is_rejected():
    tl = Timeline()
    tl.set_occurrence("P::a", 5.0)
    with pytest.raises(TemporalError):
        tl.end_occurrence("P::a", 1.0)


def test_timeline_resolves_a_unique_suffix():
    tl = Timeline()
    tl.set_occurrence("Mission::Vehicle::scan", 10.0, 20.0)
    assert "scan" in tl
    assert tl.time_of("scan").value == 10.0


def test_timeline_unknown_occurrence_is_missing_context():
    tl = Timeline()
    with pytest.raises(MissingTemporalContext):
        tl.time_of("Mission::nothing")
    with pytest.raises(MissingTemporalContext):
        tl.is_during("Mission::nothing", "Mission::nothing")


def test_timeline_round_trips_through_json(tmp_path):
    tl = _timeline()
    path = tmp_path / "timeline.json"
    tl.save(path)
    rebuilt = Timeline.load(path)
    assert rebuilt.names() == tl.names()
    assert rebuilt.extent("Mission::scan").duration == 60.0
    assert (
        json.loads(path.read_text())["occurrences"]["Mission::scan"]["start"] == 100.0
    )


def test_timeline_dict_form_is_json_safe():
    tl = _timeline()
    assert Timeline.from_dict(tl.to_dict()).names() == tl.names()


# -- isDuring -----------------------------------------------------------


def test_is_during_true_for_contained_extent():
    assert _timeline().is_during("Mission::scan", "Mission::rover") is True


def test_is_during_false_for_disjoint_extent():
    assert _timeline().is_during("Mission::rover", "Mission::scan") is False


def test_is_during_counts_touching_boundaries_as_contained():
    tl = Timeline()
    tl.set_occurrence("P::outer", 10.0, 20.0)
    tl.set_occurrence("P::inner", 10.0, 20.0)
    assert tl.is_during("P::inner", "P::outer") is True


def test_is_during_against_an_open_outer_extent():
    tl = Timeline()
    tl.set_occurrence("P::outer", 10.0)
    tl.set_occurrence("P::inner", 12.0, 14.0)
    assert tl.is_during("P::inner", "P::outer") is True


def test_is_during_of_a_running_inner_extent_is_undecidable():
    tl = Timeline()
    tl.set_occurrence("P::outer", 10.0, 20.0)
    tl.set_occurrence("P::inner", 12.0)
    with pytest.raises(MissingTemporalContext):
        tl.is_during("P::inner", "P::outer")


def test_duration_of_a_running_occurrence_is_undecidable():
    tl = Timeline()
    tl.set_occurrence("P::inner", 12.0)
    with pytest.raises(MissingTemporalContext):
        tl.duration_of("P::inner")


# -- evaluator integration ---------------------------------------------


def test_time_of_returns_the_start_instant():
    value = evaluate_expression(
        "TimeOf(Mission::scan)", model=_model(), timeline=_timeline()
    )
    assert isinstance(value, Instant)
    assert value.value == 100.0


def test_time_of_without_timeline_is_missing_input_not_error():
    report = _reasons(_model())
    assert report["Mission::roverRunning"].reason is not None
    assert report["Mission::roverRunning"].reason == sp.ConstraintResult.MISSING_INPUT


def test_is_during_answers_from_the_bound_timeline():
    report = _reasons(_model(), _timeline())
    assert report["Mission::roverRunning"].value is True
    assert report["Mission::wrongWay"].value is False
    assert report["Mission::scanStarted"].value is True
    assert report["Mission::noClockBound"].value is True


def test_unqualified_temporal_call_resolves_too():
    value = evaluate_expression(
        "isDuring(Mission::scan, Mission::rover)", model=_model(), timeline=_timeline()
    )
    assert value is True


def test_duration_of_feeds_arithmetic():
    value = evaluate_expression(
        "DurationOf(Mission::scan) / 2.0", model=_model(), timeline=_timeline()
    )
    assert value == 30.0


def test_model_calc_of_the_same_name_wins_over_the_kernel():
    src = """package Demo {
      calc def TimeOf {
        in x : Real;
        return r : Real = 7.0;
      }
      attribute y = TimeOf(1.0);
    }"""
    values = collect_values(sp.loads(src))
    assert values["Demo::y"] == 7.0


def test_declared_occurrence_without_a_recorded_extent_is_missing_input():
    report = check_constraints(
        sp.loads("""package Demo {
          part def P;
          part a : P;
          part b : P;
          constraint c { isDuring(Demo::a, Demo::b) }
        }"""),
        timeline=Timeline(),
    )
    assert report.results[0].reason == sp.ConstraintResult.MISSING_INPUT
    assert "Demo::a" in report.results[0].error


def test_undeclared_occurrence_is_never_a_false_verdict():
    report = check_constraints(
        sp.loads("""package Demo {
          part def P;
          part a : P;
          constraint c { isDuring(Demo::a, Demo::ghost) }
        }"""),
        timeline=Timeline(),
    )
    result = report.results[0]
    assert result.value is None
    assert "ghost" in result.error


def test_temporal_verdict_is_absent_without_a_timeline():
    report = check_constraints(_model())
    for result in report.results:
        assert result.value is None
        assert result.reason == sp.ConstraintResult.MISSING_INPUT


# -- the clock argument (``Clocks::TimeOf`` / ``Time::DurationOf``) -----

CLOCKED = """package Mission {
  part def Vehicle;
  part scan : Vehicle;
  part millis;
  part seconds;

  constraint lasted {
    DurationOf(Mission::scan, Mission::seconds) > 1.0
  }
  constraint startedAt {
    TimeOf(Mission::scan, Mission::seconds) > 0.0
  }
}"""


def _clocks():
    """The scan runs 1000..5000 ms; two clocks, one with a conversion."""
    tl = Timeline(clock=Clock("millis", "ms"))
    tl.add_clock("seconds", "s")
    tl.add_conversion("millis", "seconds", lambda value: value / 1000.0)
    tl.set_occurrence("Mission::scan", 1000.0, 5000.0)
    return tl


def test_duration_of_converts_onto_the_named_clock():
    # Both ends are converted, so a scale change cannot leave a start
    # reading in milliseconds subtracting from an end reading in seconds.
    assert _clocks().duration_of("Mission::scan") == 4000.0
    assert _clocks().duration_of("Mission::scan", clock="seconds") == 4.0
    assert _clocks().duration_of("Mission::scan", clock=Clock("seconds", "s")) == 4.0


def test_time_of_converts_onto_the_named_clock():
    assert _clocks().time_of("Mission::scan").value == 1000.0
    assert _clocks().time_of("Mission::scan", clock="seconds").value == 1.0


def test_unconvertible_clock_arguments_are_missing_context():
    tl = _clocks()
    tl.add_clock("weeks", "wk")
    with pytest.raises(MissingTemporalContext) as failure:
        tl.duration_of("Mission::scan", clock="weeks")
    assert "no conversion" in str(failure.value)
    with pytest.raises(MissingTemporalContext) as failure:
        tl.time_of("Mission::scan", clock="julian")
    assert "unknown clock" in str(failure.value)


def test_a_clock_argument_resolves_by_its_trailing_name():
    tl = _clocks()
    assert tl.clock_named("Clocks::millis").unit == "ms"
    assert tl.clock_named("Mission::seconds").unit == "s"
    with pytest.raises(MissingTemporalContext) as failure:
        tl.clock_named(object())
    assert "a clock must be a name or a Clock" in str(failure.value)


def test_evaluator_forwards_the_clock_argument():
    report = check_constraints(sp.loads(CLOCKED), timeline=_clocks())
    results = {r.qualified_name: r for r in report.results}
    assert results["Mission::lasted"].value is True
    assert results["Mission::startedAt"].value is True
    assert (
        evaluate_expression(
            "DurationOf(Mission::scan, Mission::seconds)",
            model=sp.loads(CLOCKED),
            timeline=_clocks(),
        )
        == 4.0
    )


def test_evaluator_clock_argument_without_conversion_is_missing_input():
    tl = _clocks()
    tl.add_clock("weeks", "wk")
    report = check_constraints(
        sp.loads("""package Mission {
          part def Vehicle;
          part scan : Vehicle;
          part weeks;
          constraint lasted { DurationOf(Mission::scan, Mission::weeks) > 1.0 }
        }"""),
        timeline=tl,
    )
    assert report.results[0].reason == sp.ConstraintResult.MISSING_INPUT
    assert "weeks" in report.results[0].error


def test_the_documented_examples_still_run():
    """The temporal pages are executable: this fails when a page drifts."""
    import subprocess
    import sys
    from pathlib import Path

    script = (
        Path(__file__).resolve().parent.parent / "scripts" / "check_temporal_docs.py"
    )
    done = subprocess.run(
        [sys.executable, str(script)], capture_output=True, text=True, timeout=180
    )
    assert done.returncode == 0, done.stdout + done.stderr
    assert "every block behaved as documented" in done.stdout
    # reference, tutorial and how-to guides: all three carry runnable blocks
    assert "(3 pages, " in done.stdout, done.stdout


def test_a_saved_timeline_refuses_to_lose_its_conversions():
    import json
    from sysmlpy import TemporalError

    clocked = _clocks()
    data = clocked.to_dict()
    assert data["conversions"] == [["millis", "seconds"]]

    with pytest.raises(TemporalError) as refused:
        Timeline.from_dict(data)
    assert "millis->seconds" in str(refused.value)

    with pytest.raises(TemporalError):
        Timeline.from_dict(data, conversions={("seconds", "millis"): float})

    again = Timeline.from_dict(
        data, conversions={("millis", "seconds"): lambda v: v / 1000.0}
    )
    assert again.duration_of("Mission::scan", clock="seconds") == 4.0
    assert json.loads(json.dumps(data)) == data


def test_an_ambiguous_short_name_is_reported_as_ambiguous():
    from sysmlpy import MissingTemporalContext

    tl = Timeline()
    tl.set_occurrence("A::scan", 0.0, 10.0)
    tl.set_occurrence("B::scan", 0.0, 10.0)
    with pytest.raises(MissingTemporalContext) as ambiguous:
        tl.time_of("scan")
    assert "more than one" in str(ambiguous.value)
    assert "A::scan" in str(ambiguous.value) and "B::scan" in str(ambiguous.value)
    assert tl.time_of("A::scan").value == 0.0
    # an unknown name is a different message: not the same defect
    with pytest.raises(MissingTemporalContext) as unknown:
        tl.time_of("scan2")
    assert "no temporal facts" in str(unknown.value)
