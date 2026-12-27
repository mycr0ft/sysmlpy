"""Monotonic edit counter for the public object tree (issue #304).

A model loaded from text keeps its ANTLR parse tree, and the evaluator reads
that tree instead of re-parsing ``dump()`` output (#250).  Programmatic edits
(``set_value``, ``add_attribute``, ...) update the edited child's grammar but
not the model-level body until the next ``dump()``, so a cached tree read can
return stale values -- ``check_constraints()`` then passes a constraint that
should fail.

Every public mutator bumps this counter.  A :class:`~sysmlpy.definition.Model`
records the revision its grammar body was last synchronized at, and the
evaluator re-parses when the counter has moved on.
"""

_REVISION = 0


def touch():
    """Record that the object tree changed."""
    global _REVISION
    _REVISION += 1


def current():
    """Return the current edit revision."""
    return _REVISION
