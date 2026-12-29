"""Issue #331: a named while loop with an empty body fails to round-trip.

The report's model uses ``then action repeatStep while true {}``.  The dump
dropped the ``action repeatStep`` declaration and replaced the empty body
with ``;``, producing ``then while true ;`` that does not reparse.
"""

import sysmlpy as sp


def _flat(text):
    return " ".join(text.split())


SOURCE = """
package Example {
    action def Process {
        first start;
        then action repeatStep while true {}
        then done;
    }
}
"""


def test_named_empty_while_loop_round_trips():
    dumped = sp.loads(SOURCE).dump()
    flat = _flat(dumped)

    assert "then action repeatStep while true {}" in flat
    # the dump itself must be valid SysML
    sp.loads(dumped)


def test_initial_and_terminal_steps_survive():
    dumped = sp.loads(SOURCE).dump()
    flat = _flat(dumped)

    assert "first start;" in flat
    assert "then done;" in flat


def test_named_empty_loop_dump_is_not_semicolon_terminated():
    dumped = sp.loads(SOURCE).dump()

    assert "while true ;" not in _flat(dumped)
