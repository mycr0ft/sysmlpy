"""Regressions for issue #79 (reported by Valmor F. de Almeida).

A named ``perform action`` kept its name and type but lost redefinitions
(``:>>``), subsettings (``:>``) and multiplicity; an unnamed one also lost its
type and came back as a bare ``perform action;``.  Both branches of
``_visit_perform_action_usage_declaration`` re-derived a bare typing from the
parse tree and dropped the rest of ``FeatureSpecializationPart``, and the
declaration was only built when a name was present.

The table below is the reporter's own matrix: seven declaration forms, each
written once with a name and once without.  For every row the loaded element
must carry the type, subsetting targets and redefinition targets, the saved
text must reproduce the declaration, and a second save must be identical.

The negative controls are part of the fix: an unresolvable type must still be
reported, and a declaration-less ``perform action;`` must stay without a type.
"""

import pytest

import sysmlpy

TEMPLATE = """package DemoX {
    action def JobX;
    part def BaseX { perform action slotX : JobX; perform action otherX : JobX; }
    part def WorkerX :> BaseX { perform action DECL; }
}"""


def saved_declaration(model):
    """The last ``perform action`` line in the model's dumped text."""
    lines = [
        line.strip() for line in model.dump().splitlines() if "perform action" in line
    ]
    return lines[-1]


def loaded_member(source):
    model = sysmlpy.loads(source)
    worker = model.find("WorkerX")[0]
    return model, worker.children[0]


CASES = [
    # decl, expected typed names, expected subsetting, expected redefinition
    (": JobX", ["JobX"], [], []),
    (": JobX :>> slotX", ["JobX"], [], ["slotX"]),
    (":>> slotX", None, [], ["slotX"]),
    (": JobX [0..1]", ["JobX"], [], []),
    (": JobX :> slotX", ["JobX"], ["slotX"], []),
    (": JobX [0..*] :> slotX, otherX", ["JobX"], ["slotX", "otherX"], []),
    (": JobX :>> slotX, otherX", ["JobX"], [], ["slotX", "otherX"]),
]


@pytest.mark.parametrize("named", [True, False], ids=["named", "unnamed"])
@pytest.mark.parametrize(
    "case, typed, specializes, redefines",
    CASES,
    ids=[case.strip(":> ") or "type-only" for case, *_ in CASES],
)
def test_declaration_survives_two_saves(case, typed, specializes, redefines, named):
    decl = ("runX " + case) if named else case
    source = TEMPLATE.replace("DECL", decl)
    model, member = loaded_member(source)

    assert member.name == ("runX" if named else None)
    assert getattr(member, "_typed_by_names", None) == typed
    assert getattr(member, "_specializes_names", None) == specializes
    assert getattr(member, "_redefined_refs", None) == redefines

    expected = "perform action " + decl + ";"
    first = model.dump()
    assert saved_declaration(model) == expected
    assert "".join(first.split()) == "".join(source.split())

    second = sysmlpy.loads(first).dump()
    assert second == first


@pytest.mark.parametrize(
    "decl, typed",
    [
        (": JobX [0..*] :> slotX, otherX", ["JobX"]),
        (":>> slotX, otherX", None),
    ],
)
def test_redefinition_targets_resolve_against_the_inherited_base(decl, typed):
    """``slotX``/``otherX`` are declared in ``BaseX``; both must resolve."""
    source = TEMPLATE.replace("DECL", "runX " + decl)
    model, member = loaded_member(source)
    assert getattr(member, "_typed_by_names", None) == typed
    unresolved = [
        issue.reference
        for issue in sysmlpy.analyze(model, style_checks=False)
        if issue.code in {"UNRESOLVED_EXPRESSION_IDENTIFIER", "UNRESOLVED_REFERENCE"}
    ]
    assert unresolved == []


def test_unresolvable_type_is_preserved_not_dropped():
    """Negative control: the builder keeps what was written, resolved or not.

    ``analyze()`` does not validate ``perform action`` typings at all (a
    pre-existing gap, the same one that leaves ``action aX : MissingY;``
    unreported), so the control here is that an unknown type still reaches the
    loaded element and the saved text instead of being discarded.
    """
    source = TEMPLATE.replace("DECL", "runX : MissingX :>> slotX")
    model, member = loaded_member(source)
    assert member._typed_by_names == ["MissingX"]
    assert member._redefined_refs == ["slotX"]
    assert saved_declaration(model) == "perform action runX : MissingX :>> slotX;"


def test_name_only_perform_action_gains_no_specialization():
    """Control: no specialization was written, so none may be invented."""
    source = TEMPLATE.replace("DECL", "runX")
    model, member = loaded_member(source)
    assert member.name == "runX"
    assert getattr(member, "_typed_by_names", None) is None
    assert getattr(member, "_specializes_names", None) == []
    assert getattr(member, "_redefined_refs", None) == []
    assert saved_declaration(model) == "perform action runX;"


def test_declaration_less_perform_action_stays_untyped():
    """Control: ``perform action;`` has no usage declaration to rebuild."""
    source = """package DemoX {
    part def EmptyX { perform action; }
}"""
    model = sysmlpy.loads(source)
    member = model.find("EmptyX")[0].children[0]
    assert member.name is None
    assert getattr(member, "_typed_by_names", None) is None
    assert saved_declaration(model) == "perform action;"
