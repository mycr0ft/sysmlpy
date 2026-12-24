"""Regression tests for issue #271.

Action usages declared directly in a package lost their value clauses on the
first load: ``action y = x;`` dumped as ``action y;`` and ``action z default
x;`` dumped as ``action z;``.

The package-level ``actionUsage`` arm of ``_visit_usage_element_dict_impl()``
built its ``ActionUsageDeclaration`` inline with a hardcoded
``"valuepart": None``, while the ANTLR tree carries the ``valuePart?`` half of
``actionUsageDeclaration : usageDeclaration? valuePart?``. The loss happens
before any dump (``load_grammar()`` already shows ``valuepart: None``), and
because the truncated tree is stable on reload the drop is invisible to plain
idempotence checks -- the gate here compares the dump against the source text,
and separately inspects the parse dict.

Family: #159 (nested in action def), #206 (nested in part def and other
owners), #77 (package-level item/part/port bindings). This is the
package-level *action* arm of the same defect.

Negative controls: the same clauses nested in an ``action def`` must still
round-trip (the #159/#206 path), a package-level model that never had a value
clause must dump unchanged, and an unresolvable binding name must still be
reported by the analyzer (the fix must not silence resolution errors).
"""

import sysmlpy as sp

_PACKAGE_LEVEL = """package P {
    action x;
    action y = x;
    action z default x;
}"""

_PACKAGE_LEVEL_EXPECTED = (
    "package P { action x; action y = x; action z default x; }"
)

_NESTED_CONTROL = """package P {
    action def A {
        action x;
        action y = x;
        action z default x;
    }
}"""

_NESTED_CONTROL_EXPECTED = (
    "package P { action def A { action x; action y = x; "
    "action z default x; } }"
)

_CLEAN = """package P {
    action x;
    action y;
    action z;
}"""

_CLEAN_EXPECTED = "package P { action x; action y; action z; }"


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


def test_issue_271_package_level_binding_and_default_survive_load_dump():
    assert _flat(_PACKAGE_LEVEL) == _PACKAGE_LEVEL_EXPECTED


def test_issue_271_package_level_round_trip_is_stable():
    once = _flat(_PACKAGE_LEVEL)
    twice = _flat(once)
    assert once == _PACKAGE_LEVEL_EXPECTED
    assert twice == _PACKAGE_LEVEL_EXPECTED


def test_issue_271_valuepart_present_in_load_grammar():
    declarations = _action_declarations(sp.load_grammar(_PACKAGE_LEVEL), [])
    by_name = {}
    for decl in declarations:
        by_name[_declared_name(decl)] = decl

    assert set(by_name) == {"x", "y", "z"}
    assert by_name["x"]["valuepart"] is None
    assert _feature_value_flags(by_name["y"]) == (False, False, False)
    assert _feature_value_flags(by_name["z"]) == (False, False, True)


def test_issue_271_control_nested_action_def_still_keeps_values():
    assert _flat(_NESTED_CONTROL) == _NESTED_CONTROL_EXPECTED


def test_issue_271_control_clean_model_is_unchanged():
    assert _flat(_CLEAN) == _CLEAN_EXPECTED
    assert _flat(_flat(_CLEAN)) == _CLEAN_EXPECTED


def test_issue_271_unresolved_binding_still_reported():
    """Negative control: a misspelled target name must still error.

    The fix must not swallow resolution failures -- an unbound reference in a
    package-level action binding is still a diagnostic.
    """
    model = sp.loads("package P { action x; action y = qx; }")
    issues = sp.analyze(model, style_checks=False)
    errors = [i for i in issues if i.severity == "error"]
    assert any(i.code == "UNRESOLVED_EXPRESSION_IDENTIFIER" and "qx" in i.reference
               for i in errors), (
        "misspelled binding target should still be reported, got: %r" % (errors,)
    )
