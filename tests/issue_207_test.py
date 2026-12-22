"""Regression test for issue #207: a type test on a typed feature chain.

``owner.child istype Leaf`` was evaluable only when ``owner`` carried a
literal body (``part owner { part child : Leaf; }``).  When ``child``
came from the *declared type* of the first segment
(``part owner : Container;``) ``_type_name_of()`` walked only
``node.children`` and the type test became unevaluable
("Cannot determine the declared type of type-test operand
'owner.child'").  The chain now descends through each intermediate
feature's declared type (and its ``:>`` supertypes), so both spellings
resolve the terminal typing.  A misspelled member must remain
unevaluable, not crash.
"""

import sysmlpy as sp


def _model(body):
    return f"""
    package P {{
        part def Leaf;
        part def Container {{ part child : Leaf; }}
        {body}
    }}
    """


def _result(body):
    results = sp.check_constraints(sp.loads(_model(body))).results
    assert len(results) == 1, [r.expression_text for r in results]
    return results[0]


def test_issue_207_typed_first_segment_istype_true():
    r = _result("""
        part owner : Container;
        assert constraint { owner.child istype Leaf }
    """)
    assert (r.value, r.error) == (True, None)


def test_issue_207_explicitly_nested_feature_istype_true():
    r = _result("""
        part owner { part child : Leaf; }
        assert constraint { owner.child istype Leaf }
    """)
    assert (r.value, r.error) == (True, None)


def test_issue_207_terminal_typing_is_the_declared_child_type():
    r = _result("""
        part owner : Container;
        assert constraint { owner.child istype Container }
    """)
    assert (r.value, r.error) == (False, None)


def test_issue_207_hastype_and_at_operator_through_declared_type():
    r = _result("""
        part owner : Container;
        assert constraint { owner.child hastype Leaf }
    """)
    assert (r.value, r.error) == (True, None)
    r = _result("""
        part owner : Container;
        assert constraint { owner.child @ Leaf }
    """)
    assert (r.value, r.error) == (True, None)


def test_issue_207_misspelled_member_stays_unevaluable():
    r = _result("""
        part owner : Container;
        assert constraint { owner.childz istype Leaf }
    """)
    assert r.value is None
    assert r.error is not None
    assert "declared type" in r.error, r.error
    for crash in ("Traceback", "AttributeError", "TypeError", "NoneType"):
        assert crash not in r.error, r.error
