"""Issue #45: `dump()` dropped the `for <var> in <collection>` header.

``_visit_for_loop_node`` recorded the loop variable and collection as flat
keys, but ``ForLoopNode.dump()`` renders the header from ``declaration``, so
the whole header vanished and the surviving action body could not be
reparsed (``extraneous input 'assign'``).
"""

from sysmlpy import loads

FOR_LOOP = "package P { action def A { in xs; out y; for i in xs { assign y := i; } } }"


def test_for_loop_header_survives_dump():
    dumped = loads(FOR_LOOP).dump()
    assert "for i in xs" in dumped


def test_for_loop_dump_reparses():
    dumped = loads(FOR_LOOP).dump()
    again = loads(dumped)
    assert "for i in xs" in again.dump()
