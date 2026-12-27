"""#278: a secondary failure during diagnostic recovery must not escape."""

import sysmlpy as sp

SOURCE = """
package P {
    part def Node {
        ref part peers : Node [BOUND];
        assert constraint same { this == Node::peers }
        assert constraint later { true }
    }
}
"""

# The reproducer from the issue body, verbatim.
REPORTED = """
package P {
    part def Node {
        ref part peers : Node [*];
        assert constraint same { this == Node::peers }
        assert constraint later { true }
    }
}
"""

VOCABULARY = {
    "MISSING_INPUT",
    "UNSUPPORTED_EVALUATION",
    "EVALUATION_ERROR",
    "NO_RESULT_EXPRESSION",
    "UNCLASSIFIED",
}


def _results(bound):
    model = sp.loads(SOURCE.replace("BOUND", bound))
    return {
        r.qualified_name.split("::")[-1]: r
        for r in sp.check_constraints(model).results
    }


def test_recovery_failure_does_not_lose_the_report():
    for bound in ("*", "2..3"):
        results = _results(bound)
        assert results["same"].value is None, bound
        assert results["later"].value is True, bound


def test_reported_model_keeps_both_results():
    """(a) The exact model from the issue yields a full result set:
    the offending constraint is errored, its sibling still ran."""
    report = sp.check_constraints(sp.loads(REPORTED))
    results = {
        r.qualified_name.split("::")[-1]: r for r in report.results
    }
    assert sorted(results) == ["later", "same"]
    assert results["same"].errored is True
    assert results["same"].value is None
    assert results["same"].reason == "EVALUATION_ERROR"
    assert "structure" in results["same"].error
    assert results["later"].value is True
    assert results["later"].reason is None
    assert results["later"].errored is False


def test_no_exception_escapes_and_codes_stay_in_vocabulary():
    """(b) The report is never lost: every constraint yields a result
    with a stable code, for every multiplicative bound tried."""
    for bound in ("*", "2..3", "1"):
        model = sp.loads(SOURCE.replace("BOUND", bound))
        report = sp.check_constraints(model)
        assert len(report.results) == 2, bound
        for result in report.results:
            if result.errored:
                assert result.reason in VOCABULARY, bound
            assert result.passed or result.failed or result.errored, bound


def test_foreign_exception_during_recovery_is_unclassified(monkeypatch):
    """(c) A non-sysmlpy exception still maps to the generic code, and
    the recovery path around it stays total."""
    def boom(self, expr):
        raise ValueError("simulated external failure")

    monkeypatch.setattr(sp.evaluator._Evaluator, "evaluate", boom)
    report = sp.check_constraints(sp.loads(REPORTED))
    assert len(report.results) == 2
    for result in report.results:
        assert result.value is None
        assert result.reason == sp.ConstraintResult.UNCLASSIFIED
        assert "ValueError" in result.error
