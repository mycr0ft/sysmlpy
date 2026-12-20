"""Regression tests for issues #102 to #114 (batch 7).

Each test pins one report from Valmor F. de Almeida (0.106.16): imported-type
member access, parenthesised cast chains, short-name inheritance, use-case
actors, redefined flow names, plain ``end`` in flow bodies, flow body loading,
succession-flow fidelity, short-name alias cycles, metadata body values, and
``Action.dump()`` body fidelity.
"""
import sysmlpy


def _codes(model):
    return [(issue.code, issue.reference) for issue in
            sysmlpy.analyze(model, style_checks=False)]


def _round_trip(source):
    once = sysmlpy.loads(source).dump()
    twice = sysmlpy.loads(once).dump()
    return " ".join(once.split()), " ".join(twice.split())


# -- #102: member access through an imported library type -------------------


def test_issue_102_imported_type_member_resolves():
    source = ("package P {\n"
              "    private import KerML::Root::Element;\n"
              "    calc def Read {\n"
              "        in e : Element;\n"
              "        e.ownedElement\n"
              "    }\n"
              "}")
    assert _codes(sysmlpy.loads(source)) == []


def test_issue_102_typo_through_imported_type_still_reported():
    source = ("package P {\n"
              "    private import KerML::Root::Element;\n"
              "    calc def Read {\n"
              "        in e : Element;\n"
              "        e.noSuchMember\n"
              "    }\n"
              "}")
    codes = _codes(sysmlpy.loads(source))
    assert [code for code, ref in codes
            if code == "UNRESOLVED_EXPRESSION_IDENTIFIER"
            and ref and ref.endswith("noSuchMember")] == [
        "UNRESOLVED_EXPRESSION_IDENTIFIER"]


# -- #103 / #110: parenthesised chains and casts ---------------------------


def test_issue_103_cast_in_parenthesised_chain_resolves():
    for expression in ("(b.tag).code", "(b.tag as Tag).code"):
        source = ("package P {\n"
                  "    metadata def Tag { attribute code; }\n"
                  "    part def B { attribute tag : Tag; }\n"
                  "    part b : B;\n"
                  "    attribute probe = " + expression + ";\n"
                  "}")
        assert _codes(sysmlpy.loads(source)) == [], expression


def test_issue_110_null_comparison_accepted():
    source = ("package P {\n"
              "    metadata def Tag { attribute code; }\n"
              "    part def B { attribute tag : Tag; }\n"
              "    part b : B;\n"
              "    attribute ok = (b.tag).code == null;\n"
              "    attribute bad = (b.tag).nocode == null;\n"
              "}")
    codes = _codes(sysmlpy.loads(source))
    assert [ref for code, ref in codes
            if code == "UNRESOLVED_EXPRESSION_IDENTIFIER"
            and ref and ref.endswith("nocode")] == ["b.tag.nocode"]
    assert not [ref for code, ref in codes if ref and ref.endswith(".code")]


# -- #104: inheritance through a declared short name -----------------------


def test_issue_104_redefinition_through_short_name_base():
    source = ("package P {\n"
              "    view def <bv> BaseView { render rendering grid { view column; } }\n"
              "    view def B :> bv {\n"
              "        render rendering grid :>> grid { view cell :> column; }\n"
              "    }\n"
              "}")
    assert _codes(sysmlpy.loads(source)) == []


def test_issue_104_short_name_chain_resolves():
    source = ("package P {\n"
              "    part def <b> Base { attribute a; }\n"
              "    part def <m> Mid :> b { attribute mid; }\n"
              "    part def Top :> m { attribute t :> a; }\n"
              "}")
    assert _codes(sysmlpy.loads(source)) == []


def test_issue_104_missing_member_through_short_name_still_reported():
    source = ("package P {\n"
              "    view def <bv> BaseView { render rendering grid { view column; } }\n"
              "    view def B :> bv {\n"
              "        render rendering grid :>> grid { view cell :> noColumn; }\n"
              "    }\n"
              "}")
    assert ("UNDEFINED_SYMBOL", "noColumn") in _codes(sysmlpy.loads(source))


# -- #105: use-case actors -------------------------------------------------


def test_issue_105_case_definition_keeps_actor():
    source = ("package P {\n"
              "    part def Person;\n"
              "    use case def Inspect { actor engineer : Person; }\n"
              "}")
    model = sysmlpy.loads(source)
    body = model.find_one("Inspect").children
    assert [type(c).__name__ for c in body] == ["Actor"]
    assert body[0].name == "engineer"
    assert _round_trip(source)[0].count("actor engineer") == 1


def test_issue_105_case_usage_keeps_actor():
    source = ("package P {\n"
              "    part def Person;\n"
              "    use case inspect { actor engineer : Person; }\n"
              "}")
    model = sysmlpy.loads(source)
    assert [type(c).__name__ for c in model.find_one("inspect").children] == [
        "Actor"]


