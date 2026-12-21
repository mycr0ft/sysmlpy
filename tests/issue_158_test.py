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


def test_issue_158_anonymous_ends_distinguished():
    issues = _uncovered()
    anon = sorted(i.reference for i in issues[2:])
    assert anon == ["P::C(anonymous-1)", "P::C(anonymous-2)"]


def test_issue_158_never_renders_none():
    for issue in _uncovered():
        assert "None" not in issue.message
        assert "None" not in issue.reference


def test_issue_158_element_attached():
    for issue in _uncovered():
        assert issue.element is not None
