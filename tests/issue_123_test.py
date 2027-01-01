"""Regression tests for issue #123 — ``verify`` members inside a
verification case objective are never resolved.

The verification body is a ``CaseBody``/``CaseBodyPart`` chain that the
semantic pass walked expecting ``.children``; nothing matched, so
``verify NotARequirement;`` reported no unresolved-target diagnostic at all.
The fix scans the verification-body grammar definitions for
``VerifyRequirementUsage`` nodes instead.
"""

import sysmlpy
import sysmlpy.semantic as semantic


def _codes(source):
    model = sysmlpy.loads(source)
    return [
        getattr(issue, "code", "")
        for issue in semantic.analyze(model, style_checks=False)
    ]


GOOD = """
package P {
    requirement def R1;
    verification def C1 {
        objective {
            verify R1;
        }
    }
}
"""

BAD = """
package P {
    requirement def R1;
    verification def C1 {
        objective {
            verify NotARequirement;
        }
    }
}
"""


def test_defined_target_is_resolved():
    codes = _codes(GOOD)
    assert not [c for c in codes if "VERIFY" in c], codes


def test_undefined_target_is_reported():
    codes = _codes(BAD)
    assert [
        c for c in codes if "VERIFY" in c
    ], "issue #123: verify NotARequirement; produced no diagnostic"


def test_case_body_grammar_walk_does_not_raise():
    model = sysmlpy.loads(BAD)
    case = model.find_all(type="verification")[0]
    assert case.verified_requirements == ["NotARequirement"]
    assert semantic.analyze(model) is not None
