#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Issue #349: Model.dump() drops root-level comments around a package.

``load_grammar()`` keeps the comments on either side of a package, but
``loads().dump()`` serialized only the package.  The two comments were lost by
different paths:

* the leading comment never reached the model at all
  (``Model._load_definition``), and
* the trailing comment reached the *package* grammar body but not the model's
  member template (``Model._ensure_body``), so the rebuild dropped it.

The gate asserts the comments survive in source order, that dump is
idempotent, and that the neighbouring behaviour is untouched: comments inside
a package keep working and a comment-free document dumps byte-identically.
"""

import sysmlpy


BOTH = 'comment /* before */\npackage P { part x; }\ncomment /* after */'
LEADING = 'comment /* before */\npackage P { part x; }'
TRAILING = 'package P { part x; }\ncomment /* after */'
INSIDE = ('package P {\n'
          '   comment /* a */\n'
          '   part x;\n'
          '   comment /* b */\n'
          '}')
CLEAN = 'package P {\n   part x;\n}'


def _order(text, *needles):
    """Return the offsets of ``needles`` in ``text`` (raises when missing)."""
    positions = []
    for needle in needles:
        index = text.find(needle)
        assert index >= 0, f"{needle!r} missing from dump:\n{text}"
        positions.append(index)
    return positions


def test_root_comments_survive_in_source_order():
    """Both root comments appear, leading before the package, trailing after."""
    dumped = sysmlpy.loads(BOTH).dump()

    assert dumped.count('/* before */') == 1, dumped
    assert dumped.count('/* after */') == 1, dumped

    before, package, after = _order(
        dumped, '/* before */', 'package P', '/* after */')
    assert before < package < after, dumped


def test_root_comments_dump_is_idempotent():
    """dump -> load -> dump reproduces the same text (issue #349)."""
    once = sysmlpy.loads(BOTH).dump()
    twice = sysmlpy.loads(once).dump()
    assert once == twice, (once, twice)


def test_leading_comment_alone_survives():
    """The leading comment does not depend on a trailing one (control)."""
    dumped = sysmlpy.loads(LEADING).dump()
    _before, package = _order(dumped, '/* before */', 'package P')
    assert dumped.count('/* after */') == 0, dumped
    assert dumped.find('/* before */') < package, dumped


def test_trailing_comment_alone_survives():
    """The trailing comment does not depend on a leading one (control)."""
    dumped = sysmlpy.loads(TRAILING).dump()
    package, _after = _order(dumped, 'package P', '/* after */')
    assert dumped.count('/* before */') == 0, dumped
    assert package < dumped.find('/* after */'), dumped


def test_bare_block_comments_without_keyword_survive():
    """Bare ``/* ... */`` members at the root survive too (control)."""
    dumped = sysmlpy.loads('/* before */\npackage P { part x; }\n/* after */').dump()
    leading, package, trailing = _order(
        dumped, '/* before */', 'package P', '/* after */')
    assert leading < package < trailing, dumped
    assert sysmlpy.loads(dumped).dump() == dumped


def test_comments_inside_package_still_survive():
    """Comments inside a package body are unchanged (control)."""
    dumped = sysmlpy.loads(INSIDE).dump()

    package, first, part, second = _order(
        dumped, 'package P', '/* a */', 'part x;', '/* b */')
    assert package < first < part < second, dumped
    assert dumped.count('/* a */') == 1, dumped
    assert dumped.count('/* b */') == 1, dumped
    assert sysmlpy.loads(dumped).dump() == dumped


def test_comment_free_document_dumps_unchanged():
    """A document with only a package and no comments round-trips byte-exactly."""
    model = sysmlpy.loads(CLEAN)
    assert model.dump() == CLEAN
    assert sysmlpy.loads(CLEAN).dump() == sysmlpy.loads(CLEAN).dump()


def test_comment_between_two_packages_survives():
    """A root comment between packages stays between them (issue #349)."""
    source = 'package A { part x; }\ncomment /* mid */\npackage B { part y; }'
    dumped = sysmlpy.loads(source).dump()

    first, mid, second = _order(
        dumped, 'package A', '/* mid */', 'package B')
    assert first < mid < second, dumped
    assert sysmlpy.loads(dumped).dump() == dumped


def test_root_import_and_comments_keep_source_order():
    """Root comments keep their place relative to a root-level import."""
    source = (
        'private import A::*;\n'
        'comment /* before */\n'
        'package P { part x; }\n'
        'comment /* after */'
    )
    dumped = sysmlpy.loads(source).dump()

    import_at, before, package, after = _order(
        dumped, 'import A::*', '/* before */', 'package P', '/* after */')
    assert import_at < before < package < after, dumped
    assert sysmlpy.loads(dumped).dump() == dumped
