# #307 red gate: a collection initializer resolves sibling names outside its
# declaring scope.
#
# ``ref part sensors[2] ordered : Sensor = (a, b);`` inside ``Rack`` is
# reported as "Ambiguous name 'a' — defined in ['Demo::Other::a',
# 'Demo::Rack::a']".  ``Rack::a`` only reaches the diagnostic through the
# global namespace scan, so the initializer is not evaluated in ``Rack``'s
# scope and no owner-first precedence applies.

import sysmlpy as sp
from sysmlpy.evaluator import check_constraints

SRC = '''package Demo {
  private import ScalarValues::*;
  private import IntegerFunctions::sum;
  part def Sensor { attribute level : Integer; }
  part def Rack {
    part a : Sensor { attribute :>> level = 2; }
    part b : Sensor { attribute :>> level = 3; }
    ref part sensors[2] ordered : Sensor = (a, b);
  }
  part def Other { part %s : Sensor { attribute :>> level = 9; } }
  part rack : Rack;
  constraint checkTotal { sum(rack.sensors.level) == 5 }
}'''


def _sole(src):
    results = check_constraints(sp.loads(src)).results
    assert len(results) == 1, results
    return results[0]


def test_sibling_definition_does_not_shadow_the_declaring_owner():
    res = _sole(SRC % 'a')
    assert res.error is None, res.error
    assert res.passed, (res.value, res.error)


def test_renaming_the_sibling_still_passes():
    # Control: the reporter's workaround, which must keep working.
    res = _sole(SRC % 'a2')
    assert res.passed, (res.value, res.error)


def test_a_genuinely_unknown_name_is_still_reported():
    # Negative control: scope tightening must not silence unknown names.
    # Run without the sibling clash so the ambiguity mask is absent.
    res = _sole((SRC % 'a2').replace('(a, b)', '(a, zz)'))
    assert res.errored
    assert 'zz' in (res.error or ''), res.error