# -- #106: redefined flow keeps its name -----------------------------------


def test_issue_106_redefined_flow_name_survives():
    source = ("package P {\n"
              "    connection def A { flow f { end occurrence src; end occurrence dst; } }\n"
              "    connection def B :> A {\n"
              "        flow :>> f { end occurrence src; end occurrence dst; }\n"
              "    }\n"
              "}")
    model = sysmlpy.loads(source)
    assert model.find_one("A").children[0].name == "f"
    assert _codes(model) == []


# -- #107: plain `end` in a flow / connection body -------------------------


def test_issue_107_plain_end_reports_missing_reference():
    source = "package P { flow f { end x :>> missingEnd; } }"
    assert ("UNDEFINED_SYMBOL", "missingEnd") in _codes(sysmlpy.loads(source))


def test_issue_107_plain_end_surfaces_as_child():
    for source, names in (
        ("package P { flow f { end x; } }", ["x"]),
        ("package P { connection def C { end src; end dst; } }", ["src", "dst"]),
        ("package P { flow f { attribute q; end x; } }", ["q", "x"]),
    ):
        model = sysmlpy.loads(source)
        holder = [e for e in model.find()
                  if type(e).__name__ in ("Flow", "Connection")][0]
        assert [c.name for c in holder.children] == names, source
        first, second = _round_trip(source)
        assert first == second, source


def test_issue_107_valid_plain_end_stays_clean():
    source = "package P { item def I; flow f { end x : I; } }"
    assert _codes(sysmlpy.loads(source)) == []


# -- #108: flow body loading ----------------------------------------------


def test_issue_108_flow_body_members_survive_round_trip():
    for source in ("package P { flow f { end x; end y; } }",
                   "package P { flow f { attribute q; } }"):
        first, second = _round_trip(source)
        assert first == second, source
        assert "flow f {" in first


# -- #109: qualified supertype must not alias to a local short name -------


def test_issue_109_library_qualified_supertype_is_not_a_cycle():
    source = "package P { view def <gv> V :> StandardViewDefinitions::gv; }"
    assert _codes(sysmlpy.loads(source)) == []


def test_issue_109_real_cycles_still_reported():
    for source in ("package P { part def A :> B; part def B :> A; }",
                   "package P { part def A :> A; }",
                   "package P { part def <a> A :> a; }"):
        assert ("CYCLIC_SPECIALIZATION", "A") in [
            (code, ref) for code, ref in _codes(sysmlpy.loads(source))], source


# -- #110 covered with #103 above -----------------------------------------


# -- #111: metadata definition body values --------------------------------


def test_issue_111_metadata_definition_reports_missing_call():
    source = "package P { metadata def M { attribute x = Missing(); } }"
    assert _codes(sysmlpy.loads(source)) == [
        ("UNRESOLVED_EXPRESSION_IDENTIFIER", "Missing")]


def test_issue_111_metadata_definition_keeps_children_and_round_trips():
    source = "package P { metadata def M { attribute x = Missing(); } }"
    model = sysmlpy.loads(source)
    assert [c.name for c in model.find_one("M").children] == ["x"]
    first, second = _round_trip(source)
    assert first == second
    assert not [c for c in _codes(sysmlpy.loads(source))
                if c[0] == "UNDEFINED_SYMBOL"]


def test_issue_111_redefined_metadata_value_reported():
    source = ("package P {\n"
              "    metadata def Base { attribute x; }\n"
              "    metadata def M :> Base { attribute x :>> x = Missing(); }\n"
              "}")
    assert ("UNRESOLVED_EXPRESSION_IDENTIFIER", "Missing") in _codes(
        sysmlpy.loads(source))


# -- #112: succession flow fidelity ---------------------------------------


def test_issue_112_succession_flow_keeps_name_and_type():
    source = ("package P {\n"
              "    action def A {\n"
              "        action a1;\n"
              "        action b1;\n"
              "        succession flow [1..*] from a1 to b1;\n"
              "    }\n"
              "}")
    first, second = _round_trip(source)
    assert "succession flow [1..*] from a1 to b1" in first
    assert first == second


# -- #113: flows in an action body ----------------------------------------


def test_issue_113_action_body_keeps_flows():
    source = "package P { action def A { flow f; succession flow; } }"
    model = sysmlpy.loads(source)
    children = model.find_one("A").children
    assert len(children) == 2
    assert children[0].name == "f"
    assert children[1].is_succession is True


# -- #114: Action.dump() body fidelity ------------------------------------


def test_issue_114_action_dump_keeps_body_members():
    for source in ("package P { action def A { action b; } }",
                   "package P { action def A { in x; action b; } }",
                   "package P { action def A { flow f; attribute q; } }",
                   "package P { action a : B { action b; } action def B; }"):
        first, second = _round_trip(source)
        expected = " ".join(source.split())
        assert first == expected, source
        assert first == second, source
