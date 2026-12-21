"""Issue #151: verify targets must resolve to a requirement usage.

``verify x;`` where ``x`` is a part produced no diagnostic and the
traceability report listed the part as a verified requirement. The verify
check now rejects resolved targets whose kind is not RequirementDefinition or
RequirementUsage with INVALID_VERIFY_TARGET.
"""
import sysmlpy
from sysmlpy.traceability import extract_traceability


SRC_PART = """package P {
    part x;
    verification def V { objective { verify x; } }
}"""

SRC_REQ = """package P {
    requirement x;
    verification def V { objective { verify x; } }
}"""

SRC_MISSING = """package P {
    verification def V { objective { verify missingX; } }
}"""


def _errors(src: str):
    model = sysmlpy.loads(src)
    return [
        (i.code, i.reference)
        for i in sysmlpy.analyze(model, style_checks=False)
        if i.severity == "error"
    ]


def test_verify_of_part_flagged():
    errors = _errors(SRC_PART)
    assert ("INVALID_VERIFY_TARGET", "x") in errors, errors


def test_traceability_lists_no_requirement_for_part():
    model = sysmlpy.loads(SRC_PART)
    assert extract_traceability(model).requirements == []


def test_verify_of_requirement_clean():
    assert _errors(SRC_REQ) == [], _errors(SRC_REQ)


def test_verify_of_missing_name_still_unresolved():
    errors = _errors(SRC_MISSING)
    assert ("UNRESOLVED_VERIFY_TARGET", "missingX") in errors, errors
