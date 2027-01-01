"""A cyclic specialization must be reported, not crash the analyzer.

``tests/sysmlv2/validation/valid/Redefinition_OwningType_Cyclic_Gen.sysml`` declares
``part def A :> C;`` and ``part def C :> A, B;``. Walking specialization to find which
type defines a feature recursed through that cycle until the interpreter raised
``RecursionError``, so the whole analysis died with a traceback instead of naming the
cycle it had already detected.
"""

import os
import sys

sys.path.insert(
    0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
)

import sysmlpy  # noqa: E402
from sysmlpy.semantic import analyze  # noqa: E402

CYCLIC = """
package Cyclic {
  part def A :> C;
  part def B {
    part a : A;
  }
  part def C :> A, B {
    part a redefines B::a;
  }
}
"""


def test_cyclic_specialization_is_diagnosed_not_raised(tmp_path):
    path = tmp_path / "cyclic.sysml"
    path.write_text(CYCLIC)
    with open(path) as fh:
        model = sysmlpy.load(fh)

    issues = list(
        analyze(model, filename=str(path), style_checks=False)
    )  # must not raise

    codes = {getattr(i, "code", "?") for i in issues}
    assert "CYCLIC_SPECIALIZATION" in codes, codes


def test_cyclic_specialization_does_not_block_the_gate_by_default(tmp_path):
    """It is a real finding but not one of the codes measured clean on the corpus."""
    from sysmlpy.ci_check import STRUCTURAL_CODES

    assert "CYCLIC_SPECIALIZATION" not in STRUCTURAL_CODES
