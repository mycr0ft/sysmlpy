# Issue #323: an unused metadata definition reports a missing input, not a
# failure.
#
# ``Tag`` is never applied, so nothing binds its ``annotatedElement``
# redefinition.  ``annotatedElement istype KerML::Root::Comment`` has no
# operand value; 0.119.2 answered ``False`` and the report therefore showed a
# violation.  The row must stay in the report (a definition-level constraint
# is always listed) with ``value=None`` and reason ``MISSING_INPUT``.

import sysmlpy

UNUSED = """\
package P {
    metadata def Tag {
        :>> annotatedElement : KerML::Root::Comment;
        assert constraint onlyComments {
            annotatedElement istype KerML::Root::Comment
        }
    }
    part def Device;
}
"""

APPLIED = """\
package P {
    metadata def Tag {
        :>> annotatedElement : KerML::Root::Comment;
        assert constraint onlyComments {
            annotatedElement istype KerML::Root::Comment
        }
    }
    part def Device;
    comment note about Device /* Example */
    metadata tag : Tag about note;
}
"""


def _report(source):
    return sysmlpy.check_constraints(sysmlpy.loads(source))


def test_issue_323_unused_metadata_definition_is_missing_input():
    report = _report(UNUSED)
    rows = {r.qualified_name: r for r in report.results}

    row = rows["P::Tag::onlyComments"]
    assert (row.value, row.reason) == (None, "MISSING_INPUT"), row
    assert not row.failed and not row.passed, row
    assert "annotatedElement" in (row.error or ""), row.error


def test_issue_323_the_row_is_kept_and_does_not_count_as_a_violation():
    report = _report(UNUSED)
    names = [r.qualified_name for r in report.results]

    assert names.count("P::Tag::onlyComments") == 1, names
    assert not report.failed, report.failed


def test_issue_323_applied_metadata_evaluates():
    """The bound case stays evaluable: the check is not disabled outright."""
    rows = {r.qualified_name: (r.value, r.reason)
            for r in _report(APPLIED).results}

    assert rows["P::Tag::onlyComments"] == (True, None), rows
