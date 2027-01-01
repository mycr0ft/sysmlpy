"""Regression tests for issue #122 — ``doc`` is None on state and action
elements while ``dump()`` still emits the comment.

Both ``State.load_from_grammar`` and ``Action.load_from_grammar`` hand-roll
their body dispatch and had no arm for ``Documentation``/``CommentSysML``
(the shared ``_load_body_members`` helper has one), so the text stayed in the
grammar tree only.  ``Action.__init__`` also never set ``doc`` at all.
"""

import sysmlpy

# element name -> (source, marker that must appear in the doc string)
# Keys are the declared element names, so each case must use a distinct one:
# an earlier draft reused "A" for both the part def and the action def and the
# dict silently dropped the part-def case.
CASES = {
    "PA": ("package P { part def PA { doc /* part doc */ } }", "part doc"),
    "R": ("package P { requirement def R { doc /* req doc */ } }", "req doc"),
    "M": ("package P { state def M { doc /* machine doc */ } }", "machine doc"),
    "AA": ("package P { action def AA { doc /* action doc */ } }", "action doc"),
    "m": (
        "package P { state def M; state m : M " "{ doc /* state doc */ } }",
        "state doc",
    ),
    "a": (
        "package P { action def AA; action a : AA " "{ doc /* usage doc */ } }",
        "usage doc",
    ),
}


def _by_name(model):
    found = {}
    model.traverse(
        lambda node, depth: found.setdefault(getattr(node, "name", None), node)
    )
    found.pop(None, None)
    return found


def test_doc_is_read_for_every_body_kind():
    for name, (source, marker) in CASES.items():
        node = _by_name(sysmlpy.loads(source))[name]
        doc = getattr(node, "doc", None)
        assert isinstance(
            doc, str
        ), f"issue #122: {type(node).__name__} {name} has doc={doc!r}"
        assert marker in doc


def test_state_and_action_define_doc_attribute():
    model = sysmlpy.loads(
        "package P { state def M { doc /* m */ } " "action def A { doc /* a */ } }"
    )
    for type_name in ("state", "action"):
        node = model.find_all(type=type_name)[0]
        assert isinstance(getattr(node, "doc", None), str)


def test_doc_and_dump_agree():
    source, marker = CASES["M"][0], CASES["M"][1]
    model = sysmlpy.loads(source)
    assert marker in model.find_all(type="state")[0].doc
    assert marker in model.dump()
