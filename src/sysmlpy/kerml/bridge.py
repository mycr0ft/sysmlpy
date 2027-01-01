"""KerML notation inside the SysML ``Model`` pipeline (PLAN-gaps phase 1c).

KerML and SysML v2 share one lexical space: every KerML classifier keyword
(``class``, ``struct``, ``datatype``, ``assoc``, ``behavior``, ``feature``,
...) is a token of the SysML lexer.  The SysML *grammar*, however, has no
productions for those head keywords -- ``classifierDeclaration`` exists but
is unreachable from ``packageBodyElement`` -- so a unit written in KerML
notation fails to parse even though it is perfectly good KerML.

That made KerML a dead end in the Model API: ``loads()`` raised, so KerML
units never reached the namespace tables, ``analyze()`` diagnostics or
``evaluate_expression()``, while the reference (pilot) implementation feeds
KerML units through the same pipeline as SysML units.

``to_sysml_text`` closes that gap by rewriting *only the head keyword* of
each KerML declaration into the closest SysML head, leaving the rest of the
declaration (bodies, typings, multiplicities, redefinitions, comments)
byte-for-byte intact::

    class Point { feature x : Real; }   ->  part def Point { attribute x : Real; }
    datatype LengthUnit;                ->  attribute def LengthUnit;
    assoc struct Link { end feature a : Point; }
                                       ->  connection def Link { end attribute a : Point; }
    behavior B { step s; }             ->  action def B { attribute s; }

The rewritten text is parsed by the ordinary SysML parser, so KerML units
join the same model, the same namespace tables, the same diagnostics and the
same evaluator as SysML units.  Element kinds are recorded in
``Model._kerml_units`` (see :func:`kerml_units`) so callers can tell which
elements came from KerML notation.

The rewrite is deliberately conservative: it only fires at a *member start*
(just after ``{``, ``;`` or ``}``) and only on keywords that the SysML
parser cannot start a declaration with, so conformant SysML is never
touched.
"""

from __future__ import annotations

from typing import Dict, List, NamedTuple, Optional

__all__ = ["KerMLUnit", "KerMLSource", "to_sysml_text", "kerml_units"]


class KerMLUnit(NamedTuple):
    """One KerML declaration rewritten into SysML notation."""

    kind: str
    """KerML keyword as written, e.g. ``"class"`` or ``"datatype"``."""

    name: Optional[str]
    """Declared element name (``None`` if it could not be determined)."""

    head: str
    """SysML head the declaration was rewritten to, e.g. ``"attribute def"``."""

    line: int
    """1-based line of the keyword in the original source."""

    column: int
    """0-based column of the keyword in the original source."""


class KerMLSource(NamedTuple):
    """Result of translating a source unit out of KerML notation."""

    text: str
    """Source with KerML heads rewritten to SysML heads."""

    units: List[KerMLUnit]
    """Every declaration that was rewritten, in source order."""

    def __bool__(self) -> bool:  # pragma: no cover - trivial
        return bool(self.units)


#: KerML declaration head -> closest SysML head.
#:
#: The mapping follows the SysML v2 specializations of the KerML concepts.
#: KerML ``class``/``struct`` (and the more general ``classifier``/``type``/
#: ``subclassifier``) are object classifiers used as the type of part-like
#: features, so they map to the SysML ``part def`` -- the definition kind a
#: part usage may be typed by (``SemanticAnalyzer._PART_COMPATIBLE_DEFINITIONS``)
#: and the one that types attribute usages without diagnostics.  A
#: ``datatype`` is a value type, so it maps to the neutral ``attribute def``.
#: An ``Association`` is a SysML ``connection def``; a ``Behavior`` is an
#: ``action def``; a ``Function`` is a ``calc def``; a ``Predicate`` is a
#: ``constraint def``; a ``Metaclass`` is a ``metadata def``; a KerML
#: ``Feature`` is a non-occurrence feature, i.e. a SysML ``attribute``.
_HEAD_MAP: Dict[str, str] = {
    # classifiers (definitions)
    "class": "part def",
    "struct": "part def",
    "classifier": "part def",
    "type": "part def",
    "subclassifier": "part def",
    "datatype": "attribute def",
    "assoc": "connection def",
    "behavior": "action def",
    "function": "calc def",
    "predicate": "constraint def",
    "metaclass": "metadata def",
    "namespace": "package",
    # features (usages)
    "feature": "attribute",
    "step": "attribute",
    "expr": "attribute",
}

