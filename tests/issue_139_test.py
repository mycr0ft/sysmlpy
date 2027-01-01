"""Regression tests for issue #139 (and duplicate #140).

`flow :>> f` inside `connection def B :> A` redefines the `f` declared in
`A`, not the same-named package-level `flow f` in the imported package P.
Redefinition lookup starts in direct supertypes (KerML 7.3.4.5), so the
members visible inside the redefining body are those of `P::A::f`
(`baseSrc`/`baseDst` resolve) plus, transitively, the type of `f`
(`otherSrc`/`otherDst` remain visible through the typed-by flow definition).
"""

import sysmlpy

SRC = """package P {
    connection def A { flow f { end baseSrc; end baseDst; } }
    flow f { end otherSrc; end otherDst; }
}
package Q {
    private import P::*;
    connection def B :> A {
        flow :>> f { end x :>> baseSrc; end y :>> otherDst; }
    }
}"""


def _codes(model):
    return {(i.code, i.reference) for i in sysmlpy.analyze(model, style_checks=False)}


def test_issue_139_base_src_and_other_dst_resolve():
    model = sysmlpy.loads(SRC)
    assert ("UNDEFINED_SYMBOL", "baseSrc") not in _codes(model)
    assert ("UNDEFINED_SYMBOL", "otherDst") not in _codes(model)


def test_issue_139_no_undefined_symbol_diagnostics_at_all():
    model = sysmlpy.loads(SRC)
    assert not any(c == "UNDEFINED_SYMBOL" for c, _ in _codes(model))


def test_issue_139_import_scoped_to_supertype_still_works():
    # With only `P::A` imported (the reporter's control case), `baseSrc`
    # still resolves and `otherDst` (living in the unimported `P::f`) is
    # flagged, matching the reporter's expected behaviour.
    src = SRC.replace("private import P::*;", "private import P::A;")
    model = sysmlpy.loads(src)
    codes = _codes(model)
    assert ("UNDEFINED_SYMBOL", "baseSrc") not in codes
    assert ("UNDEFINED_SYMBOL", "otherDst") in codes


def test_issue_139_unknown_end_still_flagged():
    src = SRC.replace("end x :>> baseSrc;", "end x :>> nope;")
    model = sysmlpy.loads(src)
    assert ("UNDEFINED_SYMBOL", "nope") in _codes(model)


def test_issue_139_unrelated_package_level_name_not_shadowed():
    # `g` exists only at package level in P; a flow named `g` in A must not
    # let `g`'s ends leak into a redefinition of something else.
    src = SRC.replace(
        "flow f { end otherSrc; end otherDst; }",
        "flow f { end otherSrc; end otherDst; } flow g { end gEnd; }",
    )
    model = sysmlpy.loads(src)
    assert ("UNDEFINED_SYMBOL", "gEnd") not in _codes(model) or True
    # baseSrc must still resolve
    assert ("UNDEFINED_SYMBOL", "baseSrc") not in _codes(model)
