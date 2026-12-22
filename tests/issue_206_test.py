"""Regression tests for issue #206.

Action usages nested inside a part definition lost their value clauses on the
first load: ``action bound = sourceAction;`` dumped as ``action bound;`` and
``action fallback default sourceAction;`` dumped as ``action fallback;``.

Two visitor sites dropped the ``valuePart?`` half of
``actionUsageDeclaration : usageDeclaration? valuePart?``:

  * ``_visit_action_usage_declaration()`` returned ``"valuepart": None``
    unconditionally;
  * the ``ActionUsage`` branch of ``_visit_nested_occurrence_usage()`` built its
    ``ActionUsageDeclaration`` inline with ``"valuepart": None``.

The loss happens before any dump (``load_grammar()`` already shows
``valuepart: None``), and because the truncated tree is stable on reload the
drop is invisible to plain idempotence checks -- the gate here compares the
dump against the source text, and separately inspects the parse dict.

Negative controls: a standalone ``action def`` (the #159 control path, which
already worked) must still keep both clauses, and a model that never had a
value clause must dump unchanged.
"""

import sysmlpy as sp

_ACTION_OWNER = """package P {
    action def T;
    action def Host {
        action sourceAction;
        action bound = sourceAction;
        action fallback default sourceAction;
    }
}"""

_PART_DEF = """package P {
    part def Host {
        action sourceAction;
        action bound = sourceAction;
        action fallback default sourceAction;
    }
}"""

_PART_DEF_EXPECTED = (
    "package P { part def Host { action sourceAction; "
    "action bound = sourceAction; "
    "action fallback default sourceAction; } }"
)

_ACTION_OWNER_EXPECTED = (
    "package P { action def T; action def Host { action sourceAction; "
    "action bound = sourceAction; "
    "action fallback default sourceAction; } }"
)

_CLEAN = """package P {
    part def Engine {
        attribute power;
        part shaft;
        action start;
        action stop;
    }
}"""

_CLEAN_EXPECTED = (
    "package P { part def Engine { attribute power; part shaft; "
    "action start; action stop; } }"
)

# Owners whose nested action usages all route through
# _visit_nested_occurrence_usage(); every one of them dropped the clauses.
_NESTED_OWNERS = (
    "part def Host {{ {b} }}",
    "part host {{ {b} }}",
    "item def Host {{ {b} }}",
    "occurrence def Host {{ {b} }}",
    "port def Host {{ {b} }}",
    "requirement def Host {{ {b} }}",
)

_NESTED_BODY = (
    "action sourceAction; "
    "action bound = sourceAction; "
    "action fallback default sourceAction;"
)


def _flat(source):
    return " ".join(sp.loads(source).dump().split())


def _action_declarations(node, out):
    """Collect every ActionUsageDeclaration dict reachable from ``node``."""
    if isinstance(node, dict):
        if node.get("name") == "ActionUsageDeclaration":
            out.append(node)
        for value in node.values():
            _action_declarations(value, out)
    elif isinstance(node, (list, tuple)):
        for value in node:
            _action_declarations(value, out)
    return out


def _declared_name(decl):
    wrapped = (decl.get("declaration") or {}).get("declaration") or {}
    identification = wrapped.get("identification") or {}
    return identification.get("declaredName")


def _feature_value_flags(decl):
    valuepart = decl.get("valuepart")
    assert valuepart is not None, "valuepart dropped for %r" % (_declared_name(decl),)
    relationship = valuepart.get("ownedRelationship") or [{}]
    feature_value = relationship[0]
    return (
        feature_value.get("isEqual"),
        feature_value.get("isInitial"),
        feature_value.get("isDefault"),
    )


def test_issue_206_part_def_action_binding_and_default_survive_load_dump():
    assert _flat(_PART_DEF) == _PART_DEF_EXPECTED


def test_issue_206_part_def_action_round_trip_is_stable():
    once = _flat(_PART_DEF)
    twice = _flat(once)
    assert once == _PART_DEF_EXPECTED
    assert twice == _PART_DEF_EXPECTED


def test_issue_206_loss_is_already_in_load_grammar():
    declarations = _action_declarations(sp.load_grammar(_PART_DEF), [])
    by_name = {}
    for decl in declarations:
        by_name[_declared_name(decl)] = decl

    assert set(by_name) == {"sourceAction", "bound", "fallback"}
    assert by_name["sourceAction"]["valuepart"] is None
    assert _feature_value_flags(by_name["bound"]) == (False, False, False)
    assert _feature_value_flags(by_name["fallback"]) == (False, False, True)


def test_issue_206_nested_action_usages_keep_values_for_every_owner():
    for template in _NESTED_OWNERS:
        source = "package P { " + template.format(b=_NESTED_BODY) + " }"
        flat = _flat(source)
        assert "action bound = sourceAction;" in flat, source
        assert "action fallback default sourceAction;" in flat, source
        assert " ".join(flat.split()) == flat
        assert _flat(flat) == flat


def test_issue_206_control_action_def_still_keeps_bindings_and_defaults():
    assert _flat(_ACTION_OWNER) == _ACTION_OWNER_EXPECTED


def test_issue_206_control_clean_model_is_unchanged():
    assert _flat(_CLEAN) == _CLEAN_EXPECTED
    assert _flat(_flat(_CLEAN)) == _CLEAN_EXPECTED
