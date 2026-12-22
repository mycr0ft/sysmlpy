"""Regression test for issue #199.

A selection predicate declares ``in candidateX;`` and uses it.  The declared
input is never registered as a local scope, so ``ExpressionIdentifierCollector``
gives the use the enclosing attribute's namespace and reports the name as
unresolved.  Expected: the input resolves inside its predicate; a genuine typo
is still reported.
"""
import sysmlpy as sp

SOURCE = """
package P {
    attribute values [*] : ScalarValues::Integer;
    attribute positives [*] = values->ControlFunctions::select {
        in candidateX;
        candidateX > 0
    };
}
"""


def _unresolved(text):
    return [i.reference for i in sp.analyze(sp.loads(text), style_checks=False)
            if i.code == "UNRESOLVED_EXPRESSION_IDENTIFIER"]


def test_predicate_input_resolves_locally():
    assert _unresolved(SOURCE) == []


def test_genuine_typo_still_reported():
    assert _unresolved(SOURCE.replace("candidateX >", "typo >")) == ["typo"]
