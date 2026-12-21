"""Regression tests for issue #163.

``Usage._ensure_body()`` rebuilds a view body from the public children plus
the doc string and replaces the original grammar body whenever the rebuild is
non-empty. ``ElementFilterMember`` grammar objects store their expression in
``filter_expression`` with empty ``children`` and are skipped by
``load_from_grammar()``, so ``filter false;`` next to a `doc` comment or an
attribute was deleted on the first dump (a lone filter survived only because
the empty rebuild never triggered the replacement).
"""

import sysmlpy as sp


def _flat(source):
    return " ".join(sp.loads(source).dump().split())


_LONE = "package P { view def V { filter false; } }"
_WITH_DOC = "package P { view def V { doc /* keep */ filter false; } }"
_WITH_ATTR = "package P { view def V { attribute n; filter false; } }"
_USAGE = "package P { view v { attribute n; filter false; } }"


def test_issue_163_lone_filter_still_survives():
    assert _flat(_LONE) == _LONE


def test_issue_163_filter_survives_with_doc():
    out = _flat(_WITH_DOC)
    assert "doc /* keep */" in out
    assert "filter false;" in out


def test_issue_163_filter_survives_with_attribute():
    out = _flat(_WITH_ATTR)
    assert "attribute n;" in out
    assert "filter false;" in out


def test_issue_163_filter_survives_in_view_usage():
    out = _flat(_USAGE)
    assert "attribute n;" in out
    assert "filter false;" in out


def test_issue_163_round_trip_is_stable():
    assert _flat(_flat(_WITH_DOC)) == _flat(_WITH_DOC)
