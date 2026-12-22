"""Issue #214: ``private import Lib::**;`` must import recursively.

``Lib::**`` is a *recursive membership* import (KerML 7.3.4.3): the
imported element plus every member it owns, transitively.  The visitor
records the flag on ``ImportedMembership.isRecursive``, but
``_resolve_membership_import`` only registered the import target itself
and never walked its owned members.  So under

    package Lib {
        part def MainRule;
        package Inner { part def NestedRule; }
    }
    package Consumer {
        private import Lib::**;
        part def Uses { part a : MainRule; part b : NestedRule; }
    }

both ``MainRule`` (a direct member) and ``NestedRule`` (a member of the
package nested inside the import root) reported UNDEFINED_SYMBOL.

The controls below pin the other side of the rule: a plain
``import Lib::MainRule`` still imports one membership only, ``import
Lib::*`` is still non-recursive, and a name that the import root does not
own stays UNDEFINED_SYMBOL.

All fixtures are hand-authored inline strings; nothing here touches a
network host.
"""

import sysmlpy

LIB = """
package Lib {
    part def MainRule;
    part def OtherRule;
    package Inner {
        part def NestedRule;
        package Deeper {
            part def DeepRule;
        }
    }
}
"""


def _undefined(source):
    """Sorted reference strings that still report UNDEFINED_SYMBOL."""
    model = sysmlpy.loads(source)
    return sorted(
        issue.reference
        for issue in sysmlpy.analyze(model, style_checks=False)
        if issue.code == "UNDEFINED_SYMBOL"
    )


def test_issue_214_recursive_membership_imports_direct_and_nested_members():
    """The reporter's repro: both the direct and the nested member resolve."""
    assert _undefined(LIB + """
package Consumer {
    private import Lib::**;
    part def Uses {
        part a : MainRule;
        part b : NestedRule;
    }
}
""") == []


def test_issue_214_recursive_membership_imports_deeply_nested_members():
    """Recursion is transitive: two levels below the import root resolve."""
    assert _undefined(LIB + """
package Consumer {
    private import Lib::**;
    part def Uses {
        part a : DeepRule;
    }
}
""") == []


def test_issue_214_recursive_import_of_a_nested_package_root():
    """``Lib::Inner::**`` imports Inner's own members and below, not Lib's."""
    assert _undefined(LIB + """
package Consumer {
    private import Lib::Inner::**;
    part def Uses {
        part a : NestedRule;
        part b : DeepRule;
    }
}
""") == []


def test_issue_214_recursive_import_keeps_qualified_names_working():
    """The recursion does not disturb ordinary qualified-name resolution."""
    assert _undefined(LIB + """
package Consumer {
    private import Lib::**;
    part def Uses {
        part a : Lib::MainRule;
        part b : Lib::Inner::NestedRule;
    }
}
""") == []


def test_issue_214_undefined_member_not_owned_by_import_root_still_flags():
    """Control: a name the import root does not own stays undefined."""
    assert _undefined(LIB + """
package Consumer {
    private import Lib::**;
    part def Uses {
        part a : MainRule;
        part b : MissingRule;
    }
}
""") == ["MissingRule"]


def test_issue_214_non_recursive_membership_import_is_unchanged():
    """Control: ``import Lib::MainRule`` imports that one membership only."""
    assert _undefined(LIB + """
package Consumer {
    private import Lib::MainRule;
    part def Uses {
        part a : MainRule;
        part b : OtherRule;
    }
}
""") == ["OtherRule"]


def test_issue_214_star_import_is_still_non_recursive():
    """Control: ``import Lib::*`` imports direct members, not nested ones."""
    assert _undefined(LIB + """
package Consumer {
    private import Lib::*;
    part def Uses {
        part a : MainRule;
        part b : NestedRule;
    }
}
""") == ["NestedRule"]


def test_issue_214_recursive_import_of_a_library_namespace():
    """A library namespace with no model element follows the table path."""
    assert _undefined("""
package Consumer {
    private import ScalarValues::**;
    part def Uses {
        attribute a : Real;
        attribute b : Integer;
    }
}
""") == []


def test_issue_214_public_recursive_import_is_re_exported():
    """A public recursive import hands the members to importing scopes."""
    assert _undefined(LIB + """
package Consumer {
    public import Lib::**;
    part def Uses { part a : MainRule; }
}
package Downstream {
    private import Consumer::*;
    part def Other {
        part b : NestedRule;
    }
}
""") == []
