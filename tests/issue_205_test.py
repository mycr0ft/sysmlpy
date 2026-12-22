"""Regression test for issue #205: `occurrence p :>> participant;` inside a
``connection def`` warned ``IMPLICIT_LIBRARY_IMPORT`` for ``participant``.
``connection def`` implicitly specializes ``Connections::Connection``
(SysML 2.0, Table 31), and ``participant`` is inherited from
``Links::Link`` — so the explicit ``:> Connections::Connection`` spelling
needs a transitive library lookup (`Connections::Connection` does not
declare the feature itself; ``Links::Link::participant`` does).  A
misspelled feature must still report ``UNDEFINED_SYMBOL``.
"""

import sysmlpy as sp

_SRC = """
package P {{
    connection def A{base} {{
        occurrence p :>> participant;
    }}
}}
"""


def _issues(text):
    return [
        (i.code, i.reference)
        for i in sp.analyze(sp.loads(text), style_checks=False)
        if i.severity in ("error", "warning")
    ]


def test_issue_205_participant_resolves_through_library_lineage():
    for base in ("", " :> Connections::Connection", " :> Links::Link"):
        assert _issues(_SRC.format(base=base)) == [], base


def test_issue_205_misspelled_feature_still_flagged():
    codes = [
        code
        for code, _ref in _issues("""
        package P { connection def A { occurrence p :>> participantz; } }
        """)
    ]
    assert "UNDEFINED_SYMBOL" in codes, codes
