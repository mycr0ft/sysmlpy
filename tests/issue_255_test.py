#!/usr/bin/env python3
"""Regression tests for issue #255: calc invocation must honor qualification.

Before the fix a bare call name fell back to *any* collected calc whose
last segment matched, and a qualified call collapsed to its last
segment — so an unrelated ``package Q { calc def isDuring ... }`` hijacked
calls meant for the (unsupported) OccurrenceFunctions library, flipping
library verdicts from UNSUPPORTED_EVALUATION to a false pass.
"""

import sysmlpy as sp
from sysmlpy import ConstraintResult

BASE = """package P {
    private import OccurrenceFunctions::*;
    part p;
    assert constraint library_call { isDuring(p) }
    assert constraint qualified_call { OccurrenceFunctions::isDuring(p) }
}"""

WITH_Q = BASE + """
package Q {
    calc def isDuring { in x : Parts::Part; return result = true; }
}"""

CONTROL = """package P {
    private import OccurrenceFunctions::*;
    part p;
    assert constraint library_call { isDuring(p) }
    assert constraint qualified_call { OccurrenceFunctions::isDuring(p) }
}
package Q {
    calc def isDuring { in x : Parts::Part; return result = true; }
    assert constraint explicit { Q::isDuring(p) }
}"""


def _by_name(src):
    results = sp.check_constraints(sp.loads(src)).results
    return {r.qualified_name: r for r in results}


def test_library_calls_stay_unsupported_with_unrelated_calc_present():
    """The Q calc must not hijack the OccurrenceFunctions calls."""
    by_name = _by_name(WITH_Q)
    for name in ("P::library_call", "P::qualified_call"):
        result = by_name[name]
        assert result.value is None, (name, result.value, result.error)
        # v0.119.0: isDuring is implemented now, so the verdict is a missing
        # input (no Timeline bound) rather than an unsupported expression.
        # The #255 property is unchanged: no value, and the diagnostic names
        # the kernel function rather than the Q calc that shadows it.
        assert result.reason == ConstraintResult.MISSING_INPUT, (
            name,
            result.reason,
            result.error,
        )
        assert "OccurrenceFunctions::isDuring" in result.error, (name, result.error)


def test_baseline_without_q_is_unchanged():
    by_name = _by_name(BASE)
    for name in ("P::library_call", "P::qualified_call"):
        result = by_name[name]
        assert result.value is None, (name, result.value, result.error)
        assert result.reason == ConstraintResult.MISSING_INPUT, (
            name,
            result.reason,
            result.error,
        )


def test_explicit_qualified_call_to_the_calc_evaluates():
    """Control: an explicit, correct qualification still invokes the calc."""
    result = _by_name(CONTROL)["Q::explicit"]
    assert (result.value, result.error) == (True, None)
    assert result.passed
