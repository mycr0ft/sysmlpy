# DRAFT regression tests for issue #264 — intended for tests/issue_264_test.py.
# Validates only with the #264 visitor fix applied (exact real-literal text).
# Validated under ~/.hermes/cache/scratch/lit264_patch_plugin.py.
import sysmlpy


def _src():
    return """\
package P {
   private import SI::*;
   attribute a = 1.0000000000000001;
   attribute b = 1E-400;
   attribute c = 1E309;
   attribute d = 9.007199254740993E15 [m];
}"""


def test_issue264_round_trip_exact_text():
    m = sysmlpy.loads(_src())
    dump = m.dump()
    assert "attribute a = 1.0000000000000001;" in dump
    assert "attribute b = 1E-400;" in dump
    assert "attribute c = 1E309;" in dump
    assert "attribute d = 9.007199254740993E15[m];" in dump


def test_issue264_dump_reparse_identity():
    m = sysmlpy.loads(_src())
    dump1 = m.dump()
    dump2 = sysmlpy.loads(dump1).dump()
    assert dump2 == dump1


def test_issue264_control_ints_and_exponents():
    m = sysmlpy.loads(
        "package P { attribute e = 7; attribute f = 123456789012345678901234567; }"
    )
    dump = m.dump()
    assert "attribute e = 7;" in dump
    assert "attribute f = 123456789012345678901234567;" in dump


def test_issue264_negative_exponent_not_collapsed():
    m = sysmlpy.loads("package P { attribute g = 2E-5; }")
    assert "attribute g = 2E-5;" in m.dump()


def test_issue264_trailing_digits_not_normalized():
    m = sysmlpy.loads("package P { attribute h = 1.10; }")
    assert "attribute h = 1.10;" in m.dump()


def test_issue264_1e309_reparse_resolves_numeric():
    m = sysmlpy.loads("package P { attribute c = 1E309; }")
    first = m.dump()
    reparsed = sysmlpy.loads(first)
    codes = {i.code for i in sysmlpy.analyze(reparsed, style_checks=False)}
    assert "UNRESOLVED_EXPRESSION_IDENTIFIER" not in codes
