"""Issue #345: a fully qualified part type beats file order.

``part box : B::Box;`` names ``B::Box`` outright, so ``box.n`` is 2 and
``box.n == 1`` is false whatever order the files load in.  The inherited
feature lookup used the collector's short-name table, which keeps the
first definition registered under a bare name, so loading ``A::Box``
first made ``box.n`` read 1.
"""

from pathlib import Path

import pytest

import sysmlpy as sp

from sysmlpy.evaluator import check_constraints

A = "package A { part def Box { attribute n : ScalarValues::Integer = 1; } }"
B = "package B { part def Box { attribute n : ScalarValues::Integer = 2; } }"
C = "package C { part box : B::Box; assert constraint isOne { box.n == 1 } }"

ORDERS = [
    ("ABC", (A, B, C)),
    ("ACB", (A, C, B)),
    ("BAC", (B, A, C)),
    ("BCA", (B, C, A)),
    ("CAB", (C, A, B)),
    ("CBA", (C, B, A)),
]


def _verdict(tmp_path, sources):
    tmp_path = Path(tmp_path)
    tmp_path.mkdir(parents=True, exist_ok=True)
    paths = []
    for index, source in enumerate(sources):
        path = Path(tmp_path) / f"{index}.sysml"
        path.write_text(source)
        paths.append(path)
    model = sp.load_files(paths)
    (result,) = check_constraints(model).results
    assert result.qualified_name == "C::isOne"
    return result


@pytest.mark.parametrize("label, sources", ORDERS)
def test_declared_type_decides_the_verdict(tmp_path, label, sources):
    result = _verdict(tmp_path, sources)

    assert result.error is None
    assert result.value is False


def test_the_first_definition_is_not_preferred(tmp_path):
    a_first = _verdict(tmp_path / "a_first", (A, B, C))
    b_first = _verdict(tmp_path / "b_first", (B, A, C))

    assert (a_first.value, a_first.reason) == (b_first.value, b_first.reason)


def test_renaming_the_other_package_changes_nothing(tmp_path):
    source = A.replace("Box", "ItemA")

    assert _verdict(tmp_path, (source, B, C)).value is False


def test_without_the_other_package_the_check_fails(tmp_path):
    assert _verdict(tmp_path, (B, C)).value is False


def test_the_declared_value_passes_when_the_constraint_asks_for_it(tmp_path):
    assert _verdict(tmp_path, (A, B, C.replace("== 1", "== 2"))).value is True
