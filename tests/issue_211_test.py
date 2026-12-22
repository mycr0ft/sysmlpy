"""Regression test for issue #211: requirement-typed connection ends are
not requirement-coverage gaps.

A ``connection def`` declares its ends as requirement-typed features::

    connection def Pair {
        end requirement origin : R;
        end requirement target : R;
    }

Those ends name the roles of the connection; they are not traceable
requirement instances, so ``REQUIREMENT_UNCOVERED`` must not fire for
them.  The ends carry the ``end`` keyword on the ``RefPrefix`` three
wrappers below the usage's grammar (``OccurrenceUsagePrefix`` →
``BasicUsagePrefix`` → ``RefPrefix``), which distinguishes them from a
standalone requirement usage — that case (including a requirement used
as a reference feature) must keep warning.
"""

import sysmlpy as sp

_CRASHES = ("Traceback", "AttributeError", "TypeError", "NoneType")


def _uncovered(text):
    model = sp.loads(text)
    return sorted(
        diagnostic.reference
        for diagnostic in sp.analyze(model, style_checks=False)
        if diagnostic.code == "REQUIREMENT_UNCOVERED"
    )


def test_issue_211_named_connection_ends_are_not_uncovered():
    """The reporter's repro: only the standalone requirement is a gap."""
    assert _uncovered("""
    package P {
        requirement def R;
        requirement actual : R;
        connection def Pair {
            end requirement origin : R;
            end requirement target : R;
        }
    }
    """) == ["P::actual"]


def test_issue_211_anonymous_connection_ends_are_not_uncovered():
    """Anonymous formal ends follow the same rule, synthetic name or not."""
    assert _uncovered("""
    package P {
        requirement def R;
        connection def Pair {
            end requirement : R;
            end requirement : R;
        }
    }
    """) == []


def test_issue_211_plain_and_reference_requirement_usages_still_warn():
    """Negative control: a usage without ``end`` stays a coverage gap."""
    assert _uncovered("""
    package Q {
        requirement def R;
        requirement plain : R;
        ref requirement referenced : R;
    }
    """) == ["Q::plain", "Q::referenced"]


def test_issue_211_checked_against_crashes():
    """The analysis itself must not blow up on either shape."""
    model = sp.loads("""
    package P {
        requirement def R;
        connection def Pair {
            end requirement origin : R;
            end requirement : R;
        }
    }
    """)
    diagnostics = sp.analyze(model, style_checks=False)
    for diagnostic in diagnostics:
        assert not any(marker in str(diagnostic) for marker in _CRASHES)
