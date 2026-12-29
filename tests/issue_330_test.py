# Issue #330: result path for a requirement nested in a do action.
#
# ``state def S { do action run { requirement req : R; } }``.  The model
# API already reports ``run`` as ``req``'s owner, so the inherited
# condition result must be qualified the same way:
# ``P::S::run::req::check``.  On 0.119.2 the collector opened no
# namespace for the anonymous action usage that carries the name on its
# performed-action part, so the row came out as ``P::S::req::check`` --
# a path that does not exist in the model.

import sysmlpy

SRC = """\
package P {
    requirement def R { require constraint check { true } }
    state def S {
        do action run { requirement req : R; }
    }
}
"""


def _rows():
    report = sysmlpy.check_constraints(sysmlpy.loads(SRC))
    return {r.qualified_name: r for r in report.results}


def test_issue_330_nested_requirement_keeps_action_name():
    row = _rows()["P::S::run::req::check"]
    assert row.error is None, row.error
    assert row.value is True, (row.value, row.reason)


def test_issue_330_no_truncated_path_is_emitted():
    # Control: the old, model-inconsistent spelling must be gone rather
    # than duplicated alongside the correct one.
    assert "P::S::req::check" not in _rows()


def test_issue_330_definition_row_unchanged():
    row = _rows()["P::R::check"]
    assert row.value is True, (row.value, row.reason)


def test_issue_330_model_api_owner_matches_result_path():
    module = sysmlpy.loads(SRC)
    (req,) = module.find("req")
    assert req.parent.name == "run"
