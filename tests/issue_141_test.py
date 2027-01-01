"""Issue #141: bare library names re-exported through KerML resolve.

``private import KerML::*`` re-exports ``Element`` via ``KerML::Kernel``,
``Core`` and ``Root``; the member read ``e.ownedElement`` must resolve
instead of raising UNRESOLVED_EXPRESSION_IDENTIFIER.
"""

import sysmlpy


def _errors(src: str):
    model = sysmlpy.loads(src)
    return [
        (i.code, i.reference)
        for i in sysmlpy.analyze(model, style_checks=False)
        if i.severity == "error"
    ]


SRC = """package P {
    private import KerML::*;
    calc def Read { in e : Element; e.ownedElement }
}"""


def test_owned_element_via_star_import_resolves():
    assert _errors(SRC) == []


def test_owned_element_via_core_star_import():
    src = SRC.replace("KerML::*", "KerML::Core::*")
    assert _errors(src) == []


def test_owned_element_via_root_star_import():
    src = SRC.replace("KerML::*", "KerML::Root::*")
    assert _errors(src) == []


def test_typo_still_flagged():
    src = SRC.replace("e.ownedElement", "e.typo")
    errors = _errors(src)
    assert any(
        code == "UNRESOLVED_EXPRESSION_IDENTIFIER" and "e.typo" in ref
        for code, ref in errors
    ), errors


def test_direct_qualified_import_still_works():
    src = """package P {
    private import KerML::Root::Element;
    calc def Read { in e : Element; e.ownedElement }
}"""
    assert _errors(src) == []
