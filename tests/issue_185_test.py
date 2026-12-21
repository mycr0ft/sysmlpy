"""Issue #185: ``loads(s, library=...)`` does not resolve an import of a
package defined in another file in that directory (UNRESOLVED_IMPORT).

The ``library`` parameter was threaded from ``loads`` down to the ANTLR
parser and silently dropped.  The fix records the library path(s) on the
Model at load time and lets ``analyze(model)`` use them as default
library roots when the caller does not pass ``library=`` explicitly.
"""

import sysmlpy

KATALOG = """package Katalog {
    private import ScalarValues::*;
    attribute priceA : Real = 640;
}"""

USE = """package Use {
    private import ScalarValues::*;
    private import Katalog::*;
    part def P {
        attribute price : Real = priceA;
    }
}"""


def _write_library(tmp_path):
    (tmp_path / "Katalog.sysml").write_text(KATALOG)
    (tmp_path / "Use.sysml").write_text(USE)


def _error_codes(model):
    return {i.code for i in sysmlpy.analyze(model).errors}


def test_library_directory_resolves_import(tmp_path, monkeypatch):
    """A same-directory .sysml import resolves via loads(library=<dir>)."""
    _write_library(tmp_path)
    monkeypatch.chdir(tmp_path)
    model = sysmlpy.loads(USE, library=".")
    codes = _error_codes(model)
    assert "UNRESOLVED_IMPORT" not in codes
    assert "UNRESOLVED_EXPRESSION_IDENTIFIER" not in codes
    assert not codes


def test_library_directory_without_chdir(tmp_path):
    """The library path itself locates the file; cwd is irrelevant."""
    _write_library(tmp_path)
    model = sysmlpy.loads(USE, library=str(tmp_path))
    assert not _error_codes(model)


def test_bundled_standard_library_still_resolves(tmp_path):
    """ScalarValues keeps resolving alongside the load-time library."""
    _write_library(tmp_path)
    model = sysmlpy.loads(USE, library=tmp_path)
    codes = _error_codes(model)
    assert "UNRESOLVED_IMPORT" not in codes


def test_explicit_analyze_library_wins(tmp_path):
    """An explicit analyze(library=...) argument overrides the recorded one."""
    model = sysmlpy.loads(USE)  # no library recorded
    issues = sysmlpy.analyze(model, library=tmp_path)
    codes = {i.code for i in issues.errors}
    assert "UNRESOLVED_IMPORT" not in codes


def test_model_without_library_records_nothing():
    """loads() without library leaves no recorded paths (bundled default)."""
    model = sysmlpy.loads(KATALOG)
    assert getattr(model, "_load_library_paths", None) is None
