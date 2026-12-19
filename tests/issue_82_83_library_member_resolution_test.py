"""Regressions for issues #82 and #83: member access through library types.

#82: a feature typed by a library type (``KerML::Root::Namespace``,
``SysML::Systems::MetadataUsage``) reported every member access as
``UNRESOLVED_EXPRESSION_IDENTIFIER``, including members the library type
really declares, because the resolver regenerated the library facts instead
of looking the qualified name up in the loaded library model.

#83: member access written through parentheses or a cast
(``(t).code``, ``(t as Tag).code``) also reported the member, because the
emitted reference chained the receiver with the access while the resolver
rejected the parenthesized prefix; the diagnostic then quoted the whole
expression instead of the plain reference.

The negative controls matter as much as the positives: a misspelled member
must still be reported, a local type that shadows a library name must not
silence the report, and the reported reference must stay the bare
``receiver.member`` form.
"""

import pytest

import sysmlpy

UNRESOLVED = "UNRESOLVED_EXPRESSION_IDENTIFIER"


def _unresolved(source):
    """Return the ``(code, reference)`` pairs reported for ``source``."""
    issues = sysmlpy.analyze(sysmlpy.loads(source), style_checks=False)
    return [(i.code, i.reference) for i in issues if i.code == UNRESOLVED]


def _wrap(member, typed="t : Tag", preamble="item def Tag { attribute code; }"):
    return (
        "package P {\n"
        f"    {preamble}\n"
        "    calc def Read {\n"
        f"        in {typed};\n"
        f"        {member}\n"
        "    }\n"
        "}"
    )


LIBRARY_CASES = {
    "namespace ownedMember": (
        "package P {\n"
        "    calc def Members {\n"
        "        in n : KerML::Root::Namespace;\n"
        "        n.ownedMember\n"
        "    }\n"
        "}",
        [],
    ),
    "namespace typo": (
        "package P {\n"
        "    calc def Members {\n"
        "        in n : KerML::Root::Namespace;\n"
        "        n.typo\n"
        "    }\n"
        "}",
        [(UNRESOLVED, "n.typo")],
    ),
    "namespace typo with local shadow": (
        "package P {\n"
        "    item def Namespace { attribute typo; }\n"
        "    calc def Members {\n"
        "        in n : KerML::Root::Namespace;\n"
        "        n.typo\n"
        "    }\n"
        "}",
        [(UNRESOLVED, "n.typo")],
    ),
    "metadataUsage metadataDefinition": (
        "package P {\n"
        "    calc def Members {\n"
        "        in n : SysML::Systems::MetadataUsage;\n"
        "        n.metadataDefinition\n"
        "    }\n"
        "}",
        [],
    ),
    "metadataUsage typo": (
        "package P {\n"
        "    calc def Members {\n"
        "        in n : SysML::Systems::MetadataUsage;\n"
        "        n.typo\n"
        "    }\n"
        "}",
        [(UNRESOLVED, "n.typo")],
    ),
}


CHAIN_CASES = {
    "plain": (_wrap("t.code"), []),
    "parenthesized": (_wrap("(t).code"), []),
    "cast": (_wrap("(t as Tag).code", typed="t"), []),
    "parenthesized typo": (_wrap("(t).typo"), [(UNRESOLVED, "t.typo")]),
    "cast typo": (_wrap("(t as Tag).typo", typed="t"), [(UNRESOLVED, "t.typo")]),
    "plain typo": (_wrap("t.typo"), [(UNRESOLVED, "t.typo")]),
}


@pytest.mark.parametrize("label,case", sorted(LIBRARY_CASES.items()))
def test_library_type_members(label, case):
    """Members of a library-typed feature resolve; typos still report."""
    source, expected = case
    assert _unresolved(source) == expected


@pytest.mark.parametrize("label,case", sorted(CHAIN_CASES.items()))
def test_parenthesized_and_cast_member_chains(label, case):
    """Parentheses and casts must not hide or invent a member diagnostic."""
    source, expected = case
    assert _unresolved(source) == expected
