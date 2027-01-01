"""#286: inherited required conditions are evaluated per usage.

SysML 2.0 §7.21 makes a requirement usage the context for its
definition, so a ``require constraint`` declared in the definition is a
condition on every usage, evaluated with that usage's redefined inputs
bound.  Before #286 the body was evaluated once, in the definition's
scope, where its inputs are unbound, and no result identified the
usage.
"""

import sysmlpy as sp

MODEL = """
package P {
    requirement def R {
        attribute actual : ScalarValues::Integer;
        require constraint { actual >= 5 }
    }
    requirement good : R { attribute :>> actual = 8; }
    requirement bad : R { attribute :>> actual = 2; }
    part p;
    assert satisfy good by p;
    assert satisfy bad by p;
}
"""

UNBOUND = """
package P {
    requirement def R {
        attribute actual : ScalarValues::Integer;
        require constraint { actual >= 5 }
    }
    requirement good : R { attribute :>> actual = 8; }
    requirement pending : R;
}
"""

OWN_BODY = """
package P {
    requirement def R {
        attribute actual : ScalarValues::Integer;
        require constraint { actual >= 5 }
    }
    requirement also : R {
        attribute :>> actual = 9;
        require constraint { actual < 10 }
    }
}
"""

NESTED = """
package P {
    requirement def R {
        attribute actual : ScalarValues::Integer;
        require constraint { actual >= 5 }
    }
    part def System {
        requirement inner : R { attribute :>> actual = 1; }
    }
    part sys : System;
}
"""

NO_USAGE = """
package P {
    requirement def R {
        attribute actual : ScalarValues::Integer;
        require constraint { actual >= 5 }
    }
}
"""


def _results(src):
    return list(sp.check_constraints(sp.loads(src)).results)


def _named(results, name):
    return [r for r in results if f"::{name}::" in r.qualified_name]


def test_inherited_body_evaluated_per_usage():
    results = _results(MODEL)
    good = _named(results, "good")
    bad = _named(results, "bad")
    assert [r.value for r in good] == [True], results
    assert [r.value for r in bad] == [False], results


def test_definition_level_result_is_retained():
    results = _results(MODEL)
    definition = [r for r in results if "::R::" in r.qualified_name]
    assert len(definition) == 1
    assert definition[0].value is None


def test_unbound_usage_stays_unknown_without_hiding_others():
    results = _results(UNBOUND)
    pending = _named(results, "pending")
    assert [r.value for r in pending] == [None], results
    assert pending[0].reason == sp.evaluator.ConstraintResult.MISSING_INPUT
    assert [r.value for r in _named(results, "good")] == [True]


def test_inherited_and_declared_conditions_report_separately():
    results = _results(OWN_BODY)
    assert [r.value for r in _named(results, "also")] == [True, True]


def test_usage_nested_inside_a_part_definition():
    results = _results(NESTED)
    inner = _named(results, "inner")
    assert [r.value for r in inner] == [False], results
    assert inner[0].qualified_name == "P::System::inner::__anon1"


def test_definition_without_usages_reports_once():
    results = _results(NO_USAGE)
    assert len(results) == 1, results
