"""Regression tests for issue #168.

``_make_reference_usage_dict()`` hardcoded all three ``FeatureDirection``
fields to empty strings, so ``in ref y;`` / ``out ref z;`` / ``inout ref w;``
lost their direction and dumped as a bare ``ref y;``. The kind-less form
(``in x;``) already read the direction off ``refPrefix().featureDirection()``;
the explicit-``ref`` path now does the same.
"""

import sysmlpy as sp

_SOURCE = "package P { action def A { in x; in ref y; out ref z; inout ref w; } }"


def _flat(source):
    return " ".join(sp.loads(source).dump().split())


def test_issue_168_directions_survive_on_explicit_ref():
    assert _flat(_SOURCE) == _SOURCE


def test_issue_168_round_trip_is_stable():
    assert _flat(_flat(_SOURCE)) == _SOURCE
