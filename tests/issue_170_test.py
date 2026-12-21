"""Regression test for issue #170: dump() rewrote ``library package`` as
``standard library package`` (and lost ``library`` only when the
existing flag was cleared).  The visitor now distinguishes the
``library`` and ``standard`` keywords: the dict carries ``isLibrary``
independently of ``isStandardLibrary``, and Package.dump() emits the
exact keyword combination from the source.
"""

import sysmlpy as sp


def _norm(dumped):
    return " ".join(dumped.split())


def test_issue_170_three_top_level_headers_stay_distinct():
    cases = {
        "package P { part def T; }": "package P { part def T; }",
        "library package P { part def T; }":
            "library package P { part def T; }",
        "standard library package P { part def T; }":
            "standard library package P { part def T; }",
    }
    for source, expect in cases.items():
        assert _norm(sp.loads(source).dump()) == expect


def test_issue_170_headers_stable_across_reloads():
    for prefix in ("", "library ", "standard library "):
        source = prefix + "package P { part def T; }"
        first = sp.loads(source).dump()
        assert _norm(sp.loads(first).dump()) == _norm(first)


def test_issue_170_nested_library_package_preserved():
    src = "package Outer { library package Inner { part def T; } }"
    dumped = _norm(sp.loads(src).dump())
    assert "library package Inner" in dumped
    assert "standard" not in dumped
    assert _norm(sp.loads(dumped).dump()) == dumped


def test_issue_170_nested_standard_library_preserved():
    src = "package Outer { standard library package Inner { part def T; } }"
    dumped = _norm(sp.loads(src).dump())
    assert "standard library package Inner" in dumped
    assert _norm(sp.loads(dumped).dump()) == dumped
