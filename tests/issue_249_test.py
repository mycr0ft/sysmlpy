"""Issue #249: package-level prefix metadata feature that carries assignments.

Round trip silently dropped any package-level extended usage, including the
assignment-bearing metadata form from the report:

    package P { part def A; part def B; #Tag { x = 1; } dependency A to B; }
    # → package P { part def A; part def B; dependency A to B; }   # Tag gone

Trigger rule (wider than the report snippet): ``_visit_usage_element_dict``'s
``nonOccurrenceUsageElement`` branch handled ``referenceUsage``,
``defaultReferenceUsage`` and ``attributeUsage`` but had no ``extendedUsage``
arm, so EVERY package-level extended usage fell through to ``None``. The
nested-body dispatcher (issue #25) already routed ``extendedUsage`` through
``_make_extended_usage_dict``; package-level members now reuse it. This covers:

* ``#Tag { x = 1; }``  — metadata typing plus an assignment body (the report).
  Note the issue's own diagnosis ("no ownedFeatureTyping on the brace form")
  is wrong: the parse tree puts ``{ x = 1; }`` in the *usage* body of the
  member that carries ``#Tag`` in its ``usageExtensionKeyword`` prefix; the
  typing IS present. The drop was purely the missing dispatch arm.
* bare ``#Tag M1;`` / ``abstract #M z2;`` — typing-only forms, same arm.
* already-working forms re-checked: ``#Tag dependency A to B;`` (rides the
  dependency's prefixMetadataAnnotation, issue #248) and the in-body form
  (issue #25 path).
"""

from sysmlpy import loads


def test_issue249_report_snippet_round_trip():
    model = loads(
        "package P { part def A; part def B; #Tag { x = 1; } " "dependency A to B; }"
    )
    dump = model.dump()
    assert "#Tag" in dump, dump
    assert "x = 1;" in dump, dump
    assert "dependency A to B;" in dump, dump
    # and the re-dump of the re-load is stable
    assert loads(dump).dump() == dump, dump


def test_issue249_solo_assignment_member_round_trip():
    model = loads("package P { #Tag { x = 1; } }")
    dump = model.dump()
    assert "#Tag" in dump, dump
    assert "x = 1;" in dump, dump
    assert loads(dump).dump() == dump, dump


def test_issue249_siblings_keep_the_tag_member():
    # one case per sibling kind: definition, reference usage, attribute
    for src, sibling in (
        ("package P { #Tag { x = 1; } part def C; }", "part def C;"),
        ("package P { part def A; #Tag { x = 1; } ref r : A; }", "ref r : A;"),
        (
            "package P { part def A; #Tag { x = 1; } "
            "attribute a : ScalarValues::Integer; }",
            "attribute a : ScalarValues::Integer;",
        ),
    ):
        model = loads(src)
        dump = model.dump()
        assert "#Tag" in dump, dump
        assert "x = 1;" in dump, dump
        assert sibling in dump, dump


def test_issue249_bare_typed_and_prefixed_typing_forms():
    # the same dispatch arm dropped every package-level extended usage, so
    # pin the bare typed forms alongside the assignment-bearing report form
    for src, expected in (
        ("package P { #Tag M1; }", "#Tag M1;"),
        ("package P { abstract #M z2; }", "abstract #M z2;"),
    ):
        model = loads(src)
        dump = model.dump()
        assert expected in dump, dump
        assert loads(dump).dump() == dump, dump


def test_issue249_already_working_forms_unchanged():
    # regression guard for the pre-existing paths (#248 dependency form,
    # #25 in-body form): the package-level fix must not disturb them
    model = loads("package P { part def A; part def B; #Tag dependency A to B; }")
    dump = model.dump()
    assert "#Tag dependency A to B;" in dump, dump

    model = loads("package P { part def A { #Tag { x = 1; } } }")
    dump = model.dump()
    assert "#Tag" in dump, dump
    assert "x = 1;" in dump, dump
