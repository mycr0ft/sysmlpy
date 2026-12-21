"""Regression test for issue #160: ``check_constraints()`` silently
skipped ``require constraint`` bodies inside requirements, because the
evaluator's collector only dispatched ``AssertConstraintUsage`` and
``ConstraintUsage`` nodes.  Required constraints are conditions on
satisfaction (SysML 2.0 §7.21.2) and must be evaluated; ``assume
constraint`` bodies are preconditions and remain unchecked.
"""

import sysmlpy as sp


def test_issue_160_require_constraint_body_fails():
    model = sp.loads("""
    package P {
        part p;
        requirement def R;
        requirement r : R { require constraint { false } }
        assert satisfy r by p;
        assert constraint { true }
    }
    """)
    report = sp.check_constraints(model)
    results = [(r.expression_text, r.value) for r in report.results]
    assert ("false", False) in results
    assert ("true", True) in results


def test_issue_160_require_constraint_body_passes_when_true():
    model = sp.loads("""
    package P {
        requirement r { require constraint { true } }
    }
    """)
    report = sp.check_constraints(model)
    assert [(r.expression_text, r.value) for r in report.results] == [
        ("true", True),
    ]


def test_issue_160_assume_constraint_stays_unchecked():
    model = sp.loads("""
    package P {
        requirement r {
            assume constraint { false }
            require constraint { true }
        }
    }
    """)
    report = sp.check_constraints(model)
    assert [(r.expression_text, r.value) for r in report.results] == [
        ("true", True),
    ]
