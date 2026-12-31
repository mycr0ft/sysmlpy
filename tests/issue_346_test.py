"""Issue #346: an explicit import picks the inherited requirement condition.

``private import B::R;`` in package C names one definition, so
``requirement r : R;`` inherits ``B::R``'s ``right`` condition — and only
that one — whichever order the packages are parsed in.  The declared
type lookup searched enclosing namespaces and then the whole model by
short name, skipping the import, so with ``A`` first it inherited
``A::R``'s ``left`` condition instead.
"""

import sysmlpy as sp

from sysmlpy.evaluator import check_constraints

A = "package A { requirement def R { require constraint left { true } } }"
B = "package B { requirement def R { require constraint right { false } } }"


def _imported(statement):
    return f"package C {{ {statement} requirement r : R; }}"


def _conditions(source):
    model = sp.loads(source)
    found = {}
    for result in check_constraints(model).results:
        if result.qualified_name.startswith("C::r::"):
            found[result.qualified_name] = result
    return found


def test_membership_import_selects_the_imported_definition():
    for source in (A + B, B + A):
        found = _conditions(source + _imported("private import B::R;"))

        assert list(found) == ["C::r::right"]
        assert found["C::r::right"].value is False


def test_wildcard_import_selects_the_imported_definition():
    for source in (A + B, B + A):
        found = _conditions(source + _imported("private import B::*;"))

        assert list(found) == ["C::r::right"]
        assert found["C::r::right"].value is False


def test_the_reverse_import_selects_the_other_definition():
    for source in (A + B, B + A):
        found = _conditions(source + _imported("private import A::R;"))

        assert list(found) == ["C::r::left"]
        assert found["C::r::left"].value is True


def test_a_qualified_type_is_unaffected_by_the_import_rule():
    for source in (A + B, B + A):
        found = _conditions(
            source + "package C { requirement r : B::R; }")

        assert list(found) == ["C::r::right"]
        assert found["C::r::right"].value is False


def test_the_definition_results_stay_separate():
    found = _conditions(A + B + _imported("private import B::R;"))

    assert not any(name.startswith(("A::R", "B::R")) for name in found)
