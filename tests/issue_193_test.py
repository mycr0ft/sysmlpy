"""Issue #193: action parameter lists omit ``inout`` parameters.

``_extract_parameter_from_non_occurrence`` only checked
``FeatureDirection.isIn``/``isOut``; for ``inout y;`` both are false
(``isInOut`` is true), so the parameter matched neither ``action_inputs``
nor ``action_outputs`` and vanished — while the retained grammar body
still emitted it in ``dump()``, so the model text and the public
signature disagreed.

The fix detects ``isInOut``: an ``inout`` parameter now appears in BOTH
``action_inputs`` and ``action_outputs`` (intentional behavior change),
and the new ``Action.action_parameters`` property lists every parameter
in declaration order as ``ActionParameter(name, type, direction)``
entries so bidirectional parameters are discoverable.
"""

import sysmlpy
from sysmlpy.usage import ActionParameter


def _only(src: str):
    model = sysmlpy.loads(src)
    issues = [
        (i.code, i.reference)
        for i in sysmlpy.analyze(model, style_checks=False)
        if i.severity == "error"
    ]
    return model, issues


def test_reporter_reproducer():
    """The exact snippet from the issue report."""
    model = sysmlpy.loads("package P { action def A { in x; inout y; out z; } }")
    a = model.find_one("A")
    assert " ".join(a.dump().split()) == "action def A { in x; inout y; out z; }"
    assert a.action_inputs == [("x", None), ("y", None)]
    assert a.action_outputs == [("y", None), ("z", None)]


def test_lone_inout_parameter_is_not_dropped():
    """Reporter: 'with just ``inout y;``, both lists are empty'."""
    model, issues = _only("package P { action def A { inout y; } }")
    assert issues == []
    a = model.find_one("A")
    assert a.action_inputs == [("y", None)]
    assert a.action_outputs == [("y", None)]


def test_inout_parameter_keeps_its_declared_type():
    model, issues = _only(
        "package P { action def A { inout y : Real; out z : Image; } }"
    )
    assert issues == []
    a = model.find_one("A")
    assert ("y", "Real") in a.action_inputs
    assert ("y", "Real") in a.action_outputs
    assert ("z", "Image") in a.action_outputs


def test_action_parameters_lists_all_params_in_declaration_order():
    model, _ = _only("package P { action def A { in x; inout y; out z; } }")
    a = model.find_one("A")
    assert a.action_parameters == [
        ActionParameter("x", None, "in"),
        ActionParameter("y", None, "inout"),
        ActionParameter("z", None, "out"),
    ]
    # Named access is how a caller tells bidirectional parameters apart.
    assert [p.name for p in a.action_parameters if p.direction == "inout"] == ["y"]


def test_inout_works_in_nested_action_usage():
    model, issues = _only(
        "package P { action def A { action sub { inout y; } } }"
    )
    assert issues == []
    sub = model.find_one("sub")
    assert ("y", None) in sub.action_inputs
    assert ("y", None) in sub.action_outputs
    assert [p.direction for p in sub.action_parameters] == ["inout"]


def test_inout_works_in_perform_action_body():
    model, issues = _only(
        "package P { part def V { perform action run { inout y; } } }"
    )
    assert issues == []
    run = model.find_one("run")
    assert ("y", None) in run.action_inputs
    assert ("y", None) in run.action_outputs


def test_existing_in_out_lists_keep_their_shape():
    """Backward compatibility: entries stay plain (name, type_name) tuples."""
    model, _ = _only("package P { action def A { in x; inout y; out z; } }")
    a = model.find_one("A")
    for entry in a.action_inputs + a.action_outputs:
        assert type(entry) is tuple
        assert len(entry) == 2


def test_programmatic_add_input_and_output_feed_the_combined_view():
    from sysmlpy import Action

    a = Action(definition=True, name="A")
    a.add_input("x").add_output("z")
    assert a.action_parameters == [
        ActionParameter("x", None, "in"),
        ActionParameter("z", None, "out"),
    ]


def test_dump_still_emits_exactly_one_inout_declaration():
    """Saving the model must not duplicate the inout parameter."""
    src = "package P { action def A { in x; inout y; out z; } }"
    model, _ = _only(src)
    text = model.dump()
    assert text.count("inout y") == 1
    reloaded = sysmlpy.loads(text)
    assert reloaded.dump() == text
    a = reloaded.find_one("A")
    assert ("y", None) in a.action_inputs
    assert ("y", None) in a.action_outputs
