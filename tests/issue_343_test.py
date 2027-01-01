"""Issue #343: a bare ``subactions`` must resolve inside an action definition.

``Actions::Action::subactions`` is a derived collection every action
usage inherits, so a constraint declared in an ``action def`` body reads
it without qualification exactly like it does behind ``this.``.  The
first-segment lookup in ``_Evaluator.resolve`` only searched declared
names, so the bare spelling fell through to ``UnknownNameError`` while
``this.subactions`` evaluated.

The controls pin the collection's contents: one owned action makes the
count 1, no action or two actions make it 0 or 2 — never an error.
"""

import sysmlpy as sp

from sysmlpy.evaluator import check_constraints

TEMPLATE = """
package P {
    action def Job {
        :BODY:
        assert constraint one { SequenceFunctions::size(:REF:) == 1 }
    }
}
"""

ONE = "action work;"
NONE = ""
TWO = "action work; action rest;"


def _result(body, ref):
    model = sp.loads(TEMPLATE.replace(":BODY:", body).replace(":REF:", ref))
    (result,) = check_constraints(model).results
    return result


def test_bare_subactions_resolves():
    result = _result(ONE, "subactions")

    assert result.error is None
    assert result.value is True
    assert result.reason is None


def test_qualified_subactions_still_resolves():
    result = _result(ONE, "this.subactions")

    assert result.error is None
    assert result.value is True
    assert result.reason is None


def test_bare_spelling_agrees_with_the_qualified_one():
    for body in (NONE, TWO):
        bare = _result(body, "subactions")
        qualified = _result(body, "this.subactions")

        assert bare.error is None
        assert (bare.value, bare.reason) == (qualified.value, qualified.reason)
        assert bare.value is False


def test_qualified_collection_counts_the_owned_actions():
    assert _result(NONE, "this.subactions").value is False
    assert _result(TWO, "this.subactions").value is False


def test_bare_collection_holds_the_owned_actions():
    source = (
        TEMPLATE.replace(":BODY:", TWO)
        .replace(":REF:", "subactions")
        .replace("== 1", "== 2")
    )
    (result,) = check_constraints(sp.loads(source)).results

    assert result.error is None
    assert result.value is True
