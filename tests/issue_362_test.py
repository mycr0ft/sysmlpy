"""Issue #362: one undefined identifier, one diagnostic, on its owner.

``out item : Sample = missingSample;`` reaches the collector twice: once for
the ``Action`` and once for the unnamed ``Item`` nested under it.  Both
findings shared a scope, so the default value was reported twice.  The
reporting layer now dedupes by identifier and scope, collapsing a descendant
finding into its owner rather than the other way round.
"""

import sysmlpy as sp

SOURCE = """
package P {
    item def Sample;
    action collect { out item : Sample = missingSample; }
}
"""
NAMED = SOURCE.replace("out item :", "out item reading :")


def _errors(text: str) -> list[tuple[str, str, str]]:
    issues = sp.analyze(sp.loads(text), style_checks=False)
    return [(i.code, i.reference, type(i.element).__name__) for i in issues.errors]


def test_unnamed_output_reports_once_on_the_item():
    assert _errors(SOURCE) == [
        ("UNRESOLVED_EXPRESSION_IDENTIFIER", "missingSample", "Item")
    ]


def test_named_output_reports_once_on_the_item():
    assert _errors(NAMED) == [
        ("UNRESOLVED_EXPRESSION_IDENTIFIER", "missingSample", "Item")
    ]


def test_different_identifier_still_reports():
    text = SOURCE.replace("missingSample", "notThere")
    assert _errors(text) == [("UNRESOLVED_EXPRESSION_IDENTIFIER", "notThere", "Item")]


def test_two_identifiers_still_report_separately():
    text = SOURCE.replace(
        "out item : Sample = missingSample;",
        "out item : Sample = missingSample; out item other : Sample = otherMissing;",
    )
    assert [ref for _code, ref, _owner in _errors(text)] == [
        "missingSample",
        "otherMissing",
    ]


def test_resolved_default_stays_clean():
    text = SOURCE.replace("= missingSample", "= new Sample()")
    assert _errors(text) == []
