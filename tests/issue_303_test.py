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
    return [i.reference for i in sp.analyze(m, style_checks=False)
            if i.code == "UNRESOLVED_EXPRESSION_IDENTIFIER"]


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
