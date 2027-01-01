"""Issue #177: empty documentation dropped when a sibling member exists."""

import sysmlpy


def test_empty_documentation_survives_sibling():
    first = " ".join(
        sysmlpy.loads("package P { part def T { doc /**/ part p; } }").dump().split()
    )
    assert "doc /**/" in first
    assert "part p;" in first
