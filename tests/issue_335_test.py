"""Issue #335: an operator expression's operands do not type its value.

``y = s.x + s.x`` is a ``Real`` -- both operands are ``Real`` -- but when the
result type of the arithmetic expression was unknown the alias fallback
harvested the names the value mentions (``s``) and reported ``y`` as a
``Sensor``, rejecting ``take(y)``.

Only a bare reference (or a parenthesised list of references, issue #309)
binds the names it writes, because only then is the value *the* referenced
feature.  An operator expression contributes no result type at all: its
operands say nothing about its type, so an unknown result stays unknown
(silent) instead of being guessed at.
"""

import sysmlpy as sp

CODE = "CALC_INCOMPATIBLE_ARGUMENT"

REPRODUCER = """
package P {
  private import ScalarValues::*;
  part def Sensor { attribute x : Real; }
  calc def take { in v : Real; return : Real = v; }
  calc def test {
    in s : Sensor;
    y = s.x + s.x;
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


def test_arithmetic_alias_is_not_typed_by_its_operand():
    assert _flags(REPRODUCER) == []


def test_control_explicitly_typed_operand_is_accepted():
    """Inlining the expression was already clean; the alias must agree."""
    source = """
package P {
  private import ScalarValues::*;
  part def Sensor { attribute x : Real; }
  calc def take { in v : Real; return : Real = v; }
  calc def test { in s : Sensor; return : Real = take(s.x + s.x); }
}
"""

    assert _flags(source) == []


def test_control_unrelated_argument_still_fails():
    """Silence is not achieved by turning the check off (#316 controls)."""
    source = """
package P {
  private import ScalarValues::*;
  part def Sensor { attribute x : Real; }
  calc def take { in v : Real; return : Real = v; }
  calc def test { in s : Sensor; y = s; return : Real = take(y); }
}
"""

    flags = _flags(source)

    assert [issue.code for issue in flags] == [CODE]
    assert "of type 'Sensor'" in flags[0].message


def test_control_reference_alias_is_still_typed():
    """A bare reference alias keeps the referenced feature's type (#309)."""
    source = """
package P {
  private import ScalarValues::*;
  part def Sensor { attribute x : Real; }
  calc def take { in v : Real; return : Real = v; }
  calc def test { in s : Sensor; y = s.x; return : Real = take(y); }
}
"""

    assert _flags(source) == []
