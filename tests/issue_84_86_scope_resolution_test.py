"""Regression tests for issues #84, #85 and #86.

All three report ``UNDEFINED_SYMBOL`` for a member that is declared on a
supertype or on the type of an enclosing usage. The nested body never sees it
because neither the symbol table nor the inherited-feature walk models usage
type scopes.
"""

import sysmlpy


def _codes(source):
    model = sysmlpy.loads(source)
    return [issue.code for issue in sysmlpy.analyze(model, style_checks=False)]


def _undefined(source):
    model = sysmlpy.loads(source)
    return [
        issue.reference
        for issue in sysmlpy.analyze(model, style_checks=False)
        if issue.code == "UNDEFINED_SYMBOL"
    ]


def test_issue_84_subsetting_sees_type_of_subsetted_feature():
    source = """package P {
    part def Shelf { part bins [*]; attribute shelfCode; }
    part def Store { part shelves : Shelf [*]; }
    part def Shop :> Store {
        part :>> shelves;
        part rack :> shelves {
            part bin :> bins;
            attribute :>> shelfCode;
        }
    }
}"""
    assert _undefined(source) == []


def test_issue_85_view_redefinition_sees_supertype_members():
    source = """package P {
    view def <bv> BaseView { part panel; }
    view def Display :> bv { part :>> panel; }
}"""
    assert _undefined(source) == []


def test_issue_86_redefinition_sees_type_of_enclosing_usage():
    source = """package P {
    part def Lid { attribute color; }
    part def Box { part lid : Lid; }
    part box : Box { part :>> lid { attribute :>> color; } }
}"""
    assert _undefined(source) == []


def test_issue_84_round_trip_preserves_source():
    source = """package P {
    part def Shelf { part bins [*]; attribute shelfCode; }
    part def Store { part shelves : Shelf [*]; }
    part def Shop :> Store {
        part :>> shelves;
        part rack :> shelves {
            part bin :> bins;
            attribute :>> shelfCode;
        }
    }
}"""
    text = sysmlpy.loads(source).dump()
    for fragment in (
        "part :>> shelves;",
        "part rack :> shelves {",
        "part bin :> bins;",
        "attribute :>> shelfCode;",
    ):
        assert fragment in text


def test_issue_90_multiplicity_stays_before_redefinition():
    source = """package P {
    part def Device {
        state mode [0..1] :>> ownedStates;
    }
}"""
    text = sysmlpy.loads(source).dump()
    assert "state mode [0..1] :>> ownedStates;" in text


def test_issue_90_multiplicity_after_type_is_preserved():
    source = """package P {
    action def JobX;
    part def Runner { part runX : JobX [0..1]; }
}"""
    text = sysmlpy.loads(source).dump()
    assert "part runX : JobX [0..1];" in text


def test_issue_88_import_order_does_not_change_result():
    """Swapping two imports must not turn a warning into UNDEFINED_SYMBOL."""
    from sysmlpy.semantic import LibrarySymbolIndex

    star, named = "Base::*", "ScalarValues::Real"
    seen = []
    for first, second in ((star, named), (named, star)):
        LibrarySymbolIndex.clear_cache()
        source = f"""package P {{
        private import {first};
        private import {second};
        part def Box {{ part lids :> subparts; }}
    }}"""
        model = sysmlpy.loads(source)
        seen.append(
            [
                (issue.severity, issue.code, issue.reference)
                for issue in sysmlpy.analyze(model, style_checks=False)
            ]
        )
    assert seen[0] == seen[1]
    assert not [entry for entry in seen[0] if entry[1] == "UNDEFINED_SYMBOL"]
