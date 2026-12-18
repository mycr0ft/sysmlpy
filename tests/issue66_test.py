"""Regression tests for issue #66.

The n-ary interface form ``interface (aX, bX, cX);`` must survive a load/save
cycle as an n-ary part, without printing a truncation message.
"""

import sysmlpy

WRAPPER = """package PkgX {{
    part asmX {{
        port aX; port bX; port cX; port dX;
        {statement}
    }}
}}"""


def _iface(statement):
    model = sysmlpy.loads(WRAPPER.format(statement=statement))
    asm = model.find("asmX")[0]
    return [c for c in asm.children if hasattr(c, "iface_connections")][-1]


def _endpoints(iface):
    return [target for _, target in iface.iface_connections]


def _norm(text):
    return " ".join(text.split())


def test_binary_control(capsys):
    iface = _iface("interface (aX, bX);")
    assert _endpoints(iface) == ["aX", "bX"]
    assert _norm(iface.dump()) == "interface connect aX to bX;"
    assert "more than 2 children" not in capsys.readouterr().out


def test_three_ends_stay_nary(capsys):
    iface = _iface("interface (aX, bX, cX);")
    assert _endpoints(iface) == ["aX", "bX", "cX"]
    dumped = _norm(iface.dump())
    assert dumped == "interface connect (aX, bX, cX);"
    out = capsys.readouterr().out
    assert "more than 2 children" not in out
    assert "not yet implemented" not in out


def test_four_ends_stay_nary():
    iface = _iface("interface (aX, bX, cX, dX);")
    assert _endpoints(iface) == ["aX", "bX", "cX", "dX"]
    assert _norm(iface.dump()) == "interface connect (aX, bX, cX, dX);"


def test_nary_survives_two_save_cycles():
    for statement in (
            "interface (aX, bX, cX);",
            "interface (aX, bX, cX, dX);",
            "interface quadX connect (aX, bX, cX, dX);",
            "interface (aX, bX);"):
        first = _iface(statement)
        expected = _endpoints(first)
        text = first.dump()
        second = _iface(text)
        assert _endpoints(second) == expected
        assert _norm(second.dump()) == _norm(text)
