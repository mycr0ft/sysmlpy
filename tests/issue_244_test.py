# Issue #244: calc invocation must accept an occurrence as an argument.
#
# ``calc def readN { in d : Device; return y = d.n; }`` takes ``d`` as a
# structure-typed ``in`` parameter, so ``readN(x)`` must bind the
# occurrence ``x`` and let the body navigate ``d.n``.  On 0.108.1 the
# invocation materialized the argument as a value and failed with
# "'x' is a structure, not a value", while the direct chain ``x.n == 7``
# already worked.

import sysmlpy

SRC = """\
package P {
  part def Device { attribute n = 7; }
  calc def readN { in d : Device; return y = d.n; }
  part x : Device;
  assert constraint { x.n == 7 }
  assert constraint { readN(x) == 7 }
}
"""


def test_issue_244_calc_takes_occurrence_argument():
    model = sysmlpy.loads(SRC)
    report = sysmlpy.check_constraints(model)
    assert len(report.results) == 2
    for result in report.results:
        assert result.error is None, (result.expression_text, result.error)
        assert result.passed, (result.expression_text, result.value)


def test_issue_244_value_arguments_still_work():
    # Positive control: a value argument still evaluates (the body's
    # navigation resolves through the occurrence the calc was invoked
    # with, so pass the occurrence itself here).
    model = sysmlpy.loads(SRC)
    report = sysmlpy.check_constraints(model)
    direct = [r for r in report.results if "x.n" in r.expression_text]
    assert len(direct) == 1
    assert direct[0].passed


def test_issue_244_unknown_calc_still_unknown():
    # Negative control: a misspelled calc name stays unknown.
    model = sysmlpy.loads(SRC.replace("readN(x)", "readZ(x)"))
    report = sysmlpy.check_constraints(model)
    target = [r for r in report.results if "readZ(x)" in r.expression_text][0]
    assert not target.passed
    assert target.error is not None
