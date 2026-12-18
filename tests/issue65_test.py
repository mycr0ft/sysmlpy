"""Regression tests for issue #65.

dump() on a single interface must re-emit the declaration form and keep the
``::>`` targets of explicit body ends, matching what model.dump() produces.
"""

import sysmlpy

WRAPPER = """package PkgX {{
    part asmX {{
        part leftX {{ port aX; }}
        part rightX {{ port bX; }}
        {statement}
    }}
}}"""


def _iface(statement):
    model = sysmlpy.loads(WRAPPER.format(statement=statement))
    asm = model.find("asmX")[0]
    return model, [c for c in asm.children if hasattr(c, "iface_connections")][-1]


def _norm(text):
    return " ".join(text.split())


def test_anonymous_binary_shorthand_keeps_paths():
    _, iface = _iface("interface leftX.aX to rightX.bX;")
    assert _norm(iface.dump()) == "interface connect leftX.aX to rightX.bX;"


def test_named_connect_keeps_paths():
    _, iface = _iface("interface wireX connect leftX.aX to rightX.bX;")
    assert _norm(iface.dump()) == "interface wireX connect leftX.aX to rightX.bX;"


def test_body_ends_keep_reference_subsetting():
    _, iface = _iface(
        "interface wireX { end pX ::> leftX.aX; end qX ::> rightX.bX; }")
    assert _norm(iface.dump()) == (
        "interface wireX { end pX ::> leftX.aX; end qX ::> rightX.bX; }")


def test_constructed_interface_control():
    """An interface with no grammar and no targets still dumps its ends."""
    iface = sysmlpy.Interface(name="ctlX")
    iface.add_end("uX", None, None)
    iface.add_end("vX", None, None)
    assert _norm(iface.dump()) == "interface ctlX { end uX; end vX; }"


def test_dump_round_trips():
    for statement in (
            "interface leftX.aX to rightX.bX;",
            "interface wireX connect leftX.aX to rightX.bX;",
            "interface wireX { end pX ::> leftX.aX; end qX ::> rightX.bX; }"):
        _, iface = _iface(statement)
        first = iface.dump()
        reparsed, again = _iface(first + (" " if not first.endswith(";") else ""))
        assert _norm(again.dump()) == _norm(first)


def test_model_dump_keeps_both_paths():
    """model.dump() serializes the interface through the grammar, which spells
    the declaration ends as body ends; both paths must survive either way."""
    model, iface = _iface("interface wireX connect leftX.aX to rightX.bX;")
    dumped = model.dump()
    assert "leftX.aX" in dumped
    assert "rightX.bX" in dumped
    assert "wireX" in dumped
