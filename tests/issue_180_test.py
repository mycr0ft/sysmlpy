"""Issue #180: documentation on an enumeration definition is dropped."""

import sysmlpy


def test_enum_def_keeps_documentation():
    first = " ".join(
        sysmlpy.loads("package P { enum def Color { doc /* Palette */ enum red; } }")
        .dump()
        .split()
    )
    assert "doc /* Palette */" in first
    assert "enum red;" in first
