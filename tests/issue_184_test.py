# Issue #184: dump() indents the next top-level package after braces in
# documentation or a multiline expression — RootNamespace.dump() joins
# top-level elements and calls beautify(), which increased indent on any
# line ending in '{' (counting braces inside comments) and only decreased
# for a line equal to '}' after trimming, so 'doc /* Example {\n} */' and
# '};' lines left a stale indent level.

import sysmlpy


def test_issue_184_braces_in_doc_do_not_indent_next_package():
    source = 'package P { part def A { doc /* Example {\n} */ } } package Q;'
    dumped = sysmlpy.loads(source).dump()
    lines = [l for l in dumped.splitlines() if l.strip() == 'package Q;']
    assert lines, dumped
    assert lines[0] == 'package Q;', dumped


def test_issue_184_multiline_expression_semicolon_closes_level():
    source = 'package P { attribute x = {\n1\n}; } package Q;'
    dumped = sysmlpy.loads(source).dump()
    lines = [l for l in dumped.splitlines() if l.strip() == 'package Q;']
    assert lines, dumped
    assert lines[0] == 'package Q;', dumped


def test_issue_184_beautify_respects_braces_outside_comments():
    # Nested elements still indent inside the braces.
    source = 'package P { part def A { doc /* Example {\n} */ } } package Q;'
    dumped = sysmlpy.loads(source).dump()
    lines = dumped.splitlines()
    assert any(l.startswith('   part def A') for l in lines), dumped


def test_issue_184_indentation_stable_over_round_trip():
    source = 'package P { part def A { doc /* Example {\n} */ } } package Q;'
    first = sysmlpy.loads(source).dump()
    assert sysmlpy.loads(first).dump() == first
