"""Issue #178: only the last comment or documentation entry survives."""

import sysmlpy


def _dump(body):
    return " ".join(
        sysmlpy.loads("package P { part def T { " + body + " } }").dump().split()
    )


def test_two_comments_both_kept():
    out = _dump("/* First */ /* Second */")
    assert "First" in out and "Second" in out


def test_documentation_and_comment_both_kept():
    out = _dump("doc /* First */ /* Second */")
    assert "First" in out and "Second" in out
