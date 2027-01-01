"""Issue #144: casts inside conditionals and nested casts lose their receiver.

``_PARENTHESIZED_CHAIN`` demanded that the expression start with ``(`` and
excluded parentheses inside the receiver, so ``if true ? (t as Tag).code
else 0`` and ``((t as Tag) as Tag).code`` both degraded to a bare ``code``
and were reported unresolved — while accepting ``.typo`` as if it existed.

The fix replaces that single regular expression with a depth-aware scanner
(``_matching_paren`` / ``_strip_outer_parens`` / ``_top_level_as_split``), so
the receiver of a trailing ``.member`` survives however deeply it is wrapped.
"""

import sysmlpy

DECLS = """package P {
    item def Tag { attribute code; }
    item t : Tag;
    %s
}"""


def _diagnostics(body: str):
    model = sysmlpy.loads(DECLS % body)
    return [
        (issue.element.name, issue.code, issue.reference)
        for issue in sysmlpy.analyze(model, style_checks=False)
        if issue.severity == "error"
    ]


def test_reported_conditional_and_nested_cast_are_resolved():
    """The reported case, verbatim: no diagnostics at all."""
    assert (
        _diagnostics(
            "attribute a = if true ? (t as Tag).code else 0;\n"
            "    attribute b = ((t as Tag) as Tag).code;"
        )
        == []
    )


def test_reported_misspelling_is_no_longer_accepted():
    """The false negative in the report: ``.typo`` on a cast receiver."""
    found = _diagnostics(
        "attribute typo;\n"
        "    attribute a = if true ? (t as Tag).typo else 0;\n"
        "    attribute b = ((t as Tag) as Tag).typo;"
    )
    assert [name for name, _, _ in found] == ["a", "b"]
    assert {code for _, code, _ in found} == {"UNRESOLVED_EXPRESSION_IDENTIFIER"}
    assert all("typo" in reference for _, _, reference in found)
    assert all(reference == "t.typo" for _, _, reference in found)


def test_plain_and_doubly_parenthesised_receivers_stay_clean():
    assert (
        _diagnostics("attribute c = (t).code;\n" "    attribute d = ((t)).code;") == []
    )


def test_plain_and_doubly_parenthesised_receivers_report_real_typos():
    found = _diagnostics("attribute c = (t).typo;\n" "    attribute d = ((t)).typo;")
    assert [name for name, _, _ in found] == ["c", "d"]


def test_cast_inside_conditional_test_and_branches():
    assert (
        _diagnostics(
            "attribute e = if (t as Tag).code == 1 ? (t as Tag).code else (t as Tag).code;"
        )
        == []
    )


def test_cast_receiver_survives_a_member_chain():
    """A further ``.member`` after the cast keeps the whole receiver."""
    assert (
        _diagnostics(
            "item def Wrap { attribute inner; }\n"
            "    attribute f = ((t as Tag) as Tag).code;"
        )
        == []
    )


def test_earlier_cast_shapes_still_pass():
    """Regression guards for #103 and #110, which share this code path."""
    assert (
        _diagnostics(
            "attribute g = (t as Tag).code;\n"
            "    attribute h = (t as Tag).code == null;"
        )
        == []
    )


def test_conditional_without_cast_is_untouched():
    assert _diagnostics("attribute i = if true ? t.code else t.code;") == []
