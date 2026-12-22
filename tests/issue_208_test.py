"""Regression test for issue #208 (duplicate #210): ``this`` in a
constraint on a concrete part.

A part's literal attribute evaluated in a constraint
(``assert constraint { n == 1 }``) but the same attribute through
``this`` was unevaluable ("Unknown name 'this.n'"): the evaluator had
no contextual binding at all — neither ``this`` nor an owning
occurrence.  ``this`` now resolves to the occurrence that owns the
constraint (the enclosing part usage, or an instance of the enclosing
part definition) before the remaining feature segments are handled, so
``this.n`` evaluates like the direct ``n``.  ``this.missing`` must
remain unevaluable, not crash.
"""

import sysmlpy as sp

_CRASHES = ("Traceback", "AttributeError", "TypeError", "NoneType")


def _model(body):
    return f"""
    package P {{
        part p {{
            attribute n : ScalarValues::Integer = 1;
            {body}
        }}
    }}
    """


def _result(body):
    results = sp.check_constraints(sp.loads(_model(body))).results
    assert len(results) == 1, [r.expression_text for r in results]
    return results[0]


def test_issue_208_direct_attribute_control():
    r = _result("assert constraint { n == 1 }")
    assert (r.value, r.error) == (True, None)


def test_issue_208_this_attribute_matches_direct_attribute():
    r = _result("assert constraint { this.n == 1 }")
    assert (r.value, r.error) == (True, None)


def test_issue_208_this_missing_stays_unevaluable():
    r = _result("assert constraint { this.missing == 1 }")
    assert r.value is None
    assert r.error is not None
    assert "missing" in r.error, r.error
    for crash in _CRASHES:
        assert crash not in r.error, r.error


def test_issue_208_this_chains_into_owned_structure():
    model = """
    package P {
        part p {
            part q { attribute n : ScalarValues::Integer = 2; }
            assert constraint { this.q.n == 2 }
        }
    }
    """
    results = sp.check_constraints(sp.loads(model)).results
    assert len(results) == 1, [r.expression_text for r in results]
    assert (results[0].value, results[0].error) == (True, None)


def test_issue_208_this_in_a_part_definition_body():
    model = """
    package P {
        part def Container {
            attribute n : ScalarValues::Integer = 1;
            assert constraint { this.n == 1 }
        }
    }
    """
    results = sp.check_constraints(sp.loads(model)).results
    assert len(results) == 1, [r.expression_text for r in results]
    assert (results[0].value, results[0].error) == (True, None)
