"""Issue #223: satisfy targets nested in a requirement body were not walked.

``_check_trace_targets`` iterates ``_walk_usages(model)`` and checks the
``ors``/``ssm`` of each ``SatisfyRequirementUsage`` wrapper.  A satisfy
statement written *inside a requirement body* is not yielded as a
separate wrapper element — it parses into the requirement's own grammar —
so its target never reached the check: ``satisfy missingReq by device;``
in ``requirement spec`` was silent, while the same statement at package
scope produced both UNRESOLVED_TRACE_TARGET and
TRACE_TARGET_NOT_REQUIREMENT.  The requirement's own body is now scanned
and each target resolved at the requirement's scope.

The control pins the package-scope behaviour that already worked.

All fixtures are hand-authored inline strings; nothing here touches a
network host.
"""

import sysmlpy

NESTED = """
package P {
    part device;
    part other;
    requirement spec {
        satisfy missingReq by device;
        satisfy other by device;
    }
}
"""


def _codes(source):
    """(code, reference) pairs, sorted, for the model in *source*."""
    model = sysmlpy.loads(source)
    return sorted(
        (issue.code, issue.reference)
        for issue in sysmlpy.analyze(model, style_checks=False)
    )


def test_issue_223_unresolved_nested_target_is_reported():
    """``satisfy missingReq`` inside a requirement body now errors."""
    codes = dict(_codes(NESTED))
    assert codes.get("UNRESOLVED_TRACE_TARGET") == "missingReq"


def test_issue_223_non_requirement_nested_target_is_reported():
    """``satisfy other`` (a part) inside a requirement body now warns."""
    codes = dict(_codes(NESTED))
    assert codes.get("TRACE_TARGET_NOT_REQUIREMENT") == "other"


def test_issue_223_resolvable_nested_target_stays_silent():
    """Control: nested satisfy whose target resolves produces no finding."""
    assert _codes("""
package P {
    part device;
    requirement top { satisfy top by device; }
    part driver { satisfy top by driver; }
}
""") == []


def test_issue_223_package_scope_control_unchanged():
    """Control: the same statements at package scope still report both."""
    assert (
        _codes("""
package P {
    part device;
    part other;
    satisfy missingReq by device;
    satisfy other by device;
}
""")
        == [
            ("TRACE_TARGET_NOT_REQUIREMENT", "other"),
            ("UNRESOLVED_TRACE_TARGET", "missingReq"),
        ]
    )


def test_issue_223_uncovered_check_still_fires():
    """The pre-existing REQUIREMENT_UNCOVERED on P::spec is not suppressed."""
    model = sysmlpy.loads(NESTED)
    assert sorted(
        issue.reference
        for issue in sysmlpy.analyze(model, style_checks=False)
        if issue.code == "REQUIREMENT_UNCOVERED"
    ) == ["P::spec"]
