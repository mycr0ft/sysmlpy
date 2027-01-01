"""Regression tests for issue #120 — ``individual`` dropped from
requirement definitions.

The grammar puts ``INDIVIDUAL`` on ``occurrenceDefinitionPrefix``
(``basicDefinitionPrefix? ( INDIVIDUAL | INDIVIDUAL? basicDefinitionPrefix
)?``), but ``_get_occurrence_definition_prefix`` only looked at
``basicDefinitionPrefix``, so the flag was never read and
``individual requirement def R;`` dumps without ``individual``.
"""

import sysmlpy


def _dump(source):
    return " ".join(sysmlpy.loads(source).dump().split())


def test_individual_requirement_definition_round_trips():
    assert _dump("package P { individual requirement def R; }") == (
        "package P { individual requirement def R; }"
    )


def test_individual_part_definition_round_trips():
    assert _dump("package P { individual part def R; }") == (
        "package P { individual part def R; }"
    )


def test_individual_with_prefix_metadata_round_trips():
    assert _dump("package P { individual #M requirement def R; }") == (
        "package P { individual #M requirement def R; }"
    )


def test_individual_survives_two_rounds():
    once = _dump("package P { individual requirement def R; }")
    assert _dump(once) == once


def test_plain_requirement_definition_is_not_individual():
    assert _dump("package P { requirement def R; }") == (
        "package P { requirement def R; }"
    )
