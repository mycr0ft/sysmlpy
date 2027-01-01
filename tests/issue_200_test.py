"""Regression test for issue #200.

``TimeValue`` is an alias declared in the bundled ``ISQSpaceTime`` package.
A wildcard import of that package must make it visible; importers currently
warn ``IMPLICIT_LIBRARY_IMPORT`` because the model-backed namespace table only
carries the 112 declared members and drops the alias (facts carry 137).
"""

import sysmlpy as sp


def _warned(import_clause):
    src = f"package P {{ {import_clause} calc def C {{ in t : TimeValue; }} }}"
    return [
        i.reference
        for i in sp.analyze(sp.loads(src), style_checks=False)
        if i.code == "IMPLICIT_LIBRARY_IMPORT"
    ]


def test_wildcard_import_exposes_alias():
    assert _warned("private import ISQSpaceTime::*;") == []


def test_named_import_still_clean():
    assert _warned("private import ISQSpaceTime::TimeValue;") == []


def test_no_import_keeps_advisory():
    assert _warned("") == ["TimeValue"]
