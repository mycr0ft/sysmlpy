"""Regression tests for the batch-5 load/dump reports (#89, #90, #91, #92).

Each case is a round trip: the construct has to survive ``loads()`` followed by
``dump()``.  The reports all came from Valmor F. de Almeida via GitHub issues.
"""

import sysmlpy


def _round_trip(source: str) -> str:
    return sysmlpy.loads(source).dump()


def test_use_case_definition_keeps_body_members():
    """#89: a ``caseBody`` member such as ``use case leg;`` must survive."""
    out = _round_trip(
        "package P { use case def Trip { use case leg; action plan; } }"
    )
    assert "use case leg;" in out
    assert "action plan;" in out


def test_include_use_case_usage_keeps_keyword():
    """#89: ``include use case visit;`` keeps both the marker and the name."""
    out = _round_trip(
        "package P { use case def Trip { use case leg; include use case visit; } }"
    )
    assert "include use case visit;" in out


def test_include_use_case_reference_form():
    """#89: the reference spelling ``include someRef;`` round trips."""
    out = _round_trip("package P { use case def Trip { include ref1; } }")
    assert "include ref1;" in out
    assert "use case ref1" not in out


def test_plain_use_case_usage_not_marked_include():
    """A plain use case usage must not gain an ``include`` marker."""
    out = _round_trip("package P { use case standalone; }")
    assert "use case standalone;" in out
    assert "include" not in out


def test_state_usage_keeps_multiplicity_before_redefinition():
    """#90: `state mode [0..1] :>> ownedStates;` keeps both parts, in order."""
    out = _round_trip(
        "package P { part def Device { state mode [0..1] :>> ownedStates; } }"
    )
    assert "state mode [0..1] :>> ownedStates;" in out


def test_state_usage_with_exhibit_prefix_unchanged():
    """Control case from #90: the ``exhibit state`` spelling still works."""
    out = _round_trip(
        "package P { part def Device {"
        " exhibit state mode [0..1] :>> exhibitedStates; } }"
    )
    assert "[0..1]" in out
    assert ":>> exhibitedStates" in out


def test_subject_redefinition_kept():
    """#91: ``subject y :>> x;`` inside a specializing requirement definition."""
    out = _round_trip(
        "package P { requirement def A { subject x; }"
        " requirement def B :> A { subject y :>> x; } }"
    )
    assert "subject y :>> x;" in out


def test_requirement_usage_in_action_body():
    """#92: ``requirement r1;`` is a legal ``actionBodyItem``."""
    out = _round_trip("package P { action def A { requirement r1; } }")
    assert "requirement r1;" in out


def test_requirement_usage_in_nested_action_body():
    """#92: the same member inside a nested action usage body."""
    out = _round_trip(
        "package P { action def A { action run { requirement r2; } } }"
    )
    assert "requirement r2;" in out


def test_requirement_usage_in_state_do_action_body():
    """#92: requirements survive inside ``do action`` bodies of state defs."""
    out = _round_trip(
        "package P { state def S { do action run { requirement r3; } } }"
    )
    assert "requirement r3;" in out
