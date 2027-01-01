"""Issue #365: a positionally redefined parameter name leaves scope.

``action def Job { in item request; }`` followed by ``action work : Job {
in item msg; item copy = request; }``: the usage's own parameter ``msg``
redefines ``request`` by position (KerML p.63), so the inherited name is no
longer a feature of the usage and the reference to it is unresolved.  The
guard existed only on the direct-type path, and the feature-scope fallback
still returned the inherited parameter, so ``request`` stayed resolved.
"""

import pytest

import sysmlpy as sp

SOURCE = """
package P {
    action def Job { in item request; }
    action work : Job { in item msg; item copy = VALUE; }
}
"""


@pytest.mark.parametrize(
    "value, expected",
    [
        ("msg", []),
        ("request", ["UNRESOLVED_EXPRESSION_IDENTIFIER"]),
        ("unknown", ["UNRESOLVED_EXPRESSION_IDENTIFIER"]),
    ],
)
def test_only_the_redefining_parameter_is_in_scope(value, expected):
    issues = sp.analyze(sp.loads(SOURCE.replace("VALUE", value)), style_checks=False)
    assert [issue.code for issue in issues.errors] == expected
    if expected:
        assert issues.errors[0].reference == value


def test_inherited_parameter_stays_in_scope_without_a_redefinition():
    source = """
    package P {
        action def Job { in item request; }
        action work : Job { item copy = request; }
    }
    """
    issues = sp.analyze(sp.loads(source), style_checks=False)
    assert [(issue.code, issue.reference) for issue in issues.errors] == []


def test_explicit_redefinition_also_hides_the_inherited_name():
    source = """
    package P {
        action def Job { in item request; }
        action work : Job { in item msg :>> request; item copy = request; }
    }
    """
    issues = sp.analyze(sp.loads(source), style_checks=False)
    assert [issue.code for issue in issues.errors] == [
        "UNRESOLVED_EXPRESSION_IDENTIFIER"
    ]
