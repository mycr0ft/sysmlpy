"""Issue #336: a subsetting feature is typed by what it subsets.

``part def Sensor { attribute x :> values; }`` declares no type for ``x``:
its contract is the type of ``values``, which is a ``Real`` in the enclosing
package.  The chain walk found no declared type for ``x`` and fell back to
the type of the *owner* (``Sensor``), so ``y = s.x; take(y)`` was rejected.

Subsetting is subtyping, so the type is inherited along ``:>`` -- and only
along it: a feature that writes a type, or a genuinely wrong argument, still
behaves exactly as before.
"""

import sysmlpy as sp

CODE = "CALC_INCOMPATIBLE_ARGUMENT"

REPRODUCER = """
package P {
  private import ScalarValues::*;
  attribute values : Real;
  part def Sensor { attribute x :> values; }
  calc def take { in v : Real; return : Real = v; }
  calc def test {
    in s : Sensor;
    y = s.x;
    return : Real = take(y);
  }
}
"""


def _flags(source):
    return [
        issue
        for issue in sp.analyze(sp.loads(source), style_checks=False)
        if issue.code == CODE
    ]


def test_subsetting_feature_inherits_the_subsetted_type():
    assert _flags(REPRODUCER) == []


def test_control_explicitly_typed_feature_is_accepted():
    """Writing ``x : Real`` was already clean; inheritance must match it."""
    source = """
package P {
  private import ScalarValues::*;
  attribute values : Real;
  part def Sensor { attribute x : Real; }
  calc def take { in v : Real; return : Real = v; }
  calc def test { in s : Sensor; y = s.x; return : Real = take(y); }
}
"""

    assert _flags(source) == []


def test_control_untyped_feature_is_not_guessed():
    """No declared type and no subsetting: no type, hence no report."""
    source = """
package P {
  private import ScalarValues::*;
  part def Sensor { attribute x; }
  calc def take { in v : Real; return : Real = v; }
  calc def test { in s : Sensor; y = s.x; return : Real = take(y); }
}
"""

    assert _flags(source) == []


def test_control_wrong_argument_still_fails():
    source = """
package P {
  private import ScalarValues::*;
  attribute values : Real;
  part def Sensor { attribute x :> values; }
  calc def take { in v : Real; return : Real = v; }
  calc def test { in s : Sensor; return : Real = take(s); }
}
"""

    flags = _flags(source)

    assert [issue.code for issue in flags] == [CODE]
    assert "of type 'Sensor'" in flags[0].message
