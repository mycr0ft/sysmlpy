"""Issue #134: a two-step access through a library feature stopped after one hop.

``n.ownedMember.owner`` reported unresolved because the library member table
answered only "does this member exist", not "what is its declared type".  A
chained access therefore had no type to navigate from at the second step.
The fix returns the member's declared type, so ``ownedMember`` carries
``Namespace`` and ``owner`` resolves on it.  A typo at either step must still
be reported.
"""

import sysmlpy

HEAD = "package P { calc def Read { in n : KerML::Root::Namespace;"


def _codes(src: str) -> list[str]:
    model = sysmlpy.loads(src)
    return [i.code for i in sysmlpy.analyze(model, style_checks=False)]


def test_first_step_member_resolves():
    assert _codes(HEAD + " n.ownedMember } }") == []


def test_two_step_chain_resolves():
    assert _codes(HEAD + " n.ownedMember.owner } }") == []


def test_two_step_chain_typo_is_still_reported():
    assert _codes(HEAD + " n.ownedMember.typo } }") == [
        "UNRESOLVED_EXPRESSION_IDENTIFIER"
    ]


def test_head_typo_is_still_reported():
    assert _codes(HEAD + " n.typo } }") == ["UNRESOLVED_EXPRESSION_IDENTIFIER"]
