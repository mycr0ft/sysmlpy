"""Issue #304: edits must not leave ``check_constraints()`` reading a stale tree.

``set_value()`` (and the other public mutators) rewrite the edited child's
grammar, but a ``Model`` keeps its model-level grammar body until the next
``dump()``.  Since #250 the evaluator reads that tree directly instead of
serializing and re-parsing, so a value written through the API was invisible
to it: ``level = 2`` passed ``level <= 5``, then ``set_value(9)`` still
reported a pass.  The object tree now carries a revision counter that every
mutator bumps, and the evaluator falls back to dump/re-parse once it has
moved past the revision the grammar body was built from.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent / "src"))

import sysmlpy as sp

SRC = """package P {
    attribute level = 2;
    assert constraint low { level <= 5 }
}
"""


def _load():
    model = sp.loads(SRC)
    (level,) = model.find("level")
    return model, level


def _verdict(model):
    results = sp.check_constraints(model).results
    assert len(results) == 1
    return results[0]


def test_set_value_reaches_constraint_check():
    model, level = _load()
    assert _verdict(model).value is True
    level.set_value(9)
    result = _verdict(model)
    assert result.value is False
    assert result.passed is False


def test_set_value_reaches_value_collection_before_dump():
    model, level = _load()
    level.set_value(9)
    assert sp.collect_values(model)["P::level"] == 9


def test_set_value_reaches_expression_evaluation():
    model, level = _load()
    level.set_value(9)
    assert sp.evaluate_expression("level - 5", model=model, element="P") == 4


def test_repeated_edits_keep_reaching_the_evaluator():
    model, level = _load()
    for value, expected in ((9, False), (1, True), (7, False), (0, True)):
        level.set_value(value)
        assert sp.collect_values(model)["P::level"] == value
        assert _verdict(model).value is expected


def test_dump_does_not_hide_an_earlier_edit():
    model, level = _load()
    level.set_value(9)
    assert "9" in model.dump()
    assert _verdict(model).value is False


def test_structural_edit_reaches_constraint_check():
    model, level = _load()
    level.set_value(9)
    part = sp.Part()._set_name("spare")
    model.children[0]._set_child(part)
    assert "spare" in model.dump()
    assert _verdict(model).value is False


def test_untouched_model_still_reads_its_tree():
    model, _ = _load()
    # No edit: repeated reads agree with each other and with the dump.
    first = sorted(sp.collect_values(model))
    sp.check_constraints(model)
    assert sorted(sp.collect_values(model)) == first
    assert "P::level" in first
    assert "level = 2" in model.dump()
