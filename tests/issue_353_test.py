"""Issue #353: a named accept payload must resolve in its transition guard.

A ``Signal`` payload introduced by ``accept msg : Signal`` on a transition
is not a model element: it lives in the transition's own grammar.  The
expression checker only looked at model children, so ``msg.reading`` in the
guard was reported as undefined.  The payload bindings are now read from the
owning element's grammar.
"""

import sysmlpy as sp

SOURCE = """
package P {
    item def Signal { attribute reading : ScalarValues::Integer; }
    state def Controller {
        entry; then idle;
        state idle;
        state busy;
        transition t first idle accept msg : Signal
            if msg.reading > 0 then busy;
    }
}
"""


def _errors(text: str) -> list[tuple[str, str]]:
    issues = sp.analyze(sp.loads(text), style_checks=False)
    return [(i.code, i.reference) for i in issues.errors]


def test_accept_payload_member_resolves():
    assert _errors(SOURCE) == []


def test_unknown_payload_member_still_reports():
    text = SOURCE.replace("msg.reading", "msg.missingAttribute")
    assert _errors(text)


def test_foreign_payload_still_reports():
    text = SOURCE.replace("msg.reading", "other.reading")
    assert _errors(text)


def test_state_body_dump_has_no_space_before_semicolon():
    """The dump must stay parseable: ``entry ;`` is not valid SysML."""
    dumped = sp.loads(SOURCE).dump()
    offenders = [ln for ln in dumped.splitlines() if " ;" in ln]
    assert offenders == []
    sp.loads(dumped)
