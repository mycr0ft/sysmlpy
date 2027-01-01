"""Issue #50: wildcard import of a nested package made visible by an import.

``private import CatalogX::*`` puts the package ``OptionsX`` in scope, but
``_find_namespace_table``'s single-name branch only consulted
``from_table._children`` (plus the same lookup on the owner), so
``private import OptionsX::*`` failed even though the NAME resolved: the
members live in the declaring scope's table, not in the importing one.
"""

from sysmlpy import analyze, loads

SOURCE = """
package CatalogX {
    package OptionsX {
        part def WidgetX;
    }
}
package ClientX {
    private import CatalogX::*;
    private import OptionsX::*;
    part sample : WidgetX;
}
"""

MISSING_FIRST_IMPORT = SOURCE.replace("    private import CatalogX::*;\n", "")


def codes(source):
    return sorted(
        (issue.code, issue.reference)
        for issue in analyze(loads(source), style_checks=False)
    )


def test_unqualified_nested_import_resolves():
    assert codes(SOURCE) == []


def test_qualified_spelling_still_resolves():
    text = SOURCE.replace("import OptionsX::*", "import CatalogX::OptionsX::*")
    assert codes(text) == []


def test_without_first_import_the_name_is_unresolved():
    assert codes(MISSING_FIRST_IMPORT) == [
        ("UNDEFINED_SYMBOL", "WidgetX"),
        ("UNRESOLVED_IMPORT", "OptionsX"),
    ]
