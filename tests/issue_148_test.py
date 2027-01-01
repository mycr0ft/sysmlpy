"""Issue #148: action definition and perform usage may share a name.

KerML Membership::isDistinguishableFrom lets two members share a name when
neither metaclass conforms to the other, so ``action def A`` plus
``perform action A`` is a legal pair while two definitions (or two usages)
named ``A`` are still DUPLICATE_NAME.
"""

import sysmlpy


def _errors(src: str):
    model = sysmlpy.loads(src)
    return [
        (i.code, i.reference)
        for i in sysmlpy.analyze(model, style_checks=False)
        if i.severity == "error"
    ]


MIXED = """package P {
    occurrence def O {
        action def A;
        perform action A;
    }
}"""


def test_mixed_def_and_perform_share_name_clean():
    assert _errors(MIXED) == []


def test_find_returns_both_elements():
    model = sysmlpy.loads(MIXED)
    found = model.find("A")
    assert len(found) == 2, found


def test_two_definitions_still_duplicate():
    src = """package P {
        occurrence def O {
            action def A;
            action def A;
        }
    }"""
    errors = _errors(src)
    assert ("DUPLICATE_NAME", "A") in errors, errors


def test_two_perform_usages_still_duplicate():
    src = """package P {
        occurrence def O {
            perform action A;
            perform action A;
        }
    }"""
    errors = _errors(src)
    assert ("DUPLICATE_NAME", "A") in errors, errors
