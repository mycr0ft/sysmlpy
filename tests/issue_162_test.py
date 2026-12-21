"""Regression test for issue #162: dump() rewrote a feature chain
``b.c.dist`` as ``b.c::dist`` because _qn_parts_of() flattened every
qualified-name segment into one step list, and QualifiedName.dump()
joins names with ``::``.  Each QualifiedNameContext is now kept as its
own chain step so FeatureChain.dump() rejoins them with dots, while a
genuine namespace qualification inside one step keeps its ``::``.
"""

import sysmlpy as sp

_SOURCE = """package P {
    part def C { attribute dist : ScalarValues::Real; }
    part def B { part c : C; }
    part b : B;
    attribute x : ScalarValues::Real = b.c.dist;
}"""


def test_issue_162_first_dump_preserves_feature_chain_dots():
    first = sp.loads(_SOURCE).dump()
    assert "b.c.dist" in first
    assert "b.c::dist" not in first
    assert "ScalarValues::Real" in first


def test_issue_162_dump_is_stable_across_reloads():
    first = sp.loads(_SOURCE).dump()
    second = sp.loads(first).dump()
    assert second == first


def test_issue_162_namespace_qualification_inside_step_kept():
    src = """package P {
    package Q { part def C2 { attribute dist : ScalarValues::Real; } }
    part q : Q::C2;
    attribute y : ScalarValues::Real = q.dist;
}"""
    dumped = sp.loads(src).dump()
    assert "q.dist" in dumped
    assert "Q::C2" in dumped
    assert sp.loads(dumped).dump() == dumped
