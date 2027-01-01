"""Issue #212: an ordinary comment's locale clause is dropped on first dump.

Grammar (SysMLv2Parser.g4:202)::

    comment
      : ( COMMENT identification? ( ABOUT annotation ( COMMA annotation )* )? )?
        ( LOCALE DOUBLE_STRING )? REGULAR_COMMENT
      ;

The locale clause sits after the identification / annotation list and
before the body, exactly as ``documentation`` spells it.  The visitor read
the body and the identification but ignored ``LOCALE DOUBLE_STRING``, so
``comment note about x locale "fr" /* Bonjour */`` dumped as
``comment note about x /* Bonjour */``: the first dump lost the tag, the
second dump was stable (already-stripped text), i.e. first-dump fidelity
loss only.

All fixtures are hand-authored inline strings; nothing here touches a
network host.
"""

import sysmlpy
from sysmlpy.grammar.classes import CommentSysML

REPORTER_SOURCE = """
package P {
    part x;
    doc locale "fr" /* Documentation */
    comment note about x locale "fr" /* Bonjour */
}
"""


def _squash(text):
    return " ".join(text.split())


def _dump(source):
    return _squash(sysmlpy.loads(source).dump())


def _find_named(node, name):
    """Collect every dict named ``name`` anywhere in a grammar load tree."""
    found = []
    if isinstance(node, dict):
        if node.get("name") == name:
            found.append(node)
        for value in node.values():
            found.extend(_find_named(value, name))
    elif isinstance(node, list):
        for value in node:
            found.extend(_find_named(value, name))
    return found


def _comment_definition(
    body, identification=None, locale=None, force_keyword=False, annotations=None
):
    """Build the dictionary shape ``CommentSysML`` consumes."""
    return {
        "name": "CommentSysML",
        "body": body,
        "identification": identification,
        "locale": locale,
        "force_keyword": force_keyword,
        "ownedRelationship": annotations or [],
    }


def test_load_grammar_carries_comment_locale():
    """The visitor must hand the locale tag to the grammar object."""
    tree = sysmlpy.load_grammar(
        'package P { part x; comment note about x locale "fr" /* Bonjour */ }'
    )
    comments = _find_named(tree, "CommentSysML")
    assert len(comments) == 1
    assert comments[0]["locale"] == "fr"
    assert comments[0]["body"] == "/* Bonjour */"


def test_reporter_model_keeps_comment_locale():
    dumped = _dump(REPORTER_SOURCE)
    assert 'comment note about x locale "fr" /* Bonjour */' in dumped


def test_reporter_model_keeps_documentation_locale():
    """Doc-control line: documentation already carried its locale (#175)."""
    dumped = _dump(REPORTER_SOURCE)
    assert 'doc locale "fr" /* Documentation */' in dumped


def test_reporter_model_dump_is_idempotent():
    first = sysmlpy.loads(REPORTER_SOURCE).dump()
    second = sysmlpy.loads(first).dump()
    assert first == second


def test_anonymous_comment_with_locale_round_trips():
    """No identification and no about: keyword plus locale, then the body."""
    source = 'package P { comment locale "fr" /* Bonjour */ part x; }'
    dumped = _dump(source)
    assert 'comment locale "fr" /* Bonjour */' in dumped
    assert sysmlpy.loads(source).dump() == sysmlpy.loads(dumped).dump()


def test_anonymous_comment_without_locale_is_unchanged():
    """A bare anonymous comment still dumps verbatim, with no keyword.

    Raw grammar-tree dumps stay verbatim (issue #179 only adds the keyword
    for bodies rebuilt by the semantic loaders), so the locale support must
    not force one either.
    """
    comment = CommentSysML(_comment_definition("/* Note */"))
    assert comment.locale is None
    assert comment.dump() == "/* Note */"
    assert comment.get_definition()["locale"] is None


def test_named_comment_locale_precedes_body():
    dumped = _dump(
        'package P { part def T { comment note locale "fr" /* Bonjour */ } }'
    )
    assert 'comment note locale "fr" /* Bonjour */' in dumped


def test_force_keyword_comment_keeps_locale():
    """Issue #179's rebuilt-body marker plus a locale tag (object level)."""
    comment = CommentSysML(
        _comment_definition("/* Bonjour */", locale="fr", force_keyword=True)
    )
    assert comment.locale == "fr"
    assert comment.dump() == 'comment locale "fr" /* Bonjour */'
    definition = comment.get_definition()
    assert definition["locale"] == "fr"
    assert definition["force_keyword"] is True


def test_force_keyword_comment_without_locale_is_unchanged():
    """Issue #179 behaviour: keyword kept, no locale clause invented."""
    comment = CommentSysML(_comment_definition("/* Note */", force_keyword=True))
    assert comment.locale is None
    assert comment.dump() == "comment /* Note */"
    assert comment.get_definition()["locale"] is None
