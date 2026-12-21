"""Issue #152: dotted feature chains in ``assert satisfy ... by`` resolve.

``_is_resolved`` handled direct, inherited and ``::``-qualified names but not
a dotted chain, so ``by d.sensor`` was reported as UNRESOLVED_SATISFY_PART
even when ``d`` is typed by a definition that declares ``sensor``. The
resolver now descends the chain segment by segment through member and typing
scopes.
"""
import sysmlpy


SRC_OK = """package P {
    requirement r;
    part def Device { part sensor; }
    part d : Device;
    assert satisfy r by d.sensor;
}"""

SRC_BAD_MEMBER = SRC_OK.replace("by d.sensor;", "by d.nosuch;")
SRC_BAD_ROOT = SRC_OK.replace("by d.sensor;", "by nosuch.sensor;")
SRC_DIRECT = SRC_OK.replace("by d.sensor;", "by d;")


def _errors(src: str):
    model = sysmlpy.loads(src)
    return [
        (i.code, i.reference)
        for i in sysmlpy.analyze(model, style_checks=False)
        if i.severity == "error"
    ]


def test_dotted_chain_resolves():
    assert _errors(SRC_OK) == [], _errors(SRC_OK)


def test_direct_subject_still_clean():
    assert _errors(SRC_DIRECT) == [], _errors(SRC_DIRECT)


def test_bad_member_still_flagged():
    errors = _errors(SRC_BAD_MEMBER)
    assert ("UNRESOLVED_SATISFY_PART", "d.nosuch") in errors, errors


def test_bad_root_still_flagged():
    errors = _errors(SRC_BAD_ROOT)
    assert any(
        code == "UNRESOLVED_SATISFY_PART" and "nosuch" in ref
        for code, ref in errors
    ), errors
