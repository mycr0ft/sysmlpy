"""Issue #317: invocation deduplication must not outlive the grammar tree.

``_check_calc_argument_counts``/``_check_calc_argument_types`` kept
``id(invocation)`` in a set that spanned every body, while each body's
grammar dicts are rebuilt (and discarded) per element, so a later call could
be mistaken for one already reported and silently skipped.  The reported
model has 60 call sites; the count must be 60 on every analysis of the same
parsed model, and two calls inside one body must both be reported.
"""

import sysmlpy as sp

MISSING = "CALC_MISSING_ARGUMENTS"
INCOMPATIBLE = "CALC_INCOMPATIBLE_ARGUMENT"


def _counts(model, code):
    return [
        sum(issue.code == code for issue in sp.analyze(model, style_checks=False))
        for _ in range(10)
    ]


def test_sixty_call_sites_are_always_reported():
    """The report's model: 60 missing-argument diagnostics, every run."""
    calls = "".join(f"attribute v{i} = f(1);" for i in range(60))
    model = sp.loads(
        "package P { calc def f { in a; in b; return r = a; }" + calls + "}"
    )

    assert _counts(model, MISSING) == [60] * 10


def test_many_call_sites_are_always_reported():
    """The same stability at a size that churns through far more grammar
    dicts before the last body is reached."""
    calls = "".join(f"attribute v{i} = f(1);" for i in range(200))
    model = sp.loads(
        "package P { calc def f { in a; in b; return r = a; }" + calls + "}"
    )

    counts = _counts(model, MISSING)

    assert counts == [200] * 10
    assert len(set(counts)) == 1


def test_type_diagnostics_are_always_reported():
    """The type checker deduplicates invocations the same way, so its count
    is equally stable."""
    calls = "".join(f"attribute v{i} = f(true);" for i in range(60))
    model = sp.loads(
        "package P { private import ScalarValues::*;"
        " calc def f { in a : Integer; return r : Integer = a; }" + calls + "}"
    )

    assert _counts(model, INCOMPATIBLE) == [60] * 10


def test_two_calls_in_one_body_are_both_reported():
    """Deduplication inside a live body is preserved: two distinct calls in
    one expression are two diagnostics."""
    model = sp.loads(
        "package P { calc def f { in a; in b; return r = a; }"
        " calc def test { return r = f(1) + f(2); } }"
    )

    issues = [
        issue
        for issue in sp.analyze(model, style_checks=False)
        if issue.code == MISSING
    ]

    assert len(issues) == 2


def test_genuinely_missing_argument_still_fails():
    """The reported diagnostic is not suppressed by the fix."""
    model = sp.loads(
        "package P { calc def f { in a; in b; return r = a; }" " attribute v = f(1); }"
    )

    issues = [
        issue
        for issue in sp.analyze(model, style_checks=False)
        if issue.code == MISSING
    ]

    assert len(issues) == 1
    assert "expects at least 2 argument(s), supplied 1" in issues[0].message
    assert "'b'" in issues[0].message


def test_complete_calls_report_nothing():
    """A call that supplies every required argument stays clean, so the fix
    cannot pass by reporting unconditionally."""
    calls = "".join(f"attribute v{i} = f(1, 2);" for i in range(60))
    model = sp.loads(
        "package P { calc def f { in a; in b; return r = a; }" + calls + "}"
    )

    assert _counts(model, MISSING) == [0] * 10
