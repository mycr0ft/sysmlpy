# Issue #327: a standard collection operation named with its library package.
#
# ``ControlFunctions::select`` is the same operation as an imported
# ``select``.  0.119.2's chain splitter kept only the first identifier after
# ``->`` and left ``::select`` unconsumed, so the qualified spelling was
# diagnosed as unsupported while the imported spelling worked.  The splitter
# now keeps the full ``::``-qualified name and the dispatch maps it back to
# the bare operation, so a qualifier is only honoured for a real collection
# library.

import sysmlpy

SRC = """\
package P {
    private import ScalarValues::Integer;
    private import ControlFunctions::select;
    private import SequenceFunctions::size;
    attribute xs : Integer[2] ordered = (1, 2);
    attribute a = xs->select { in x : Integer; x > 1 }->size();
    attribute b = xs->ControlFunctions::select { in x : Integer; x > 1 }->size();
    assert constraint imported { a == 1 }
    assert constraint qualified { b == 1 }
}
"""


def _rows(source):
    return {
        r.qualified_name: (r.value, r.reason)
        for r in sysmlpy.check_constraints(sysmlpy.loads(source)).results
    }


def test_issue_327_qualified_select_matches_the_imported_one():
    rows = _rows(SRC)

    assert rows["P::imported"] == (True, None), rows
    assert rows["P::qualified"] == (True, None), rows


def test_issue_327_qualified_and_imported_agree_through_the_chain():
    model = sysmlpy.loads(SRC)

    assert sysmlpy.evaluate_expression("P::a", model=model) == 1
    assert sysmlpy.evaluate_expression("P::b", model=model) == 1


def test_issue_327_an_unrelated_package_is_still_unsupported():
    """A qualifier that names no collection library stays an error."""
    rows = _rows("""\
package P {
    private import ScalarValues::Integer;
    attribute xs : Integer[2] ordered = (1, 2);
    assert constraint bogus {
        xs->Bogus::select { in x : Integer; x > 1 }->size() == 1
    }
}
""")

    assert rows["P::bogus"] == (None, "UNSUPPORTED_EVALUATION"), rows


def test_issue_327_an_unknown_operation_in_a_library_is_unsupported():
    rows = _rows("""\
package P {
    private import ScalarValues::Integer;
    attribute xs : Integer[2] ordered = (1, 2);
    assert constraint bogus {
        xs->ControlFunctions::frobnicate { in x : Integer; x > 1 }
    }
}
""")

    assert rows["P::bogus"] == (None, "UNSUPPORTED_EVALUATION"), rows
