"""Issue #48: semantic checks silently skipped when the dump cannot reparse.

``_check_trigger_payloads`` and ``_check_connector_directions`` wrapped
``load_grammar(model.dump())`` in a bare ``except Exception: return []``, so
a serialization defect erased every finding from those checks while the
analysis still reported success.  The checks now read the model's
already-parsed grammar tree and, if even that is unavailable, report a
``SEMANTIC_CHECK_SKIPPED`` error instead of hiding the gap.
"""

import pytest

from sysmlpy import analyze, loads

BODY = """
    state def M {
        state S;
        transition first S accept Missing then S;
    }
    port def A;
    port def B;
    part def D {
        out port a : A;
        out port b : B;
        connection c connect a to b;
        connection d connect a to missing;
    }
"""

EXPECTED = [
    "CONNECTOR_DIRECTION_MISMATCH",
    "CONNECTOR_END_TYPE_MISMATCH",
    "UNRESOLVED_CONNECTOR_END",
    "UNRESOLVED_TRIGGER_PAYLOAD",
]


def test_findings_survive_an_unrelated_flow():
    model = loads(f"package P {{ {BODY} flow f {{ end x; end y; }} }}")
    result = analyze(model, style_checks=False)
    assert sorted(issue.code for issue in result) == EXPECTED


def test_missing_grammar_tree_is_reported_not_swallowed():
    model = loads(f"package P {{ {BODY} }}")
    model.grammar = None

    def boom(*args, **kwargs):
        raise RuntimeError("boom")

    model.dump = boom
    result = analyze(model, style_checks=False)
    skipped = [i for i in result.errors if i.code == "SEMANTIC_CHECK_SKIPPED"]
    assert len(skipped) == 2
    assert "boom" in skipped[0].message

    with pytest.raises(ValueError):
        analyze(model, style_checks=False, strict=True)
