"""Issue #179: comments serialize as documentation and lose their names."""

import sysmlpy


def _dump(body):
    return " ".join(
        sysmlpy.loads("package P { part def T { " + body + " } }").dump().split()
    )


def test_block_comment_stays_a_comment():
    assert "comment /* Note */" in _dump("/* Note */")


def test_named_comment_keeps_name():
    assert "comment a /* Note */" in _dump("comment a /* Note */")


def test_documentation_stays_documentation():
    assert "doc /* Note */" in _dump("doc /* Note */")
