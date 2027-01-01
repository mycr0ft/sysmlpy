"""Issue #348: a succession declared directly in a package must survive dump().

``first a then b;`` parses into a ``SuccessionAsUsageContext``, but the
package-member dispatcher (``_visit_usage_element_dict_impl``) had no branch
for it and returned ``None``: the ``PackageMember`` never reached the grammar
dict, so ``Model.dump()`` emitted only the two actions and the explicit
ordering was lost.  The nested-body visitor already routes the same context
through ``_make_succession_as_usage_dict``; the package path must reuse that
factory.

Each round-trip assertion also re-loads the emitted text: the loss must not
merely move to the second dump.
"""

import sysmlpy as sp

BARE = "package P { action a; action b; first a then b; }"
NAMED = "package P { action a; action b; succession first a then b; }"
NESTED_PACKAGE = "package Outer { package P { action a; action b; first a then b; } }"
DEF_BODY_CONTROL = (
    "package P { action def Job { action a; action b; first a then b; } }"
)
PLAIN_CONTROL = "package P { action a; action b; }"


def _dump(source):
    """Dump ``source`` with runs of whitespace collapsed to one space."""
    return " ".join(sp.loads(source).dump().split())


def test_package_level_succession_survives_dump():
    assert "first a then b;" in _dump(BARE)


def test_package_level_succession_dump_is_stable_across_a_reload():
    first = _dump(BARE)
    assert _dump(first) == first


def test_named_succession_spelling_survives_dump():
    assert "succession first a then b;" in _dump(NAMED)
    first = _dump(NAMED)
    assert _dump(first) == first


def test_succession_inside_a_nested_package_survives_dump():
    assert "first a then b;" in _dump(NESTED_PACKAGE)


def test_definition_body_control_still_retains_the_succession():
    # Different visitor path (nested body -> _make_succession_as_usage_dict);
    # must keep working.
    assert "first a then b;" in _dump(DEF_BODY_CONTROL)


def test_plain_action_members_still_dump():
    # Negative control: the action member branch must be untouched.
    assert _dump(PLAIN_CONTROL) == "package P { action a; action b; }"
