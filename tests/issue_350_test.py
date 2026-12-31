"""Issue #350: ``Model.dump()`` must not move prefix metadata before ``ref``.

``OccurrenceUsagePrefix.dump()`` emitted ``#M ref part x;``.  The grammar
expects the prefix metadata *after* the basic prefix, so the dumped text
failed to reload with ``mismatched input 'ref'``.  The dump has to keep
``ref #M part x`` and stay re-parseable.
"""

import sysmlpy as sp

SOURCE = "package P { metadata def M; ref #M part x; }"


def _squash(text: str) -> str:
    return " ".join(text.split())


def test_dump_keeps_ref_before_prefix_metadata():
    dumped = sp.loads(SOURCE).dump()
    assert "ref #M part x;" in _squash(dumped)


def test_dump_round_trips():
    dumped = sp.loads(SOURCE).dump()
    assert "ref #M part x;" in _squash(sp.loads(dumped).dump())
