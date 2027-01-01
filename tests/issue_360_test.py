"""Issue #360: a performed action must redefine an inherited output.

``perform action runJob references collect { out item :>> reading; }`` states
its subsetting through an ``OwnedReferenceSubsetting``, which neither target
collector visited, and the ``references`` clause was hidden behind an early
return in the grammar drill.  The inherited ``reading`` therefore looked
undefined.
"""

import sysmlpy as sp

SOURCE = """
package P {
    action def Job { out item reading; }
    action collect : Job;
    part station {
        perform action runJob references collect { out item :>> reading; }
    }
}
"""

CLAUSES = ["references collect", ":> collect", ": Job references collect"]


def _errors(text: str) -> list[tuple[str, str]]:
    issues = sp.analyze(sp.loads(text), style_checks=False)
    return [(i.code, i.reference) for i in issues.errors]


def test_redefinition_resolves_in_every_spelling():
    assert [
        _errors(SOURCE.replace("references collect", clause)) for clause in CLAUSES
    ] == [
        [],
        [],
        [],
    ]


def test_unknown_redefined_output_still_reports():
    text = SOURCE.replace(":>> reading", ":>> notAnOutput")
    assert [code for code, _ref in _errors(text)] == ["UNDEFINED_SYMBOL"]


def test_unknown_referenced_action_still_reports():
    text = SOURCE.replace("references collect", "references noSuchAction")
    assert [ref for _code, ref in _errors(text)]
