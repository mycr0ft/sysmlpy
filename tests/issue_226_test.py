"""Issue #226: the missing-import suggestion must be conformant, parseable SysML.

The IMPLICIT_LIBRARY_IMPORT warning suggested ``import Parts::Part;`` /
``import Parts::*;``, but bare imports are non-conformant by design and the
parser rejects them; only ``private import Parts::Part;`` parses.  The
message template now includes the required visibility keyword, so following
the advice compiles.
"""

import sysmlpy


def _suggestion(src: str):
    model = sysmlpy.loads(src)
    return [
        i.message
        for i in sysmlpy.analyze(model, style_checks=False)
        if i.code == "IMPLICIT_LIBRARY_IMPORT"
    ]


def test_suggestion_carries_visibility_keyword():
    messages = _suggestion("package P { part x : Part; }")
    assert any("private import Parts::Part;" in m for m in messages), messages


def test_suggested_import_parses():
    # The exact text the message recommends must be acceptable input.
    sysmlpy.loads("package P { private import Parts::Part; part x : Part; }")
