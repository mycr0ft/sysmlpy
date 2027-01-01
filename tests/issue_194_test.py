"""Regression tests for issue #194.

A ``calc`` usage nested inside an action (or part) previously had
``parent is None`` and its ``stable_id`` raised ``TypeError: to_interchange
expects a Model or SysML text, not Calculation`` -- the child was appended
without a parent and the stable-ID fallback could not walk up.
"""

import sysmlpy


def _calc_model(owner_src):
    return sysmlpy.loads(f"package P {{ {owner_src} }}")


def _find_calc(model):
    return model.find("c")[0]


def test_calc_in_action_has_parent():
    m = _calc_model("action def A { action a { calc c; } }")
    c = _find_calc(m)
    a = m.find("a")[0]
    assert c.parent is a


def test_calc_in_part_has_parent():
    m = _calc_model("part p { calc c; }")
    c = _find_calc(m)
    assert c.parent is m.find("p")[0]


def test_calc_stable_id_matches_map():
    for owner in (
        "action def A { action a { calc c; } }",
        "part p { calc c; }",
    ):
        m = _calc_model(owner)
        c = _find_calc(m)
        ids = sysmlpy.stable_ids(m)
        assert c in ids
        assert c.stable_id == ids[c]
        assert c.stable_id


def test_calc_stable_id_stable_across_parse():
    src = "package P { action def A { action a { calc c; } } }"
    c1 = _find_calc(sysmlpy.loads(src))
    c2 = _find_calc(sysmlpy.loads(src))
    assert c1.stable_id == c2.stable_id
