"""Issue #182: package member order changes when documentation leads the body."""

import sysmlpy


def test_package_members_keep_source_order():
    src = """package L { part def T; } package P {
        doc /* About P */
        private import L::*;
        part x : T; }"""
    first = " ".join(sysmlpy.loads(src).dump().split())
    assert (
        first.index("doc /* About P */")
        < first.index("private import L::*;")
        < first.index("part x : T;")
    ), first
