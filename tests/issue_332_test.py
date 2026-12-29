"""Issue #332: an empty ``while`` body must dump as ``{}``, not ``;``.

``sysmlpy.loads()`` accepts ``while true {}``, but ``Model.dump()`` used to
delegate the loop body to ``ActionBody.dump()``, which returns a bare ``;``
when the body has no children.  The dumped ``while true ;`` does not parse
again.  The loop grammar always requires a braced body, so an empty loop
body must render as ``{}``.

The control cases (a nameless loop with a body, nested loops, and a loop
with a condition that is not the literal ``true``) must keep round-tripping.
"""

import sysmlpy as sp


def _flat(text):
    return " ".join(text.split())


def test_empty_while_body_keeps_braces_and_reparses():
    source = "package P { action def A { while true {} } }"

    dumped = sp.loads(source).dump()
    flat = _flat(dumped)

    assert "while true ;" not in flat
    assert "while true {}" in flat
    # the dump itself must be valid SysML
    sp.loads(dumped)


def test_plain_while_body_still_round_trips():
    source = "package P { action def A { while true { action step; } } }"

    dumped = sp.loads(source).dump()

    assert "while true" in _flat(dumped)
    assert "action step;" in _flat(dumped)
    sp.loads(dumped)


def test_nested_while_loops_still_round_trip():
    source = (
        "package P { action def A { "
        "while true { while true { action step; } } } }"
    )

    dumped = sp.loads(source).dump()
    flat = _flat(dumped)

    assert flat.count("while true") == 2
    assert "action step;" in flat
    sp.loads(dumped)


def test_non_literal_while_condition_still_round_trips():
    source = (
        "package P { action def A { "
        "attribute x = 1; while x > 0 { action step; } } }"
    )

    dumped = sp.loads(source).dump()

    assert "while x>0" in _flat(dumped)
    assert "action step;" in _flat(dumped)
    sp.loads(dumped)
