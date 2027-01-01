"""Issue #251: negation of an unbound Boolean must be MISSING_INPUT."""

import sysmlpy


def test_negated_unbound_boolean_is_missing_input():
    model = sysmlpy.loads("""package P {
        private import ScalarValues::*;
        attribute flag : Boolean;
        assert constraint c { not flag }
    }""")
    result = sysmlpy.check_constraints(model).results[0]
    assert result.value is None
    assert result.reason == sysmlpy.ConstraintResult.MISSING_INPUT, result.error
