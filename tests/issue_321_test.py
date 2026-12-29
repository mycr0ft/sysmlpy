# Issue #321: ``istype`` through a reference bound to an occurrence.
#
# ``ref part selected : Sensor = probe`` binds ``selected`` to the
# occurrence ``probe``.  KerML 1.0 §7.4.9.2 defines ``istype`` over the
# *values* of its operand, so ``selected istype Probe`` must follow the
# initializer and see ``probe``'s actual type, not the reference's
# declared type ``Sensor``.

import sysmlpy

SRC = """\
package P {
    part def Sensor;
    part def Probe :> Sensor;
    part def Unrelated;
    part probe : Probe;
    ref part selected : Sensor = probe;

    assert constraint same { selected == probe }
    assert constraint direct { probe istype Probe }
    assert constraint viaRef { selected istype Probe }
    assert constraint declared { selected istype Sensor }
    assert constraint unrelated { selected istype Unrelated }
}
"""


def _results():
    report = sysmlpy.check_constraints(sysmlpy.loads(SRC))
    return {r.expression_text: r for r in report.results}


def test_issue_321_istype_follows_reference_binding():
    via_ref = _results()["selected istype Probe"]
    assert via_ref.error is None, via_ref.error
    assert via_ref.reason is None, via_ref.reason
    assert via_ref.value is True


def test_issue_321_bound_and_direct_checks_agree():
    results = _results()
    assert results["selected == probe"].value is True
    assert results["probe istype Probe"].value is True


def test_issue_321_declared_type_is_still_a_supertype():
    # Control: the binding does not erase the declared type; Sensor is
    # still a type of the value ``probe``.
    declared = _results()["selected istype Sensor"]
    assert declared.value is True, (declared.value, declared.reason)


def test_issue_321_unrelated_type_is_still_false():
    # Control: only the binding is followed -- an unrelated type stays
    # a definite False rather than becoming unknown.
    unrelated = _results()["selected istype Unrelated"]
    assert unrelated.error is None, unrelated.error
    assert unrelated.value is False, (unrelated.value, unrelated.reason)
