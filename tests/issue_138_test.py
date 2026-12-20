"""Issue #138: search and traceability miss requirements nested in action bodies.

``find()`` and ``extract_traceability()`` only walked ``Model.children``, and
nested usages were collected the wrong way in two places:

* ``Action._process_nested_usage()`` built model elements only for grammar
  members whose class name contained *Action*; a ``requirement``, ``state`` or
  ``calc`` written inside an action body was parsed and then dropped on the
  floor, so ``requirement r1;`` in an action body never became an element.
* ``State._extract_do_action()`` (and the ``entry``/``exit`` twins) parked the
  grammar ``StateActionUsage`` in ``do_actions`` without ever building a model
  element, so ``do action run { requirement r2; }`` contributed nothing to
  ``State.children``: neither ``run`` nor ``r2`` was reachable.

Both now load the element and append it to the owner's ``children``, which is
what ``find()``, ``traverse()`` and ``extract_traceability()`` walk.  The
grammar nodes stay in ``_do_actions``/``_entry_actions``/``_exit_actions`` so
``dump()`` still re-emits them once.
"""

import sysmlpy


def _model(src):
    return sysmlpy.loads(src)


def _errors(model):
    return [
        (issue.code, issue.reference)
        for issue in sysmlpy.analyze(model, style_checks=False)
        if issue.severity == "error"
    ]


def test_requirement_in_action_body_is_findable():
    model = _model(
        """
        package P {
            requirement def Top;
            action def A {
                requirement r1;
            }
        }
        """
    )
    assert _errors(model) == []

    assert [node.name for node in model.find("r1")] == ["r1"]
    action = model.find("A")[0]
    assert [child.name for child in action.children] == ["r1"]
    assert action.children[0].sysml_type == "requirement"


def test_requirement_in_do_action_body_is_findable():
    model = _model(
        """
        package P {
            requirement def Top;
            state def S {
                do action run {
                    requirement r2;
                }
            }
        }
        """
    )
    assert _errors(model) == []

    assert [node.name for node in model.find("run")] == ["run"]
    assert [node.name for node in model.find("r2")] == ["r2"]

    state = model.find("S")[0]
    children = [(child.sysml_type, child.name) for child in state.children]
    assert children == [("action", "run")]


def test_entry_and_exit_actions_are_children_too():
    model = _model(
        """
        package P {
            state def S {
                entry action start;
                do action run;
                exit action stop;
            }
        }
        """
    )
    assert _errors(model) == []

    state = model.find("S")[0]
    assert [child.name for child in state.children] == ["start", "run", "stop"]
    for name in ("start", "run", "stop"):
        assert len(model.find(name)) == 1


def test_extract_traceability_walks_nested_requirement():
    model = _model(
        """
        package P {
            requirement def Top;
            action def A {
                requirement r1;
            }
            state def S {
                do action run {
                    requirement r2;
                }
            }
        }
        """
    )

    found = {trace.name for trace in sysmlpy.extract_traceability(model).requirements}
    assert {"r1", "r2", "Top"} <= found


def test_dump_emits_each_nested_usage_once():
    source = """
        package P {
            state def S {
                entry action start;
                do action run {
                    requirement r2;
                }
                exit action stop;
            }
        }
        """
    dumped = _model(source).dump()
    assert dumped.count("do action run") == 1
    assert dumped.count("requirement r2") == 1
    assert dumped.count("entry action start") == 1
    assert dumped.count("exit action stop") == 1
