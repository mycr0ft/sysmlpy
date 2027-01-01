"""#285: attributes are readable through a typed action and perform action."""

import sysmlpy as sp

SOURCE = """
package P {
    KIND def Read { attribute n : ScalarValues::Integer = 7; }
    part def Device { USAGE step : Read; }
    part d : Device;
    assert constraint { d.step.n == 7 }
}
"""

# ``action def`` / ``perform action`` arrive in the parse tree as a
# single wrapper element carrying the declaration and body itself,
# instead of the ``PartDefinition`` over ``Definition`` nesting.
USAGES = ("part", "action", "perform action")


def _evaluate(usage, member="n"):
    kind = "part" if usage == "part" else "action"
    text = SOURCE.replace("KIND", kind).replace("USAGE", usage)
    text = text.replace("d.step.n", "d.step." + member)
    model = sp.loads(text)
    (result,) = sp.check_constraints(model).results
    return result


def test_action_usage_member_is_readable():
    for usage in USAGES:
        result = _evaluate(usage)
        assert result.value is True, (usage, result.error)


def test_typed_action_member_is_readable():
    result = _evaluate("action")
    assert result.error is None, result.error
    assert result.value is True


def test_perform_action_member_is_readable():
    result = _evaluate("perform action")
    assert result.error is None, result.error
    assert result.value is True


def test_undeclared_action_member_is_still_unknown():
    for usage in USAGES:
        result = _evaluate(usage, member="missing")
        assert result.value is None, usage
        assert result.error == (
            "Unknown name 'd.step.missing' (no 'missing' in scope)"
        ), (usage, result.error)
