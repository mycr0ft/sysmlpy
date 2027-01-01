# Issue #329: inherited conditions through requirement specialization.
#
# ``requirement def Derived :> Base;`` inherits ``Base``'s condition
# ``limit``.  ``indirect : Derived { attribute :>> n = 2; }`` therefore
# violates it exactly like ``direct : Base`` does.  On 0.119.2 the usage
# was indexed under its immediate type ``Derived``, so the lookup for
# ``Base``'s condition missed it and no ``P::indirect::limit`` row was
# produced at all.  The definition-level row remains, since ``Base``'s
# own ``n`` is unbound.

import sysmlpy

SRC = """\
package P {
    requirement def Base {
        attribute n : ScalarValues::Integer;
        require constraint limit { n >= 5 }
    }
    requirement def Derived :> Base;
    requirement direct : Base { attribute :>> n = 2; }
    requirement indirect : Derived { attribute :>> n = 2; }
}
"""


def _rows():
    return [
        (r.qualified_name, r.expression_text, r.value, r.reason)
        for r in sysmlpy.check_constraints(sysmlpy.loads(SRC)).results
    ]


def test_issue_329_specialized_usage_inherits_condition():
    rows = {q: (t, v, r) for q, t, v, r in _rows()}
    assert rows["P::indirect::limit"] == ("n >= 5", False, None), rows


def test_issue_329_direct_usage_and_definition_rows_unchanged():
    rows = {q: (t, v, r) for q, t, v, r in _rows()}
    assert rows["P::direct::limit"] == ("n >= 5", False, None), rows
    assert rows["P::Base::limit"] == ("n >= 5", None, "MISSING_INPUT"), rows


def test_issue_329_violation_reported_exactly_once():
    names = [q for q, _t, _v, _r in _rows()]
    assert len(names) == 3, names
    assert names.count("P::indirect::limit") == 1
