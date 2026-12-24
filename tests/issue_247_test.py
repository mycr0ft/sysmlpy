"""Regression tests for issue #247: round trip drops ``nonunique``
when an attribute has no explicit bounds.

``attribute a : T nonunique;`` carried its flag only inside the
MultiplicityPart dict, which the multiplicity visitor
(``_extract_multiplicity_from_mp``, and the ``featureSpecializationPart``
variant) built only when an ``OwnedMultiplicity`` (explicit bounds) was
present.  With no bounds the visitor returned ``None`` and the naked
``ordered``/``nonunique`` indicators were discarded; ``T[*] nonunique``
kept them because the flags rode the bounded dict.

Pin naked ``nonunique``, ``ordered``, and ``ordered nonunique`` forms
plus the bounded positive controls.
"""

import sysmlpy as sp


def _roundtrip(src):
    return sp.loads(src).dump()


def test_issue_247_control_bounded_nonunique():
    """Positive control: flags riding explicit bounds already survived."""
    out = _roundtrip(
        "package P { attribute def T; "
        "part def A { attribute a : T[*] nonunique; } }")
    assert "[*]" in out, out
    assert "nonunique" in out, out


def test_issue_247_control_bounded_ordered():
    out = _roundtrip(
        "package P { attribute def T; "
        "part def A { attribute a : T[3] ordered; } }")
    assert "[3]" in out, out
    assert "ordered" in out, out


def test_issue_247_naked_nonunique():
    """The defect: bound-less ``nonunique`` was dropped entirely."""
    out = _roundtrip(
        "package P { attribute def T; "
        "part def A { attribute a : T nonunique; } }")
    assert "nonunique" in out, out


def test_issue_247_naked_ordered():
    out = _roundtrip(
        "package P { attribute def T; "
        "part def A { attribute a : T ordered; } }")
    assert "ordered" in out, out


def test_issue_247_naked_ordered_nonunique():
    out = _roundtrip(
        "package P { attribute def T; "
        "part def A { attribute a : T ordered nonunique; } }")
    assert "ordered" in out, out
    assert "nonunique" in out, out


def test_issue_247_flags_survive_second_roundtrip():
    """A fixed flags-only dict must be stable: reparse keeps the flag
    and does not invent bounds."""
    first = _roundtrip(
        "package P { attribute def T; "
        "part def A { attribute a : T nonunique; } }")
    second = _roundtrip(first)
    assert second == first, second
