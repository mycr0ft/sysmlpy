"""Issue #176: attribute documentation lost when the attribute has a child."""

import sysmlpy


def test_attribute_doc_survives_child():
    dump = " ".join(
        sysmlpy.loads("package P { attribute x { doc /* Keep */ attribute y; } }")
        .dump()
        .split()
    )
    assert "doc /* Keep */" in dump
    assert sysmlpy.loads(dump).find_one("x").doc == "Keep"
