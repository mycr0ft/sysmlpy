"""Issue #237: nested redefinitions through subsetting lose their type scope.

``_context_types_for_resolution`` reaches a nested ``:>>`` body by walking
enclosing usages.  For an enclosing usage with no declaration of its own,
``_feature_scope_types`` follows subsetting/redefinition to inherit a type,
but ``_redefined_declaration_in_enclosing_types``'s sibling branch consults
only ``_get_element_types(parent)`` — the *declared* type.  An untyped
``snapshot now :> rack`` therefore contributes no scope, the innermost
``part :>> pin`` never sees ``Board::pin``, and ``UNDEFINED_SYMBOL`` fires.
The same gap lets
``_resolve_feature_by_name`` fall back to a same-named import, so
``Lib::board : Other`` lends ``Other``'s members to a body that
redefines ``Rack::slot::board`` (the #216 class of leak).

Fixed by consulting ``_feature_scope_types(parent, ...)`` (with a fresh
visited set and bumped depth) in that branch, so subsetting- and
redefinition-derived types supply the scope before the import fallback;
the controls pin that a genuinely missing member and the import leak
both stay errors.
"""

import sysmlpy

_LIB = """package Lib { part def Other { part marker; } part board : Other; }
package P {
  private import Lib::*;
  part def Board { part pin; }
  part def Rack { part slot { part board : Board; } }
  part site {
    part rack : Rack;
    %s {
      part :>> slot { part :>> board { part :>> pin; } }
    }
  }
}
"""


def _errors(source):
    model = sysmlpy.loads(source)
    return sorted(
        issue.reference
        for issue in sysmlpy.analyze(model, style_checks=False)
        if issue.severity == "error"
    )


def test_redefinition_chain_through_untyped_subsetting():
    """``snapshot now :> rack`` supplies Rack via subsetting (reported)."""
    assert _errors(_LIB % "snapshot now :> rack") == []


def test_redefinition_chain_through_typed_subsetting():
    """Control: the declared form ``snapshot now : Rack :> rack`` resolves."""
    assert _errors(_LIB % "snapshot now : Rack :> rack") == []


def test_missing_member_still_undefined():
    """Control: a member absent from Board is still an error."""
    source = (_LIB % "snapshot now :> rack").replace(
        "part :>> pin;", "part :>> pxin;"
    )
    assert _errors(source) == ["pxin"]


def test_import_does_not_supply_redefined_body_members():
    """Control: ``marker`` exists only on the unrelated imported board."""
    source = (_LIB % "snapshot now :> rack").replace(
        "part :>> pin;", "part :>> marker;"
    )
    assert _errors(source) == ["marker"]
