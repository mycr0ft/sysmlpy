"""Issue #142: ``find()``/``find_all()`` do not match control nodes by name.

``Action._extract_nested_action()`` appends the grammar ``ControlNode``
straight into ``Action.children``.  That node stores the name in
``declared_name`` and the kind in ``keyword``, while both search methods
filtered on ``name``.  A named ``fork f;`` was therefore invisible to
``find("f")``, ``find_all(name="f")`` and ``find(sysml_type="fork")``,
although ``traverse()`` already visited it.

The fix gives the control-flow grammar nodes a model-element view
(``_ControlFlowNodeView`` in ``grammar/classes.py``) and keeps a name/type
fallback in ``navigate`` for any node that arrives without one.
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


ALL_KINDS = (
    "fork f;",
    "join j;",
    "merge me;",
    "decide d;",
)


def test_named_control_nodes_are_found_by_name():
    """The reported case: one fork, both searches."""
    model, issues = _only("package P { action def A { fork f; } }")
    assert issues == []
    assert len(model.find("f")) == 1
    assert len(model.find_all(name="f")) == 1


def test_every_control_kind_is_found_by_name():
    expected = {"f": "fork", "j": "join", "me": "merge", "d": "decide"}
    src = "package P { action def A { %s } }" % " ".join(ALL_KINDS)
    model, issues = _only(src)
    assert issues == []
    for name, kind in expected.items():
        assert len(model.find(name)) == 1, name
        assert len(model.find_all(name=name)) == 1, name
        found = model.find(name)[0]
        assert found.name == name
        assert found.sysml_type == kind


def test_control_nodes_are_found_by_type():
    src = "package P { action def A { %s } }" % " ".join(ALL_KINDS)
    model, issues = _only(src)
    assert issues == []
    for kind in ("fork", "join", "merge", "decide"):
        hits = model.find_all(sysml_type=kind)
        assert len(hits) == 1, kind
        assert hits[0].sysml_type == kind
    assert len(model.find(sysml_type="fork")) == 1


def test_a_named_action_is_still_found_as_before():
    """The issue's contrast case must keep working."""
    model, issues = _only("package P { action def A { action f; } }")
    assert issues == []
    assert len(model.find("f")) == 1
    named = [e for e in model.find_all(sysml_type="action") if e.name == "f"]
    assert len(named) == 1


def test_unnamed_control_node_stays_unnamed():
    """``fork;`` has no name, so no name search may match it."""
    model, issues = _only("package P { action def A { fork; fork f; } }")
    assert issues == []
    assert len(model.find("f")) == 1
    assert len(model.find_all(sysml_type="fork")) == 2
    names = [node.name for node in model.find_all(sysml_type="fork")]
    assert sorted(name for name in names if name) == ["f"]
    assert names.count(None) == 1


def test_control_node_search_does_not_disturb_the_dump():
    src = "package P { action def A { fork f; join j; merge me; decide d; } }"
    model, issues = _only(src)
    assert issues == []
    text = model.dump()
    for fragment in ("fork f;", "join j;", "merge me;", "decide d;"):
        assert fragment in text
    reloaded = sysmlpy.loads(text)
    assert reloaded.dump() == text
    assert len(reloaded.find("me")) == 1


def test_terminate_node_reaches_children():
    """``terminate stop;`` used to be dropped from ``Action.children``.

    The member matched no branch of the action-body dispatch, so the node
    was invisible to ``find``/``find_all``/``traverse`` even though the
    grammar (and the dump) kept it.
    """
    model, _ = _only("package P { action def B { terminate stop; } }")
    action = model.find("B")[0]
    kinds = [type(child).__name__ for child in action.children]
    assert "TerminateNode" in kinds
    assert len(model.find_all(sysml_type="terminate")) == 1
    # ``stop`` is the node being terminated, not a name for the terminate node.
    assert len(model.find("stop")) == 0
    assert "terminate stop;" in " ".join(model.dump().split())
