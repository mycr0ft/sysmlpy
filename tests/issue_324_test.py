# Issue #324: ``ControlFunctions::forAll`` over a sequence chain.
#
# ``forAll`` is a standard collection control function, and both the
# ``ControlFunctions::``-qualified spelling and the imported bare spelling
# name it.  0.119.2 had no handler (and the chain splitter dropped a
# qualified operation name), so every assertion came back
# ``UNSUPPORTED_EVALUATION``.  ``forAll`` is a boolean fold: ``True`` while
# every element satisfies the predicate, false on the first element that does
# not, ``True`` for the empty sequence.

import pytest

import sysmlpy

SRC = """\
package P {
    private import ScalarValues::Integer;
    private import ControlFunctions::forAll;
    attribute xs : Integer[2] ordered = (1, 2);
    assert constraint positive {
        xs->ControlFunctions::forAll { in x : Integer; x > 0 }
    }
    assert constraint aboveOne {
        xs->ControlFunctions::forAll { in x : Integer; x > 1 }
    }
    assert constraint imported {
        xs->forAll { in x : Integer; x > 0 }
    }
}
"""


def _rows(source):
    return {
        r.qualified_name: (r.value, r.reason)
        for r in sysmlpy.check_constraints(sysmlpy.loads(source)).results
    }


@pytest.mark.parametrize(
    "name, want",
    [
        ("P::positive", True),
        ("P::aboveOne", False),
        ("P::imported", True),
    ],
)
def test_issue_324_forall_over_a_sequence(name, want):
    rows = _rows(SRC)

    assert rows[name] == (want, None), rows


def test_issue_324_vacuous_truth_over_an_empty_sequence():
    rows = _rows("""\
package P {
    private import ScalarValues::Integer;
    attribute xs : Integer[2] ordered = (1, 2);
    assert constraint vacuous {
        xs->reject { in x : Integer; x > 0 }->forAll { in x : Integer; x > 100 }
    }
}
""")

    assert rows["P::vacuous"] == (True, None), rows


def test_issue_324_a_false_predicate_is_reported_as_false():
    """``forAll`` must not degrade into a bare "no violation"."""
    rows = _rows("""\
package P {
    private import ScalarValues::Integer;
    attribute xs : Integer[2] ordered = (1, 2);
    assert constraint noneMatch {
        xs->forAll { in x : Integer; x > 5 }
    }
}
""")

    assert rows["P::noneMatch"] == (False, None), rows


def test_issue_324_missing_lambda_body_is_unsupported():
    """Without a predicate there is nothing to fold."""
    rows = _rows("""\
package P {
    private import ScalarValues::Integer;
    attribute xs : Integer[2] ordered = (1, 2);
    assert constraint bare { xs->forAll() }
}
""")

    assert rows["P::bare"] == (None, "UNSUPPORTED_EVALUATION"), rows
