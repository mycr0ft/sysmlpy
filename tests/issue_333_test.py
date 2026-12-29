"""Issue #333: ``Model.dump()`` must not drop a while loop's action name.

``action repeatStep while true { ... }`` parses, and the parse tree keeps
``repeatStep`` in ``actionNodePrefix().actionNodeUsageDeclaration()``.
The visitor only kept the occurrence-usage prefix, so the dump lost the
name: the loop could no longer be referenced by name after a round-trip.
"""

import sysmlpy as sp


def _flat(text):
    return " ".join(text.split())


NAMED_LOOP = (
    "package P { action def A { "
    "action repeatStep while true { action step; } } }"
)


def test_named_while_loop_keeps_its_name():
    dumped = sp.loads(NAMED_LOOP).dump()

    assert "action repeatStep while" in _flat(dumped)
    # the dump must remain valid SysML
    sp.loads(dumped)


def test_named_while_loop_keeps_condition_and_body():
    dumped = sp.loads(NAMED_LOOP).dump()
    flat = _flat(dumped)

    assert "action repeatStep while true" in flat
    assert "action step;" in flat
    assert flat.count("repeatStep") == 1


def test_unnamed_while_loop_does_not_gain_a_name():
    source = "package P { action def A { while true { action step; } } }"

    dumped = sp.loads(source).dump()
    flat = _flat(dumped)

    assert "action repeatStep" not in flat
    assert "while true" in flat
    sp.loads(dumped)
