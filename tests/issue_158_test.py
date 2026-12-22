"""Regression test for issue #158: every REQUIREMENT_UNCOVERED diagnostic
must stay attributable to its source declaration.  Like-named requirements
in different scopes resolve to their qualified paths, each diagnostic
carries its source element, and anonymous requirements (e.g. connection
ends) get a distinguishing ordinal with the owner path instead of the
literal string ``None``.
"""

import sysmlpy as sp

_MODEL = """
package P {
    requirement r;
    part def D { requirement r; }
    part def X { requirement; }
    connection def C {
        end requirement;
        end requirement;
    }
}
"""


def _uncovered():
    model = sp.loads(_MODEL)
    return [
        issue for issue in sp.analyze(model, style_checks=False)
        if issue.code == "REQUIREMENT_UNCOVERED"
    ]


def test_issue_158_named_requirements_distinguished():
    issues = _uncovered()
    named = sorted(i.reference for i in issues[:2])
    assert named == ["P::D::r", "P::r"]


def test_issue_158_anonymous_usages_distinguished():
    """Anonymous non-end requirement usages keep a distinguishing ordinal.

    #211 dropped anonymous formal ends (role names, never satisfiable)
    out of coverage; the #158 guarantee itself moved onto the anonymous
    usage in ``part def X`` shown above: still ``X(anonymous-1)``, never
    the literal ``None``.
    """
    anon = sorted(i.reference for i in _uncovered()
                  if "(anonymous" in i.reference)
    assert anon == ["P::X(anonymous-1)"]


def test_issue_158_never_renders_none():
    for issue in _uncovered():
        assert "None" not in issue.message
        assert "None" not in issue.reference


def test_issue_158_element_attached():
    for issue in _uncovered():
        assert issue.element is not None
