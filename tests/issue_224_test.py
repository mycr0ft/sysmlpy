"""Issue #224: unresolved / non-requirement satisfy targets materialised.

When a package-scope ``satisfy other by device;`` names a *part* (or
otherwise a non-requirement), ``_extract_satisfy_edges`` still
materialised a ``RequirementTrace`` named after the target — the trace
read ``partial`` as if a requirement had been satisfied, while
``analyze()`` correctly said TRACE_TARGET_NOT_REQUIREMENT and no
requirement 'other' existed.  The trace is now only recorded when the
in-scope-resolution target is a requirement-kind element; analyze()'s
diagnostic text is unchanged.

The named control keeps working: with a ``requirement other;`` in scope
the trace is materialised and reads ``partial``.

All fixtures are hand-authored inline strings; nothing here touches a
network host.
"""

import sysmlpy
from sysmlpy.traceability import extract_traceability


def test_issue_224_no_trace_for_non_requirement_target():
    """A satisfy targeting a part produces no phantom 'other' trace."""
    report = extract_traceability(sysmlpy.loads("""
package P {
    part device;
    part other;
    satisfy other by device;
}
"""))
    assert report.requirements == []


def test_issue_224_analyzer_still_reports_the_mistyped_target():
    """analyze() keeps the TRACE_TARGET_NOT_REQUIREMENT diagnostic."""
    model = sysmlpy.loads("""
package P {
    part device;
    part other;
    satisfy other by device;
}
""")
    assert sorted(
        issue.reference
        for issue in sysmlpy.analyze(model, style_checks=False)
        if issue.code == "TRACE_TARGET_NOT_REQUIREMENT"
    ) == ["other"]


def test_issue_224_requirement_called_other_still_traces_partial():
    """Control: with an in-scope requirement 'other', the keep-partial."""
    report = extract_traceability(sysmlpy.loads("""
package P {
    part device;
    requirement other;
    satisfy other by device;
}
"""))
    entry = next(trace for trace in report.requirements
                 if trace.name == "other")
    assert entry.status == "partial"
    assert entry.satisfied_by


def test_issue_224_unresolved_target_keeps_the_report_edge():
    """Control: an out-of-model requirement target still records the edge.

    The report is complete even though nothing in this model declares the
    requirement; analyze() reports UNRESOLVED_TRACE_TARGET for it.
    """
    report = extract_traceability(sysmlpy.loads("""
package P {
    part device;
    satisfy External::review by device;
}
"""))
    entry = next(trace for trace in report.requirements
                 if trace.name == "review")
    assert entry.qualified_name == "External::review"
    assert entry.satisfied_by
