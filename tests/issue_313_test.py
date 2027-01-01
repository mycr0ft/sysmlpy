"""Issue #313: a feature chain argument is typed by the feature it names.

``checkFlag(sensor.ok)`` was checked as ``Sensor`` -- the type of the chain's
*owner* -- and rejected as incompatible with a ``Boolean`` parameter.  The
argument's type is the type of the terminal chain segment (``ok``), so the
call is accepted; passing the owner itself is still a genuine mismatch.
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
  part def Sensor { attribute ok : ScalarValues::Boolean; }
  part sensor : Sensor;
  calc def checkFlag { in flag : ScalarValues::Boolean; return r = flag; }
  assert constraint c { checkFlag(sensor.ok) }
}
"""


def test_issue_reproducer():
    """The report's model: a Boolean feature reached through a part passes."""
    assert _flags(REPRODUCER) == []


def test_three_segment_chain():
    """A longer chain is typed by its last segment too."""
    source = """
package P {
  part def Sensor { attribute ok : ScalarValues::Boolean; }
  part def Rack { part sensor : Sensor; }
  part rack : Rack;
  calc def checkFlag { in flag : ScalarValues::Boolean; return r = flag; }
  assert constraint c { checkFlag(rack.sensor.ok) }
}
"""

    assert _flags(source) == []


def test_chain_of_a_non_boolean_feature_still_fails():
    """The chain's *own* type decides, so a Boolean feature still mismatches
    an ``Integer`` parameter."""
    source = """
package P {
  part def Sensor { attribute ok : ScalarValues::Boolean; }
  part sensor : Sensor;
  calc def checkCount { in n : ScalarValues::Integer; return r = n; }
  assert constraint c { checkCount(sensor.ok) }
}
"""

    flags = _flags(source)

    assert len(flags) == 1
    assert "'sensor.ok'" in flags[0].message
    assert "Boolean" in flags[0].message


def test_passing_the_owner_still_fails():
    """The report's control: ``checkFlag(sensor)`` must keep failing."""
    source = """
package P {
  part def Sensor { attribute ok : ScalarValues::Boolean; }
  part sensor : Sensor;
  calc def checkFlag { in flag : ScalarValues::Boolean; return r = flag; }
  assert constraint c { checkFlag(sensor) }
}
"""

    flags = _flags(source)

    assert len(flags) == 1
    assert "'sensor'" in flags[0].message
    assert "'Sensor'" in flags[0].message
