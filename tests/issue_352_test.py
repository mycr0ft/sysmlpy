"""Issue #352: ``loads()`` must keep a package level perform action.

``_load_body_members`` had no ``PerformActionUsage`` branch, so
``perform action takeSample { ... }`` inside a package was dropped from the
model and ``takeSample.reading`` dangled.  The loader reuses the behaviour
child path that already handles actions and calculations.
"""

import sysmlpy as sp

SOURCE = """
package P {
    perform action takeSample { out item reading; }
    item savedReading = takeSample.reading;
}
"""


def _errors(text: str) -> list[tuple[str, str]]:
    issues = sp.analyze(sp.loads(text), style_checks=False)
    return [(i.code, i.reference) for i in issues.errors]


def test_perform_action_resolves():
    assert _errors(SOURCE) == []


def test_perform_action_survives_the_dump():
    dumped = sp.loads(SOURCE).dump()
    assert "perform action takeSample" in dumped
    assert _errors(dumped) == []


def test_unknown_performed_action_still_reports():
    text = SOURCE.replace("takeSample.reading", "noSuchAction.reading")
    assert _errors(text)
