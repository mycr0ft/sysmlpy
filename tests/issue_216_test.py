"""Issue #216: a same-named import must not shadow an inherited feature.

``:>> board`` denotes the inherited ``Rack::board : Board``, so its body must
be resolved against ``Board``.  0.106.32 instead let the imported
``Lib::board : Other`` decide the feature scope:

    package Lib {
        part def Other { part socket; }
        part board : Other;
    }
    package P {
        private import Lib::*;
        part def Board { part pin; }
        part def Rack { part board : Board; }
        part rack : Rack {
            part :>> board { part :>> pin; part :>> socket; }
        }
    }

The import supplied ``Other`` as the body's feature scope, so ``pin``
reported UNDEFINED_SYMBOL while ``Other``'s ``socket`` was accepted: exactly
inverted.  ``_feature_scope_types`` resolved the redefined name with an
ordinary name lookup, which prefers the imported symbol.

The redefinition now resolves through the feature it redefines first, and
only falls back to a plain name lookup when there is no such feature.  The
controls cover both directions: a genuinely undefined member of the
redefined feature's type still flags, and an ordinary (non-redefinition)
reference to an imported name still resolves.

All fixtures are hand-authored inline strings; nothing here touches a
network host.
"""

import sysmlpy


def _undefined(source):
    """Sorted reference strings that still report UNDEFINED_SYMBOL."""
    model = sysmlpy.loads(source)
    return sorted(
        issue.reference
        for issue in sysmlpy.analyze(model, style_checks=False)
        if issue.code == "UNDEFINED_SYMBOL"
    )


SHADOW = """
package Lib {
    part def Other { part socket; }
    part board : Other;
}
package P {
    private import Lib::*;
    part def Board { part pin; }
    part def Rack { part board : Board; }
    part rack : Rack {
        part :>> board { part :>> pin; part :>> socket; }
    }
}
"""


def test_issue_216_import_does_not_shadow_the_redefined_feature():
    """The reporter's repro: only ``socket`` is undefined."""
    assert _undefined(SHADOW) == ["socket"]


def test_issue_216_redefined_feature_member_resolves():
    """``pin`` belongs to the redefined feature's type and must resolve."""
    assert "pin" not in _undefined(SHADOW)


def test_issue_216_imported_types_member_is_not_accepted():
    """``socket`` comes only from the unrelated import and must not survive."""
    assert "socket" in _undefined(SHADOW)


def test_issue_216_renaming_the_import_keeps_the_result():
    """The documented workaround (rename ``Lib::board``) stays correct."""
    assert _undefined("""
package Lib {
    part def Other { part socket; }
    part otherBoard : Other;
}
package P {
    private import Lib::*;
    part def Board { part pin; }
    part def Rack { part board : Board; }
    part rack : Rack {
        part :>> board { part :>> pin; }
    }
}
""") == []


def test_issue_216_imported_type_is_usable_without_redefinition():
    """Control: the same import still provides types to ordinary usages."""
    assert _undefined("""
package Lib {
    part def Other { part socket; }
    part otherBoard : Other;
}
package P {
    private import Lib::*;
    part def Uses {
        part a : Other;
        part b : otherBoard;
    }
}
""") == []


def test_issue_216_member_of_the_redefined_type_only():
    """``Board`` members resolve, ``Other`` members do not, in one body."""
    assert _undefined("""
package Lib {
    part def Other { part socket; part lever; }
    part board : Other;
}
package P {
    private import Lib::*;
    part def Board { part pin; part pad; }
    part def Rack { part board : Board; }
    part rack : Rack {
        part :>> board {
            part :>> pin;
            part :>> pad;
            part :>> lever;
        }
    }
}
""") == ["lever"]


def test_issue_216_star_import_still_brings_in_types():
    """Control: importing a namespace still makes its definitions usable."""
    assert _undefined("""
package Lib {
    part def Spare { part bolt; }
}
package P {
    private import Lib::*;
    part def Uses { part a : Spare; }
}
""") == []
