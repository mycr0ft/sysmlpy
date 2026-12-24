"""Regression tests for issue #265: ``expose`` rejected in a view definition.

The 2026-05 grammar allows ``expose`` in ``viewDefinitionBody``
(``viewDefinitionBodyItem : definitionBodyItem | elementFilterMember |
viewRenderingMember | expose``), but the vendored ``SysMLv2Parser.g4``
omitted the ``expose`` alternative, so

    package P { part def Sensor; view def V1 { expose Sensor; } }

raised ``SysMLSyntaxError`` while the same statement parsed inside a view
*usage* body.

Pin the grammar alternative, the regenerated parser, and the visitor
branch that surfaces the member in the parse dict.
"""

import pytest

import sysmlpy as sp
from sysmlpy.antlr_parser import SysMLSyntaxError
from sysmlpy.antlr_visitor import parse_to_dict


def _view_def_body_dict(src):
    d = parse_to_dict(src)
    stack = [d]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            if node.get("name") == "ViewDefinitionBody":
                return node
            stack.extend(node.values())
        elif isinstance(node, list):
            stack.extend(node)
    return None


def _body_items(body):
    return body.get("ownedRelatedElement") or body.get("children") or []


def test_issue_265_grammar_g4_allows_expose_in_view_definition_body():
    """The vendored .g4 carries the ``expose`` alternative."""
    import re
    from pathlib import Path

    import sysmlpy

    g4 = (
        Path(sysmlpy.__file__).parent
        / "grammar"
        / "antlr4"
        / "SysMLv2Parser.g4"
    )
    text = g4.read_text()
    match = re.search(
        r"^viewDefinitionBodyItem\s*:.*?;", text, re.MULTILINE | re.DOTALL
    )
    assert match is not None, "viewDefinitionBodyItem rule not found"
    assert "expose" in match.group(0), match.group(0)


def test_issue_265_view_def_membership_expose_parses():
    """``view def V1 { expose Sensor; }`` parses (was SysMLSyntaxError)."""
    src = "package P { part def Sensor; view def V1 { expose Sensor; } }"
    try:
        model = sp.loads(src)
    except SysMLSyntaxError as exc:  # pragma: no cover - regression marker
        pytest.fail(f"expose rejected inside view def body: {exc}")
    assert model.find("V1")


def test_issue_265_visitor_emits_expose_for_view_definition():
    """The view-definition body dict carries the Expose member."""
    body = _view_def_body_dict(
        "package P { part def Sensor; view def V1 { expose Sensor; } }"
    )
    assert body is not None, "no ViewDefinitionBody in parse dict"
    names = [c.get("name") for c in _body_items(body)]
    assert "Expose" in names, body


def test_issue_265_view_def_expose_round_trip():
    """A view def body expose survives a dump/loads round trip."""
    out = sp.loads(
        "package P { part def Sensor; view def V1 { expose Sensor; } }"
    ).dump()
    assert "expose Sensor;" in out, out
    assert sp.loads(out).dump() == out, out


def test_issue_265_view_def_namespace_expose_round_trip():
    """Wildcard namespace expose in a view def body round trips too."""
    out = sp.loads("package P { view def V1 { expose P::*; } }").dump()
    assert "expose P::*;" in out, out
    assert sp.loads(out).dump() == out, out


def test_issue_265_view_usage_expose_still_parses():
    """Positive control: view *usage* bodies already accepted expose."""
    model = sp.loads("package P { part def Sensor; view v1 { expose Sensor; } }")
    assert model.find("v1")
