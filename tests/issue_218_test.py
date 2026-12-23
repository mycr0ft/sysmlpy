"""Issue #218: ends owned by an unnamed connection scope to their own container.

``_walk_element`` only opened a named child scope for a container that had a
name, so the ends of an UNNAMED ``connection {}`` block landed in the
enclosing part's namespace.  Two unrelated anonymous connections declaring
same-named ends then collided in that namespace, raising DUPLICATE_NAME for
``left``/``right``.  Each anonymous container now gets its own unnamed child
scope, so duplicate detection sees one namespace per connection.  Duplicates
declared inside a single connection still clash in that connection's scope.
"""
import sysmlpy


SRC_CROSS_CONNECTION = """package P {
    part def Assembly {
        part a; part b; part c;
        connection { end left ::> a; end right ::> b; }
        connection { end left ::> b; end right ::> c; }
    }
}"""

SRC_WITHIN_ONE_CONNECTION = """package P { part def A { part a; part b;
  connection { end left ::> a; end left ::> b; } } }"""


def _duplicate_names(src: str):
    model = sysmlpy.loads(src)
    return [
        (i.code, i.reference, i.message)
        for i in sysmlpy.analyze(model, style_checks=False)
        if i.code == "DUPLICATE_NAME"
    ]


def test_same_named_ends_in_unrelated_connections_clean():
    issues = _duplicate_names(SRC_CROSS_CONNECTION)
    assert issues == [], issues


def test_duplicate_end_within_one_connection_still_flagged():
    issues = _duplicate_names(SRC_WITHIN_ONE_CONNECTION)
    assert any(
        code == "DUPLICATE_NAME" and reference == "left"
        for code, reference, _ in issues
    ), issues
