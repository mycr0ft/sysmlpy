"""#273: each analysis usage's subject must stay in its own scope.

Two sibling analyses declaring a subject with the same name must not
share one registration: only ``Test``'s subject is typed by ``Device``,
so ``d.ready`` resolves inside ``Test`` regardless of declaration order.
"""

import sysmlpy as sp

TYPES = """
    part def Base;
    part def Device :> Base { attribute ready : ScalarValues::Boolean; }
"""
TEST = """
    analysis Test {
        subject d : Device;
        out result : ScalarValues::Boolean = d.ready;
    }
"""
OTHER = "analysis Other { subject d : Base; }"


def _errors(cases):
    model = sp.loads("package P {" + TYPES + cases + "}")
    return [i for i in sp.analyze(model, style_checks=False) if i.severity == "error"]


def test_sibling_analysis_subjects_are_scoped_to_their_analysis():
    for cases in (TEST + OTHER, OTHER + TEST):
        codes = [(i.code, i.reference) for i in _errors(cases)]
        assert codes == []


def test_misspelled_subject_member_is_still_reported():
    bad = TEST.replace("d.ready", "d.typo")
    for cases in (bad + OTHER, OTHER + bad):
        codes = [i.code for i in _errors(cases)]
        assert codes == ["UNRESOLVED_EXPRESSION_IDENTIFIER"]
