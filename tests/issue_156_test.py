"""Regression test for issue #156: ``:>> subparts`` inside a ``part def``
with no explicit base fired a spurious IMPLICIT_LIBRARY_IMPORT.  Per
SysML 2.0 Table 31 a part definition implicitly specializes
``Parts::Part``; the symbol table now records that implied base (same
mechanism as issue #135 for metadata definitions), so inherited-member
lookup succeeds and the advisory does not fire.  A misspelled target must
still report UNDEFINED_SYMBOL.
"""

import sysmlpy as sp

_BOX = """
package P {{
    part def Box{base} {{
        part lids : Box [0..*] :>> subparts;
    }}
}}
"""


def test_issue_156_implicit_base_round_trip_clean():
    for base in ("", " :> Parts::Part"):
        model = sp.loads(_BOX.format(base=base))
        issues = sp.analyze(model, style_checks=False)
        assert issues == [], base


def test_issue_156_owned_ports_redefinition():
    model = sp.loads("""
    package P {
        part def Box {
            port sockets : Ports::Port [0..*] :>> ownedPorts;
        }
    }
    """)
    assert sp.analyze(model, style_checks=False) == []


def test_issue_156_misspelled_target_still_flagged():
    model = sp.loads("""
    package P {
        part def Box {
            part lids : Box [0..*] :>> missingSubparts;
        }
    }
    """)
    issues = sp.analyze(model, style_checks=False)
    assert [(i.code, i.reference) for i in issues] == [
        ("UNDEFINED_SYMBOL", "missingSubparts"),
    ]
