"""Issue #217: a recursive membership import must dump its ``::**`` suffix.

``private import Lib::**;`` is a *recursive membership* import (KerML
``MembershipImport : 'import' QualifiedName ( '::' '**' )?``).  The
visitor recorded ``isRecursive`` on the ``ImportedMembership`` dict, but
``ImportedMembership.dump()`` downgraded the recursive form to ``::*``
(with a stale comment claiming ``X::**`` was unparseable), so the first
dump silently turned a recursive import into a non-recursive one.

The two suffixes are distinct:

    Lib::**        recursive *membership* import  -> ImportedMembership
    Lib::*::**     recursive *namespace* import    -> ImportedNamespace
    Lib::*         non-recursive namespace import  -> ImportedNamespace
    Lib            plain membership import, no suffix

This file pins all four spellings plus dump/reload idempotency, so the
fix cannot be over-applied to the namespace form.

All fixtures are hand-authored inline strings; nothing here touches a
network host.
"""

import sysmlpy

LIB = """package Lib {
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


def _import_lines(text):
    """The import statements of a dump, stripped of indentation."""
    return [
        line.strip()
        for line in text.splitlines()
        if line.strip().startswith(
            ("private import", "public import", "protected import", "import ")
        )
    ]


def _undefined(model):
    """Sorted reference strings that still report UNDEFINED_SYMBOL."""
    return sorted(
        issue.reference
        for issue in sysmlpy.analyze(model, style_checks=False)
        if issue.code == "UNDEFINED_SYMBOL"
    )


def test_issue_217_recursive_membership_import_keeps_double_star():
    """(a) ``import Lib::**;`` dumps with ``Lib::**``, not ``Lib::*``."""
    model = sysmlpy.loads(LIB + """
package Consumer {
    private import Lib::**;
}
""")
    assert _import_lines(model.dump()) == ["private import Lib::**;"]


def test_issue_217_recursive_membership_import_never_dumps_star_star_pair():
    """The namespace spelling ``::*::**`` must not leak into membership imports."""
    model = sysmlpy.loads(LIB + """
package Consumer {
    private import Lib::**;
}
""")
    dumped = model.dump()
    assert "::**" in dumped
    assert "::*::**" not in dumped


def test_issue_217_qualified_recursive_membership_import_keeps_double_star():
    """The suffix attaches to a dotted qualified name the same way."""
    model = sysmlpy.loads(LIB + """
package Consumer {
    private import Lib::Inner::**;
}
""")
    assert _import_lines(model.dump()) == ["private import Lib::Inner::**;"]


def test_issue_217_dump_reload_still_resolves_nested_member():
    """(b) Reloading the dump resolves the same recursive members."""
    source = LIB + """
package Consumer {
    private import Lib::**;
    part def Uses {
        part a : MainRule;
        part b : NestedRule;
        part c : DeepRule;
    }
}
"""
    from_source = sysmlpy.loads(source)
    dumped = from_source.dump()
    from_dump = sysmlpy.loads(dumped)

    assert _import_lines(dumped) == ["private import Lib::**;"]
    assert _undefined(from_source) == []
    assert _undefined(from_dump) == []


def test_issue_217_dump_is_idempotent_and_keeps_the_flag():
    """Dump -> reload -> dump is a fixed point, and the flag survives it."""
    source = LIB + """
package Consumer {
    private import Lib::**;
    part def Uses { part b : NestedRule; }
}
"""
    first = sysmlpy.loads(source).dump()
    second = sysmlpy.loads(first).dump()
    third = sysmlpy.loads(second).dump()
    assert first == second == third
    assert _import_lines(second) == ["private import Lib::**;"]


def test_issue_217_non_recursive_membership_import_of_a_leaf_is_unchanged():
    """Control: ``import Lib::MainRule;`` keeps a plain qualified name."""
    model = sysmlpy.loads(LIB + """
package Consumer {
    private import Lib::MainRule;
}
""")
    assert _import_lines(model.dump()) == ["private import Lib::MainRule;"]


def test_issue_217_plain_import_has_no_suffix():
    """(c) A plain membership import has no suffix at all.

    The import is spelled with a visibility keyword because the SysML v2
    syntax requires one (a bare ``import Lib;`` is rejected by design,
    see tests/import_test.py); the suffix behaviour under test is the
    same either way.
    """
    model = sysmlpy.loads(LIB + """
package Consumer {
    private import Lib;
}
""")
    dumped = model.dump()
    assert _import_lines(dumped) == ["private import Lib;"]
    assert "*" not in dumped


def test_issue_217_non_recursive_namespace_import_still_dumps_single_star():
    """(d) ``import Lib::*;`` still dumps exactly ``::*``."""
    model = sysmlpy.loads(LIB + """
package Consumer {
    private import Lib::*;
}
""")
    assert _import_lines(model.dump()) == ["private import Lib::*;"]


def test_issue_217_recursive_namespace_import_keeps_its_own_spelling():
    """Control: ``Lib::*::**`` is the namespace form and must not change.

    Downgrading it to ``Lib::**`` would silently turn a namespace import
    into a membership import on reload.
    """
    model = sysmlpy.loads(LIB + """
package Consumer {
    private import Lib::*::**;
}
""")
    dumped = model.dump()
    assert _import_lines(dumped) == ["private import Lib::*::**;"]
    assert dumped == sysmlpy.loads(dumped).dump()


def test_issue_217_reload_of_star_star_keeps_recursive_semantics():
    """Control: the reloaded recursive import still reaches nested members.

    A non-recursive ``Lib::*`` leaves ``NestedRule`` undefined, so this
    pins that ``::**`` in the dump is doing real work.
    """
    recursive = sysmlpy.loads(sysmlpy.loads(LIB + """
package Consumer {
    private import Lib::**;
    part def Uses { part b : NestedRule; }
}
""").dump())
    non_recursive = sysmlpy.loads(LIB + """
package Consumer {
    private import Lib::*;
    part def Uses { part b : NestedRule; }
}
""")
    assert _undefined(recursive) == []
    assert _undefined(non_recursive) == ["NestedRule"]
