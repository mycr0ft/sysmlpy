"""Issue #195: control nodes in ``Action.children`` have no ``parent``.

``Action._extract_nested_action`` appends the grammar node (ControlNode /
TerminateNode — reused as the model view via ``_ControlFlowNodeView``)
straight into ``_control_flow_nodes`` and ``children``, then returned
without assigning ``parent``; the grammar classes never defined one
either.  Following ``parent`` from a ``fork f;`` raised ``AttributeError``,
while a sibling ``action a;`` linked back fine.

The fix grafts ``parent`` onto each adopted node in that branch and adds
a class-level ``parent = None`` default on ``_ControlFlowNodeView`` so the
attribute answers even for unattached grammar nodes.
"""

import sysmlpy


def _only(src: str):
    model = sysmlpy.loads(src)
    issues = [
        (i.code, i.reference)
        for i in sysmlpy.analyze(model, style_checks=False)
        if i.severity == "error"
    ]
    return model, issues


def test_reporter_reproducer():
    """The exact probe from the issue: every row must end True True."""
    model = sysmlpy.loads(
        "package P { action def A { action a; fork f; terminate; } }"
    )
    a = model.find_one("A")
    rows = [
        (node.sysml_type, hasattr(node, "parent"),
         getattr(node, "parent", None) is a)
        for node in a.children
    ]
    assert rows == [
        ("action", True, True),
        ("fork", True, True),
        ("terminate", True, True),
    ]


def test_every_control_node_variant_gets_a_parent():
    model, issues = _only(
        "package P { action def A { fork f; join j; merge me; decide d; terminate; } }"
    )
    assert issues == []
    a = model.find_one("A")
    for kind in ("fork", "join", "merge", "decide", "terminate"):
        node = model.find_all(sysml_type=kind)[0]
        assert hasattr(node, "parent"), kind
        assert node.parent is a, kind


def test_unnamed_fork_gets_a_parent():
    model, _ = _only("package P { action def A { fork; } }")
    a = model.find_one("A")
    forks = model.find_all(sysml_type="fork")
    assert len(forks) == 1
    assert forks[0].name is None
    assert forks[0].parent is a


def test_unnamed_terminate_gets_a_parent():
    model, _ = _only("package P { action def A { terminate; } }")
    a = model.find_one("A")
    node = model.find_all(sysml_type="terminate")[0]
    assert node.parent is a


def test_control_nodes_in_perform_action_body_get_parents():
    model, issues = _only(
        "package P { part def V { perform action run { fork f; } } }"
    )
    assert issues == []
    run = model.find_one("run")
    fork = model.find_one("f")
    assert fork.parent is run


def test_parent_chain_walks_up_to_the_model():
    model, _ = _only("package P { action def A { fork f; } }")
    fork = model.find_one("f")
    root = fork
    hops = 0
    while getattr(root, "parent", None) is not None and hops < 64:
        root = root.parent
        hops += 1
    assert type(root).__name__ == "Model"
    assert root in getattr(model, "_models", [model]) or root is model


def test_control_nodes_are_covered_by_stable_ids():
    model, _ = _only(
        "package P { action def A { action a; fork f; terminate; } }"
    )
    a = model.find_one("A")
    ids = sysmlpy.stable_ids(model)
    for node in a.children:
        assert node in ids, node.sysml_type
        assert ids[node].startswith("sysml:")


def test_lookup_still_works_and_dump_is_unchanged():
    """Regression guard against issue #142 behavior."""
    src = "package P { action def A { fork f; join j; merge me; decide d; } }"
    model, issues = _only(src)
    assert issues == []
    assert len(model.find("f")) == 1
    assert len(model.find_all(sysml_type="terminate")) == 0
    text = model.dump()
    for fragment in ("fork f;", "join j;", "merge me;", "decide d;"):
        assert fragment in text
    reloaded = sysmlpy.loads(text)
    assert reloaded.dump() == text
    fork = reloaded.find_one("f")
    assert fork.parent is reloaded.find_one("A")
