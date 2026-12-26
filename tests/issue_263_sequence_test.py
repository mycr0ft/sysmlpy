"""Issue #263: sequence and collection evaluation in the evaluator.

The visitor glues collection literals (``(1, 2, 3)``) and sequence
operator chains (``xs->select { ... }->collect { ... }->sum()``) into
single QualifiedName feature references; the evaluator now recognizes
these glued forms and evaluates them in scope.
"""

from sysmlpy import loads
from sysmlpy.evaluator import check_constraints, collect_values
from sysmlpy.evaluator import evaluate_expression

MODEL_HEAD = """package P {
  private import ScalarValues::*;
  attribute xs : Integer[*] = (1, 2, 3);
"""

MODEL_TAIL = "}\n"


def _model(body):
    text = MODEL_HEAD + body + MODEL_TAIL
    model = loads(text)
    return model


def test_collection_literal_binds_list():
    model = _model("")
    assert collect_values(model)["P::xs"] == [1, 2, 3]


def test_select_filters_elements():
    model = _model("  attribute sel = xs->select { in x : Integer; x > 1 };\n")
    vals = collect_values(model)
    assert vals["P::sel"] == [2, 3]


def test_collect_maps_elements():
    model = _model("  attribute dbl = xs->collect { in x : Integer; x * 3 };\n")
    vals = collect_values(model)
    assert vals["P::dbl"] == [3, 6, 9]


def test_select_collect_sum_chain():
    model = _model(
        "  attribute total = xs->select { in x : Integer; x > 1 }"
        "->collect { in y : Integer; y * 2 }->sum();\n"
    )
    vals = collect_values(model)
    assert vals["P::total"] == 10


def test_sum_zero_arg_and_size():
    model = _model(
        "  attribute total = xs->sum();\n"
        "  attribute n = xs->size();\n"
    )
    vals = collect_values(model)
    assert vals["P::total"] == 6
    assert vals["P::n"] == 3


def test_sum_of_empty_collection_is_zero():
    result = evaluate_expression("xs->sum()", bindings={"xs": []})
    assert result == 0


def test_reject_filters_inverse():
    model = _model("  attribute small = xs->reject { in x : Integer; x > 1 };\n")
    vals = collect_values(model)
    assert vals["P::small"] == [1]


def test_contains_includes_excludes():
    model = _model(
        "  attribute has_two = xs->includes(2);\n"
        "  attribute lacks_five = xs->excludes(5);\n"
    )
    vals = collect_values(model)
    assert vals["P::has_two"] is True
    assert vals["P::lacks_five"] is True


def test_is_empty_zero_arg():
    model = _model("  attribute nonempty = xs->isEmpty();\n")
    vals = collect_values(model)
    assert vals["P::nonempty"] is False


def test_last_operator():
    model = _model("  attribute tail = xs->last();\n")
    vals = collect_values(model)
    assert vals["P::tail"] == 3


def test_collection_literal_of_expressions():
    model = _model("  attribute ys : Integer[*] = (1 + 1, 2 * 2);\n")
    vals = collect_values(model)
    assert vals["P::ys"] == [2, 4]


def test_scalar_wrapper_is_singleton_sequence():
    model = _model(
        "  attribute one : Integer = 42;\n"
        "  attribute n = one->size();\n"
    )
    vals = collect_values(model)
    assert vals["P::n"] == 1


def test_lambda_comparison_results_in_list():
    model = _model(
        "  attribute flags = xs->collect "
        "{ in x : Integer; x > 1 };\n"
    )
    vals = collect_values(model)
    assert vals["P::flags"] == [False, True, True]


def test_chain_result_feeds_constraint():
    model = loads(MODEL_HEAD
                  + "  attribute total = xs->select { in x : Integer; x > 1 }"
                    "->collect { in y : Integer; y * 2 }->sum();\n"
                  + "  assert constraint c { total == 10 };\n"
                  + MODEL_TAIL)
    report = check_constraints(model)
    assert report.failed == []
    assert len(report.passed) == 1
    assert report.results[0].value is True


def test_expression_evaluation_direct():
    assert evaluate_expression("(1, 2, 3)") == [1, 2, 3]
    assert evaluate_expression("(1, 2, 3)->sum()") == 6
    assert evaluate_expression(
        "(1, 2, 3)->select { in x : Integer; x > 1 }") == [2, 3]


def test_unknown_sequence_operation_is_reported():
    model = _model("  attribute bad = xs->smash();\n")
    collected = collect_values(model)
    message = str(collected["P::bad"])
    assert "smash" in message
    assert "Unsupported evaluation" in message
