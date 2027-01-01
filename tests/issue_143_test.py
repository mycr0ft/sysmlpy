"""Issue #143: members of a non-package library member are nested.

``Views.sysml`` declares ``columnView`` inside the rendering
``asElementTable``, so the qualified reference ``Views::asElementTable::columnView``
resolves and the flat spelling ``Views::columnView`` is UNDEFINED_SYMBOL.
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
    rendering r :> Views::asElementTable {
        view a :> Views::asElementTable::columnView;
        view b :> Views::columnView;
    }
}"""


def test_nested_column_view_resolves():
    errors = _errors(SRC)
    assert (
        "UNDEFINED_SYMBOL",
        "Views::asElementTable::columnView",
    ) not in errors, errors


def test_flat_column_view_flagged():
    errors = _errors(SRC)
    assert ("UNDEFINED_SYMBOL", "Views::columnView") in errors, errors


def test_only_flat_spelling_flagged():
    errors = _errors(SRC)
    assert errors == [("UNDEFINED_SYMBOL", "Views::columnView")], errors
