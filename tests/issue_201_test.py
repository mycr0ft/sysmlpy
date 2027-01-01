"""Regression test for issue #201.

``private import KerML::*;`` must re-export ``Kernel``/``Core``/``Root`` and
their members through the public import chain.  The KerML visitor-dict table
builder registers 3 direct entries and zero imported ones, so ``Element`` and
``Feature`` warn ``IMPLICIT_LIBRARY_IMPORT`` despite the import.
"""

import sysmlpy as sp


def _warned(import_clause):
    src = f"package P {{ {import_clause} calc def C {{ in e : Element; in f : Feature; }} }}"
    return sorted(
        i.reference
        for i in sp.analyze(sp.loads(src), style_checks=False)
        if i.code == "IMPLICIT_LIBRARY_IMPORT"
    )


def test_kerml_star_import_reexports_public_chain():
    assert _warned("private import KerML::*;") == []


def test_direct_namespace_imports_clean():
    assert (
        _warned("private import KerML::Root::*; private import KerML::Core::*;") == []
    )


def test_no_import_keeps_advisory():
    assert _warned("") == ["Element", "Feature"]
