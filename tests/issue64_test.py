"""Regression tests for issue #64.

RELATED_ELEMENTS must count the ends of a binary interface declaration, not
only the ends written inside an interface body.
"""

import sysmlpy

WRAPPER = """package PkgX {{
    part asmX {{
        part leftX {{ port aX; }}
        part rightX {{ port bX; }}
        {statement}
    }}
}}"""


def _related(statement):
    """Return (number of ends, RELATED_ELEMENTS codes) for a statement."""
    model = sysmlpy.loads(WRAPPER.format(statement=statement))
    asm = model.find("asmX")[0]
    iface = [c for c in asm.children if hasattr(c, "iface_connections")][-1]
    codes = [
        i.code
        for i in sysmlpy.analyze(model, style_checks=False)
        if i.code == "RELATED_ELEMENTS"
    ]
    return len(iface.ends), codes


def test_shorthand_declaration_has_two_ends():
    ends, codes = _related("interface leftX.aX to rightX.bX;")
    assert ends == 2
    assert codes == []


def test_connect_declaration_has_two_ends():
    ends, codes = _related("interface connect leftX.aX to rightX.bX;")
    assert ends == 2
    assert codes == []


def test_named_declaration_has_two_ends():
    ends, codes = _related("interface wireX connect leftX.aX to rightX.bX;")
    assert ends == 2
    assert codes == []


def test_body_ends_still_count():
    ends, codes = _related(
        "interface wireX { end pX ::> leftX.aX; end qX ::> rightX.bX; }"
    )
    assert ends == 2
    assert codes == []


def test_single_end_is_still_flagged():
    ends, codes = _related("interface wireX { end pX ::> leftX.aX; }")
    assert ends == 1
    assert codes == ["RELATED_ELEMENTS"]


def test_declaration_ends_are_not_double_counted():
    """A declaration end must be counted once even with a matching body end."""
    model = sysmlpy.loads(
        WRAPPER.format(
            statement="interface wireX { end aX ::> leftX.aX; end bX ::> rightX.bX; }"
        )
    )
    asm = model.find("asmX")[0]
    iface = [c for c in asm.children if hasattr(c, "iface_connections")][-1]
    assert len(iface.ends) == 2
    assert len(iface.children) == 2
