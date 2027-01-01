"""Regression tests for issue #198.

``load_files()`` parses each input into a separate model and merges packages
by appending to ``model.children`` / ``existing.children`` without setting
``.parent`` — merged packages and moved members kept pointing at per-file
parse objects instead of the returned model.
"""

from pathlib import Path
from tempfile import TemporaryDirectory

import sysmlpy as sp


def test_merged_package_and_members_point_at_merged_model():
    with TemporaryDirectory() as tmp:
        a, b = Path(tmp) / "a.sysml", Path(tmp) / "b.sysml"
        a.write_text("package P { part a; }", encoding="utf-8")
        b.write_text("package P { part b; }", encoding="utf-8")
        m = sp.load_files([a, b])

    (p,) = m.children
    assert p.name == "P"
    assert p.parent is m
    names = sorted(part.name for part in p.children)
    assert names == ["a", "b"]
    for part in p.children:
        assert part.parent is p


def test_single_file_top_level_parent():
    with TemporaryDirectory() as tmp:
        a = Path(tmp) / "a.sysml"
        a.write_text("package P { part a; }", encoding="utf-8")
        m = sp.load_files([a])

    (p,) = m.children
    assert p.parent is m
    assert all(part.parent is p for part in p.children)


def test_differently_named_packages_parents():
    with TemporaryDirectory() as tmp:
        a, b = Path(tmp) / "a.sysml", Path(tmp) / "b.sysml"
        a.write_text("package P { part a; }", encoding="utf-8")
        b.write_text("package Q { part b; }", encoding="utf-8")
        m = sp.load_files([a, b])

    assert len(m.children) == 2
    for pkg in m.children:
        assert pkg.parent is m
        for part in pkg.children:
            assert part.parent is pkg
