"""Issue #222: ``satisfy`` targets resolved by last segment misattributed.

``_extract_satisfy_edges`` (and the nested-satisfy handling in pass 1) used
``_last_segment`` to pick the receiving trace, so ``satisfy A::r`` written
inside ``requirement B::r`` was attributed to the enclosing ``B::r`` simply
because its last segment is also ``r`` — while the child's own link
(``satisfy child by device``) was dropped.  The reported model showed
``['A::r', 'B::r::child']`` as uncovered even though both carry satisfies.
Satisfy targets are now resolved in the writing scope, the same lookup
rules the analyzer's other checks use.

The control pins that an *unqualified* ``satisfy r`` from inside B::r still
resolves to the enclosing ``B::r`` (not the shadowed ``A::r``).

All fixtures are hand-authored inline strings; nothing here touches a
network host.
"""

import sysmlpy
from sysmlpy.traceability import extract_traceability


REPORTED = """
package A { requirement r; }
package B {
    part device;
    requirement r {
        requirement child;
        satisfy child by device;
        satisfy A::r by device;
    }
}
"""


def _trace(model, qualified):
    """Traceability entry for *qualified*, else None."""
    return next(
        (trace for trace in model.requirements
         if trace.qualified_name == qualified),
        None,
    )


def test_issue_222_qualified_target_resolves_to_its_own_requirement():
    """A::r and B::r::child carry their edges; the enclosing B::r does not."""
    report = extract_traceability(sysmlpy.loads(REPORTED))
    assert _trace(report, "A::r").satisfied_by == ["device"]
    assert _trace(report, "B::r::child").satisfied_by == ["device"]
    assert sorted(
        trace.qualified_name for trace in report.uncovered()
    ) == ["B::r"]


def test_issue_222_analyzer_no_longer_reports_the_satisfied_requirements():
    """REQUIREMENT_UNCOVERED fires only for the requirement without satisfy."""
    model = sysmlpy.loads(REPORTED)
    assert sorted(
        issue.reference
        for issue in sysmlpy.analyze(model, style_checks=False)
        if issue.code == "REQUIREMENT_UNCOVERED"
    ) == ["B::r"]


def test_issue_222_unqualified_name_still_resolves_to_enclosing_scope():
    """Control: ``satisfy r`` from inside B::r targets the enclosing B::r."""
    report = extract_traceability(sysmlpy.loads("""
package A { requirement r; }
package B {
    part device;
    requirement r {
        requirement child;
        satisfy r by device;
    }
}
"""))
    assert _trace(report, "B::r").satisfied_by == ["device"]
    assert _trace(report, "B::r::child").satisfied_by == []
    assert _trace(report, "A::r").status == "uncovered"


def test_issue_222_self_satisfy_inside_requirement_body_is_recorded():
    """The nested edge in the original roadmap form still lands on the trace."""
    report = extract_traceability(sysmlpy.loads("""
package P {
    part device;
    requirement top { satisfy top by device; }
}
"""))
    assert _trace(report, "P::top").satisfied_by == ["device"]
