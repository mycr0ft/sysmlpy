#!/usr/bin/env python3
"""Regression test for issue #245: structured constraint evaluation reasons.

``check_constraints()`` returned only diagnostic strings for unevaluable
constraints, so programmatic consumers had to parse messages to tell a
missing input from an unsupported construct.  ``ConstraintResult`` now
carries an optional ``reason`` with stable codes:

==========================  =================================================
``MISSING_INPUT``           declared feature with no bound value
``UNSUPPORTED_EVALUATION``  capability outside the supported subset (textual
                            bodies, ``UnsupportedExpressionError``)
``EVALUATION_ERROR``        expression evaluated to a non-boolean or failed
``NO_RESULT_EXPRESSION``    constraint body without a result expression
``UNCLASSIFIED``            failure the classifier cannot attribute
==========================  =================================================

Verdicts and diagnostic messages are unchanged; ``reason`` is ``None``
whenever a verdict exists (``passed`` or ``failed``).
"""

import pytest

import sysmlpy as sp
from sysmlpy import ConstraintResult
from sysmlpy.evaluator import ConstraintReport, UnsupportedExpressionError

_NO_RESULT = "package P { assert constraint { attribute flag = true; } }"


def _model(init="", body="m > 0"):
    src = (
        f"package P {{ part def W {{ attribute m : ScalarValues::Real "
        f"{init}; constraint c {{ {body} }} }} }}"
    )
    return src


def _one(src, bindings=None):
    """check_constraints on a single-constraint model."""
    results = sp.check_constraints(sp.loads(src), bindings=bindings).results
    assert len(results) == 1
    return results[0]


class TestReasonCodesExposed:
    def test_constants_are_stable_strings(self):
        codes = [
            ConstraintResult.MISSING_INPUT,
            ConstraintResult.UNSUPPORTED_EVALUATION,
            ConstraintResult.EVALUATION_ERROR,
            ConstraintResult.NO_RESULT_EXPRESSION,
            ConstraintResult.UNCLASSIFIED,
        ]
        assert codes == [
            "MISSING_INPUT",
            "UNSUPPORTED_EVALUATION",
            "EVALUATION_ERROR",
            "NO_RESULT_EXPRESSION",
            "UNCLASSIFIED",
        ]

    def test_default_reason_is_none(self):
        r = ConstraintResult(qualified_name="A::c")
        assert r.reason is None
        assert not r.errored


class TestReasonClassification:
    def test_missing_input_for_unbound_declared_feature(self):
        r = _one(_model(init="", body="m > 0"))
        assert r.errored is True
        assert r.reason == ConstraintResult.MISSING_INPUT
        assert "unbound Real" in r.error

    def test_missing_input_cleared_when_value_bound(self):
        r = _one(_model(init="", body="m > 0"), bindings={"m": 1.0})
        assert r.passed is True
        assert r.reason is None and r.error is None

    def test_unsupported_textual_body(self):
        r = _one(
            "package P { part def W { constraint c { "
            'rep language "English" /* m > 0 */ } } }'
        )
        assert r.errored is True
        assert r.reason == ConstraintResult.UNSUPPORTED_EVALUATION
        assert "not machine-evaluable" in r.error

    def test_unsupported_expression_error(self, monkeypatch):
        def boom(self, expr):
            raise UnsupportedExpressionError("no dice")

        monkeypatch.setattr(sp.evaluator._Evaluator, "evaluate", boom)
        r = _one(_model(init=":= 1.0", body="m > 0"))
        assert r.errored is True
        assert r.reason == ConstraintResult.UNSUPPORTED_EVALUATION

    def test_no_result_expression(self):
        r = _one(_NO_RESULT)
        assert r.errored is True
        assert r.reason == ConstraintResult.NO_RESULT_EXPRESSION
        assert "no result expression" in r.error

    def test_non_boolean_result(self):
        r = _one(_model(init=":= 1.0", body="m + 1"), bindings={"m": 1.0})
        assert r.errored is True
        assert r.reason == ConstraintResult.EVALUATION_ERROR
        assert "boolean" in r.error

    def test_unknown_name_is_evaluation_error(self):
        """An undeclared free name is not a *declared* input; the
        stable code stays EVALUATION_ERROR (bindings may still supply
        it, but the model itself is wrong)."""
        r = _one("package P { part def W { constraint c { q > 0 } } }", bindings=None)
        assert r.errored is True
        assert r.reason == ConstraintResult.EVALUATION_ERROR

    def test_external_failure_is_unclassified(self, monkeypatch):
        """A non-sysmlpy exception leaves the failure classifiable only
        as UNCLASSIFIED — the honest fallback."""

        def boom(self, expr):
            raise ValueError("simulated external failure")

        monkeypatch.setattr(sp.evaluator._Evaluator, "evaluate", boom)
        r = _one(_model(init=":= 1.0", body="m > 0"))
        assert r.errored is True
        assert r.reason == ConstraintResult.UNCLASSIFIED
        assert "ValueError" in r.error


class TestVerdictsPreserved:
    def test_pass_has_no_reason(self):
        r = _one(_model(init=":= 1.0", body="m > 0"), bindings={"m": 1.0})
        assert r.passed is True and r.reason is None

    def test_fail_has_no_reason(self):
        r = _one(_model(init=":= 1.0", body="1 > 2"))
        assert r.failed is True and r.reason is None


class TestReportSerialization:
    def test_to_json_includes_reason(self):
        rep = ConstraintReport(
            results=[
                ConstraintResult(
                    qualified_name="A::c",
                    error="oops",
                    reason=ConstraintResult.MISSING_INPUT,
                )
            ]
        )
        (entry,) = rep.to_json()["constraints"]
        assert entry["reason"] == "MISSING_INPUT"
