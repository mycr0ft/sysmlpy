"""#303: single-quoted identifiers dropped from sequence-expression references."""

import sysmlpy as sp


def _unresolved(owner, field):
    m = sp.loads(f"""
        package P {{
            part {owner} {{ attribute readingQ7 : ScalarValues::Integer; }}
            attribute pair : ScalarValues::Integer[2] ordered nonunique
                = ({owner}.{field}, 0);
        }}
    """)
    return [
        i.reference
        for i in sp.analyze(m, style_checks=False)
        if i.code == "UNRESOLVED_EXPRESSION_IDENTIFIER"
    ]


def test_quoted_owner_keeps_its_member():
    assert _unresolved("box", "readingQ7") == []
    assert _unresolved("'box'", "readingQ7") == []
    assert _unresolved("'my box'", "readingQ7") == []


def test_quoted_member_still_checked():
    # The reference is reported as written; what matters is that the
    # missing member is flagged whichever way it is spelled.
    assert _unresolved("box", "absentQ7") == ["box.absentQ7"]
    assert _unresolved("box", "'absentQ7'") == ["box.'absentQ7'"]
    assert _unresolved("'box'", "absentQ7") == ["'box'.absentQ7"]
    assert _unresolved("'my box'", "absentQ7") == ["'my box'.absentQ7"]


def test_quoted_owner_and_member():
    m = sp.loads("""
        package P {
            part 'box' { attribute 'readingQ7' : ScalarValues::Integer; }
            attribute pair : ScalarValues::Integer[2] ordered nonunique
                = ('box'.'readingQ7', 0);
        }
    """)
    assert [] == [
        i.reference
        for i in sp.analyze(m, style_checks=False)
        if i.code == "UNRESOLVED_EXPRESSION_IDENTIFIER"
    ]


def test_double_quoted_string_is_still_a_literal():
    m = sp.loads(
        "package P {"
        " part box { attribute readingQ7 : ScalarValues::Integer; }"
        ' attribute label : ScalarValues::String := "box.absentQ7"; }'
    )
    assert [] == [
        i.reference
        for i in sp.analyze(m, style_checks=False)
        if i.code == "UNRESOLVED_EXPRESSION_IDENTIFIER"
    ]


def test_quoted_name_round_trips():
    m = sp.loads("""
        package P {
            part 'my box' { attribute readingQ7 : ScalarValues::Integer; }
            attribute pair : ScalarValues::Integer[2] ordered nonunique
                = ('my box'.readingQ7, 0);
        }
    """)
    box = m.children[0].children[0]
    assert box.name == "'my box'"
    assert "'my box'" in m.dump()
