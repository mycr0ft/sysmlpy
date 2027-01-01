"""Issue #149: qualified satisfy/verify links must attach to the exact requirement.

``extract_traceability`` keyed traces by short name, so ``A::r`` and ``B::r``
collided and coverage depended on declaration order. Traces now resolve the
written qualified reference against the declared requirement qnames first.
"""

import sysmlpy
from sysmlpy.traceability import extract_traceability

SRC = """package A { requirement r; }
package B { requirement r; }
package C {
    part w;
    assert satisfy A::r by w;
    verification def V { objective { verify B::r; } }
}"""

SWAPPED = (
    SRC.replace("package A {", "package Bx {", 1)
    .replace("package B {", "package A {", 1)
    .replace("package Bx {", "package B {", 1)
)


def _by_qname(src: str):
    model = sysmlpy.loads(src)
    return {t.qualified_name: t for t in extract_traceability(model).requirements}


def _errors(src: str):
    model = sysmlpy.loads(src)
    return [
        (i.code, i.reference)
        for i in sysmlpy.analyze(model, style_checks=False)
        if i.severity == "error"
    ]


def test_links_attach_to_exact_qualified_targets():
    traces = _by_qname(SRC)
    assert traces["A::r"].satisfied_by == ["C::w"], traces["A::r"].satisfied_by
    assert traces["A::r"].verified_by == [], traces["A::r"].verified_by
    assert traces["B::r"].satisfied_by == [], traces["B::r"].satisfied_by
    assert traces["B::r"].verified_by == ["C::V"], traces["B::r"].verified_by


def test_declaration_order_does_not_matter():
    traces = _by_qname(SWAPPED)
    assert traces["A::r"].satisfied_by == ["C::w"]
    assert traces["B::r"].verified_by == ["C::V"]


def test_no_uncovered_requirement_warning():
    assert _errors(SRC) == [], _errors(SRC)
