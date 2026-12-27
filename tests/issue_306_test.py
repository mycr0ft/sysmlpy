# #306 red gate: a calc-local attribute initializer ignores the bound argument.
#
# With ``in x : Group`` bound to ``g``, ``attribute levels : Integer[2] =
# x.sensors.level`` is refused with "Feature 'sensors' has multiplicity
# [2..2] — cannot select a single value", i.e. the chain descends into the
# parameter's DECLARED type instead of the bound occurrence and never
# flattens a collection.  The same chain in argument position
# (``sum(x.sensors.level)``) passes, a literal ``(2, 3)`` initializer passes,
# and a concrete-instance chain ``g.sensors.level`` passes — so the defect is
# the calc-parameter chain in initializer position only.

import sysmlpy as sp
from sysmlpy.evaluator import check_constraints

BODY = '''package Demo {
  private import ScalarValues::*;
  private import IntegerFunctions::sum;
  part def Sensor { attribute level : Integer; }
  part def Group { part sensors[2] ordered : Sensor; }
  part g : Group {
    part a : Sensor { attribute :>> level = 2; }
    part b : Sensor { attribute :>> level = 3; }
    part :>> sensors = (a, b);
  }
  calc def Total {
    in x : Group;
    %s
  }
  constraint checkTotal { Total(g) == 5 }
}'''

INIT = ('attribute levels : Integer[2] = x.sensors.level;\n'
        '    return result : Integer = sum(levels);')
NO_MULT = ('attribute levels = x.sensors.level;\n'
           '    return result : Integer = sum(levels);')
INLINE = 'return result : Integer = sum(x.sensors.level);'


def _sole(src):
    results = check_constraints(sp.loads(src)).results
    assert len(results) == 1, results
    return results[0]


def test_calc_local_initializer_uses_the_bound_argument():
    res = _sole(BODY % INIT)
    assert res.error is None, res.error
    assert res.passed, (res.value, res.error)


def test_initializer_without_a_declared_multiplicity_also_passes():
    res = _sole(BODY % NO_MULT)
    assert res.error is None, res.error
    assert res.passed, (res.value, res.error)


def test_inline_argument_position_still_passes():
    # Negative control: this form already works today and must not regress.
    res = _sole(BODY % INLINE)
    assert res.error is None, res.error
    assert res.passed, (res.value, res.error)
