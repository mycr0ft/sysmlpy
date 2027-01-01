"""Issue #314: an argument contributes its expression's *result* type.

``checkFlag(ok)`` was checked against ``ok``'s value (a ``Sensor``) and
``checkFlag(n > 0)`` against ``n`` (an ``Integer``).  A nested calc call
contributes the callee's result type and a comparison contributes
``Boolean``, so both calls are accepted; genuinely non-Boolean arguments
still fail.
"""

import sysmlpy as sp

CODE = "CALC_INCOMPATIBLE_ARGUMENT"


def _flags(source):
    return [
        issue
        for issue in sp.analyze(sp.loads(source), style_checks=False)
        if issue.code == CODE
    ]


REPRODUCER = """
package P {
  private import ScalarValues::*;
  part def Sensor;
  calc def readFlag { in s : Sensor; return v : Boolean = true; }
  calc def checkFlag { in b : Boolean; return r : Boolean = b; }
  calc def test {
    in device : Sensor;
    in n : Integer;
    ok = readFlag(device);
    return r = checkFlag(ok) and checkFlag(n > 0);
  }
}
"""


def test_issue_reproducer():
    """A calc result and a comparison are both Boolean arguments."""
    assert _flags(REPRODUCER) == []


def test_relational_result_alone():
    source = """
package P {
  private import ScalarValues::*;
  calc def checkFlag { in b : Boolean; return r : Boolean = b; }
  calc def test { in n : Integer; return r = checkFlag(n + 1 > 2); }
}
"""

    assert _flags(source) == []


def test_boolean_operators():
    """``and``/``not`` results are Boolean whatever their operands are."""
    source = """
package P {
  private import ScalarValues::*;
  part def Sensor { attribute ok : Boolean; }
  part sensor : Sensor;
  calc def checkFlag { in b : Boolean; return r : Boolean = b; }
  calc def test {
    return r = checkFlag(sensor.ok and not sensor.ok);
  }
}
"""

    assert _flags(source) == []


def test_integer_literal_still_fails():
    """A genuinely wrong-typed argument still gets the diagnostic."""
    source = """
package P {
  private import ScalarValues::*;
  calc def checkFlag { in b : Boolean; return r : Boolean = b; }
  calc def test { return r = checkFlag(3); }
}
"""

    flags = _flags(source)

    assert len(flags) == 1
    assert "Integer" in flags[0].message
    assert "Boolean" in flags[0].message


def test_integer_result_of_a_nested_call_still_fails():
    """The callee's *result* type is used, so an ``Integer`` result still
    mismatches a ``Boolean`` parameter."""
    source = """
package P {
  private import ScalarValues::*;
  calc def count { in b : Boolean; return c : Integer = 1; }
  calc def checkFlag { in b : Boolean; return r : Boolean = b; }
  calc def test { return r = checkFlag(count(true)); }
}
"""

    flags = _flags(source)

    assert len(flags) == 1
    assert "Integer" in flags[0].message
    assert "Boolean" in flags[0].message
