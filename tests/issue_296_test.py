#!/usr/bin/env python3
"""Regression coverage for issue #296.

``Model.dump()`` silently dropped the ``then`` target of a target
transition inside a state body, and the text it emitted no longer
parsed::

    SysMLSyntaxError: Syntax error at 5:16: mismatched input ';'
        expecting {'do', 'if', 'then'}

``TargetTransitionUsage`` keeps its members in four fixed slots that are
sparse in the grammar -- ``accept Sig then t`` fills slots 1 and 4 only.
``self.children`` is therefore a *compacted* list, so writing it back
out by index moved the succession into the guard slot, where
``__init__`` looked for a ``GuardExpressionMember`` and discarded it.
Both directions now key on the member's own class name.

The defect also explains the second symptom in the issue report, which
was filed as a ``state s : Sig;`` re-parse failure.  A state definition
with a type round-trips fine (pinned below); the real failure was a
target transition whose trigger carries a payload: ``accept s : Sig
then t;`` lost its ``then`` the same way, leaving the bare
``accept s: Sig;`` that the grammar rejects.
"""

import pytest

from sysmlpy import SysMLSyntaxError, loads
from sysmlpy.antlr_visitor import parse_to_dict
from sysmlpy.grammar import classes as C


ISSUE_SRC = """package Demo {
    attribute def Sig;
    state def Mode {
        state s;
        accept Sig then t;
        state t;
    }
}"""


# A target transition cannot be the first member of a state body: an
# unrelated, pre-existing parser quirk rejects ``accept`` there with
# "extraneous input 'accept'".  Every fixture opens its body with a
# plain ``state s0;`` so this suite tests serialization, not grammar
# coverage of that quirk.
def state_body(statement, tail=""):
    return (
        "package D {\n"
        "    attribute def Sig;\n"
        "    state def M {\n"
        "        state s0;\n"
        f"        {statement}\n"
        "        state t;\n"
        f"{tail}"
        "    }\n"
        "}"
    )


def squash(text):
    """Collapse whitespace so assertions read like SysML source."""
    return " ".join(text.split())


def tokens(text):
    """Like squash(), but also normalises spacing around ``:``.

    The accept-payload spelling is emitted as ``s: Sig`` (no space before
    the colon).  That parses, so it is left alone here; this helper keeps
    the assertions from depending on it.
    """
    return squash(text).replace(" :", ":")


def find_target_transition(node):
    """Return the first TargetTransitionUsage dict in a parse dict."""
    if isinstance(node, dict):
        if node.get("name") == "TargetTransitionUsage":
            return node
        for value in node.values():
            found = find_target_transition(value)
            if found is not None:
                return found
    elif isinstance(node, list):
        for item in node:
            found = find_target_transition(item)
            if found is not None:
                return found
    return None


def member_slots(ttu_dict):
    """Map each populated slot to the class name stored in it."""
    return {
        key: (value or {}).get("name")
        for key, value in ttu_dict.items()
        if key.startswith("ownedRelationship")
    }


def roundtrip(statement):
    """Dump a fixture, re-parse the dump, and return the dumped text."""
    dumped = loads(state_body(statement)).dump()
    try:
        again = loads(dumped)
    except SysMLSyntaxError as exc:  # pragma: no cover - the bug
        raise AssertionError(f"dump() output does not parse: {exc}")
    assert again.dump() == dumped, "dump() is not idempotent"
    return dumped


def test_model_dump_keeps_accept_then_target():
    """The verbatim repro from the issue must keep and re-parse ``then``."""
    dumped = loads(ISSUE_SRC).dump()
    assert "accept Sig then t;" in squash(dumped)
    # Re-parsing must not raise; a second dump must be byte-identical.
    assert loads(dumped).dump() == dumped


def test_get_definition_writes_succession_into_its_own_slot():
    ttu_dict = find_target_transition(parse_to_dict(
        state_body("accept Sig then t;")))
    ttu = C.TargetTransitionUsage(ttu_dict)
    assert member_slots(ttu.get_definition()) == {
        "ownedRelationship1": "TriggerActionMember",
        "ownedRelationship2": None,
        "ownedRelationship3": None,
        "ownedRelationship4": "TransitionSuccessionMember",
    }


def test_get_definition_keeps_effect_and_succession_apart():
    """Trigger + effect fills slots 1/3/4, not 1/2/3."""
    ttu_dict = find_target_transition(parse_to_dict(
        state_body("accept Sig do action D then t;")))
    ttu = C.TargetTransitionUsage(ttu_dict)
    assert member_slots(ttu.get_definition()) == {
        "ownedRelationship1": "TriggerActionMember",
        "ownedRelationship2": None,
        "ownedRelationship3": "EffectBehaviorMember",
        "ownedRelationship4": "TransitionSuccessionMember",
    }


def test_accept_payload_then_target_roundtrips():
    """Second symptom from the issue: payload trigger lost its target."""
    dumped = roundtrip("accept s : Sig then t;")
    assert "accept s: Sig then t;" in tokens(dumped)


def test_accept_payload_via_then_target_roundtrips():
    dumped = roundtrip("accept s : Sig via p then t;")
    assert "accept s: Sig via p then t;" in tokens(dumped)


def test_state_definition_with_type_roundtrips():
    """``state s : Sig;`` is not a transition and was never broken."""
    src = (
        "package D {\n"
        "    attribute def Sig;\n"
        "    state def M {\n"
        "        state s : Sig;\n"
        "    }\n"
        "}"
    )
    dumped = loads(src).dump()
    assert "state s : Sig;" in squash(dumped)
    assert loads(dumped).dump() == dumped


@pytest.mark.parametrize(
    "statement",
    [
        "accept Sig then t;",
        "accept Sig do action D then t;",
        "accept Sig if true then t;",
        "if true then t;",
        "if true do action D then t;",
        "accept Sig if true do action D then t;",
    ],
)
def test_target_transition_forms_keep_their_then(statement):
    dumped = roundtrip(statement)
    assert "then t;" in squash(dumped)


def test_trigger_guard_effect_text_is_pinned():
    """Regression pin: all three members survive in grammar order."""
    dumped = roundtrip("accept Sig if true do action D then t;")
    assert "accept Sig if true do action D then t;" in squash(dumped)


TRANSITION_SRC = """package D {
    action a;
    action b;
    state def M {
        state s0;
        transition
            first a
            accept Sig
            if true
            do action D
            then b;
    }
}"""


def test_explicit_transition_usage_form_is_unchanged():
    """The ``transition ... first ... then`` form already round-tripped.

    ``TransitionUsage`` stores a plain member list, so the slot fix must
    leave its emitted text alone.
    """
    dumped = loads(TRANSITION_SRC).dump()
    assert (
        "transition first a accept Sig if true do action D then b;"
        in squash(dumped)
    )
    assert loads(dumped).dump() == dumped


def test_compacted_legacy_dict_still_loads():
    """A dict written by the pre-fix get_definition() put a succession
    in the guard slot; reading it must still yield a full transition."""
    ttu_dict = find_target_transition(parse_to_dict(
        state_body("accept Sig then t;")))
    succession = ttu_dict["ownedRelationship4"]
    assert succession["name"] == "TransitionSuccessionMember"

    legacy = dict(ttu_dict)
    legacy["ownedRelationship4"] = None
    legacy["ownedRelationship2"] = succession

    ttu = C.TargetTransitionUsage(legacy)
    assert [child.__class__.__name__ for child in ttu.children] == [
        "TriggerActionMember",
        "TransitionSuccessionMember",
    ]
    assert "accept Sig then t;" in squash(ttu.dump())
