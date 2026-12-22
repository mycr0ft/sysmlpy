"""Tests for ``%sysml_eval`` (PLAN-gaps phase 2b, gap 9).

The command lives in :mod:`sysmlpy.session_commands` and delegates to
:func:`sysmlpy.evaluator.evaluate_expression` — the same path the REPL's
``%eval`` uses — so these tests pin the wrapper, not the evaluator (whose own
coverage is ``tests/evaluator_test.py``).  Fixtures are hand-authored inline;
nothing here touches the network.
"""

from __future__ import annotations

from pathlib import Path

import pytest

import sysmlpy
from sysmlpy.repo_commands import CommandError
from sysmlpy.session_commands import SessionCommands, format_value

MODEL_SRC = """
package Demo {
    attribute mass = 5;
    attribute speed = 4;
    attribute range = mass * speed;

    part def Vehicle {
        attribute wheels = 4;
        attribute spare = 1;
    }
}
"""


@pytest.fixture()
def model():
    return sysmlpy.loads(MODEL_SRC)


@pytest.fixture()
def output():
    return []


@pytest.fixture()
def commands(model, output):
    return SessionCommands(lambda: model, out=output.append)


# ---------------------------------------------------------------------------
# computed values
# ---------------------------------------------------------------------------


def test_eval_returns_an_attribute_value(commands):
    assert commands.evaluate("mass") == 5


def test_eval_returns_a_numeric_expression(commands):
    assert commands.evaluate("2*3") == 6


def test_eval_combines_attributes(commands):
    assert commands.evaluate("mass * speed") == 20


def test_eval_reads_a_derived_attribute(commands):
    assert commands.evaluate("range") == 20


def test_eval_resolves_a_qualified_name(commands):
    assert commands.evaluate("Demo::mass") == 5


def test_eval_resolves_a_nested_member(commands):
    assert commands.evaluate("Vehicle::wheels") == 4


def test_eval_parses_subtraction_as_arithmetic_not_an_option(commands):
    assert commands.evaluate("mass - 1") == 4


def test_eval_prints_the_value(commands, output):
    assert commands.evaluate("2*3") == 6
    assert output == ["= 6"]


def test_eval_prints_attribute_values(commands, output):
    commands.evaluate("mass * speed")
    assert output == ["= 20"]


# ---------------------------------------------------------------------------
# graceful failures
# ---------------------------------------------------------------------------


def test_eval_errors_gracefully_on_an_unresolvable_name(commands, output):
    with pytest.raises(CommandError) as caught:
        commands.evaluate("nosuchname")
    assert "nosuchname" in str(caught.value)
    assert output == []


def test_eval_errors_gracefully_on_a_malformed_expression(commands, output):
    with pytest.raises(CommandError) as caught:
        commands.evaluate("mass +")
    assert "mass +" in str(caught.value)
    assert output == []


def test_eval_requires_an_expression(commands):
    with pytest.raises(CommandError) as caught:
        commands.evaluate("   ")
    assert "needs an expression" in str(caught.value)


def test_eval_without_a_session_model():
    commands = SessionCommands(lambda: None, out=lambda _line: None)
    with pytest.raises(CommandError) as caught:
        commands.evaluate("2*3")
    assert "no session model" in str(caught.value)


def test_eval_does_not_mutate_the_model(commands, model):
    before = model.dump()
    commands.evaluate("mass * speed")
    assert model.dump() == before


# ---------------------------------------------------------------------------
# value presentation
# ---------------------------------------------------------------------------


def test_format_value_spells_booleans_as_sysml_literals():
    assert format_value(True) == "true"
    assert format_value(False) == "false"
    assert format_value(6) == "6"
    assert format_value(None) == "null"


# ---------------------------------------------------------------------------
# dispatch and module hygiene
# ---------------------------------------------------------------------------


def test_run_dispatches_eval(commands):
    assert commands.run("eval", "2*3") == 6


def test_command_layer_imports_no_ipython():
    source = Path(sysmlpy.session_commands.__file__).read_text(encoding="utf-8")
    assert "import IPython" not in source
    assert "from IPython" not in source
    assert "ipython_magic" not in source


def test_magics_expose_the_eval_command():
    pytest.importorskip("IPython")
    from sysmlpy.ipython_magic import SysMLMagics

    for attribute in ("sysml_eval", "_run_session_command", "_session"):
        assert hasattr(SysMLMagics, attribute)
