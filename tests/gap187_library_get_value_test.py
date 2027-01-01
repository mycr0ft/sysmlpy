"""Issue #187 follow-up: a value defined in a ``library=`` file must be
visible to runtime name resolution, not just to import validation.

The reporter's model imports ``Katalog::*`` from a library directory and
defaults an attribute to ``priceA``, an attribute defined in ``Katalog``.
Since issue #185 the import resolves and ``analyze()`` is clean, but
``get_value()`` returned the reference text (``'priceA'``) instead of 640,
because the packages parsed from the library files never entered the
runtime object tree.

The fix merges the namespaces the source imports out of the library root
into the model (flagged ``is_library_namespace``), so the evaluation-time
name walk sees them.  The merged namespace becomes part of the model, so
``dump()`` carries it exactly once and a dump/reload round-trip reproduces
the same values without needing the library root again.
"""

import sysmlpy
from sysmlpy import check_constraints, evaluate_expression

KATALOG = """package Katalog {
    private import ScalarValues::*;
    attribute priceA : Real = 640;
}"""

# The reporter's case, verbatim.
USE = """package Use {
    private import ScalarValues::*;
    private import Katalog::*;
    part def P {
        attribute price : Real = priceA;
    }
}"""


def _lib(tmp_path, name="Katalog"):
    root = tmp_path / "lib"
    root.mkdir(exist_ok=True)
    (root / f"{name}.sysml").write_text(KATALOG)
    return root


def _values(model):
    return [
        (a.name, a.get_value())
        for p in model.packages
        for part in p.parts
        for a in part.attributes
    ]


# ---------------------------------------------------------------------------
# the reporter case
# ---------------------------------------------------------------------------


def test_library_default_resolves_through_library(tmp_path):
    """get_value() evaluates a default that names a library attribute."""
    model = sysmlpy.loads(USE, library=str(_lib(tmp_path)))
    assert _values(model) == [("price", 640)]


def test_same_source_default_still_resolves(tmp_path):
    """The single-source form keeps working (no library= involved)."""
    model = sysmlpy.loads(KATALOG + "\n" + USE)
    assert _values(model) == [("price", 640)]


def test_library_namespace_is_reachable_and_flagged(tmp_path):
    """The library package is a model member, flagged as a library one."""
    model = sysmlpy.loads(USE, library=str(_lib(tmp_path)))
    by_name = {p.name: p for p in model.packages}
    assert set(by_name) == {"Use", "Katalog"}
    assert by_name["Katalog"].is_library_namespace is True
    assert by_name["Use"].is_library_namespace is False
    # issue #198 invariant: merged members are reparented to this model
    assert by_name["Katalog"].parent is model


def test_dump_carries_the_merged_namespace_once(tmp_path):
    """dump() is self-contained: the merged namespace appears exactly once,
    so the dumped text reloads to the same values without a library root."""
    model = sysmlpy.loads(USE, library=str(_lib(tmp_path)))
    dumped = model.dump()
    assert dumped.count("package Katalog {") == 1
    reloaded = sysmlpy.loads(dumped)
    assert [p.name for p in reloaded.packages] == ["Use", "Katalog"]
    assert _values(reloaded) == [("price", 640)]


def test_without_library_the_name_stays_unresolved():
    """No library= means no merge, so the reference text is returned."""
    model = sysmlpy.loads(USE)
    assert _values(model) == [("price", "priceA")]


# ---------------------------------------------------------------------------
# constraint expressions
# ---------------------------------------------------------------------------


def test_library_constant_in_constraint_expression(tmp_path):
    """A constraint over the library constant evaluates to a real boolean."""
    source = """package Use {
    private import ScalarValues::*;
    private import Katalog::*;
    part def P {
        attribute price : Real = priceA;
        constraint budget { priceA > 600 }
    }
}"""
    model = sysmlpy.loads(source, library=str(_lib(tmp_path)))
    report = check_constraints(model)
    assert len(report.results) == 1
    assert not report.errored
    assert not report.failed
    assert report.results[0].value is True
    # parity with the single-source form, where nothing is merged
    same = sysmlpy.loads(KATALOG + "\n" + source)
    assert [r.value for r in check_constraints(same).results] == [True]


def test_library_constant_evaluates_standalone(tmp_path):
    """evaluate_expression(model=...) sees the merged namespace too."""
    model = sysmlpy.loads(USE, library=str(_lib(tmp_path)))
    assert evaluate_expression("priceA * 2", model=model) == 1280


# ---------------------------------------------------------------------------
# no duplicate namespaces
# ---------------------------------------------------------------------------


def test_package_in_source_and_library_is_not_duplicated(tmp_path):
    """A package defined by the source wins over the library copy."""
    root = _lib(tmp_path)  # lib/Katalog.sysml
    (tmp_path / "Katalog.sysml").write_text(KATALOG)
    model = sysmlpy.loads(KATALOG + "\n" + USE, library=str(root))
    names = [p.name for p in model.packages]
    assert names == ["Katalog", "Use"]
    assert [p.is_library_namespace for p in model.packages] == [False, False]
    assert _values(model) == [("price", 640)]


def test_repeated_loads_are_idempotent(tmp_path):
    """Merging the same library file twice adds no second package."""
    root = _lib(tmp_path)
    first = sysmlpy.loads(USE, library=str(root))
    second = sysmlpy.loads(USE, library=str(root))
    assert [p.name for p in second.packages] == [p.name for p in first.packages]
    assert _values(second) == _values(first) == [("price", 640)]


def test_library_root_accepted_as_path_object(tmp_path):
    """A Path (not just str) works for the library root."""
    root = _lib(tmp_path)
    model = sysmlpy.loads(USE, library=root)
    assert _values(model) == [("price", 640)]


def test_missing_library_root_is_harmless(tmp_path):
    """A nonexistent library root leaves resolution as it was."""
    model = sysmlpy.loads(USE, library=str(tmp_path / "absent"))
    assert _values(model) == [("price", "priceA")]


# ---------------------------------------------------------------------------
# issue #185 validation is unaffected
# ---------------------------------------------------------------------------


def test_analyze_import_validation_still_passes(tmp_path):
    """The merge does not introduce new analyzer findings (issue #185)."""
    root = _lib(tmp_path)
    (root / "Use.sysml").write_text(USE)
    model = sysmlpy.loads(USE, library=str(root))
    codes = {issue.code for issue in sysmlpy.analyze(model).errors}
    assert "UNRESOLVED_IMPORT" not in codes
    assert "UNRESOLVED_EXPRESSION_IDENTIFIER" not in codes
    assert not codes
