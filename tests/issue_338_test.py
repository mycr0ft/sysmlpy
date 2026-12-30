"""Issue #338: an unrelated nested member must not shadow a visible import.

``analysis a { r = check(sample); }`` is inside package ``P``, which imports
``Lib::*``: ``sample`` is ``Lib::sample : Other`` and ``check`` expects a
``Device``, so the call is an incompatible argument.  The nested
``Q::Rack::sample`` -- a member of a definition that is not in scope at all
-- was found first by the outward grammar walk and answered for the name,
silently accepting the call.  Whether it did depended on where ``Q`` was
written, because the walk keeps the first declaration in grammar order.

Only a namespace's *direct* members are in scope, so the import decides and
package order stops mattering.
"""

import sysmlpy as sp

CODE = "CALC_INCOMPATIBLE_ARGUMENT"

REPRODUCER = """
package Q { part def Rack { part sample : P::Device; } }
package Lib { part def Other; part sample : Other; }
package P {
  private import Lib::*;
  part def Device;
  calc def check { in d : Device; return : Device = d; }
  analysis a { r = check(sample); }
}
"""


def _flags(source):
    return [issue for issue in sp.analyze(sp.loads(source), style_checks=False)
            if issue.code == CODE]


def test_nested_member_does_not_shadow_import():
    flags = _flags(REPRODUCER)

    assert [issue.code for issue in flags] == [CODE]
    assert "Argument 'sample'" in flags[0].message
    assert "of type 'Other'" in flags[0].message


def test_package_order_does_not_change_the_verdict():
    """The report's control: with ``Q`` written last it was already found."""
    source = """
package Lib { part def Other; part sample : Other; }
package P {
  private import Lib::*;
  part def Device;
  calc def check { in d : Device; return : Device = d; }
  analysis a { r = check(sample); }
}
package Q { part def Rack { part sample : P::Device; } }
"""

    flags = _flags(source)

    assert [issue.code for issue in flags] == [CODE]
    assert "of type 'Other'" in flags[0].message


def test_control_compatible_import_is_still_accepted():
    """Nothing to report when the imported ``sample`` is a ``Device``."""
    assert _flags(
        """
package Q { part def Rack { part sample : P::Device; } }
package Lib { part def Other; part sample : Device; }
package P {
  private import Lib::*;
  part def Device;
  calc def check { in d : Device; return : Device = d; }
  analysis a { r = check(sample); }
}
"""
    ) == []


def test_control_nested_member_is_not_visible_at_all():
    """``Q::Rack::sample`` cannot be named from ``P``: no silent inheritance."""
    flags = _flags(
        """
package Q { part def Rack { part sample : P::Device; } }
package Lib { part def Other; }
package P {
  private import Lib::*;
  part def Device;
  calc def check { in d : Device; return : Device = d; }
  analysis a { r = check(sample); }
}
"""
    )

    assert [issue.code for issue in flags] == []
