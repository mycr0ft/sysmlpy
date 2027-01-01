# Issue #326: ``subactions`` must be reachable on a composite action.
#
# ``Actions::Action::subactions`` is an inherited derived collection, like
# ``subparts`` for parts and ``subitems`` for items, but 0.119.2 knew only the
# latter two: ``size(job.subactions)`` failed with ``Unknown name
# 'job.subactions'``.  A composite action usage such as ``action job : Job``
# does not set the collector's usage flag either, so the collection also has
# to be admitted for an occurrence whose kind owns it.

import pytest

import sysmlpy

HEADER = """\
package P {
    private import SequenceFunctions::size;
    action def Job {
        action stepA [1] { attribute n = 1; }
    }
    action job : Job;
"""


def _rows(source):
    return {
        r.qualified_name: (r.value, r.reason)
        for r in sysmlpy.check_constraints(sysmlpy.loads(source)).results
    }


def test_issue_326_reproducer():
    rows = _rows(HEADER + """\
    assert constraint direct { job.stepA.n == 1 }
    assert constraint inherited { size(job.subactions) >= 1 }
}
""")

    assert rows["P::direct"] == (True, None), rows
    assert rows["P::inherited"] == (True, None), rows


@pytest.mark.parametrize(
    "body, want",
    [
        # every step contributes one subaction
        ("action stepA [1]; action stepB [1];", 2),
        # a composite with no steps has none — the collection is not a stub
        ("", 0),
        # the declared multiplicity is the lower bound, as for ``subparts``
        ("action stepA [3];", 3),
    ],
)
def test_issue_326_subaction_counts(body, want):
    rows = _rows(f"""\
package P {{
    private import SequenceFunctions::size;
    action def Widget {{ {body} }}
    action widget : Widget;
    assert constraint count {{ size(widget.subactions) == {want} }}
}}
""")

    assert rows["P::count"] == (True, None), rows


def test_issue_326_nested_steps_are_not_flattened():
    """Only the direct subactions of the composite are counted."""
    rows = _rows("""\
package P {
    private import SequenceFunctions::size;
    action def Leaf { action inner [1]; }
    action def Job { action stepA : Leaf [1]; action stepB [1]; }
    action job : Job;
    assert constraint count { size(job.subactions) == 2 }
}
""")

    assert rows["P::count"] == (True, None), rows


def test_issue_326_an_unrelated_collection_stays_unknown():
    """The new name must not open the door to arbitrary collections."""
    rows = _rows("""\
package P {
    private import SequenceFunctions::size;
    action def Job { action stepA [1]; }
    action job : Job;
    assert constraint bogus { size(job.subcomponents) >= 1 }
}
""")

    assert rows["P::bogus"] == (None, "EVALUATION_ERROR"), rows
