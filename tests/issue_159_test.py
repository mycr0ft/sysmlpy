"""Regression tests for issue #159.

``_make_action_usage_element()`` hardcoded ``valuepart: None`` when building
the declaration dict for a nested action usage, so ``action y : T default x``
and ``action z : T = x`` both lost their value part at load time. The dump
was stable across reloads, which hid the loss from idempotence checks.
The gate here compares the dump against the source text.
"""

import sysmlpy as sp

_SOURCE = """package P {
    action def T;
    action def A {
        action x : T;
        action y : T default x;
        action z : T = x;
    }
}"""

_EXPECTED = (
    "package P { action def T; action def A { action x : T; "
    "action y : T default x; action z : T = x; } }"
)


def _flat(source):
    return " ".join(sp.loads(source).dump().split())


def test_issue_159_default_and_binding_survive_load_dump():
    assert _flat(_SOURCE) == _EXPECTED


def test_issue_159_round_trip_is_stable_after_fix():
    once = _flat(_SOURCE)
    twice = _flat(once)
    assert twice == _EXPECTED
