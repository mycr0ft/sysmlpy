"""Issue #316: a subsetted feature is typed by what it subsets.

``in obj :> mass`` inherits ``mass``'s type (``MassValue``), but the argument
was checked against the *name* ``mass`` -- a feature, not a type -- so the
call was rejected.  Both directions (argument subsetting a feature, and
parameter subsetting a feature) are typed through the subsetting chain, and
a genuinely unrelated argument still fails.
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
  private import ISQBase::*;
  calc def checkMass { in arg : MassValue; return r = true; }
  calc def test { in obj :> mass; return r = checkMass(obj); }
}
"""


def test_issue_reproducer():
    assert _flags(REPRODUCER) == []


def test_explicitly_typed_argument_still_clean():
    """The report's control: ``obj : MassValue`` was already accepted."""
    source = """
package P {
  private import ISQBase::*;
  calc def checkMass { in arg : MassValue; return r = true; }
  calc def test { in obj : MassValue; return r = checkMass(obj); }
}
"""

    assert _flags(source) == []


def test_parameter_subsetting_a_feature():
    """The reverse case: the *parameter* subsets ``mass``."""
    source = """
package P {
  private import ISQBase::*;
  calc def checkMass { in arg :> mass; return r = true; }
  calc def test { in obj : MassValue; return r = checkMass(obj); }
}
"""

    assert _flags(source) == []


def test_unrelated_argument_still_fails():
    """A genuinely wrong-typed argument is still reported."""
    source = """
package P {
  private import ISQBase::*;
  private import ScalarValues::*;
  calc def checkMass { in arg : MassValue; return r = true; }
  calc def test { in name : String; return r = checkMass(name); }
}
"""

    flags = _flags(source)

    assert len(flags) == 1
    assert "'name'" in flags[0].message
    assert "MassValue" in flags[0].message
