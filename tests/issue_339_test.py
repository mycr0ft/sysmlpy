"""Issue #339: an ordered action collection must expose both its members.

``ref action steps [2] ordered : Step default (a, b);`` carries its
default in the *declaration* (``ActionUsageDeclaration.valuepart``),
not in the wrapper's completion, so the collector never registered a
value for ``steps``: ``size(steps)`` then measured the feature's own
occurrence — one item — and answered 1.  The identical ``part`` case
registers ``(a, b)`` and answers 2.
"""

import sysmlpy as sp

from sysmlpy.evaluator import check_constraints

ACTION_MODEL = """
package P {
    private import SequenceFunctions::size;
    action def Step;
    action def Run {
        action a [1] : Step;
        action b [1] : Step;
        ref action steps [2] ordered : Step default (a, b);
        assert constraint pair { size(steps) == 2 }
        assert constraint single { size(steps) == 1 }
    }
}
"""

PART_CONTROL = ACTION_MODEL.replace("action", "part")


def _verdicts(source):
    return [r.value for r in check_constraints(sp.loads(source)).results]


def test_action_collection_counts_both_members():
    assert _verdicts(ACTION_MODEL) == [True, False]


def test_action_collection_matches_the_part_control():
    assert _verdicts(ACTION_MODEL) == _verdicts(PART_CONTROL) == [True, False]


def test_ordered_default_survives_a_dump_round_trip():
    dumped = sp.loads(ACTION_MODEL).dump()

    assert "default (a, b)" in " ".join(dumped.split())
    assert _verdicts(dumped) == [True, False]
