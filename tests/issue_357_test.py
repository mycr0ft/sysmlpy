"""Issue #357: a use case subject must load without a stray actor.

``subject device;`` was not materialised as a child element: the visitor
walked the usage body only, never ``usageCompletion().usageBody()
.definitionBody()``, so the subject and actor features never reached the
model and ``testCase.specimen`` dangled.  Adding an unrelated actor made the
lookup succeed because the body was finally walked.
"""

import sysmlpy as sp

SOURCE = """
package P {
    use case baseCase { subject device; actor technician; }
    use case testCase :> baseCase { subject specimen :>> device; }
    part selected :> testCase.specimen;
}
"""


def _errors(text: str) -> list[tuple[str, str]]:
    issues = sp.analyze(sp.loads(text), style_checks=False)
    return [(i.code, i.reference) for i in issues.errors]


def test_subject_loads_without_extra_actor():
    assert _errors(SOURCE) == []


def test_subject_loads_with_extra_actor():
    text = SOURCE.replace(":>> device;", ":>> device; actor observer;")
    assert _errors(text) == []


def test_unknown_subject_still_reports():
    assert _errors(SOURCE.replace("testCase.specimen", "testCase.noSuchSubject"))
