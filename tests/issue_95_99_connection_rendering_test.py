"""Regression tests for issues #95 to #99 (batch 6).

Each test pins one of the five reports from Valmor F. de Almeida: anonymous
connections losing their keyword, metadata on a connection usage, `end` on a
requirement end, empty ``Connection.children`` for package-level connections,
and the inherited body of a redefined view rendering.
"""
import sysmlpy


def _codes(model):
    return [(issue.code, issue.reference) for issue in
            sysmlpy.analyze(model, style_checks=False)]


def _round_trip(source):
    once = sysmlpy.loads(source).dump()
    twice = sysmlpy.loads(once).dump()
    return " ".join(once.split()), " ".join(twice.split())


def test_issue_95_anonymous_connection_keeps_keyword():
    for source in ("package P { connection; }",
                   "package P { connection { end a; end b; } }"):
        first, second = _round_trip(source)
        expected = " ".join(source.split())
        assert first == expected
        assert second == expected


def test_issue_96_metadata_prefix_survives_on_connection():
    source = "package P { metadata def M; #M connection c; }"
    model = sysmlpy.loads(source)
    assert [a.type_name for a in model.find_one("c").annotations] == ["M"]
    first, second = _round_trip(source)
    assert "#M connection c;" in first
    assert first == second


def test_issue_96_derivation_prefix_survives():
    source = ("package P {\n"
              "    private import RequirementDerivation::*;\n"
              "    #derivation connection c;\n"
              "}")
    model = sysmlpy.loads(source)
    assert [a.type_name for a in model.find_one("c").annotations] == ["derivation"]
    first, second = _round_trip(source)
    assert "#derivation connection c;" in first
    assert first == second


def test_issue_97_end_before_requirement_is_preserved():
    source = ("package P {\n"
              "    connection def C { end part p; end requirement r; }\n"
              "    connection c { end part p; end requirement r; }\n"
              "}")
    first, second = _round_trip(source)
    assert first.count("end requirement r;") == 2
    assert first.count("end part p;") == 2
    assert first == second


def test_issue_97_end_precedes_prefix_metadata():
    source = "package P { metadata def M; connection def C { end #M requirement r; } }"
    first, second = _round_trip(source)
    assert "end #M requirement r;" in first
    assert first == second


def test_issue_98_connection_children_are_reachable():
    model = sysmlpy.loads("""package P {
    connection def C { attribute x; }
    connection c { attribute y; }
}""")
    assert [child.name for child in model.find_one("C").children] == ["x"]
    assert [child.name for child in model.find_one("c").children] == ["y"]
    assert [element.name for element in model.find("x")] == ["x"]


def test_issue_98_ends_survive_when_children_are_loaded():
    source = "package P { connection def D { end a; end b; attribute x; } }"
    model = sysmlpy.loads(source)
    # Issue #107: a plain `end` now surfaces as a model child, the same way
    # `end occurrence a` always has, so the end features are reachable through
    # `children` and not only through the retained grammar.
    assert [child.name for child in model.find_one("D").children] == [
        "a", "b", "x"]
    first, second = _round_trip(source)
    assert "end a; end b; attribute x;" in first
    assert first == second


TEMPLATE = """package P {
    %s
    view def B :> A {
        render rendering grid :>> grid { view cell :> column; }
    }
}"""


def test_issue_99_inline_rendering_redefinition_resolves():
    source = TEMPLATE % "view def A { render rendering grid { view column; } }"
    assert _codes(sysmlpy.loads(source)) == []


def test_issue_99_reference_rendering_redefinition_resolves():
    source = TEMPLATE % (
        "rendering grid { view column; } view def A { render grid; }")
    assert _codes(sysmlpy.loads(source)) == []


def test_issue_99_unknown_member_still_flagged():
    source = TEMPLATE % "view def A { render rendering grid { view column; } }"
    broken = source.replace("view cell :> column;", "view cell :> typo;")
    assert _codes(sysmlpy.loads(broken)) == [("UNDEFINED_SYMBOL", "typo")]
