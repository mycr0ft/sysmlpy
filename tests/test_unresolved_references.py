"""Unresolved references must be errors, and the corpus must stay quiet.

The motivating case came from a real model: an ``allocate source.wheels to
target.spareWheel`` whose ends cannot resolve, in a file that ``sysmlpy.load``
returned happily with zero messages. Parsing is not validation, so the fix has two
parts, and both are pinned here:

1. the analyzer names the defect (``ALLOCATION_ENDPOINT_UNRESOLVED``), and
2. the CI gate blocks on it by default, without anyone passing ``--semantic strict``.

The third test guards the other direction: a qualified name in a redefinition
(``redefines FuelTankAssembly::fuelTankPort`` written inside a part typed by
``FuelTankAssembly``) is an absolute reference, not a chain through the context, and
treating it as a chain produced false ``INCOMPATIBLE_FEATURE_CHAIN`` errors on a
corpus file the specification says is valid.
"""

import os
import sys

import pytest

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
)

import sysmlpy  # noqa: E402
from sysmlpy.semantic import analyze  # noqa: E402
from sysmlpy.ci_check import STRUCTURAL_CODES, run_check  # noqa: E402

UNRESOLVED = """
package Unres {
  part def Wheel;
  part def Vehicle {
    part wheels[1..4] : Wheel;
  }
  part def Axle;
  allocation def BadAlloc {
    end :>> source : Wheel;
    end :>> target : Wheel;
    allocate source.wheels to target.spareWheel;
  }
  connection nope connect axleA to ghost;
  part def AxleHolder { part axleA : Axle; }
}
"""

RESOLVED = """
package Res {
  part def Wheel;
  part def Vehicle {
    part wheels[1..4] : Wheel;
    part spareWheel : Wheel;
  }
  allocation def GoodAlloc {
    end :>> source : Vehicle;
    end :>> target : Vehicle;
    allocate source.wheels to target.spareWheel;
  }
}
"""


def _codes(text, name):
    with open(name, "w") as fh:
        fh.write(text)
    with open(name) as fh:
        model = sysmlpy.load(fh)
    return {
        getattr(i, "code", "?")
        for i in analyze(model, filename=name, style_checks=False)
        if i.severity == "error"
    }


def test_unresolvable_allocation_endpoints_are_errors(tmp_path):
    codes = _codes(UNRESOLVED, str(tmp_path / "unres.sysml"))
    assert "ALLOCATION_ENDPOINT_UNRESOLVED" in codes


def test_unresolvable_connector_end_is_an_error(tmp_path):
    codes = _codes(UNRESOLVED, str(tmp_path / "unres.sysml"))
    assert "UNRESOLVED_CONNECTOR_END" in codes


def test_resolvable_allocation_endpoints_are_quiet(tmp_path):
    codes = _codes(RESOLVED, str(tmp_path / "res.sysml"))
    assert "ALLOCATION_ENDPOINT_UNRESOLVED" not in codes


def test_the_gate_blocks_by_default(tmp_path):
    (tmp_path / "unres.sysml").write_text(UNRESOLVED)
    result = run_check([str(tmp_path)])
    assert result.semantic_mode == "structural"
    assert result.exit_code == 1, result.as_text()
    assert any(
        f.code == "ALLOCATION_ENDPOINT_UNRESOLVED" for f in result.structural_errors
    )


def test_advisory_blocks_nothing_but_still_reports(tmp_path):
    (tmp_path / "unres.sysml").write_text(UNRESOLVED)
    result = run_check([str(tmp_path)], semantic="advisory")
    assert result.exit_code == 0
    assert result.semantic_errors, "advisory mode must still report the finding"


def test_clean_model_passes_the_default_gate(tmp_path):
    (tmp_path / "res.sysml").write_text(RESOLVED)
    result = run_check([str(tmp_path)])
    assert result.exit_code == 0, result.as_text()


def test_structural_codes_are_the_measured_ones():
    """The set that blocks by default is small, named, and justified by measurement."""
    assert set(STRUCTURAL_CODES) == {
        "ALLOCATION_ENDPOINT_UNRESOLVED",
        "UNRESOLVED_CONNECTOR_END",
        "UNRESOLVED_INTERFACE_END",
        "INCOMPATIBLE_FEATURE_CHAIN",
    }
    # the library-dependent classes must never block by default
    for code in (
        "UNDEFINED_SYMBOL",
        "UNRESOLVED_IMPORT",
        "UNRESOLVED_EXPRESSION_IDENTIFIER",
    ):
        assert code not in STRUCTURAL_CODES


def test_qualified_redefinition_target_is_not_a_feature_chain():
    """A corpus model the specification calls valid must not report a chain error.

    ``redefines FuelTankAssembly::fuelTankPort`` inside a part typed by
    ``FuelTankAssembly`` names the port on the definition. Walking the chain against
    the context made the first segment look like a missing feature of its own type.
    """
    fixture = os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
        "sysmlv2",
        "validation",
        "valid",
        "BindingConnector_redefined.sysml",
    )
    if not os.path.exists(fixture):
        pytest.skip("corpus fixture not present")
    with open(fixture) as fh:
        model = sysmlpy.load(fh)
    codes = {
        getattr(i, "code", "?")
        for i in analyze(model, filename=fixture)
        if i.severity == "error"
    }
    assert "INCOMPATIBLE_FEATURE_CHAIN" not in codes, codes
