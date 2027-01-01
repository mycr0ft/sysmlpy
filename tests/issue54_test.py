"""Issue #54: part typing was judged against a global simple-name search.

``_check_part_grammar`` called ``_find_definition_by_name(element, name)``
with the last segment of the type reference.  That search ignored the
usage's scope and the qualification, so the verdict for

    package A { requirement def TokenX; }
    package B { part def TokenX; part localX : TokenX; }

depended on which package the loader saw first: with A first, B's part was
reported as typed by a RequirementDefinition.  The reference is now resolved
from the scope enclosing the usage, honoring imports and qualification, and
the compatibility test accepts the definition kinds a part may legally be
typed by (PartDefinition and its Item and View specializations).
"""

import pytest

from sysmlpy import analyze, loads

PACKAGE_A = """
package A {
    requirement def TokenX {
        subject subjectX : ScalarValues::Real;
        require constraint { subjectX > 0 }
    }
}
"""


def package_b(typing):
    return f"""
package B {{
    private import ScalarValues::*;
    part def TokenX;
    item def ParcelX;
    view def LayoutX;
    part localX : {typing};
}}
"""


CASES = [
    ("localX : TokenX", "TokenX", []),
    ("localX : A::TokenX", "A::TokenX", ["INCOMPATIBLE_PART_DEFINITION"]),
    ("localX : ParcelX", "ParcelX", []),
    ("localX : LayoutX", "LayoutX", []),
    ("localX : MissingX", "MissingX", []),
]


def incompatible(source):
    return [
        issue.code
        for issue in analyze(loads(source), style_checks=False)
        if issue.code == "INCOMPATIBLE_PART_DEFINITION"
    ]


@pytest.mark.parametrize("label,typing,expected", CASES)
@pytest.mark.parametrize("order", ["a_first", "b_first"])
def test_part_typing_is_order_independent(order, label, typing, expected):
    body = package_b(typing)
    source = PACKAGE_A + body if order == "a_first" else body + PACKAGE_A
    assert incompatible(source) == expected


def test_requirement_definition_in_the_same_scope_is_reported():
    source = """
    package B {
        requirement def R;
        part p : R;
    }
    """
    assert incompatible(source) == ["INCOMPATIBLE_PART_DEFINITION"]


def test_compatible_part_definition_stays_clean():
    source = """
    package B {
        part def P;
        part p : P;
    }
    """
    assert analyze(loads(source), style_checks=False) == []
