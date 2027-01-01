# #309 red gate: static type checking for calculation arguments.
#
# The reporter asks analyze() to flag an argument whose static type is
# incompatible with the declared parameter type (including collection
# elements), and to stay silent when the type cannot be determined.  Today
# no such check exists: ``grep -c 'incompatible|expected type|actual type'
# evaluator.py`` is 0 and semantic.py's type vocabulary covers operators,
# units, subsetting/redefinition and feature chains only.

import sysmlpy as sp

SRC = """package Demo {
  private import SI::*;
  part def Device;
  calc def CountDevices {
    in devices : Device[*];
    return n : ScalarValues::Natural = SequenceFunctions::size(devices);
  }
  analysis sample {
    subject device : Device;
    componentsHere = (%s);
    quantityHere = CountDevices(componentsHere);
  }
}"""


def _errors(src):
    return [i for i in sp.analyze(sp.loads(src)) if i.severity == "error"]


def test_incompatible_collection_element_is_reported():
    errs = _errors(SRC % "device, lm")
    assert errs, "expected a type error for the SI lumen element"
    text = " ".join(f"{i.code} {i.message}" for i in errs)
    for needle in ("CountDevices", "devices"):
        assert needle in text, text


def test_direct_incompatible_argument_is_reported():
    errs = _errors(SRC % "lm")
    assert errs, "expected a type error for CountDevices(lm)"


def test_compatible_argument_stays_clean():
    # Negative control: a correct call must not be reported.
    assert _errors(SRC % "device") == []
