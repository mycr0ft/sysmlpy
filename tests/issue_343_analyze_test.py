"""Issue #343: the analyzer must resolve ``this.<name>`` inside a feature body.

``this`` inside a feature body names the occurrence that owns the
expression — the innermost enclosing usage, or the enclosing definition
when the constraint sits directly in a definition body (the rule
``_Evaluator._context_namespace`` applies).  ``this.subactions`` is
therefore a member reference into that occurrence, and ``subactions``
comes from the standard-library lineage (``Actions::Action::subactions``),
exactly like the bare spelling that already resolved.

``analyze()`` had no handling for a ``this`` head at all: the head never
resolved, so ``this.subactions`` was reported as
``UNRESOLVED_EXPRESSION_IDENTIFIER`` while ``check_constraints`` evaluated
the very same expression to ``True``.

The controls below are the point of the fix: only a member the occurrence
really has may resolve.  An unknown member (``this.nosuchfeature``), a
misspelled library collection (``this.subaction``), a mis-typed path
segment (``this.subactions.x``), and every ``this`` with no owning
occurrence (package level, a part definition with no such member, an
attribute definition) must keep being reported.
"""

import sysmlpy as sp

UNRESOLVED = "UNRESOLVED_EXPRESSION_IDENTIFIER"

JOB = """
package P {{
    action def Job {{
        action work;
        assert constraint one {{ SequenceFunctions::size({expr}) == 1 }}
    }}
}}
"""


def _analyze(source):
    return sp.analyze(sp.loads(source), style_checks=False)


def _codes(source):
    return [issue.code for issue in _analyze(source)]


def _unresolved(source):
    return [issue.reference for issue in _analyze(source) if issue.code == UNRESOLVED]


def _result(source):
    results = sp.check_constraints(sp.loads(source)).results
    assert len(results) == 1, [r.expression_text for r in results]
    return results[0]


# -- the defect -----------------------------------------------------------


def test_this_subactions_is_not_reported_inside_an_action_definition():
    assert _unresolved(JOB.format(expr="this.subactions")) == []


def test_this_subactions_agrees_with_the_evaluator():
    result = _result(JOB.format(expr="this.subactions"))

    assert (result.value, result.reason, result.error) == (True, None, None)


# -- neighbouring spellings that already worked ---------------------------


def test_bare_subactions_is_still_not_reported():
    # Only the analyzer is under test here; the evaluator half of #343
    # (bare ``subactions`` evaluating to ``True``) lives in evaluator.py.
    assert _codes(JOB.format(expr="subactions")) == []


def test_bare_member_reference_is_still_not_reported():
    assert _codes(JOB.format(expr="work")) == []
    assert _result(JOB.format(expr="work")).value is True


# -- negative controls: genuine unresolved identifiers stay reported ------


def test_this_unknown_member_is_still_reported():
    assert _unresolved(JOB.format(expr="this.nosuchfeature")) == ["this.nosuchfeature"]


def test_this_misspelled_library_collection_is_still_reported():
    assert _unresolved(JOB.format(expr="this.subaction")) == ["this.subaction"]


def test_this_member_with_unknown_tail_is_still_reported():
    assert _unresolved(JOB.format(expr="this.subactions.nosuchfeature")) == [
        "this.subactions.nosuchfeature"
    ]


def test_unknown_bare_name_is_still_reported():
    assert _unresolved(JOB.format(expr="bogus")) == ["bogus"]


def test_this_at_package_level_is_still_reported():
    source = """
    package P {
        assert constraint c { SequenceFunctions::size(this.subactions) == 1 }
    }
    """

    assert _unresolved(source) == ["this.subactions"]


def test_this_unknown_member_at_package_level_is_still_reported():
    source = """
    package P {
        assert constraint c { SequenceFunctions::size(this.bogus) == 1 }
    }
    """

    assert _unresolved(source) == ["this.bogus"]


def test_this_unknown_member_in_a_part_definition_is_still_reported():
    source = """
    package P {
        part def Frame {
            part inner;
            assert constraint c { SequenceFunctions::size(this.subactions) == 1 }
        }
    }
    """

    assert _unresolved(source) == ["this.subactions"]


def test_this_unknown_member_in_an_attribute_definition_is_still_reported():
    source = """
    package P {
        attribute def A {
            attribute x : ScalarValues::Integer;
            assert constraint c { this.subactions == x }
        }
    }
    """

    assert _unresolved(source) == ["this.subactions"]


# -- a member the occurrence really has resolves in the same spellings ----


def test_this_existing_member_of_a_part_definition_resolves():
    source = """
    package P {
        part def Frame {
            part inner;
            assert constraint c { SequenceFunctions::size(this.inner) == 1 }
        }
    }
    """

    assert _unresolved(source) == []
    assert _result(source).value is True


def test_this_finds_library_features_of_the_enclosing_usage():
    # ``other`` is an action usage, so its Actions::Action lineage supplies
    # ``subactions`` just like it does for the enclosing definition; the
    # evaluator resolves the same expression (to an empty collection).
    source = """
    package P {
        action def Job {
            action work;
            action other {
                assert constraint c { SequenceFunctions::size(this.subactions) == 1 }
            }
        }
    }
    """

    assert _unresolved(source) == []
    assert _result(source).value is False
