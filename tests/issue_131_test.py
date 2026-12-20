"""Regression tests for issue #131 — diagnostics depended on the order the
files were loaded in.

::

    package <A> Alpha { part def Box { part onlyA; } }
    package Beta      { part def Box { part onlyB; } }
    part p : A::Box { part :>> onlyA; part :>> onlyB; }

``<A>`` is a *short name* for ``Alpha``, so ``A::Box`` names ``Alpha::Box``.
The definition index only knew ``Alpha::Box``, so the qualified reference gave
no match, was reduced to its last segment ``Box``, and matched whichever
``Box`` had been registered first.  With ``beta.sysml`` loaded first that is
``Beta::Box``: ``:>> onlyA`` was then reported undefined and ``:>> onlyB``
resolved — the mirror image of the answer in the other order, and the wrong
answer either way.  ``onlyA`` exists, so ``onlyB`` is the one that must be
reported, in every order.  OpenSysML reports ``onlyB`` in all three.

The fix is index-side: a namespace's declared short name is recorded, and both
the definition-key lookup and the feature-scope type lookup honour a qualified
name before falling back to its leaf.
"""
import pytest

import sysmlpy
from sysmlpy.project import load_files
from sysmlpy.semantic import SymbolTable

ALPHA = "package <A> Alpha { part def Box { part onlyA; } }"
BETA = "package Beta { part def Box { part onlyB; } }"
TAIL = "part p : A::Box { part :>> onlyA; part :>> onlyB; }"
#: the reporting model puts the usage inside the package that declares `<A>`
ALPHA_WITH_USAGE = ("package <A> Alpha { part def Box { part onlyA; }\n"
                    + TAIL + " }")


def _issues_order(tmp_path, files):
    paths = []
    for index, text in enumerate(files):
        path = tmp_path / ("%d_%d.sysml" % (index, abs(hash(text)) % 1000))
        path.write_text(text + "\n", encoding="utf-8")
        paths.append(str(path))
    issues = sysmlpy.analyze(load_files(paths), style_checks=False)
    return [(issue.code, issue.reference) for issue in issues]


@pytest.mark.parametrize("order", [
    (ALPHA_WITH_USAGE, BETA),
    (BETA, ALPHA_WITH_USAGE),
])
def test_redefinition_target_reported_independently_of_load_order(tmp_path, order):
    issues = _issues_order(tmp_path, order)
    assert issues == [("UNDEFINED_SYMBOL", "onlyB")], order


def test_short_name_qualified_reference_resolves_to_the_named_package(tmp_path):
    alpha = tmp_path / "alpha.sysml"
    alpha.write_text(ALPHA_WITH_USAGE + "\n", encoding="utf-8")
    beta = tmp_path / "beta.sysml"
    beta.write_text(BETA + "\n", encoding="utf-8")

    for files in ([str(beta), str(alpha)], [str(alpha), str(beta)]):
        table = SymbolTable()
        table.build_from_model(load_files(files), [])
        assert table.resolve_definition_key("A::Box") == "Alpha::Box", files
        assert table.definition_info("A::Box")["features"] == {"onlyA"}, files


def test_plain_definition_without_short_name_unaffected():
    source = ("package Alpha { part def Box { part onlyA; }\n"
              "part p : Alpha::Box { part :>> onlyA; } }")
    assert [i.code for i in sysmlpy.analyze(sysmlpy.loads(source),
                                           style_checks=False)] == []
