"""Issue #137: member access on a library type was reported as unresolved.

``in n : KerML::Root::Namespace; n.owner`` produced
``UNRESOLVED_EXPRESSION_IDENTIFIER n.owner`` because the standard library's
members are not model elements and no table answered for them.  The fix adds
library member tables (own members plus re-exported supertypes), so inherited
features such as ``Namespace::owner`` resolve while a typo does not.
"""

import sysmlpy

HEAD = "package P { calc def Read { in n : KerML::Root::Namespace;"


def _codes(src: str) -> list[str]:
    model = sysmlpy.loads(src)
    return [i.code for i in sysmlpy.analyze(model, style_checks=False)]


def test_inherited_library_member_resolves():
    assert _codes(HEAD + " n.owner } }") == []


def test_library_member_typo_is_reported():
    assert _codes(HEAD + " n.typo } }") == ["UNRESOLVED_EXPRESSION_IDENTIFIER"]


def test_local_definition_still_shadows_the_library_one():
    src = (
        "package P { part def Namespace; "
        "calc def Read { in n : Namespace; n.typo } }"
    )
    assert _codes(src) == ["UNRESOLVED_EXPRESSION_IDENTIFIER"]
