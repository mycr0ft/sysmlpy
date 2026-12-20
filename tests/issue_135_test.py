"""Issue #135: inherited ``annotatedElement`` did not resolve in a metadata def.

A ``metadata def`` implicitly specializes ``SysML::MetadataItem`` (SysML 2.0,
7.27.2), which reaches ``KerML::Metaobject``'s ``annotatedElement :
Element[1..*]``.  Nothing recorded that supertype and library declarations
never enter the model's definition index, so the inherited feature was
invisible: ``annotatedElement.owner`` stopped after the first access step and
the bare name was even reported as an implicit library import.

The fix records the implicit supertype on the definition and lets the feature
scope consult the library lineage for members the model does not declare.
"""

import sysmlpy

BODY = "ref x [*] = annotatedElement.owner;"


def _codes(src: str) -> list[str]:
    model = sysmlpy.loads(src)
    return [i.code for i in sysmlpy.analyze(model, style_checks=False)]


def test_inherited_annotated_element_chain_resolves():
    src = f"package P {{ metadata def M {{ {BODY} }} }}"
    assert _codes(src) == []


def test_explicit_annotated_element_member_still_works():
    src = (
        "package P { metadata def M { "
        ":> annotatedElement : SysML::ActionDefinition; "
        f"{BODY} }} }}"
    )
    assert _codes(src) == []


def test_typo_in_inherited_chain_is_still_reported():
    src = "package P { metadata def M { ref x [*] = annotatedElement.typo; } }"
    assert _codes(src) == ["UNRESOLVED_EXPRESSION_IDENTIFIER"]


def test_annotated_element_is_not_an_implicit_library_import():
    # The report also saw ``IMPLICIT_LIBRARY_IMPORT annotatedElement``: the
    # name resolved only through the library plain-name fallback.  With the
    # lineage recorded it is an ordinary inherited feature.
    src = f"package P {{ metadata def M {{ {BODY} }} }}"
    assert "IMPLICIT_LIBRARY_IMPORT" not in _codes(src)
