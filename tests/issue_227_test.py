"""Regression test for issue #227: assertion bodies have no result of
their own.

``_body_expression`` fell back to a wide ``_find_first(body,
'OwnedExpression')`` scan, so an ``assert constraint`` whose body only
declares a local value inherited the declaration's *initializer* as its
result expression and silently reported pass/fail::

    assert constraint { attribute flag = true; }      # (True, None)
    assert constraint { attribute flag = false; }     # (False, None)

A body with no result expression of its own is now reported as an
unknown verdict; an explicit result expression still decides.
"""

import sysmlpy as sp

_REPRO = """
package P { %(expr)s }
"""


def _result(text):
    return sp.check_constraints(sp.loads(text)).results


def test_issue_227_local_declaration_initializer_is_not_a_result():
    """The reported repro: a bare initializer must not decide pass/fail."""
    results = _result(_REPRO % {"expr": """
    assert constraint { attribute flag = true; }
    assert constraint { attribute flag = false; }"""})
    assert len(results) == 2
    for r in results:
        assert r.value is None
        assert r.error is not None
        assert "unknown" in r.error


def test_issue_227_explicit_result_expression_still_decides():
    (r,) = _result(_REPRO % {"expr": """
    assert constraint { attribute flag = true; true }"""})
    assert (r.value, r.error) == (True, None)


def test_issue_227_plain_result_expression_unchanged():
    """Negative control: an ordinary result expression is untouched by
    the lookup change."""
    (r,) = _result(_REPRO % {"expr": """
    assert constraint { true }"""})
    assert (r.value, r.error) == (True, None)

    (r,) = _result(_REPRO % {"expr": """
    assert constraint { false }"""})
    assert (r.value, r.error) == (False, None)
