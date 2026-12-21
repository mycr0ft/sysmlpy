"""Issue #174: bound on the cross feature of a named allocation end is dropped."""

import sysmlpy


def test_named_allocation_end_keeps_leading_multiplicity():
    source = """package P { part def T; allocation def A {
        end a [1] : T;
        end b : T [1]; } }"""
    first = " ".join(sysmlpy.loads(source).dump().split())
    assert "end a [1] : T;" in first
    assert "end b : T [1];" in first
    assert " ".join(sysmlpy.loads(first).dump().split()) == first
