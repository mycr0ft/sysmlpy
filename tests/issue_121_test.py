"""Regression tests for issue #121 — ``Transition.effect`` is always None.

``_extract_effect`` did ``hasattr(effect_member, "declaration")`` where
``effect_member.children`` is a *list*, so the guard never held and the
``do act_go`` text was discarded even though ``dump()`` kept it.
"""

import sysmlpy

SOURCE = """
package F {
    attribute def msg_go;
    action def act_go;
    state def M {
        entry; then waiting;
        state waiting;
        state done;
        transition t1 first waiting accept msg_go do act_go then done;
    }
}
"""


def _transition():
    model = sysmlpy.loads(SOURCE)
    machine = model.find_all(type="state")[0]
    return [t for t in machine.transitions if not t.is_entry][0]


def test_effect_is_extracted_from_do_clause():
    effect = _transition().effect
    assert effect is not None, "issue #121: `do act_go` was dropped"
    assert "act_go" in effect


def test_other_transition_parts_still_extract():
    t = _transition()
    assert t.source == "waiting"
    assert t.target == "done"
    assert "msg_go" in (t.trigger or "")


def test_transition_dump_keeps_effect():
    dump = " ".join(sysmlpy.loads(SOURCE).dump().split())
    assert "do act_go" in dump
