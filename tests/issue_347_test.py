"""Issue #347: a binding declared directly in a package must survive dump().

``bind a = b;`` parses into a ``BindingConnectorAsUsageContext``, but the
package-member dispatcher (``_visit_usage_element_dict_impl``) had no branch
for it and returned ``None``: the ``PackageMember`` never reached the grammar
dict, so ``Model.dump()`` emitted only the two attributes.  The nested-body
visitor already routes the same context through
``_make_binding_connector_dict``; the package path must reuse that factory.

Each round-trip assertion also re-loads the emitted text: the loss must not
merely move to the second dump.
"""

import sysmlpy as sp

BARE = "package P { attribute a; attribute b; bind a = b; }"
NAMED = "package P { attribute a; attribute b; binding eq bind a = b; }"
NESTED_PACKAGE = "package Outer { package P { attribute a; attribute b; bind a = b; } }"
DEF_BODY_CONTROL = (
    "package P { part def Box { attribute a; attribute b; bind a = b; } }"
)
PLAIN_CONTROL = "package P { attribute a; attribute b; }"


def _dump(source):
    """Dump ``source`` with runs of whitespace collapsed to one space."""
    return " ".join(sp.loads(source).dump().split())


def test_package_level_bind_survives_dump():
    assert "bind a = b;" in _dump(BARE)


def test_package_level_bind_dump_is_stable_across_a_reload():
    first = _dump(BARE)
    assert _dump(first) == first


def test_named_binding_spelling_survives_dump():
    assert "binding eq bind a = b;" in _dump(NAMED)
    first = _dump(NAMED)
    assert _dump(first) == first


def test_binding_inside_a_nested_package_survives_dump():
    assert "bind a = b;" in _dump(NESTED_PACKAGE)


def test_definition_body_control_still_retains_the_binding():
    # Different visitor path (nested body -> _make_binding_connector_dict);
    # must keep working.
    assert "bind a = b;" in _dump(DEF_BODY_CONTROL)


def test_plain_attribute_members_still_dump():
    # Negative control: the attribute branch must be untouched.
    assert _dump(PLAIN_CONTROL) == "package P { attribute a; attribute b; }"
