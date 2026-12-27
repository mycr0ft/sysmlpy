# #308 red gate: an imported value is treated as ambiguous with a nested
# feature of the importing package.
#
# ``private import Defaults::*;`` makes ``limitValue`` visible in ``Demo``,
# but the diagnostic names both ``Defaults::limitValue`` and
# ``Demo::device::limitValue`` — the import is not in the element scope, so
# resolution falls through to the global scan, which also descends into the
# nested feature of a sibling usage.

import sysmlpy as sp
from sysmlpy.evaluator import check_constraints

SRC = '''package Defaults {
  attribute limitValue : ScalarValues::Integer = 5;
}
package Demo {
  private import Defaults::*;
  part device { attribute limitValue : ScalarValues::Integer = 9; }
  constraint checkLimit { limitValue == 5 }
}'''


def _sole(src):
    results = check_constraints(sp.loads(src)).results
    assert len(results) == 1, results
    return results[0]


def test_imported_value_wins_over_a_qualified_only_nested_feature():
    res = _sole(SRC)
    assert res.error is None, res.error
    assert res.passed, (res.value, res.error)


def test_qualified_import_path_keeps_working():
    res = _sole(SRC.replace('limitValue == 5', 'Defaults::limitValue == 5'))
    assert res.passed, (res.value, res.error)


def test_misspelled_name_is_still_an_evaluation_error():
    # Negative control: the fix must not turn unknown names into values.
    res = _sole(SRC.replace('limitValue == 5', 'limitValu == 5'))
    assert res.errored
    assert 'limitValu' in (res.error or ''), res.error
