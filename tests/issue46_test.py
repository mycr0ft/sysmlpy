"""Issue #46: `dump()` dropped the names of plain flow ends.

A plain ``end a;`` keeps its name in the *direct* ``featureDeclaration`` ->
``featureIdentification`` path.  The end-feature builder only consulted the
cross-feature prefix, so the dump emitted ``end ;`` and could not be
reparsed (``no viable alternative``).
"""

from sysmlpy import loads

FLOW_ENDS = "package P { flow f { end a; end b; } }"


def test_flow_end_names_survive_dump():
    dumped = loads(FLOW_ENDS).dump()
    assert "end a;" in dumped
    assert "end b;" in dumped


def test_flow_end_dump_reparses():
    dumped = loads(FLOW_ENDS).dump()
    assert "end a;" in loads(dumped).dump()