#: Tokens that may precede a declaration head without starting a new member.
_MODIFIERS = frozenset(
    {
        "abstract",
        "public",
        "private",
        "protected",
        "end",
        "in",
        "out",
        "inout",
        "ref",
        "derived",
        "composite",
        "portion",
        "individual",
        "variation",
        "constant",
        "nonunique",
        "ordered",
        "default",
        "not",
        "library",
        "standard",
        "snapshot",
        "timeslice",
        "readonly",
    }
)


def _tokens(src: str):
    """Tokenize ``src`` with the SysML lexer (KerML keywords included)."""
    from antlr4 import CommonTokenStream, InputStream

    from sysmlpy.antlr.SysMLv2Lexer import SysMLv2Lexer

    lexer = SysMLv2Lexer(InputStream(src))
    lexer.removeErrorListeners()
    stream = CommonTokenStream(lexer)
    stream.fill()
    # default channel only: comments/whitespace must not hide a member start
    return [t for t in stream.tokens if t.channel == 0 and t.type != -1]


def to_sysml_text(src: str) -> KerMLSource:
    """Rewrite KerML declaration heads in ``src`` into SysML notation.

    ``src`` is scanned with the SysML lexer, so the rewrite is token-aware:
    the head keyword of each declaration is replaced, together with any
    additional KerML head keyword stacked on it (``assoc struct X`` becomes
    ``connection def X``).  Everything else -- bodies, typings,
    multiplicities, redefinitions, documentation, comments -- is preserved
    verbatim.

    Returns a :class:`KerMLSource`.  ``units`` is empty when the source
    contains no KerML notation, in which case ``text`` equals ``src``.
    """
    toks = _tokens(src)
    edits: List[tuple] = []  # (start, stop, replacement)
    units: List[KerMLUnit] = []
    root_usage = False  # a bare usage declared at the root scope

    member_start = True
    depth = 0  # brace depth while scanning
    head_pending = False  # just rewrote a head; another may follow
    def_head = False  # the pending head already ends in "def"

    idx = 0
    while idx < len(toks):
        tok = toks[idx]
        txt = tok.text
        idx += 1

        if txt in ("{", ";", "}"):
            member_start = True
            head_pending = False
            def_head = False
            if txt == "{":
                depth += 1
            elif txt == "}":
                depth = max(0, depth - 1)
            continue

        if not member_start and not head_pending:
            continue

        if member_start and txt in _MODIFIERS:
            continue  # stay at member start

        head = _HEAD_MAP.get(txt)
        if head is None:
            if head_pending:
                head_pending = False  # first non-head token ends the run
            elif member_start:
                member_start = False
            continue

        if head_pending and def_head and head.endswith("def"):
            # e.g. "assoc struct Link": the first head already supplied "def"
            edits.append((tok.start, tok.stop + 1, ""))
            continue

        name = None
        for nxt in toks[idx : idx + 3]:
            if nxt.text not in _MODIFIERS and nxt.text not in _HEAD_MAP:
                name = nxt.text
                break
        edits.append((tok.start, tok.stop + 1, head))
        units.append(
            KerMLUnit(kind=txt, name=name, head=head, line=tok.line, column=tok.column)
        )
        if depth == 0 and not head.endswith("def"):
            # A root-scope feature (``feature top : Real;``) is legal KerML
            # but ``Model`` requires package encapsulation, so the rewritten
            # text gets a synthetic unnamed package below.
            root_usage = True

        member_start = False
        head_pending = True
        def_head = head.endswith("def")

    if not edits:
        return KerMLSource(text=src, units=units)

    out = src
    for start, stop, replacement in sorted(edits, reverse=True):
        out = out[:start] + replacement + out[stop:]
    if root_usage:
        out = "package {\n" + out + "\n}\n"
    return KerMLSource(text=out, units=units)


def kerml_units(model) -> List[KerMLUnit]:
    """KerML declarations that :meth:`Model.load` absorbed into ``model``."""
    return list(getattr(model, "_kerml_units", ()) or ())
