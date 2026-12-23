"""Regression tests for issue #239: a quoted declared-unit symbol
(``<'pt'> pitch``) never satisfies a quoted use site (``1 ['pt']``).

Mechanism: the collector registered the conversion in ``units`` keyed by
the declared short name *with its quote characters* (``"'pt'"``), while
the use site's unit name is normalized by stripping quotes (#230), so
the lookup missed and pint's stock ``pt`` (typographic point, not the
model's ``2 m`` convention) answered instead — silently returning
``False`` for a constraint that must pass.

Fix: unit registry keys are normalized to the bare symbol, the same
normalization the use site applies.
"""

import sysmlpy as sp

_REPRO = """
package P {
  private import SI::*;
  private import ISQ::*;
  private import MeasurementReferences::*;
  attribute <'pt'> pitch : LengthUnit {
    :>> unitConversion : ConversionByConvention {
      :>> referenceUnit = m;
      :>> conversionFactor = 2.0;
    }
  }
  attribute a = 1 ['pt'];
  attribute b = 2 [m];
  assert constraint { a == b }
}
"""


def _single(src):
    results = sp.check_constraints(sp.loads(src)).results
    assert len(results) == 1, [r.expression_text for r in results]
    return results[0]


def test_issue_239_quoted_decl_and_use_convert():
    r = _single(_REPRO)
    assert (r.value, r.error) == (True, None), (r.value, r.error)


def test_issue_239_quoted_decl_plain_use():
    """The declaration's quotes must not leak into use-site matching: a
    bare ``[pt]`` use with a ``<'pt'>`` declaration must also convert."""
    r = _single(_REPRO.replace("1 ['pt']", "1 [pt]"))
    assert (r.value, r.error) == (True, None), (r.value, r.error)


def test_issue_239_misspelled_quoted_unit_still_unknown():
    """Negative control: the quotes carry no meaning, but a name that was
    never declared still must not resolve."""
    r = _single(_REPRO.replace("1 ['pt']", "1 ['ptq']"))
    assert r.value is None
    assert r.error
