"""Issue #173: multiplicity on an explicit satisfaction requirement is dropped."""

import sysmlpy


def _dump(source):
    return " ".join(sysmlpy.loads(source).dump().split())


def test_assert_satisfy_requirement_keeps_multiplicity():
    source = """package P { requirement def R; part def D {
        requirement r : R [0..*];
        assert satisfy requirement s : R [0..*]; } }"""
    first = _dump(source)
    assert "assert satisfy requirement s : R [0..*];" in first
    assert _dump(first) == first
