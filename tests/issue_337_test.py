"""Issue #337: ``:>`` on a calc return and on a body-local feature.

``calc def measure { in s : Sensor; return :> values = s.x; }`` types its
return by what it subsets -- ``values : Real`` -- and ``y :> values =
measure(s)`` does the same for the body-local ``y``.  Neither writes a
``: Type`` of its own, so both fell through to the value expression's
operands and ``take(y)`` saw a ``Sensor``.

Both paths honour subsetting now: the return-type resolution and the
body-local member resolution, with the value expression only as a fallback
for a return parameter that writes neither.
"""

import sysmlpy as sp

CODE = "CALC_INCOMPATIBLE_ARGUMENT"

REPRODUCER = """
package P {
  private import ScalarValues::*;
  attribute values : Real;
  part def Sensor { attribute x : Real; }
  calc def take { in v : Real; return : Real = v; }
  calc def measure { in s : Sensor; return :> values = s.x; }
  calc def test {
    in s : Sensor;
    y :> values = measure(s);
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


def test_subsetting_return_and_body_local_feature_are_typed():
    assert _flags(REPRODUCER) == []


def test_control_calc_return_subsetting_alone():
    """Only ``measure`` subsets; ``y`` is a plain alias of the call."""
    source = """
package P {
  private import ScalarValues::*;
  attribute values : Real;
  part def Sensor { attribute x : Real; }
  calc def take { in v : Real; return : Real = v; }
  calc def measure { in s : Sensor; return :> values = s.x; }
  calc def test { in s : Sensor; y = measure(s); return : Real = take(y); }
}
"""

    assert _flags(source) == []


def test_control_body_local_feature_subsetting_alone():
    """Only ``y`` subsets; the callee writes an explicit ``: Real``."""
    source = """
package P {
  private import ScalarValues::*;
  attribute values : Real;
  part def Sensor { attribute x : Real; }
  calc def take { in v : Real; return : Real = v; }
  calc def measure { in s : Sensor; return : Real = s.x; }
  calc def test { in s : Sensor; y :> values = measure(s); return : Real = take(y); }
}
"""

    assert _flags(source) == []


def test_control_wrong_argument_still_fails():
    source = """
package P {
  private import ScalarValues::*;
  attribute values : Real;
  part def Sensor { attribute x : Real; }
  calc def take { in v : Real; return : Real = v; }
  calc def measure { in s : Sensor; return :> values = s.x; }
  calc def test { in s : Sensor; return : Real = take(s); }
}
"""

    flags = _flags(source)

    assert [issue.code for issue in flags] == [CODE]
    assert "of type 'Sensor'" in flags[0].message
