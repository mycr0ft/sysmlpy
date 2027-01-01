"""Issue #315: a local body member shadows an imported declaration.

``Demo`` declares ``chosen : ItemType``, but the wildcard import's
``Library::chosen : OldType`` was used instead, so passing ``chosen`` to an
``ItemType`` parameter was rejected.  A body-local declaration is visible
before any import, and that also holds for the analysis body's own
``out``/``return`` expressions.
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
package Library {
  part def OldType;
  part chosen : OldType;
}
package P {
  private import Library::*;
  part def ItemType;
  calc def checkItem { in itemArg : ItemType; return r = true; }
  analysis def Demo {
    subject sample : ItemType;
    chosen : ItemType = sample;
    out result = checkItem(chosen);
  }
}
"""


def test_issue_reproducer():
    assert _flags(REPRODUCER) == []


def test_shadowed_member_in_a_nested_call():
    """The same shadowing holds when the local name is used deeper in the
    analysis body."""
    source = """
package Library {
  part def OldType;
  part chosen : OldType;
}
package P {
  private import Library::*;
  part def ItemType;
  part local : ItemType;
  calc def checkItem { in itemArg : ItemType; return r = true; }
  analysis def Demo {
    chosen : ItemType = local;
    part wrapper { out result = checkItem(chosen); }
  }
}
"""

    assert _flags(source) == []


def test_imported_feature_still_fails():
    """Without a local declaration the import answers, and a genuine
    mismatch is still reported."""
    source = """
package Library {
  part def OldType;
  part chosen : OldType;
}
package P {
  private import Library::*;
  part def ItemType;
  calc def checkItem { in itemArg : ItemType; return r = true; }
  analysis def Demo {
    out result = checkItem(Library::chosen);
  }
}
"""

    flags = _flags(source)

    assert len(flags) == 1
    assert "OldType" in flags[0].message
    assert "ItemType" in flags[0].message
