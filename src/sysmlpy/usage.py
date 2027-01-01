#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Created on Fri Jun 30 23:23:31 2023

@author: mycr0ft
"""

# import os

# os.chdir(os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from sysmlpy._revision import touch as _touch
import uuid as uuidlib
from collections import namedtuple

import pint
import os

ureg = pint.UnitRegistry()


def _is_uuid(s: str) -> bool:
    """Return True if *s* looks like an auto-generated UUID4 string."""
    if not isinstance(s, str) or len(s) != 36:
        return False
    parts = s.split("-")
    if len(parts) != 5:
        return False
    lengths = [8, 4, 4, 4, 12]
    return all(
        len(p) == n and all(c in "0123456789abcdef" for c in p.lower())
        for p, n in zip(parts, lengths)
    )


def _declaration_name(elem):
    """Extract a declared name from a grammar usage/definition object (v0.62.0).

    Handles both declaration layouts: ``UsageDeclaration`` (identification
    directly) and ``CalculationUsageDeclaration`` (nested ``declaration``).
    Returns None when no declared name is present.
    """
    decl = getattr(elem, "declaration", None)
    if decl is None:
        return None
    ident = getattr(decl, "identification", None)
    if ident is not None and getattr(ident, "declaredName", None):
        return ident.declaredName
    inner = getattr(decl, "declaration", None)
    if inner is not None:
        ident = getattr(inner, "identification", None)
        if ident is not None and getattr(ident, "declaredName", None):
            return ident.declaredName
    return None


# Sentinel for Attribute.get_value reference resolution (issue #187):
# distinct from None because ``= null`` legitimately resolves to None.
_UNRESOLVED = object()


def _resolve_names_to_elements(obj, names):
    """Resolve names-as-written to elements, lazily (issue #23 #24).

    Walks up to the model root and matches each name against element names;
    a name is only returned as an element when exactly one element carries
    it, so an ambiguous reference (or a reference into the standard library)
    stays unresolved instead of guessing.  Used by the ``*_elements``
    endpoint properties; resolution is never implied by ``load``.

    Issue #43: qualified names — namespace paths (``A::B``) and feature
    chains (``a.p``) — used to be skipped outright (the source_elements of
    ``allocate Architecture::Source to Target;`` came back ``[]``).  A dotted
    or ``::``-separated name is now resolved as a path anchored exactly like
    ``SymbolTable.lookup`` would anchor it from the reference site: segments
    descend through named children starting at the model root; a leading
    unnamed root is a pseudo-scope whose first hop lands in the top-level
    namespaces.  Every candidate anchor must yield exactly one endpoint;
    ambiguity or a missing segment leaves the name unresolved (fail-closed,
    same contract as before).
    """
    if not names:
        return []
    root = obj
    while getattr(root, "parent", None) is not None:
        root = root.parent

    seen = set()

    def _walk(el):
        if el is None or id(el) in seen:
            return
        seen.add(id(el))
        yield el
        for child in getattr(el, "children", None) or []:
            yield from _walk(child)

    def _try_path(segments):
        """Descend *segments* through named children from *anchor* elements.

        Anchors: every child of the root (the root itself is anonymous). A
        multi-segment path may also skip naming the top-level package the
        author's scope already sits inside, so a path that fails everywhere
        anchored at depth 0 is retried anchored at depth 1 — mirroring how a
        bare ``a`` resolves from a scope where ``P`` is visible without
        naming it.  Returns the unique endpoint set or [] when ambiguous.
        """
        for anchor_depth in (0, 1):
            cur = list(_walk_children_at_depth(root, anchor_depth))
            ok = True
            for seg in segments:
                nxt = [
                    c
                    for e in cur
                    for c in getattr(e, "children", None) or []
                    if getattr(c, "name", None) == seg
                ]
                if not nxt:
                    ok = False
                    break
                cur = nxt
            if ok and cur:
                return cur
        return []

    def _walk_children_at_depth(root_el, depth):
        """Children of *root_el* that sit *depth* namespaces down."""
        cur = [root_el]
        for _ in range(depth):
            cur = [c for e in cur for c in getattr(e, "children", None) or []]
        return cur

    out = []
    for name in names:
        if not name:
            continue
        if "::" in name or "." in name:
            segments = [
                seg for part in name.split("::") for seg in part.split(".") if seg
            ]
            candidates = _try_path(segments)
            if len(candidates) == 1:
                out.append(candidates[0])
            continue
        matches = [el for el in _walk(root) if getattr(el, "name", None) == name]
        if len(matches) == 1:
            out.append(matches[0])
            continue
        # Issue #43 (TypedAllocation repro): a nested `allocate source to
        # target;` inside an allocation definition names the definition's
        # own ends — grammar-only (EndFeatureUsage) data.  Resolve such a
        # name to the element the END is TYPED by, so
        # `inner.source_elements` yields the Architecture::Source part.
        end_match = _definition_end_element(root, name)
        if end_match is not None:
            out.append(end_match)
    return out


def _allocation_definition_end_types(root):
    """(definition, end_name, end_type) triples for every allocation
    definition under *root* — read from the parsed grammar body, since the
    ends do not load as child elements (see _allocation_definition_ends in
    semantic.py; duplicated here because usage.py cannot import semantic)."""
    from typing import Any  # local: module keeps a light import surface

    def _end_type(spec: Any):
        if not isinstance(spec, dict):
            return None
        for fs in spec.get("specialization") or []:
            typedby = (fs.get("ownedRelationship") or {}).get("typedby") or {}
            for tr in typedby.get("ownedRelationship") or []:
                ftype = (tr.get("ownedRelationship") or {}).get("type") or {}
                names = (ftype.get("type") or {}).get("names")
                if isinstance(names, list) and names:
                    return "::".join(str(n) for n in names)
        return None

    def _end_name(spec: Any):
        if not isinstance(spec, dict):
            return None
        for fs in spec.get("specialization") or []:
            red = fs.get("ownedRelationship") or {}
            owned = red.get("ownedRelationship")
            if not isinstance(owned, list):
                continue
            for orr in owned:
                names = ((orr or {}).get("redefinedFeature") or {}).get("names")
                if isinstance(names, list) and names:
                    return str(names[0])
        return None

    triples = []

    def _visit(node: Any) -> None:
        if node is None:
            return
        if type(node).__name__ == "Allocation" and getattr(
            node, "is_definition", False
        ):
            grammar = getattr(node, "grammar", None)
            definition = getattr(grammar, "definition", None)
            if definition is not None:
                try:
                    d = definition.get_definition()
                except Exception:
                    d = None
                stack = [d]
                while stack and isinstance(stack[0], (dict, list)):
                    cur = stack.pop(0)
                    if isinstance(cur, dict):
                        if cur.get("name") == "EndFeatureUsage":
                            decl_decl = (
                                (cur.get("usage") or {}).get("declaration") or {}
                            ).get("declaration") or {}
                            spec = decl_decl.get("specialization")
                            end_name = (
                                (decl_decl.get("identification") or {}).get(
                                    "declaredName"
                                )
                            ) or _end_name(spec)
                            end_type = _end_type(spec)
                            if end_name and end_type:
                                triples.append((node, end_name, end_type))
                            continue
                        stack.extend(
                            v for v in cur.values() if isinstance(v, (dict, list))
                        )
                    elif isinstance(cur, list):
                        stack.extend(cur)
        for child in getattr(node, "children", None) or []:
            _visit(child)

    _visit(root)
    return triples


def _definition_end_element(root, name):
    """The element typed by definition end *name*, when exactly one
    allocation definition under *root* declares it and exactly one element
    carries the end's type name."""
    triples = [t for t in _allocation_definition_end_types(root) if t[1] == name]
    if len(triples) != 1:
        return None
    _, _, end_type = triples[0]
    if "::" in end_type or "." in end_type:
        segments = [
            seg for part in end_type.split("::") for seg in part.split(".") if seg
        ]
        # Mirror _try_path: the author's scope already sits inside the
        # top-level package, so the type may omit it — try anchored at
        # depth 1 before failing over to the fully-qualified form.
        for anchor_depth in (1, 0):
            cur = [root]
            for _ in range(anchor_depth):
                cur = [c for e in cur for c in getattr(e, "children", None) or []]
            ok = True
            for seg in segments:
                cur = [
                    c
                    for e in cur
                    for c in getattr(e, "children", None) or []
                    if getattr(c, "name", None) == seg
                ]
                if not cur:
                    ok = False
                    break
            if ok and len(cur) == 1:
                return cur[0]
        return None
    matches = [
        el
        for el in (e for e in _tree_walk(root) if getattr(e, "name", None) == end_type)
    ]
    return matches[0] if len(matches) == 1 else None


def _tree_walk(el):
    yield el
    for c in getattr(el, "children", None) or []:
        yield from _tree_walk(c)


def _multiplicity_dict(text):
    """MultiplicityPart dict for a bound text like ``1``, ``1..*``, ``0..1``.

    Issue #29: interface ends are re-serialized from their element data, so
    the bounds have to be rebuilt in the same dict shape the visitor emits
    (``MultiplicityPart → OwnedMultiplicity → MultiplicityRange →
    MultiplicityExpressionMember → … → LiteralInteger/LiteralInfinity``).
    """
    import re as _re

    raw = (text or "").strip()
    # MultiplicityPart.dump() appends the flags ('[0..1] ordered nonunique');
    # keep only the bracketed range for the dict (the flags ride separately).
    match = _re.match(r"\[([^\]]*)\]", raw)
    if match:
        raw = match.group(1).strip()
    elif raw.startswith("[") and raw.endswith("]"):
        raw = raw[1:-1].strip()
    if not raw:
        return None

    def _member(value):
        value = value.strip()
        if not value or value == "*":
            literal = {"name": "LiteralInfinity", "value": "*"}
        else:
            try:
                literal = {"name": "LiteralInteger", "value": int(value)}
            except ValueError:
                return None
        return {
            "name": "MultiplicityExpressionMember",
            "ownedRelatedElement": [
                {
                    "name": "MultiplicityRelatedElement",
                    "ownedRelatedElement": literal,
                }
            ],
        }

    parts = raw.split("..") if ".." in raw else [raw]
    members = [m for m in (_member(p) for p in parts) if m is not None]
    if not members:
        return None
    return {
        "name": "MultiplicityPart",
        "isOrdered": False,
        "isNonunique": False,
        "ownedRelationship": [
            {
                "name": "OwnedMultiplicity",
                "ownedRelatedElement": [
                    {
                        "name": "MultiplicityRange",
                        "ownedRelationship": members,
                    }
                ],
            }
        ],
    }


def _interface_end_body_item(
    name,
    type_name=None,
    multiplicity=None,
    reference=None,
    is_ordered=False,
    is_nonunique=False,
    body_item_name="InterfaceBodyItem",
):
    """Body-item dict for one interface end (issue #29).

    The shape is the visitor's own (``InterfaceBodyItem →
    InterfaceOccurrenceUsageMember → InterfaceOccurrenceUsageElement →
    DefaultInterfaceEnd → Usage``), so a rebuilt interface body dumps and
    re-parses like a parsed one.  ``type_name`` is the declared ``: T``
    typing, ``reference`` the ``::> a.b`` chain as written, both of which
    the pre-#29 rebuild dropped.
    """
    specializations = []
    if type_name:
        specializations.append(
            {
                "name": "FeatureSpecialization",
                "ownedRelationship": {
                    "name": "Typings",
                    "typedby": {
                        "name": "TypedBy",
                        "ownedRelationship": [
                            {
                                "name": "FeatureTyping",
                                "ownedRelationship": {
                                    "name": "OwnedFeatureTyping",
                                    "type": {
                                        "name": "FeatureType",
                                        "type": {
                                            "name": "QualifiedName",
                                            "names": [type_name],
                                        },
                                        "ownedRelatedElement": [],
                                    },
                                },
                            }
                        ],
                    },
                    "ownedRelationship": [],
                },
            }
        )
    if reference:
        segments = [s for s in str(reference).split(".") if s]
        if segments:
            chainings = [
                {
                    "name": "OwnedFeatureChaining",
                    "chainingFeature": {
                        "name": "QualifiedName",
                        "names": [seg],
                    },
                }
                for seg in segments[1:]
            ]
            specializations.append(
                {
                    "name": "FeatureSpecialization",
                    "ownedRelationship": {
                        "name": "References",
                        "ownedRelationship": [
                            {
                                "name": "OwnedReferenceSubsetting",
                                "referencedFeature": {
                                    "name": "QualifiedName",
                                    "names": [segments[0]],
                                },
                                "ownedRelatedElement": [
                                    {
                                        "name": "OwnedFeatureChain",
                                        "feature": {
                                            "name": "FeatureChain",
                                            "ownedRelationship": chainings,
                                        },
                                    }
                                ],
                            }
                        ],
                    },
                }
            )

    multiplicity_dict = _multiplicity_dict(multiplicity)
    if multiplicity_dict is not None:
        # the ordered/nonunique flags ride the MultiplicityPart
        multiplicity_dict["isOrdered"] = bool(is_ordered)
        multiplicity_dict["isNonunique"] = bool(is_nonunique)

    end_usage = {
        "name": "Usage",
        "declaration": {
            "name": "UsageDeclaration",
            "declaration": {
                "name": "FeatureDeclaration",
                "identification": {
                    "name": "Identification",
                    "declaredShortName": None,
                    "declaredName": name,
                },
                "specialization": (
                    {
                        "name": "FeatureSpecializationPart",
                        "specialization": specializations,
                        "multiplicity": multiplicity_dict,
                        "specialization2": [],
                        "multiplicity2": None,
                    }
                    if (specializations or multiplicity_dict)
                    else None
                ),
            },
        },
        "completion": None,
    }
    return {
        "name": body_item_name,
        "ownedRelationship": [
            {
                "name": "InterfaceOccurrenceUsageMember",
                "prefix": None,
                "ownedRelatedElement": [
                    {
                        "name": "InterfaceOccurrenceUsageElement",
                        "element": {
                            "name": "DefaultInterfaceEnd",
                            "direction": None,
                            "isAbstract": None,
                            "isVariation": None,
                            "isEnd": "end",
                            "keyword": None,
                            "usage": end_usage,
                        },
                    }
                ],
            }
        ],
    }


def _metadata_member_dict(md):
    """One body member carrying a metadata application (issue #42).

    An application is not a member of the annotated element, but it *is* part
    of that element's body in the notation, so the dump has to place it there.
    """
    grammar = getattr(md, "grammar", None)
    if grammar is None or not hasattr(grammar, "get_definition"):
        return None
    return {
        "name": "NonOccurrenceUsageMember",
        "prefix": None,
        "ownedRelatedElement": [
            {
                "name": "NonOccurrenceUsageElement",
                "ownedRelatedElement": grammar.get_definition(),
            }
        ],
    }


def _inject_annotations(package, annotations):
    """Put the element's annotations back into its dumped body.

    ``element.annotations`` is where a parsed ``@M { … }`` lives (issue #24),
    but the dump is generated from the grammar tree, which never carried them.
    Without this, every annotation with a body vanished from ``dump()`` — the
    model kept it, the text did not (issue #42).
    """
    members = [
        _metadata_member_dict(md)
        for md in (annotations or [])
        if not getattr(md, "is_prefix", False)
    ]
    members = [m for m in members if m is not None]
    if not members:
        return package

    def find_body(node):
        if isinstance(node, dict):
            body = node.get("body")
            if isinstance(body, dict):
                name = str(body.get("name", ""))
                if name.endswith("Body"):
                    return body
            for value in node.values():
                found = find_body(value)
                if found is not None:
                    return found
        elif isinstance(node, list):
            for value in node:
                found = find_body(value)
                if found is not None:
                    return found
        return None

    body = find_body(package)
    if body is None:
        return package

    def signature(node):
        """Identify an application by what it says, across dict copies."""
        if isinstance(node, list):
            for value in node:
                found = signature(value)
                if found is not None:
                    return found
            return None
        if not isinstance(node, dict):
            return None
        if node.get("name") == "MetadataFeature":
            typing = node.get("ownedFeatureTyping") or {}
            names = None
            cursor = typing
            while isinstance(cursor, dict) and names is None:
                names = cursor.get("names")
                cursor = cursor.get("type")
            return (
                node.get("declaredKeyword") or "@",
                tuple(names or ()),
                " ".join(str(node.get("body") or "").split()),
            )
        for value in node.values():
            found = signature(value)
            if found is not None:
                return found
        return None

    present = set()

    def harvest(node):
        if isinstance(node, list):
            for value in node:
                harvest(value)
            return
        if not isinstance(node, dict):
            return
        if node.get("name") == "MetadataFeature":
            present.add(signature(node))
            return
        for value in node.values():
            harvest(value)

    harvest(body)
    members = [m for m in members if signature(m) not in present]
    if not members:
        return package
    if "ownedRelatedElement" in body:
        # DefinitionBody: members are DefinitionBodyItems around a member list
        for member in members:
            body["ownedRelatedElement"].append(
                {
                    "name": "DefinitionBodyItem",
                    "ownedRelationship": [member],
                }
            )
    else:
        body.setdefault("ownedRelationship", []).extend(members)
    return package


def _metadata_from_feature(mf):
    """Build a :class:`Metadata` element from a ``MetadataFeature`` grammar
    object (issue #24).

    Reads the application's type (``ownedFeatureTyping``), the annotated
    elements (``ownedRelationship_about`` → ``Annotation``), and the
    metadata body features (``bodyFeatures``, each with ``name`` / ``value``
    / ``text`` from the braced-body work in issue #3).
    """
    md = Metadata()
    md.grammar = mf
    name = _declaration_name(mf)
    if not name:
        # MetadataFeature carries `identification` directly (no
        # UsageDeclaration wrapper like other usages).
        ident = getattr(mf, "identification", None)
        name = getattr(ident, "declaredName", None)
    if name:
        md.name = name
    typing = getattr(mf, "typing", None)
    if typing is None:
        offt = getattr(mf, "ownedFeatureTyping", None)
        typing = getattr(getattr(offt, "type", None), "type", None)
    qn = getattr(getattr(getattr(typing, "type", None), "type", None), "names", None)
    if qn:
        md._typed_by_name = "::".join(qn)
    # The grammar stores the `about` clauses as `.annotations`
    # (`ownedRelationship_about` in the dict); read both spellings so
    # caller-built dicts work too.
    about = (
        getattr(mf, "annotations", None)
        or getattr(mf, "ownedRelationship_about", None)
        or []
    )
    for ann in about:
        target = getattr(ann, "annotatedElement", None)
        if target is None:
            # Grammar `Annotation` keeps the QualifiedName as `.annotation`
            target = getattr(ann, "annotation", None)
        if target is None:
            continue
        names_ = getattr(target, "names", None)
        if names_:
            md.annotated.append("::".join(str(part) for part in names_))
        elif hasattr(target, "dump"):
            md.annotated.append(target.dump().strip().rstrip(";").strip())
    for bf in getattr(mf, "bodyFeatures", None) or []:
        if isinstance(bf, dict):
            bname = bf.get("name")
            raw_val = bf.get("value") or bf.get("text") or ""
        else:
            bname = getattr(bf, "name", None)
            raw_val = getattr(bf, "value", None) or getattr(bf, "text", None) or ""
        if not bname:
            continue
        val = raw_val.strip().rstrip(";").strip()
        if val.startswith("="):
            val = val[1:].strip()
        md.values[bname] = val
        md.value_text[bname] = raw_val
        expression = bf.get("valuePart") if isinstance(bf, dict) else None
        if expression is None and not isinstance(bf, dict):
            expression = getattr(bf, "valuePart", None)
        if expression is not None:
            md.value_expressions[bname] = expression
    return md


def _implicit_name_from_reference(reference):
    """Last segment of a qualified reference, used as an implicit name.

    SysML 2.0 §8.3.17.14: a reference-subsetting shorthand such as
    ``perform Jobs::inspect;`` or ``include Cases::scan;`` names the new
    feature after the referenced feature's last segment.  Keeping the
    qualified text as the name instead makes the feature unnameable from
    the enclosing scope (issues #355, #356).
    """
    text = str(reference).strip()
    if not text:
        return None
    segment = text.split("::")[-1]
    segment = segment.split(".")[-1]
    return segment or None


def _resolve_name_from_specialization(specialization):
    """Find the most user-visible identifier in a ``FeatureSpecializationPart``.

    Walks ``Redefinitions`` / ``Subsettings`` / ``References`` and returns
    the last identifier segment of the first chain. Used by
    ``Usage.load_from_grammar`` as a fallback when no identification was
    given on the feature declaration (e.g. ``attribute :>> ea;`` instead
    of ``attribute ea :>> Base;``).

    Returns ``None`` if nothing usable is found; callers should treat that
    as "no resolved name" and keep their existing default (typically a
    UUID sentinel).
    """
    if specialization is None:
        return None
    for fs in getattr(specialization, "specializations", None) or []:
        rel = getattr(fs, "relationship", None)
        if rel is None:
            continue
        for child in getattr(rel, "children", None) or []:
            # OwnedRedefinition / OwnedReferenceSubsetting / OwnedSubsetting:
            # a dotted chain (:> base.x) keeps the head QualifiedName plus
            # one OwnedFeatureChain per remaining segment. Collect every
            # segment in order and resolve to the last one.
            segments = []
            qn = getattr(child, "redefinedFeature", None) or getattr(
                child, "referencedFeature", None
            )
            if qn is not None and getattr(qn, "names", None):
                segments.extend(qn.names)
            for el in getattr(child, "elements", None) or []:
                if hasattr(el, "names") and el.names:
                    segments.extend(el.names)
                elif hasattr(el, "feature"):
                    for seg in getattr(el.feature, "children", []) or []:
                        cf = getattr(seg, "chainingFeature", None)
                        if cf is not None and getattr(cf, "names", None):
                            segments.extend(cf.names)
            if segments:
                return segments[-1]
        # First chain resolved; stop looking further.
        return None
    return None


# Load custom US Customary unit definitions
_us_customary_path = os.path.join(os.path.dirname(__file__), "us_customary_units.txt")
if os.path.exists(_us_customary_path):
    with open(_us_customary_path) as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#"):
                ureg.define(line)

from sysmlpy.formatting import classtree
from sysmlpy.navigate import Searchable
from sysmlpy.validator import validate_unit_conformance

from sysmlpy.grammar.classes import (
    Identification,
    DefinitionBody,
    DefinitionBodyItem,
    FeatureSpecializationPart,
    SubclassificationPart,
    InterfaceDefinition,
    InterfaceUsage,
)

from sysmlpy.grammar.classes import (
    AttributeUsage,
    AttributeDefinition,
    ValuePart,
    PartUsage,
    PartDefinition,
    OccurrenceUsage,
    OccurrenceDefinition,
    InteractionDefinition,
    InteractionUsage,
    ItemUsage,
    ItemDefinition,
    PortUsage,
    PortDefinition,
    DefaultReferenceUsage,
    RefPrefix,
    ActionUsage,
    ActionDefinition,
    RequirementDefinition,
    UseCaseDefinition,
    StateUsage,
    StateDefinition,
    ConstraintUsage,
    ConstraintDefinition,
    ConnectionUsage,
    ConnectionDefinition,
    FlowConnectionUsage,
    FlowConnectionDefinition,
    CalculationUsage,
    CalculationDefinition,
    EnumerationDefinition,
    AllocationDefinition,
    AllocationUsage,
    MetadataDefinition,
    MetadataUsage,
    RenderingDefinition,
    RenderingUsage,
    IndividualDefinition,
    IndividualUsageSimple,
    FlowDefinition,
    ViewDefinition,
    ViewUsage,
    ViewRenderingMember,
    ViewpointDefinition,
    ViewpointUsage,
    ConcernDefinition,
    ConcernUsage,
    CaseDefinition,
    CaseUsage,
    AnalysisCaseDefinition,
    AnalysisCaseUsage,
    VerificationCaseDefinition,
    VerificationCaseUsage,
)


class Usage(Searchable):
    """Base class for all SysML v2 usage and definition wrapper objects."""

    #: SysML type keyword for this element (overridden by each subclass).
    sysml_type = None

    def __init__(self):
        """Initialize a base Usage element with default attributes.

        Sets a UUID-based name, empty children list, and null references
        for typedby and parent.
        """
        # v0.101.0 (issue #27 decision): anonymous members keep name=None —
        # a fresh uuid4 per parse churned downstream identity maps, and a
        # derived id would leak into the *content* (`name` serializes as a
        # declaredName). Durable identity: `sysmlpy.stable_ids(model)` /
        # `element.stable_id` (uuid5, see docs/stable-identities.md).
        self.name = None
        self.children = []
        self.typedby = None
        self._is_definition = None  # overridden via the setter below
        self.parent = None
        # Re-declaration chains captured from grammar (v0.57.0).
        # Previously only Action initialized these; all other usage kinds
        # loaded from grammar lost their typing / subsetting information.
        self._typed_by_name = None
        # Issue #70: every name in `: A, B, C`, in declaration order.
        self._typed_by_names = []
        self._specializes_names = []
        self._redefined_refs = []
        self._referenced_refs = []
        # Doc text from a ``doc /* ... */`` comment on this element
        # (v0.96.1: populated by _extract_doc_from_body_item for every
        # usage/definition kind, previously only Requirement).
        self.doc = None
        # Issues #176-#179, #182, #183: ordered doc/comment annotations.
        # Each entry is (position, grammar Documentation/CommentSysML object)
        # where position counts the children loaded before the annotation in
        # source order, so dump() re-emits every annotation at its original
        # spot — with names, empty bodies and multiple entries intact —
        # instead of collapsing them into a single leading ``doc``.
        self._body_annotations = []
        # v0.99.0: variation/variant/abstract markers (the
        # Vehicle-Example corpus: ``variation part def ...``,
        # ``variant part x``, ``abstract part family``).
        self.is_variant = False
        self.is_variation = False
        self.is_abstract = False
        # Issue #25: `ref part r : X;` — the referential-use marker (the
        # BasicUsagePrefix REF token); kind-less members default via the
        # Reference class (§7.6.4: a usage without a kind keyword IS a
        # reference usage).
        self.is_reference = False
        # Issue #25: ``variant X;`` — the like-named feature the variant
        # member references (ownedReferenceSubsetting chain, as written).
        self.variant_reference = None
        # Issue #24: metadata applications attached to this element via
        # `@M { … }` (braced-body form) or the `#M` prefix form.
        self.annotations = []

    def variants(self):
        """The variant members of this variation (0.99.0).

        Returns the children built from ``variant part/attribute/...``
        members — empty for a non-variation element.
        """
        return [c for c in (self.children or []) if getattr(c, "is_variant", False)]

    def variant_types(self):
        """The types referenced by this variation's variants (0.99.0).

        Resolves each variant's ``: Type`` / ``:> Type`` reference
        against the model tree, mirroring the Vehicle-Example
        ``variant part transmissionAutomatic:TransmissionAutomatic``
        pattern.  Unresolved references are skipped.
        """
        out = []
        root = self
        while getattr(root, "parent", None) is not None:
            root = root.parent
        for v in self.variants():
            for name in [getattr(v, "_typed_by_name", None)] + list(
                getattr(v, "_specializes_names", []) or []
            ):
                if not name:
                    continue
                if hasattr(root, "find"):
                    out.extend(n for n in root.find(name=name) if n is not v)
        return out

    @property
    def is_definition(self):
        """``True`` when this object wraps a *definition* (e.g. ``part def``)
        rather than a usage (``part``).

        Subclass ``__init__`` methods assign ``self.is_definition = True/False``
        which is stored via the setter so we never mask existing instance
        variable semantics.
        """
        if self._is_definition is not None:
            return self._is_definition
        # Fallback: infer from the grammar class name
        return type(getattr(self, "grammar", None)).__name__.endswith("Definition")

    @is_definition.setter
    def is_definition(self, value):
        self._is_definition = bool(value)

    def _ensure_body(self, subgrammar="usage"):
        # Add children
        body = []
        for abc in self.children:
            if type(abc).__name__ == "InterfaceEnd":
                # serialized by the interface-ends block below, in the
                # InterfaceBodyItem shape (not wrapped as a DefinitionBodyItem)
                continue
            body.append(
                DefinitionBodyItem(
                    abc._get_definition(child="DefinitionBody")
                ).get_definition()
            )

        # v0.96.1: keep the element's doc comment in the rebuilt body —
        # the doc is captured as ``self.doc`` at load time and must
        # survive re-serialization (previously dropped whenever the doc
        # shared its body with siblings).
        # RC1 (issues #177, #178, #179, #183): annotations recorded at
        # load time are interleaved with the serialized children at their
        # source positions — multiple doc/comment entries survive, names
        # and empty bodies are preserved, ``comment`` members are not
        # turned into ``doc``, and a ``doc`` keeps its position among the
        # members.  A doc set programmatically (no annotation record)
        # keeps the legacy leading position.
        annotations = getattr(self, "_body_annotations", None) or []
        if annotations:
            body_item_name = (
                "InterfaceBodyItem"
                if type(getattr(self.grammar, "body", None)).__name__ == "InterfaceBody"
                else "DefinitionBodyItem"
            )
            body = _merge_annotations(
                body, annotations, lambda sc: _annotation_body_item(sc, body_item_name)
            )
        elif getattr(self, "doc", None):
            doc_dict = {
                "name": "Documentation",
                "body": "/* %s */" % self.doc,
                "identification": None,
                "ownedRelationship": [],
            }
            body_item_name = (
                "InterfaceBodyItem"
                if type(getattr(self.grammar, "body", None)).__name__ == "InterfaceBody"
                else "DefinitionBodyItem"
            )
            body.insert(
                0,
                {
                    "name": body_item_name,
                    "ownedRelationship": [
                        {
                            "name": "DefinitionMember",
                            "prefix": None,
                            "ownedRelatedElement": [
                                {
                                    "name": "DefinitionElement",
                                    "ownedRelatedElement": {
                                        "name": "AnnotatingElement",
                                        "ownedRelatedElement": doc_dict,
                                    },
                                }
                            ],
                        }
                    ],
                },
            )

        # Interface ends (v0.96.1, issue #29): ends are first-class children
        # now — a parsed end serializes from its child, which carries the
        # declared typing (`: PD`), multiplicity and `::>` chain.  ``self.ends``
        # still covers programmatic ``add_end()`` calls.  The pre-#29 rebuild
        # emitted the name only, so `end e1 : PD;` degraded to `end e1;`.
        body_item_name = (
            "InterfaceBodyItem"
            if type(getattr(self.grammar, "body", None)).__name__ == "InterfaceBody"
            else "DefinitionBodyItem"
        )
        end_targets = {
            conn[0]: conn[1]
            for conn in (getattr(self, "iface_connections", None) or [])
            if len(conn) >= 2 and conn[1]
        }
        covered = set()
        for child in self.children:
            if type(child).__name__ != "InterfaceEnd":
                continue
            covered.add(getattr(child, "name", None))
            body.append(
                _interface_end_body_item(
                    getattr(child, "name", None),
                    getattr(child, "typed_by_name", None),
                    getattr(child, "multiplicity", None),
                    getattr(child, "reference", None),
                    getattr(child, "is_ordered", False),
                    getattr(child, "is_nonunique", False),
                    body_item_name=body_item_name,
                )
            )
        # Issue #65: declaration-form ends (`connect a to b`, `connect (a, b, c)`)
        # already appear in the declaration part; synthesizing them as body ends
        # duplicated them with the declaration text as the `::>` target
        # (`end p ::> [1] a.p;`), which does not reparse.
        decl_ends = list(getattr(self, "_declaration_ends", None) or [])
        all_ends = list(getattr(self, "ends", None) or [])
        skip_from = (len(all_ends) - len(decl_ends)) if decl_ends else len(all_ends)
        for pos, (end_name, end_type, end_mult) in enumerate(all_ends):
            if pos >= skip_from:
                continue
            if end_name in covered:
                continue
            body.append(
                _interface_end_body_item(
                    end_name,
                    end_type,
                    end_mult,
                    end_targets.get(end_name),
                    body_item_name=body_item_name,
                )
            )

        if len(body) > 0:
            # Issue #246: a `dependency` member of a definition body never
            # becomes a semantic child, so the rebuild below used to erase
            # it whenever the body also carried a sibling (a usage/action
            # member, or a doc/annotation sibling which already makes
            # ``body`` non-empty via the annotation merge).  Capture the
            # dependency-carrying items of the body being replaced and
            # re-emit them with the rebuilt members (order among the
            # children-driven members is not preserved; a dependency is a
            # relationship, not an ordered child).
            dep_items = _collect_dependency_body_items(self.grammar, subgrammar)
            body.extend(item.get_definition() for item in dep_items)
            # Most usages (Part, Item, Attribute, ...) nest their body under
            # ``grammar.usage.completion.body.body`` (a DefinitionBody).  Prefixed
            # usages such as ViewUsage carry the body directly on ``grammar.body``
            # (a ViewBody / ViewDefinitionBody) whose ``children`` are the
            # DefinitionBodyItem objects themselves.
            target = getattr(self.grammar, subgrammar, None)
            if target is not None and hasattr(target, "completion"):
                target.completion.body.body = DefinitionBody(
                    {"name": "DefinitionBody", "ownedRelatedElement": body}
                )
            elif target is not None and hasattr(target, "body"):
                target.body = DefinitionBody(
                    {"name": "DefinitionBody", "ownedRelatedElement": body}
                )
            elif hasattr(self.grammar, "body") and hasattr(self.grammar.body, "items"):
                # InterfaceBody: items are InterfaceBodyItem objects
                # (v0.96.1: dispatch on the item's own name instead of
                # try/except-ing DefinitionBodyItem — the failed probe
                # printed the name mismatch for every interface-body
                # item on each dump).
                from sysmlpy.grammar.classes import InterfaceBodyItem

                self.grammar.body.items = []
                for item in body:
                    if item.get("name") == "InterfaceBodyItem":
                        self.grammar.body.items.append(InterfaceBodyItem(item))
                    else:
                        self.grammar.body.items.append(DefinitionBodyItem(item))
            elif hasattr(self.grammar, "body") and hasattr(
                self.grammar.body, "children"
            ):
                # Issue #163: a view `filter` member never reaches
                # self.children (load_from_grammar skips empty-children body
                # items), so rebuilding from children used to delete it
                # Issue #163: a view `filter` that never reached
                # self.children is preserved from the grammar body.
                # Issue #267: a filter now does reach self.children (as a
                # ViewFilter), so it must not also be preserved here or it
                # would be serialized twice.
                if any(type(c).__name__ == "ViewFilter" for c in self.children):
                    preserved = []
                else:
                    preserved = [
                        item
                        for item in self.grammar.body.children
                        if type(item).__name__ == "ElementFilterMember"
                    ]
                self.grammar.body.children = preserved + [
                    DefinitionBodyItem(item) for item in body
                ]
        return self

    def usage_dump(self, child):
        """Serialize this element as a usage for grammar tree output.

        Wraps the grammar definition in the appropriate nesting layers
        (OccurrenceUsageElement, UsageElement, PackageMember, etc.)
        depending on the target context.

        Parameters
        ----------
        child : str or None
            Target context: "DefinitionBody", "PackageBody", or None.

        Returns
        -------
        dict
            Nested dict representing the serialized usage.
        """

        self._ensure_body("usage")

        # Add packaging
        package = {
            "name": "StructureUsageElement",
            "ownedRelatedElement": self.grammar.get_definition(),
        }
        package = {"name": "OccurrenceUsageElement", "ownedRelatedElement": package}

        if child == "DefinitionBody":
            package = {
                "name": (
                    "VariantUsageMember"
                    if getattr(self, "is_variant", False)
                    else "OccurrenceUsageMember"
                ),
                "prefix": None,
                "ownedRelatedElement": [package],
            }

            package = {"name": "DefinitionBodyItem", "ownedRelationship": [package]}
        elif "PackageBody":
            package = {"name": "UsageElement", "ownedRelatedElement": package}
            package = {
                "name": "PackageMember",
                "ownedRelatedElement": package,
                "prefix": None,
            }

        return package

    def definition_dump(self, child):
        """Serialize this element as a definition for grammar tree output.

        Wraps the grammar definition in DefinitionElement/DefinitionMember
        layers depending on the target context.

        Parameters
        ----------
        child : str or None
            Target context: "DefinitionBody", "PackageBody", or None.

        Returns
        -------
        dict
            Nested dict representing the serialized definition.
        """
        # This is a definition.

        self._ensure_body("definition")

        package = {
            "name": "DefinitionElement",
            "ownedRelatedElement": self.grammar.get_definition(),
        }

        if child == "DefinitionBody":
            package = {
                "name": "DefinitionMember",
                "prefix": None,
                "ownedRelatedElement": [package],
            }

            package = {"name": "DefinitionBodyItem", "ownedRelationship": [package]}

        elif child == "PackageBody" or child == None:
            # Add these packets to make this dump without parents

            package = {
                "name": "PackageMember",
                "ownedRelatedElement": package,
                "prefix": None,
            }

        return package

    @property
    def redefined_name(self):
        """The last identifier segment of the first re-declaration chain.

        Returns ``""`` (not None) when no redefinition / subset / reference
        is present so callers can use the property as a plain string.
        """
        spec = None
        g = getattr(self, "grammar", None)
        if g is None:
            return ""
        ud = getattr(g, "usage", None)
        if ud is not None and hasattr(ud, "declaration") and ud.declaration is not None:
            spec = (
                getattr(ud.declaration, "specialization", None)
                if not hasattr(ud.declaration, "declaration")
                else getattr(ud.declaration.declaration, "specialization", None)
            )
        else:
            d = getattr(g, "declaration", None)
            if d is not None:
                # Walk to the FeatureDeclaration: some grammars nest
                # declaration -> declaration -> declaration (e.g.
                # ActionUsageDeclaration -> UsageDeclaration ->
                # FeatureDeclaration).
                node = d
                for _ in range(3):
                    if node is None or hasattr(node, "specialization"):
                        break
                    node = getattr(node, "declaration", None)
                spec = (
                    getattr(node, "specialization", None) if node is not None else None
                )
        resolved = _resolve_name_from_specialization(spec)
        return resolved or ""

    @property
    def display_name(self):
        """User-meaningful name for this element.

        Identical to ``self.name`` when that field holds a real identifier;
        suppresses the auto-generated UUID sentinel so UI / log output
        stays clean. The original sentinel is still reachable via
        ``self.name``.
        """
        n = getattr(self, "name", None)
        if n and not _is_uuid(n):
            return n
        rn = self.redefined_name
        if rn:
            return rn
        return ""

    @property
    def typed_by_name(self):
        """The declared type of this usage as a name string (v0.57.0).

        Populated by ``load_from_grammar`` from the grammar's feature
        specialization (``part engine : Engine`` → ``"Engine"``,
        ``attribute mass : ScalarValues::Real`` → ``"ScalarValues::Real"``).
        ``None`` when the element was not loaded from grammar or carries
        no typing relationship.

        Note: this is the *declared name*; ``self.typedby`` holds the
        resolved definition object (only when set programmatically via
        ``set_typed_by`` or when a second resolution pass has run).
        """
        return getattr(self, "_typed_by_name", None)

    def _typedby_serialized_elsewhere(self):
        """True when ``self.typedby`` is already a member of the model tree.

        The ``_get_definition`` output inserts the typed-by definition
        as a sibling member so that a *standalone* programmatic usage
        (one wired via ``set_typed_by`` whose definition was never
        added to a package) still serializes completely.  When the
        definition is already part of the enclosing tree — the case
        for every parsed model, where ``resolve_types()`` fills in
        ``typedby`` — the insertion would duplicate it (the definition
        is serialized by its own package), so it must be skipped.

        Walks up ``parent`` to the tree root, then searches the tree
        excluding this element's own subtree.  O(model size) per typed
        usage; ``dump()`` is not a hot path.
        """
        target = self.typedby
        if target is None:
            return False
        root = self
        depth = 0
        while getattr(root, "parent", None) is not None and depth < 1000:
            root = root.parent
            depth += 1
        stack = [root]
        while stack:
            node = stack.pop()
            for child in getattr(node, "children", []) or []:
                if child is self:
                    # Don't descend into our own subtree: the question
                    # is whether the definition is serialized anywhere
                    # *else*.
                    continue
                if child is target:
                    return True
                stack.append(child)
        return False

    def _get_definition(self, child=None):
        """Build the grammar tree dict for this element.

        Automatically detects whether this is a definition or usage based
        on the grammar class name and delegates to the appropriate dump method.

        Parameters
        ----------
        child : str or None
            Target context for nesting.

        Returns
        -------
        dict
            Nested dict ready for serialization.
        """
        grammar_cls_name = type(self.grammar).__name__
        is_def = grammar_cls_name.endswith("Definition")

        if is_def:
            package = self.definition_dump(child)
        else:
            package = self.usage_dump(child)

        if child is None:
            package = {
                "name": "PackageBodyElement",
                "ownedRelationship": [package],
                "prefix": None,
            }

        # Add the typed by definition to the package output — but only
        # when it is not already part of the tree (a parsed model whose
        # ``typedby`` was filled in by ``Model.resolve_types()`` already
        # serializes the definition from its own package; inserting it
        # again would duplicate it).
        if self.typedby is not None and not self._typedby_serialized_elsewhere():
            if child is None:
                package["ownedRelationship"].insert(
                    0, self.typedby._get_definition(child="PackageBody")
                )
            elif child == "PackageBody":
                package = [self.typedby._get_definition(child="PackageBody"), package]
            else:
                package["ownedRelationship"].insert(
                    0, self.typedby._get_definition(child=child)["ownedRelationship"][0]
                )

        # Issue #42: metadata applications belong in the annotated element's
        # body, and the grammar tree does not carry them.
        package = _inject_annotations(package, getattr(self, "annotations", None))

        return package

    def dump(self, child=None) -> str:
        """Serialize this element to SysML v2 textual notation.

        Parameters
        ----------
        child : bool, optional
            If True, wraps output for embedding in a parent element.

        Returns
        -------
        str
            SysML v2 source code representing this element.
        """
        return classtree(self._get_definition(child)).dump()

    def __str__(self) -> str:
        """Return the SysML v2 text representation of this element."""
        try:
            return self.dump()
        except Exception:
            return repr(self)

    def __repr__(self):
        """Return a constructor-mirroring string representation.

        Output can be passed back to the class constructor to recreate an
        equivalent (though unpopulated-grammar) instance::

            Part(definition=True, name='Engine')
            Part(name='wheel', shortname='w')
            Action()

        Returns
        -------
        str
        """
        # Use the is_definition property — reliable across all 29 subclasses
        is_def = self.is_definition

        # Suppress auto-generated UUID names (they are meaningless to callers)
        name = getattr(self, "name", None)
        if name and _is_uuid(name):
            name = None

        # Shortname from grammar when present — path differs by definition vs usage
        shortname = None
        try:
            id_obj = getattr(self.grammar, "usage", None)
            if id_obj:
                id_obj = getattr(id_obj.declaration, "declaration", None)
                if id_obj:
                    shortname = getattr(
                        id_obj.identification, "declaredShortName", None
                    )
            if not shortname:
                # Definition path: grammar.definition.declaration.identification.declaredShortName
                def_obj = getattr(self.grammar, "definition", None)
                if def_obj:
                    id_obj = getattr(def_obj, "declaration", None)
                    if id_obj:
                        shortname = getattr(
                            id_obj.identification, "declaredShortName", None
                        )
            if shortname:
                shortname = shortname.strip("<").strip(">")
        except (AttributeError, TypeError):
            shortname = None

        cls_name = self.__class__.__name__
        parts = []
        if is_def:
            parts.append("definition=True")
        if name:
            parts.append(f"name={name!r}")
        if shortname:
            parts.append(f"shortname={shortname!r}")
        return f"{cls_name}({', '.join(parts)})"

    def _set_name(self, name, short=False):
        """Set the declared name or short name on the grammar element.

        Parameters
        ----------
        name : str
            The name to set.
        short : bool
            If True, sets the short name (declaredShortName). Otherwise sets
            the declared name.

        Returns
        -------
        Usage
            Self for chaining.
        """
        _touch()  # issue #304
        if hasattr(self.grammar, "usage"):
            path = self.grammar.usage.declaration.declaration
        elif hasattr(self.grammar, "definition"):
            path = self.grammar.definition.declaration
        else:
            # Navigate recursively through .declaration chain to find identification
            path = self.grammar.declaration
            while hasattr(path, "declaration") and not hasattr(path, "identification"):
                path = path.declaration

        if path.identification is None:
            path.identification = Identification()

        if short:
            path.identification.declaredShortName = "<" + name + ">"
        else:
            self.name = name
            path.identification.declaredName = name

        return self

    set_name = _set_name

    def _get_name(self):
        """Retrieve the declared name from the grammar element.

        Returns
        -------
        str
            The declared name.
        """
        return self.grammar.usage.declaration.declaration.identification.declaredName

    def _set_child(self, child):
        """Add a child element and set its parent reference.

        Parameters
        ----------
        child : Usage
            Child element to add.

        Returns
        -------
        Usage
            Self for chaining.
        """
        _touch()  # issue #304
        self.children.append(child)
        child.parent = self
        return self

    add_child = _set_child

    def _get_child(self, featurechain):
        """Retrieve a nested child by dot-separated name path.

        Parameters
        ----------
        featurechain : str
            Dot-separated path like "x.y.z".

        Returns
        -------
        Usage or None
            The matching child element, or None if not found.
        """
        if isinstance(featurechain, str):
            fc = featurechain.split(".")
        else:
            raise TypeError

        if fc[0] == self.name:
            # This first one must match self name, otherwise pass it all
            featurechain = ".".join(fc[1:])

        for child in self.children:
            fcs = featurechain.split(".")
            if child.name == fcs[0]:
                if len(fcs) == 1:
                    return child
                else:
                    return child._get_child(featurechain)

    get_child = _get_child

    def _set_typed_by(self, typed):
        """Set the typing relationship for this usage element.

        Only accepts definition elements as the type source. Creates the
        appropriate OwnedFeatureTyping grammar structure.

        Parameters
        ----------
        typed : Usage
            A definition element to type this usage by.

        Returns
        -------
        Usage
            Self for chaining.

        Raises
        ------
        ValueError
            If the typed element is not a definition, or if this element
            is itself a definition.
        """
        if "definition" in typed.grammar.__dict__:
            self.typedby = typed
            if "definition" in self.grammar.__dict__:
                raise ValueError("A definition element cannot be defined.")
            else:
                if self.grammar.usage.declaration.declaration.specialization is None:
                    package = {
                        "name": "QualifiedName",
                        "names": [typed.name],
                    }
                    package = {
                        "name": "FeatureType",
                        "type": package,
                        "ownedRelatedElement": [],
                    }
                    package = {"name": "OwnedFeatureTyping", "type": package}
                    package = {"name": "FeatureTyping", "ownedRelationship": package}
                    package = {"name": "TypedBy", "ownedRelationship": [package]}
                    package = {
                        "name": "Typings",
                        "typedby": package,
                        "ownedRelationship": [],
                    }
                    package = {
                        "name": "FeatureSpecialization",
                        "ownedRelationship": package,
                    }
                    package = {
                        "name": "FeatureSpecializationPart",
                        "specialization": [package],
                        "multiplicity": None,
                        "specialization2": [],
                        "multiplicity2": None,
                    }
                    self.grammar.usage.declaration.declaration.specialization = (
                        FeatureSpecializationPart(package)
                    )
        else:
            raise ValueError("Typed by element was not a definition.")
        return self

    set_typed_by = _set_typed_by

    def _set_specializes(self, *parents):
        """Set specialization (`:>`) for definitions.

        In SysML v2: `part def Car :> Vehicle;`

        Args:
            *parents: One or more definition elements to specialize.
        """
        if "definition" not in self.grammar.__dict__:
            raise ValueError(
                "Only definition elements can use specializes. "
                "Use _set_subsets() for usage elements."
            )

        names = [p.name for p in parents]
        relationships = []
        for name in names:
            relationships.append(
                {
                    "name": "OwnedSubclassification",
                    "superclassifier": {
                        "name": "QualifiedName",
                        "names": [name],
                    },
                }
            )

        package = {
            "name": "SubclassificationPart",
            "ownedRelationship": relationships,
        }
        self.grammar.definition.declaration.subclassificationpart = (
            SubclassificationPart(package)
        )
        return self

    set_specializes = _set_specializes

    def _set_subsets(self, *parents):
        """Set subsetting (`:>`) for usage elements.

        In SysML v2: `part myEng :> eng;`

        Args:
            *parents: One or more elements to subset.
        """
        if "definition" in self.grammar.__dict__:
            raise ValueError(
                "Definition elements cannot use subsets. "
                "Use _set_specializes() for definitions."
            )

        names = [p.name if hasattr(p, "name") else str(p) for p in parents]
        relationships = []
        for name in names:
            relationships.append(
                {
                    "name": "OwnedSubsetting",
                    "subsettedFeature": {
                        "name": "QualifiedName",
                        "names": [name],
                    },
                    "ownedRelatedElement": [],
                }
            )

        package = {
            "name": "Subsettings",
            "ownedRelationship": relationships,
        }
        package = {
            "name": "FeatureSpecialization",
            "ownedRelationship": package,
        }
        package = {
            "name": "FeatureSpecializationPart",
            "specialization": [package],
            "multiplicity": None,
            "specialization2": [],
            "multiplicity2": None,
        }
        self.grammar.usage.declaration.declaration.specialization = (
            FeatureSpecializationPart(package)
        )
        return self

    set_subsets = _set_subsets

    def _set_redefines(self, parent):
        """Set redefinition (`:>>`) for usage elements.

        In SysML v2: `attribute :>> mass = 100;`

        Args:
            parent: The element being redefined.
        """
        if "definition" in self.grammar.__dict__:
            raise ValueError("Definition elements cannot use redefines.")

        name = parent.name if hasattr(parent, "name") else str(parent)

        package = {
            "name": "OwnedRedefinition",
            "redefinedFeature": {
                "name": "QualifiedName",
                "names": [name],
            },
            "ownedRelatedElement": [],
        }
        package = {
            "name": "Redefinitions",
            "ownedRelationship": [package],
        }
        package = {
            "name": "FeatureSpecialization",
            "ownedRelationship": package,
        }
        package = {
            "name": "FeatureSpecializationPart",
            "specialization": [package],
            "multiplicity": None,
            "specialization2": [],
            "multiplicity2": None,
        }
        self.grammar.usage.declaration.declaration.specialization = (
            FeatureSpecializationPart(package)
        )
        return self

    set_redefines = _set_redefines

    def _get_grammar(self):
        """Ensure the grammar tree is up to date and return it.

        Triggers body serialization before returning the grammar object.

        Returns
        -------
        Grammar object
            The underlying grammar instance.
        """
        self._ensure_body()
        return self.grammar

    def load_from_grammar(self, grammar):
        """Populate this element from a parsed grammar object.

        Extracts name, children, and nested structure from the ANTLR-parsed
        grammar tree. Recursively creates child elements for known types.

        Parameters
        ----------
        grammar : object
            Parsed grammar object (e.g., PartDefinition, PartUsage).

        Returns
        -------
        Usage
            Self for chaining.
        """
        self.__init__()
        self.grammar = grammar

        # Issue with Port/PortDefinition:
        # The call to self.__init__() above reinitializes the Port with
        # definition=False, so its grammar is PortDefinition but is_definition
        # becomes false. Consequently, _get_stereotype() selects
        # USAGE_STEREOTYPES and emits <<port>>.
        self.is_definition = type(grammar).__name__.endswith("Definition")

        children = []

        # Check if this is a definition or usage
        # Some definition types use 'definition' (PartDefinition, AttributeDefinition)
        # Others use 'declaration' directly (RequirementDefinition, UseCaseDefinition)
        # PartDefinition: has .definition which is a Definition object
        # Usage: has .declaration directly

        # First check if grammar has 'definition' (for definitions like PartDefinition)
        defn = getattr(grammar, "definition", None)
        if defn:
            # This type uses 'definition' (PartDefinition, etc.)
            # Get name from definition.declaration.identification.declaredName
            u_name = defn.declaration.identification.declaredName

            # Get body from definition.body
            body = defn.body if hasattr(defn, "body") else None

            # body is DefinitionBody with .children
            if body and hasattr(body, "children") and body.children:
                children_list = []
                for body_item in body.children:
                    if body_item.__class__.__name__ == "ViewRenderingMember":
                        # Issue #81: a `render` member is its own payload
                        # container (ViewRenderingMember -> ViewRenderingUsage)
                        # and owns no BodyItem/Member/Element wrappers, so the
                        # unwrapping below skipped it and the whole rendering
                        # form was dropped from the model.
                        children_list.append(body_item)
                        continue
                    if hasattr(body_item, "children") and body_item.children:
                        member = body_item.children[0]
                        if member.__class__.__name__ == "VariantUsageMember":
                            # v0.99.0: mark the variant chain so the
                            # child loader sets is_variant (see the
                            # usage path below)
                            for inner0 in member.children or []:
                                if inner0 is not None:
                                    _mark_variant_chain(inner0)
                        if hasattr(member, "children") and member.children:
                            inner = member.children[0]
                            _apply_member_visibility(member, inner)
                            # Handle DefinitionElement wrapping
                            if (
                                inner.__class__.__name__ == "DefinitionElement"
                                and hasattr(inner, "children")
                                and inner.children
                            ):
                                inner = inner.children[0]
                            if hasattr(inner, "children"):
                                children_list.append(inner)
                            else:
                                children_list.append(inner)
                    elif hasattr(body_item, "ownedRelatedElement"):
                        children_list.append(body_item)
                children = children_list
            else:
                children = []
        elif hasattr(grammar, "usage"):
            # This is a usage (like PartUsage, ItemUsage)
            # Get name from grammar.usage.declaration.declaration.identification.declaredName
            usage = grammar.usage
            if hasattr(usage, "declaration") and hasattr(
                usage.declaration, "declaration"
            ):
                decl = usage.declaration.declaration
                if hasattr(decl, "identification") and decl.identification:
                    u_name = decl.identification.declaredName
                else:
                    u_name = None
            else:
                u_name = None

            # Extract children from usage body: grammar.usage.completion.body.body.children
            # This mirrors the PartDefinition path: grammar.definition.body.children
            try:
                body = usage.completion.body.body
                if hasattr(body, "children") and body.children:
                    children_list = []
                    for body_item in body.children:
                        if hasattr(body_item, "children") and body_item.children:
                            member = body_item.children[0]
                            mc = (
                                member.children
                                if isinstance(member.children, list)
                                else [member.children]
                            )
                            if member.__class__.__name__ == "VariantUsageMember":
                                # v0.99.0: mark the flattened variant
                                # chain so the dispatch sets is_variant
                                for inner2 in mc:
                                    if inner2 is not None:
                                        _mark_variant_chain(inner2)
                            for inner in mc:
                                if inner is None:
                                    continue
                                _apply_member_visibility(member, inner)
                                # Handle DefinitionElement wrapping
                                if (
                                    inner.__class__.__name__ == "DefinitionElement"
                                    and hasattr(inner, "children")
                                    and inner.children
                                ):
                                    inner = inner.children[0]
                                children_list.append(inner)
                    children = children_list
                else:
                    children = []
            except AttributeError:
                children = []
        elif hasattr(grammar, "declaration"):
            # This type uses 'declaration' directly (RequirementDefinition, UseCaseDefinition, some usages)
            decl = grammar.declaration
            u_name = None
            if isinstance(decl, list):
                decl = decl[0] if decl else None

            # Issue #106: a nested flow carries its name one level deeper than
            # ``UsageDeclaration`` -- FlowConnectionDeclaration ->
            # UsageDeclaration -> FeatureDeclaration -> Identification.  The
            # old two-step lookup only checked the first two levels, so
            # ``flow f { ... }`` loaded with ``name is None``; the analyzer
            # then failed to match the redefining flow against its base and
            # reported both ends of a ``:>> f`` redefinition as
            # UNDEFINED_SYMBOL.  Descend the declaration chain until a node
            # actually carries an Identification, bounded so a malformed tree
            # cannot loop.
            node = decl
            hops = 0
            while node is not None and hops < 4:
                ident = getattr(node, "identification", None)
                if isinstance(ident, list):
                    ident = ident[0] if ident else None
                if ident is not None:
                    u_name = getattr(ident, "declaredName", None)
                    if u_name is not None:
                        break
                nxt = getattr(node, "declaration", None)
                if isinstance(nxt, list):
                    nxt = nxt[0] if nxt else None
                node = nxt
                hops += 1
            # Prefixed usages (e.g. ViewUsage, ViewDefinition) and other
            # declaration-based types carry their body directly on
            # ``grammar.body`` rather than nested under
            # ``grammar.usage.completion.body.body``.  Extract children the
            # same way the usage path does when the body exposes a
            # ``children`` list (ViewBody / ViewDefinitionBody /
            # DefinitionBody).  Bodies that use ``items`` instead
            # (RequirementBody, CaseBody) are left untouched here.
            children = []
            body = getattr(grammar, "body", None)
            if body is None:
                # Issue #359: a bare ``Usage`` grammar (the payload of
                # ``SubjectUsage`` / ``ActorUsage``) carries its body under
                # ``completion.body``, not ``body``.  Reading only
                # ``grammar.body`` left ``actor technician { perform action
                # assessUnit { out item sample; } }`` with no model children,
                # so a later ``assessUnit.sample`` could not resolve even
                # though the dump (grammar-driven) kept the member.
                completion = getattr(grammar, "completion", None)
                if completion is not None:
                    body = getattr(completion, "body", None)
            # ``UsageBody`` nests its item list one level down (``body.body``
            # is the DefinitionBody that owns ``children``); reading
            # ``body.children`` alone left every connectionUsage body empty in
            # the public tree even when the grammar carried the members.
            if body is not None and not hasattr(body, "children"):
                body = getattr(body, "body", None)
            if body is not None and hasattr(body, "children") and body.children:
                children_list = []
                for body_item in body.children:
                    if body_item.__class__.__name__ == "ViewRenderingMember":
                        # Issue #81: a `render` member is its own payload
                        # container (ViewRenderingMember -> ViewRenderingUsage)
                        # and owns no BodyItem/Member/Element wrappers, so the
                        # unwrapping below skipped it and the whole rendering
                        # form was dropped from the model.
                        children_list.append(body_item)
                        continue
                    if body_item.__class__.__name__ in (
                        "Expose",
                        "ElementFilterMember",
                    ):
                        # Issues #266/#267: `expose x;` and `filter @f;` are
                        # body members whose payload (MembershipExpose /
                        # NamespaceExpose / OwnedExpression) owns no model
                        # child, so the unwrapping below dropped them and a
                        # view body with only expose/filter members loaded
                        # ``children == []``.  Hand the member itself to the
                        # loader, as for ViewRenderingMember (Issue #81).
                        children_list.append(body_item)
                        continue
                    if hasattr(body_item, "children") and body_item.children:
                        member = body_item.children[0]
                        # View-body members like Expose carry their payload
                        # directly (Expose.children = [MembershipExpose])
                        # and have no model children of their own — treat a
                        # missing/payload member gracefully instead of
                        # raising AttributeError.
                        if member.__class__.__name__ == "VariantUsageMember":
                            # v0.99.0: variant members (see the usage
                            # path above)
                            for inner2 in getattr(member, "children", None) or []:
                                if inner2 is not None:
                                    _mark_variant_chain(inner2)
                        mc = getattr(member, "children", None)
                        if not isinstance(mc, list):
                            mc = [mc] if mc is not None else []
                        for inner in mc:
                            _apply_member_visibility(member, inner)
                            if inner is None:
                                continue
                            if (
                                inner.__class__.__name__ == "DefinitionElement"
                                and hasattr(inner, "children")
                                and inner.children
                            ):
                                inner = inner.children[0]
                            children_list.append(inner)
                children = children_list
        else:
            u_name = None
            children = []

        if u_name is not None:
            self.name = u_name

        self._load_body_members(children)
        # v0.96.1: doc comments on every usage/definition kind — walk
        # the grammar body items (definition / usage / declaration
        # paths) and pick up Documentation / CommentSysML nodes.  The
        # Requirement path already called this; the shared walk here
        # covers part/item/port/action/... uniformly.
        grammar_body = None

        defn = getattr(grammar, "definition", None)
        if defn is not None and hasattr(defn, "body"):
            grammar_body = defn.body
        if grammar_body is None:
            usage = getattr(grammar, "usage", None)
            if usage is not None:
                completion = getattr(usage, "completion", None)
                if completion is not None:
                    body = getattr(completion, "body", None)
                    grammar_body = getattr(body, "body", None) if body else None
        if grammar_body is None:
            grammar_body = getattr(grammar, "body", None)
        if grammar_body is not None and hasattr(grammar_body, "children"):
            for body_item in grammar_body.children:
                try:
                    self._extract_doc_from_body_item(body_item)
                except Exception:  # pragma: no cover
                    pass

        self._extract_specialization_info(grammar)

        # v0.99.0: variation/variant/abstract markers.  The variant
        # flag rides the tagged source-class object (set by the body
        # flatten when the member was a VariantUsageMember); the
        # variation/abstract flags come from the grammar prefixes.
        if getattr(grammar, "_sysml_variant_member", False):
            self.is_variant = True
        _p = getattr(grammar, "prefix", None)
        _bp = getattr(_p, "prefix", None)
        _rp = getattr(_bp, "prefix", None) if _bp is not None else None
        for _holder in (_rp, _bp):
            if getattr(_holder, "isVariation", None) in ("variation", True):
                self.is_variation = True
            if getattr(_holder, "isAbstract", None) in ("abstract", True):
                self.is_abstract = True

        # Issue #25: `ref part r : X;` — the referential-use marker, from
        # the BasicUsagePrefix REF token (carried as `isReference`).
        if getattr(_bp, "isReference", None):
            self.is_reference = True

        # Issue #24: `#M` prefix metadata carried on the occurrence prefix
        # (OccurrenceDefinitionPrefix / OccurrenceUsagePrefix both expose
        # `.prefixMetadata` as MetadataFeature grammar objects).
        for mf in (
            getattr(grammar, "prefix", None).prefixMetadata
            if getattr(getattr(grammar, "prefix", None), "prefixMetadata", None)
            else []
        ):
            self._attach_metadata_feature(mf, is_prefix=True)

        return self

    def _record_annotation(self, annotating):
        """Remember a doc/comment body member at its source position.

        Issues #176-#179, #183: the annotation keeps the grammar object
        verbatim (kind, name, locale, raw body — empty bodies included),
        and its position among the already-loaded children so dump() can
        interleave it back where it was written.  ``self.doc`` keeps its
        legacy meaning (text of a ``doc`` member) for API consumers.
        """
        annotations = getattr(self, "_body_annotations", None)
        if annotations is None:
            annotations = self._body_annotations = []
        annotations.append((len(self.children), annotating))
        if annotating.__class__.__name__ == "Documentation":
            text = _comment_body_to_text(getattr(annotating, "body", ""))
            if text:
                self.doc = text

    def _load_body_members(self, children):
        """Load body members into ``self.children`` (shared dispatch).

        Extracted from ``load_from_grammar`` so a kind whose loader returns
        early (the keyword-less ``variant X { ... }`` VariantReference, issue
        #32) can still load its body through the same per-class dispatch.
        """
        for child in children:
            # Handle different child types
            if hasattr(child, "definition"):
                # It's a Definition (PartDefinition, ItemDefinition, etc.)
                sc = child
            elif child.__class__.__name__ in (
                "CalculationDefinition",
                "ConstraintDefinition",
                "StateDefinition",
                "ActorMember",
                "StakeholderMember",
                "SubjectMember",
                "BindingConnector",
            ):
                # v0.64.0 (Goal 4): definitions without a .definition
                # wrapper (calc def / constraint def) — dispatch on the
                # class itself rather than falling into the .children
                # branch which turns ``sc`` into a list.
                # v0.93.x: StateDefinition joins them — ``state def M
                # { ... }`` inside a part/item def body was silently
                # dropped (no .definition wrapper, no .children).
                sc = child
            elif child.__class__.__name__ in ("Expose", "ElementFilterMember"):
                # Issues #266/#267: expose/filter members of a view body are
                # payload containers (Expose.children = [MembershipExpose] /
                # [NamespaceExpose], ElementFilterMember.children = []), so the
                # generic .children unwrap turned ``sc`` into a list (or an
                # empty one) and the member never reached its dispatch.
                sc = child
            elif hasattr(child, "children"):
                # It's a StructureUsageElement or similar
                sc = child.children if hasattr(child, "children") else child
            elif hasattr(child, "declaration") or hasattr(child, "usage"):
                # A usage-shaped body member that owns no ``children`` of its
                # own (DefaultReferenceUsage, ReferenceUsage, ConnectionUsage,
                # …) — without this branch the member was ``continue``d away
                # and never reached its dispatch below.
                sc = child
            else:
                continue

            # Process the child
            class_name = (
                sc.__class__.__name__
                if not hasattr(sc, "__class__")
                else sc.__class__.__name__
            )
            if class_name == "ViewRenderingMember":
                # Issue #81: `render rendering name : Type :>> ... { ... }`
                # and `render reference { ... }` inside a view body.  The
                # member re-emits itself from its grammar object (keyword,
                # declared type, redefinition and nested view body intact)
                # and its nested view usages load as model children.
                render_member = RenderMember()
                render_member.load_from_grammar(sc)
                render_member.parent = self
                self.children.append(render_member)
                continue
            if class_name == "Expose":
                # Issue #266: `expose Sensor;` / `expose P::*;` inside a view
                # body reach the model as a ViewExpose child.
                expose = ViewExpose()
                expose.load_from_grammar(sc)
                expose.parent = self
                self.children.append(expose)
                continue
            if class_name == "ElementFilterMember":
                # Issue #267: `filter @f1;` inside a view body reaches the
                # model as a ViewFilter child.
                view_filter = ViewFilter()
                view_filter.load_from_grammar(sc)
                view_filter.parent = self
                self.children.append(view_filter)
                continue
            if class_name in ("Documentation", "CommentSysML"):
                # v0.96.1: ``doc /* ... */`` on a usage/definition body
                # item — capture the comment as ``self.doc``.
                # RC1 (issues #176-#179, #183): record the annotation
                # verbatim, at its source position, so dump() re-emits
                # every entry in place — names, empty bodies and
                # anonymous/named comments included — instead of keeping
                # only the last one as leading ``doc`` text.
                self._record_annotation(sc)
            elif class_name == "MetadataFeature":
                # Issue #24: `@M { w = 1; }` inside a definition/usage body
                # is DefinitionBodyItemContent -> DefinitionElement ->
                # AnnotatingElement -> MetadataFeature; the unwrap reaches
                # the MetadataFeature directly.  Attach it to THIS element
                # (the annotated one), not to the enclosing namespace.
                self._attach_metadata_feature(sc)
            elif class_name == "PartDefinition":
                c = Part(definition=True).load_from_grammar(sc)
                c.parent = self
                self.children.append(c)
            elif class_name == "CalculationDefinition":
                # v0.64.0 (Goal 4): calc defs inside part/item bodies were
                # dropped from the object tree (and thus from dump()); the
                # evaluator needs their result expressions.
                c = Calculation(definition=True).load_from_grammar(sc)
                c.parent = self
                self.children.append(c)
            elif class_name == "StateDefinition":
                # v0.93.x: ``state def M { ... }`` inside a part/item def
                # body was silently dropped (no .definition wrapper, no
                # .children → fell off the dispatch).
                s = State(definition=True).load_from_grammar(sc)
                s.parent = self
                self.children.append(s)
            elif class_name == "ActionDefinition":
                # Issue #128: `action def A;` as a direct member of a
                # part/occurrence body arrives bare (no .definition
                # wrapper, no .children), so it matched no arm.  The
                # grammar kept it but `children` did not, and _ensure_body()
                # rebuilds a nonempty body from children — dropping the
                # definition from `dump()` as well.
                a = Action(definition=True).load_from_grammar(sc)
                a.parent = self
                self.children.append(a)
            elif class_name == "ItemDefinition":
                c = Item(definition=True).load_from_grammar(sc)
                c.parent = self
                self.children.append(c)
            elif class_name == "PortDefinition":
                # Issue #71: a `port def` that is a direct member of an
                # ordinary usage arrives unwrapped (not inside a
                # StructureDefinitionElement), so the port branch below never
                # saw it and the definition — plus everything in its body —
                # vanished from the model and from the body rebuild.
                c = Port(definition=True).load_from_grammar(sc)
                c.parent = self
                self.children.append(c)
            elif class_name == "PartUsage":
                c = Part().load_from_grammar(sc)
                c.parent = self
                self.children.append(c)
            elif class_name == "ItemUsage":
                c = Item().load_from_grammar(sc)
                c.parent = self
                self.children.append(c)
            elif class_name == "PortionUsage":
                # Issue #75: a bare `timeslice p : R;` / `snapshot p : R;`
                # (no explicit `part`/`occurrence` keyword) is a portion of an
                # occurrence, so it must surface as an Occurrence.  Building a
                # Part here made every such member fail the part-definition
                # check with INCOMPATIBLE_PART_DEFINITION whenever its type was
                # an `occurrence def`.  PortionUsage.dump() still prints the
                # timeslice/snapshot keyword from the retained grammar prefix.
                c = Occurrence().load_from_grammar(sc)
                c.parent = self
                self.children.append(c)
            elif class_name == "ActorMember":
                # Issue #105: `actor x : P;` in a case body reached no arm, so
                # a use case / requirement body kept an empty `children` while
                # `dump()` showed the actor.  ActorUsage wraps a plain Usage,
                # so load that and keep the wrapper for the keyword.
                c = Actor().load_from_grammar(sc)
                c.parent = self
                self.children.append(c)
            elif class_name == "SubjectMember":
                # Issue #357: the subject of a use case / case body was parsed
                # and dumped but produced no element, so the case owned no
                # namespace and `x :> case.subject;` reported UNDEFINED_SYMBOL.
                # Mirrors the ActorMember arm below.
                c = Subject().load_from_grammar(sc)
                c.parent = self
                self.children.append(c)
            elif class_name == "StakeholderMember":
                # Issue #118: counterpart of the ActorMember arm above;
                # `stakeholder` only appears in requirement bodies per the
                # SysML v2 grammar, but the shared dispatch is the right home
                # because `_load_body_members` is what requirement bodies use
                # when they arrive through a generic usage path.
                c = Stakeholder().load_from_grammar(sc)
                c.parent = self
                self.children.append(c)
            elif class_name == "EndFeatureUsage":
                # Issue #107 part (a): a plain `end x;` inside a flow or
                # connection body carries no `occurrence` keyword, so it
                # matched no member arm and the end feature vanished from
                # `children` (only `dump()` still showed it, from the retained
                # grammar).  `end occurrence x;` lands in the occurrence arm
                # below; mirror that public shape so both spellings agree.
                c = Occurrence()
                c.grammar = sc
                ident = getattr(
                    getattr(sc, "declaration", None), "identification", None
                )
                name = getattr(ident, "declaredName", None)
                if name:
                    c.name = name
                c.parent = self
                self.children.append(c)
            elif class_name == "AttributeUsage":
                c = Attribute().load_from_grammar(sc)
                c.parent = self
                self.children.append(c)
            elif class_name == "DefaultReferenceUsage":
                # v0.99.4: `:>> feature = value;` members ride
                # DefaultReferenceUsage — dropped from the model (issue
                # #19) whenever they shared a body with siblings.
                c = Reference().load_from_grammar(sc)
                c.member_prefix = getattr(child, "_member_visibility", None)
                c.parent = self
                self.children.append(c)
            elif class_name == "ReferenceUsage":
                # v0.79.1: nested `ref driver : Person;` inside part/item
                # bodies was dropped from the object tree.
                c = Reference().load_from_grammar(sc)
                c.member_prefix = getattr(child, "_member_visibility", None)
                c.parent = self
                self.children.append(c)
            elif class_name == "VariantReference":
                # v0.100.1 (#25): `variant automatic;` — the keyword-less
                # variant member, an unnamed reference to the like-named
                # feature.
                c = Reference().load_from_grammar(sc)
                c.member_prefix = getattr(child, "_member_visibility", None)
                c.parent = self
                self.children.append(c)
            elif class_name == "AttributeDefinition":
                c = Attribute(definition=True).load_from_grammar(sc)
                c.parent = self
                self.children.append(c)
            elif class_name == "Succession":
                # Issue #41: keep `first a then b;` in the element tree, or the
                # body rebuild drops it when the body has other members.
                c = Succession().load_from_grammar(sc)
                c.parent = self
                self.children.append(c)
            elif class_name == "FlowConnectionUsage":
                # Issue #113: an OccurrenceUsageMember payload arrives already
                # unwrapped (its StructureUsageElement is unwrapped above), so
                # the flow branch nested under ``StructureUsageElement`` never
                # ran and both flow kinds were dropped from the tree.
                c = Flow().load_from_grammar(sc)
                c.parent = self
                self.children.append(c)
            elif class_name == "SuccessionFlowConnectionUsage":
                c = Flow().load_from_grammar(sc)
                c.is_succession = True
                c.parent = self
                self.children.append(c)
            elif class_name == "ViewUsage":
                # Issue #188: `view v;` in an action/calc/verification body
                # arrives already unwrapped to a bare ViewUsage
                # (OccurrenceUsageMember -> OccurrenceUsageElement ->
                # StructureUsageElement -> ViewUsage), so the dedicated
                # ViewUsage arm nested under ``StructureUsageElement``
                # (#52) never ran and the member vanished from the tree.
                c = View().load_from_grammar(sc)
                c.parent = self
                self.children.append(c)
            elif class_name == "BindingConnector":
                # Binding connectors are non-occurrence usages. Preserve
                # them in the public model tree so structural renderers can
                # discover their two connected feature paths.
                c = Binding().load_from_grammar(sc)
                c.parent = self
                self.children.append(c)
            elif class_name == "StructureUsageElement":
                if hasattr(sc, "children"):
                    inner = sc.children
                    if inner.__class__.__name__ == "PartUsage":
                        c = Part().load_from_grammar(inner)
                        c.parent = self
                        self.children.append(c)
                    elif inner.__class__.__name__ == "ItemUsage":
                        c = Item().load_from_grammar(inner)
                        c.parent = self
                        self.children.append(c)
                    elif inner.__class__.__name__ == "Message":
                        c = Message().load_from_grammar(inner)
                        c.parent = self
                        self.children.append(c)
                    elif inner.__class__.__name__ == "InteractionUsage":
                        c = Interaction().load_from_grammar(inner)
                        c.parent = self
                        self.children.append(c)
                    elif inner.__class__.__name__ == "PortUsage":
                        c = Port().load_from_grammar(inner)
                        c.parent = self
                        self.children.append(c)
                    elif inner.__class__.__name__ == "ConnectionUsage":
                        c = Connection().load_from_grammar(inner)
                        c.parent = self
                        self.children.append(c)
                    elif inner.__class__.__name__ == "FlowConnectionUsage":
                        c = Flow().load_from_grammar(inner)
                        c.parent = self
                        self.children.append(c)
                    elif inner.__class__.__name__ == "AllocationUsage":
                        # issue #30: through the loader — a bare
                        # ``grammar`` assignment dropped body members
                        a = Allocation().load_from_grammar(inner)
                        a.parent = self
                        self.children.append(a)
                    elif inner.__class__.__name__ == "RenderingUsage":
                        # v0.88.0: nested ``rendering r2 : E;`` inside a
                        # part/item body was dumped (via the grammar
                        # tree) but never surfaced as a public-API
                        # Rendering child.
                        r = Rendering().load_from_grammar(inner)
                        r.parent = self
                        self.children.append(r)
                    elif inner.__class__.__name__ == "PortionUsage":
                        # Issue #75: see the model-level note above; a bare
                        # timeslice/snapshot is an occurrence portion.
                        c = Occurrence().load_from_grammar(inner)
                        c.parent = self
                        self.children.append(c)
                    elif inner.__class__.__name__ == "OccurrenceUsage":
                        # Issue #62: `occurrence x;` nested in a definition or
                        # usage body was dumped through the grammar tree but
                        # never surfaced as a public-API Occurrence child.
                        c = Occurrence().load_from_grammar(inner)
                        c.parent = self
                        self.children.append(c)
                    elif inner.__class__.__name__ == "ViewUsage":
                        # issue #52: a ``view`` usage nested in a part/item
                        # body was dumped but never surfaced as a model
                        # child, so find() and the public API missed it.
                        v = View().load_from_grammar(inner)
                        v.parent = self
                        self.children.append(v)
            elif class_name == "BehaviorUsageElement":
                # Phase 0 of docs/v0.46.0_expression_capture_plan.md:
                # assert / constraint / calc / state / action / requirement /
                # satisfy / allocation usages live inside a BehaviorUsageElement
                # when they appear in a definition body. The previous
                # dispatch dropped the entire BehaviorUsageElement.
                if hasattr(sc, "children"):
                    inner = sc.children
                    inner_name = inner.__class__.__name__
                    c = _load_behavior_child(self, inner, inner_name)
                    if c is not None:
                        c.parent = self
                        self.children.append(c)
            elif class_name == "InterfaceUsage":
                # Same phase 0: interface usages are wrapped as
                # OccurrenceUsageElement -> InterfaceUsage directly (not
                # through StructureUsageElement).
                c = Interface().load_from_grammar(sc)
                c.parent = self
                self.children.append(c)
            elif class_name == "StructureDefinitionElement":
                if hasattr(sc, "children"):
                    inner = sc.children
                    if inner.__class__.__name__ == "PartDefinition":
                        c = Part(definition=True).load_from_grammar(inner)
                        c.parent = self
                        self.children.append(c)
                    elif inner.__class__.__name__ == "ItemDefinition":
                        c = Item(definition=True).load_from_grammar(inner)
                        c.parent = self
                        self.children.append(c)
                    elif inner.__class__.__name__ == "PortDefinition":
                        c = Port(definition=True).load_from_grammar(inner)
                        c.parent = self
                        self.children.append(c)
            elif class_name == "Definition":
                # Unwrap Definition to get the inner type
                if (
                    hasattr(sc, "body")
                    and hasattr(sc.body, "children")
                    and sc.body.children
                ):
                    for body_item in sc.body.children:
                        if hasattr(body_item, "children") and body_item.children:
                            inner = body_item.children[0]
                            if hasattr(inner, "children"):
                                inner = inner.children
                            if inner.__class__.__name__ == "PartDefinition":
                                c = Part(definition=True).load_from_grammar(inner)
                            else:
                                c = Item(definition=True).load_from_grammar(inner)
                            c.parent = self
                            self.children.append(c)

    def _attach_metadata_feature(self, mf, is_prefix=False):
        """Attach a ``MetadataFeature`` as one of this element's annotations.

        Issue #24: `@M { w = 1; }` inside this element's body applies `M` to
        this element, so the application lives on ``self.annotations`` — not
        on the enclosing namespace, and not as a child (it is not a member).

        ``is_prefix`` marks the `#M part def Y;` form: the application is stated
        in the element's *prefix*, so the dump must not also put it in the body
        (issue #42 — it rendered twice).
        """
        md = _metadata_from_feature(mf)
        md.is_prefix = is_prefix
        md.parent = self
        if getattr(self, "annotations", None) is None:
            self.annotations = []
        self.annotations.append(md)
        return md

    def _attach_nested_prefix_metadata(self, grammar):
        """Attach `#M` prefix metadata stored on a nested usage grammar.

        Issue #25: the kind-less prefixed usages (`private ref #M z1;`)
        carry their `#M` features on the ReferenceUsage/VariantReference
        grammar object as ``prefixMetadata`` MetadataFeature list rather
        than on an occurrence prefix.  Attach them like any application.
        """
        for mf in getattr(grammar, "prefixMetadata", None) or []:
            self._attach_metadata_feature(mf, is_prefix=True)

    def _extract_specialization_info(self, grammar):
        """Capture Typings / Subsettings / Redefinitions / References names
        from the grammar's feature specialization so ``_typed_by_name`` and
        friends are populated on every usage kind loaded from grammar
        (v0.57.0 — previously only ``Action`` did this, leaving ``Part``,
        ``Attribute``, ``Item``, ``Port``, etc. without typing information
        on the public-API object even though the grammar object kept it).

        Handles both grammar layouts:
          - usage-style: ``grammar.usage.declaration.declaration.specialization``
            (PartUsage, AttributeUsage, ItemUsage, PortUsage, ...)
          - behavior-style: ``grammar.declaration.declaration.declaration.specialization``
            (ActionUsage, ...)

        Idempotent (v0.87.0): re-running on the same object would append
        duplicate names to ``_specializes_names`` and friends (a
        subsetting-only usage has ``_typed_by_name`` None, so callers
        that guard on that attribute alone would re-extract).
        """
        if getattr(self, "_spec_info_extracted", False):
            return
        self._spec_info_extracted = True
        spec = None
        g = getattr(grammar, "grammar", grammar)
        ud = getattr(g, "usage", None)
        if ud is not None and getattr(ud, "declaration", None) is not None:
            d = ud.declaration
            if not hasattr(d, "declaration"):
                spec = getattr(d, "specialization", None)
            else:
                inner = getattr(d, "declaration", None)
                spec = (
                    getattr(inner, "specialization", None)
                    if inner is not None
                    else None
                )
        else:
            node = getattr(g, "declaration", None)
            for _ in range(4):
                if node is None or hasattr(node, "specialization"):
                    break
                inner = getattr(node, "declaration", None)
                if inner is None:
                    # Issue #60: a performed action wraps its FeatureDeclaration
                    # in a PerformActionUsageDeclaration that has no
                    # ``declaration`` at all; the usage declaration is its only
                    # child, so the fixed drill used to stop one level short and
                    # the element came back untyped.
                    kids = getattr(node, "children", None)
                    if isinstance(kids, (list, tuple)) and len(kids) == 1:
                        inner = kids[0]
                node = inner
            spec = getattr(node, "specialization", None) if node is not None else None
        # v0.88.1: satisfy members use a different layout — the
        # ``satisfy s1 : R`` form is the ors+fsp alternative of
        # SatisfyRequirementUsage (no UsageDeclaration), with the typing
        # sitting directly on ``fsp`` (FeatureSpecializationPart, which
        # exposes the same ``specializations`` list).  Fall back to it
        # when the generic navigation finds nothing.
        if spec is None:
            spec = getattr(g, "fsp", None)
            if spec is None:
                return
        all_typing_names: list[str] = []
        any_conjugated = False
        for fs in getattr(spec, "specializations", None) or []:
            rel = getattr(fs, "relationship", None)
            kind = rel.__class__.__name__ if rel is not None else None
            if kind == "Typings":
                tb = getattr(rel, "typing", None)
                typing_names: list[str] = []
                conjugated = False
                for ft in getattr(tb, "relationships", []) or []:
                    rel2 = getattr(ft, "relationship", None)
                    if (
                        rel2 is not None
                        and rel2.__class__.__name__ == "ConjugatedPortTyping"
                    ):
                        # Issue #72: `port bX : ~BusX` types bX by the
                        # conjugate of BusX. The conjugate is not a declared
                        # name, so record the base name and flag the port.
                        conj_qn = getattr(rel2, "name", None)
                        conj_names = getattr(conj_qn, "names", None)
                        if conj_names:
                            typing_names.append("::".join(conj_names))
                            conjugated = True
                        continue
                    ftype = getattr(rel2, "type", None)
                    qn = getattr(ftype, "type", None)
                    names = getattr(qn, "names", None)
                    if names:
                        typing_names.append("::".join(names))
                        continue
                    elements = getattr(ftype, "elements", None) or []
                    seg_names = []
                    for el in elements:
                        if hasattr(el, "names") and el.names:
                            seg_names.extend(el.names)
                        elif hasattr(el, "feature"):
                            for seg in getattr(el.feature, "children", []) or []:
                                cf = getattr(seg, "chainingFeature", None)
                                if cf is not None and getattr(cf, "names", None):
                                    seg_names.extend(cf.names)
                    if seg_names:
                        typing_names.append(".".join(seg_names))
                if typing_names:
                    all_typing_names.extend(typing_names)
                if conjugated:
                    any_conjugated = True
            elif kind in ("Subsettings", "Redefinitions", "References"):
                target = (
                    self._specializes_names
                    if kind == "Subsettings"
                    else (
                        self._redefined_refs
                        if kind == "Redefinitions"
                        else self._referenced_refs
                    )
                )
                for child in getattr(rel, "children", None) or []:
                    qn = getattr(child, "redefinedFeature", None) or getattr(
                        child, "referencedFeature", None
                    )
                    if qn is not None and getattr(qn, "names", None):
                        target.append("::".join(qn.names))
                        continue
                    elements = getattr(child, "elements", None) or []
                    # Issue #351: a qualified name (`:> Catalog::original`)
                    # and a feature chain (`:> holder.original`) both arrive
                    # here, but only the chain is joined with '.'. Joining
                    # everything with '.' turned `Catalog::original` into
                    # `Catalog.original`, which resolves to nothing and made
                    # the analyzer report the inherited attribute as an
                    # undefined symbol.
                    seg_names = ""
                    for el in elements:
                        if hasattr(el, "names") and el.names:
                            piece = "::".join(el.names)
                            seg_names = f"{seg_names}.{piece}" if seg_names else piece
                        elif hasattr(el, "feature"):
                            for seg in getattr(el.feature, "children", []) or []:
                                cf = getattr(seg, "chainingFeature", None)
                                if cf is not None and getattr(cf, "names", None):
                                    piece = "::".join(cf.names)
                                    seg_names = (
                                        f"{seg_names}.{piece}" if seg_names else piece
                                    )
                    if seg_names:
                        target.append(seg_names)

        if all_typing_names:
            # Issue #70: `view testX : LeftX, RightX` and `part testX :
            # LeftX : RightX` type testX by both definitions. Keep the first
            # as the primary type and the whole list so the analyzer can
            # check every one.
            self._typed_by_name = all_typing_names[0]
            self._typed_by_names = list(all_typing_names)
        if any_conjugated:
            self.conjugated = True

        return self

    def add_directed_feature(self, direction, name=None):
        """Add a directional reference (in/out/inout) as a child.

        Parameters
        ----------
        direction : str
            One of 'in', 'out', or 'inout'.
        name : str
            Name for the reference. Defaults to a UUID.

        Returns
        -------
        Usage
            Self for chaining.
        """
        _touch()  # issue #304: parse tree is stale
        self._set_child(DefaultReference()._set_name(name).set_direction(direction))
        return self

    # def modify_directed_feature(self, direction, name):
    #     child = self._get_child(name)
    #     if child is not None:
    #         pass
    #     else:
    #         raise AttributeError("Invalid Feature Name or Chain")


def _load_behavior_child(parent, inner, inner_name):
    """Construct a public-API element for a usage that lives inside a
    ``BehaviorUsageElement`` when it appears in a definition body.

    Phase 0 of docs/v0.46.0_expression_capture_plan.md: this helper
    closes the gap that caused ``assert constraint``, ``constraint``,
    ``calc``, ``state``, ``action``, ``requirement``, ``satisfy``, and
    ``allocate`` usages to be silently dropped when they appeared inside
    a ``part def``, ``item def``, etc. body.

    Parameters
    ----------
    parent : Usage
        The Part / Item / / etc. that owns the new child (for ``.parent``).
    inner : object
        The inner grammar element (e.g. ``AssertConstraintUsage``,
        ``ConstraintUsage``, ``CalculationUsage`` ...). Used for
        ``.grammar`` so the existing round-trip machinery keeps working.
    inner_name : str
        Class name of ``inner`` — selects which public-API class to
        instantiate.

    Returns
    -------
    Usage or None
        A fresh public-API element (e.g. ``Constraint``, ``Calculation``,
        ``State``, ``Action``, ``Requirement``, ``Allocation``) with
        ``.grammar`` wired up and ``.parent`` set. Returns ``None`` if
        the inner kind is unknown to this helper — the caller treats that
        as a no-op.
    """

    def _name_from_declaration(elem):
        """Extract a human-readable name from an element's declaration,
        mirroring the pattern at definition.py:1269-1290.

        Declaration chains differ per kind — e.g. ``ConstraintUsage``
        nests one level deeper than ``Usage``
        (CalculationUsageDeclaration -> UsageDeclaration ->
        FeatureDeclaration -> Identification) — so walk ``.declaration``
        until an Identification is found.
        """
        # AssertConstraintUsage has a different layout: declaration may
        # be wrapped under .usageDeclaration.
        decl = getattr(elem, "declaration", None)
        if (
            decl is not None
            and callable(getattr(decl, "usageDeclaration", None))
            and decl.usageDeclaration()
        ):
            inner_decl = decl.usageDeclaration()
            if getattr(inner_decl, "identification", None):
                ident = inner_decl.identification
                if hasattr(ident, "declaredName"):
                    return ident.declaredName
                if hasattr(ident, "name"):
                    name_obj = ident.name()
                    if name_obj:
                        if isinstance(name_obj, list):
                            return name_obj[-1].getText()
                        return name_obj.getText()
        node = decl
        depth = 0
        while node is not None and depth < 4:
            ident = getattr(node, "identification", None)
            if ident is not None:
                declared = getattr(ident, "declaredName", None)
                if declared:
                    return declared
            node = getattr(node, "declaration", None)
            depth += 1
        return None

    # Behavior usages created without load_from_grammar still capture their
    # typing from the grammar's feature specialization (v0.57.0).
    if inner_name == "AssertConstraintUsage":
        c = Constraint()
        c.grammar = inner
        c.name = _name_from_declaration(inner)
        c._extract_specialization_info(inner)
        return c
    if inner_name == "ConstraintUsage":
        c = Constraint()
        c.grammar = inner
        c.name = _name_from_declaration(inner)
        c._extract_specialization_info(inner)
        return c
    if inner_name == "CalculationUsage":
        # #188/#190: full load path (same as the StateUsage branch below,
        # v0.88.1) so members of calc-usage bodies — `view v;`,
        # `attribute x;` — inside part/item def bodies are surfaced.
        return Calculation().load_from_grammar(inner)
    if inner_name in ("StateUsage", "StateDefinition"):
        is_def = inner_name == "StateDefinition"
        c = State(definition=is_def)
        # v0.88.1: full load path — the manual grammar assignment
        # skipped the body walk, so nested states/actions inside a
        # state never surfaced in the API tree
        # (``part p { state s1 { action a1 : A; } }``).
        c.load_from_grammar(inner)
        c._extract_specialization_info(inner)
        return c
    if inner_name == "PerformActionUsage":
        # ``perform action m : M { ... }`` inside a part/item def body —
        # previously dropped entirely (mission-sequence showcase lost
        # its Flight.perform). Reuse the Action public class: the
        # PerformActionUsage grammar node carries a
        # PerformActionUsageDeclaration (ors+fsp or UsageDeclaration)
        # and an ActionBody, which Action.load_from_grammar reads
        # (declaration chain walk + body items). Keyword is set so
        # dump() emits ``perform action``.
        c = Action(grammar=inner)
        c.load_from_grammar(inner)
        c._extract_specialization_info(inner)
        # PerformActionUsageDeclaration keeps its parts in .children
        # (UsageDeclaration, or OwnedReferenceSubsetting+fspart) rather
        # than a .declaration attribute, so Action.load_from_grammar's
        # declaration walk finds nothing — extract name + typing here.
        pad = getattr(inner, "declaration", None)
        for ch in getattr(pad, "children", None) or []:
            cn = ch.__class__.__name__
            if cn == "UsageDeclaration":
                fd = getattr(ch, "declaration", None)
                ident = getattr(fd, "identification", None)
                if ident is not None and getattr(ident, "declaredName", None):
                    c.name = ident.declaredName
                spec = getattr(fd, "specialization", None)
                if spec is not None:
                    c._extract_specialization_info(
                        type("_SpecHost", (), {"grammar": None, "fsp": spec})()
                    )
            elif cn == "OwnedReferenceSubsetting":
                # Issue #355: the shorthand ``perform Jobs::inspect;`` has no
                # identification — the referenced action carries both the
                # reference subsetting target and, implicitly, the name.  The
                # name is the last segment of the reference (SysML 2.0
                # §8.3.17.14), so ``station.inspect`` resolves exactly as it
                # does for ``perform action inspect references Jobs::inspect``.
                ref = ch.dump().strip()
                if ref:
                    if not c.name:
                        c.name = _implicit_name_from_reference(ref)
                    if ref not in c._referenced_refs:
                        c._referenced_refs.append(ref)
            elif cn == "FeatureSpecializationPart":
                c._extract_specialization_info(
                    type("_SpecHost", (), {"grammar": None, "fsp": ch})()
                )
        c.keyword = "perform action"
        c.is_definition = False
        return c
    if inner_name == "ExhibitStateUsage":
        # Defensive: the visitor normalizes ``exhibit state`` into a
        # plain StateUsage (exhibit=True), so this branch should not
        # normally fire. Kept so a raw ExhibitStateUsage dict never
        # silently drops again.
        c = State()
        c.load_from_grammar(inner)
        c._extract_specialization_info(inner)
        return c
    if inner_name == "ActionUsage":
        c = Action(grammar=inner).load_from_grammar(inner)
        return c
    if inner_name == "RequirementUsage":
        c = Requirement()
        c.grammar = inner
        c.name = _name_from_declaration(inner)
        c._extract_specialization_info(inner)
        return c
    if inner_name == "SatisfyRequirementUsage":
        # Issue #23: go through load_from_grammar so the satisfy endpoints
        # (ors → requirement, ssm → satisfying) reach the public element;
        # the previous manual construction left requirement/satisfying None.
        c = Requirement().load_from_grammar(inner)
        c.name = _name_from_declaration(inner)
        # v0.88.1: the ors+fsp form (``satisfy s1 : R``) has no
        # UsageDeclaration — the member is anonymous by design (``ors``
        # is the requirement reference, not the member name).
        return c
    if inner_name == "VerificationCaseUsage":
        c = VerificationCase()
        c.grammar = inner
        c.name = _name_from_declaration(inner)
        c._extract_specialization_info(inner)
        return c
    if inner_name == "VerifyRequirementUsage":
        c = Requirement()
        c.grammar = inner
        c.name = _name_from_declaration(inner)
        c._extract_specialization_info(inner)
        return c
    if inner_name == "UseCaseUsage":
        # Issue #129: `include use case u;` inside a part/item/occurrence
        # definition body now reaches the loader (the visitor arm was
        # missing), but this dispatch had no UseCaseUsage branch either, so
        # the member was dropped a second time.  ``include_kind`` is carried
        # on the grammar node so dump() re-emits the `include` spelling.
        c = UseCase()
        c.grammar = inner
        c.name = _name_from_declaration(inner)
        c._extract_specialization_info(inner)
        c.include_kind = getattr(inner, "include", None)
        # Issue #356: ``include Cases::scan;`` is a reference subsetting of
        # the target case, so the inclusion has to carry that reference;
        # otherwise ``scan.specimen`` cannot see the referenced case's subject.
        reference = getattr(inner, "reference", None)
        if reference and reference not in c._referenced_refs:
            c._referenced_refs.append(reference)
        return c
    if inner_name == "AllocationUsage":
        # issue #30: the shared loader flattens the body members
        c = Allocation().load_from_grammar(inner)
        return c
    if inner_name == "ConcernUsage":
        # Issue #167: a ``concern`` member inside a ``part def`` (etc.)
        # definition body parsed fine (BehaviorUsageElement ->
        # ConcernUsage) but never became a public-API child, so it
        # survived only while the body was retained verbatim and was
        # erased as soon as a second body member forced an
        # _ensure_body() rebuild from children.
        c = Concern()
        c.grammar = inner
        c.name = _name_from_declaration(inner)
        c._extract_specialization_info(inner)
        return c
    return None


def _member_payloads(member):
    """Unwrap a (Non)OccurrenceUsageMember into the payload list the shared
    ``_load_body_members`` dispatch expects.

    Both wrappers carry ``children -> *UsageElement -> <usage>``.  Action
    bodies already routed members through this shape, while state/calc/
    verification bodies never unwrapped them, dropping `view`, `attribute`
    and nested-action members from ``children``/``find()`` (issues
    #188/#190).
    """
    elements = getattr(member, "children", None)
    if not isinstance(elements, list):
        elements = [elements] if elements is not None else []
    payload = []
    for element in elements:
        usage = getattr(element, "children", None)
        if usage is not None:
            payload.append(usage)
    return payload


class Attribute(Usage):
    """SysML v2 Attribute usage/definition.

    Represents a property or characteristic of an element with an optional value.

    Usage:
        Attribute()                                  # attribute ;
        Attribute(name='mass')                       # attribute mass;
        Attribute(definition=True, name='MassValue') # attribute def MassValue;
        Attribute(name='radius').set_value(5 * ureg.metre)  # attribute radius = 5 m;
    """

    sysml_type = "attribute"

    def __init__(self, definition=False, name=None):
        Usage.__init__(self)

        if definition:
            self.grammar = AttributeDefinition()
        else:
            self.grammar = AttributeUsage()

        if name is not None:
            self._set_name(name)

    def usage_dump(self, child):
        # Override - base output

        # Add children
        body = []
        for abc in self.children:
            body.append(
                DefinitionBodyItem(
                    abc._get_definition(child="DefinitionBody")
                ).get_definition()
            )
        # Issue #176: interleave the attribute's recorded doc/comment
        # annotations at their source positions so the doc survives the
        # rebuilt body instead of being dropped when the attribute has a
        # child (the base Usage._ensure_body path does not run for
        # Attribute since this override assembles the body itself).
        annotations = getattr(self, "_body_annotations", None) or []
        if annotations:
            body = _merge_annotations(
                body,
                annotations,
                lambda sc: _annotation_body_item(sc, "DefinitionBodyItem"),
            )
        if len(body) > 0:
            self.grammar.usage.completion.body.body = DefinitionBody(
                {"name": "DefinitionBody", "ownedRelatedElement": body}
            )

        # Add packaging
        package = {
            "name": "NonOccurrenceUsageElement",
            "ownedRelatedElement": self.grammar.get_definition(),
        }

        if child == "DefinitionBody":
            package = {
                "name": (
                    "VariantUsageMember"
                    if getattr(self, "is_variant", False)
                    else "NonOccurrenceUsageMember"
                ),
                "prefix": None,
                "ownedRelatedElement": [package],
            }
            package = {"name": "DefinitionBodyItem", "ownedRelationship": [package]}
        else:
            # Add these packets to make this dump without parents
            package = {"name": "UsageElement", "ownedRelatedElement": package}
            package = {
                "name": "PackageMember",
                "ownedRelatedElement": package,
                "prefix": None,
            }
        return package

    def set_value(self, value):
        """Set the value of this attribute with optional unit validation.

        If the attribute is typed by an ISQ type, the unit is validated
        for dimensional conformance. Dimensionless values skip validation.

        Parameters
        ----------
        value : float, int, or pint.Quantity
            The value to set. Non-Quantity values are treated as dimensionless.

        Raises
        ------
        ValueError
            If the attribute is typed and the unit is not conformant to the
            expected ISQ type dimension.

        Examples
        --------
        >>> attr = Attribute(name='mass')
        >>> attr.set_value(5.0 * ureg.kilogram)
        >>> attr.get_value()
        <Quantity(5.0, 'kilogram')>
        """
        _touch()  # issue #304: parse tree is stale
        if not isinstance(value, pint.Quantity):
            value = value * ureg.dimensionless
        if isinstance(value, pint.Quantity):
            # Validate unit conformance to ISQ type if attribute is typed
            if self.typedby is not None and not value.units.dimensionless:
                type_name = getattr(self.typedby, "name", None)
                if type_name is not None:
                    # Convert type name to ISQ value type format (e.g., 'mass' -> 'MassValue')
                    isq_type = type_name.capitalize() + "Value"
                    is_conformant, message = validate_unit_conformance(isq_type, value)
                    if not is_conformant:
                        raise ValueError(message)

            # Only add units if not dimensionless
            if not value.units.dimensionless:
                package_units = {
                    "name": "QualifiedName",
                    "names": [str(value.units)],
                }
                package_units = {
                    "name": "FeatureReferenceMember",
                    "memberElement": package_units,
                }
                package_units = {
                    "name": "FeatureReferenceExpression",
                    "ownedRelationship": [package_units],
                }
                package_units = {
                    "name": "BaseExpression",
                    "ownedRelationship": package_units,
                }
                package_units = {
                    "name": "PrimaryExpression",
                    "operand": [],
                    "base": package_units,
                    "operator": [],
                    "ownedRelationship1": [],
                    "ownedRelationship2": [],
                }
                package_units = {
                    "name": "ExtentExpression",
                    "operator": "",
                    "ownedRelationship": [],
                    "primary": package_units,
                }
                package_units = {
                    "name": "UnaryExpression",
                    "operand": [],
                    "operator": None,
                    "extent": package_units,
                }
                package_units = {
                    "name": "ExponentiationExpression",
                    "operand": [],
                    "operator": [],
                    "unary": package_units,
                }
                package_units = {
                    "name": "MultiplicativeExpression",
                    "operation": [],
                    "exponential": package_units,
                }
                package_units = {
                    "name": "AdditiveExpression",
                    "operation": [],
                    "multiplicitive": package_units,
                }
                package_units = {
                    "name": "RangeExpression",
                    "operand": None,
                    "additive": package_units,
                }
                package_units = {
                    "name": "RelationalExpression",
                    "operation": [],
                    "range": package_units,
                }
                package_units = {
                    "name": "ClassificationExpression",
                    "operand": [],
                    "operator": None,
                    "ownedRelationship": [],
                    "relational": package_units,
                }
                package_units = {
                    "name": "EqualityExpression",
                    "operation": [],
                    "classification": package_units,
                }
                package_units = {
                    "name": "AndExpression",
                    "operation": [],
                    "equality": package_units,
                }
                package_units = {
                    "name": "XorExpression",
                    "operand": [],
                    "operator": [],
                    "and": package_units,
                }
                package_units = {
                    "name": "OrExpression",
                    "xor": package_units,
                    "operand": [],
                    "operator": [],
                }
                package_units = {
                    "name": "ImpliesExpression",
                    "operand": [],
                    "operator": [],
                    "or": package_units,
                }
                package_units = {
                    "name": "NullCoalescingExpression",
                    "implies": package_units,
                    "operator": [],
                    "operand": [],
                }
                package_units = {
                    "name": "ConditionalExpression",
                    "operator": None,
                    "operand": [package_units],
                }
                package_units = {"name": "OwnedExpression", "expression": package_units}
                package_units = {
                    "name": "SequenceExpression",
                    "operation": [],
                    "ownedRelationship": package_units,
                }
                package_units = [package_units]
                operator = ["["]
            else:
                package_units = []
                operator = []

            package = {
                "name": "BaseExpression",
                "ownedRelationship": {
                    "name": "LiteralInteger",
                    "value": str(value.magnitude),
                },
            }
            package = {
                "name": "PrimaryExpression",
                "operand": package_units,
                "base": package,
                "operator": operator,
                "ownedRelationship1": [],
                "ownedRelationship2": [],
            }
            package = {
                "name": "ExtentExpression",
                "operator": "",
                "ownedRelationship": [],
                "primary": package,
            }
            package = {
                "name": "UnaryExpression",
                "operand": [],
                "operator": None,
                "extent": package,
            }
            package = {
                "name": "ExponentiationExpression",
                "operand": [],
                "operator": [],
                "unary": package,
            }
            package = {
                "name": "MultiplicativeExpression",
                "operation": [],
                "exponential": package,
            }
            package = {
                "name": "AdditiveExpression",
                "operation": [],
                "multiplicitive": package,
            }
            package = {
                "name": "RangeExpression",
                "operand": None,
                "additive": package,
            }
            package = {
                "name": "RelationalExpression",
                "operation": [],
                "range": package,
            }
            package = {
                "name": "ClassificationExpression",
                "operand": [],
                "operator": None,
                "ownedRelationship": [],
                "relational": package,
            }
            package = {
                "name": "EqualityExpression",
                "operation": [],
                "classification": package,
            }
            package = {
                "name": "AndExpression",
                "operation": [],
                "equality": package,
            }
            package = {
                "name": "XorExpression",
                "operand": [],
                "operator": [],
                "and": package,
            }
            package = {
                "name": "OrExpression",
                "xor": package,
                "operand": [],
                "operator": [],
            }
            package = {
                "name": "ImpliesExpression",
                "operand": [],
                "operator": [],
                "or": package,
            }
            package = {
                "name": "NullCoalescingExpression",
                "implies": package,
                "operator": [],
                "operand": [],
            }
            package = {
                "name": "ConditionalExpression",
                "operator": None,
                "operand": [package],
            }
            package = {"name": "OwnedExpression", "expression": package}
            package = {
                "name": "FeatureValue",
                "isDefault": False,
                "isEqual": False,
                "isInitial": False,
                "ownedRelatedElement": package,
            }
            package = {"name": "ValuePart", "ownedRelationship": [package]}
            self.grammar.usage.completion.valuepart = ValuePart(package)
            # value.unit

        return self

    def get_value(self):
        """Get the current value of this attribute as a pint.Quantity.

        Returns
        -------
        pint.Quantity
            The attribute's value with units. Returns dimensionless if no
            value has been set.
        """
        valuepart = self.grammar.usage.completion.valuepart
        if valuepart is None:
            raise AttributeError("No valuepart found in grammar")

        feature_value = valuepart.relationships[0]
        primary = feature_value.element.expression.operands[
            0
        ].implies.orexpression.xor.andexpression.equality.classification.relational.range.additive.left_hand.exponential.unary.extent.primary

        base = primary.base.relationship
        base_name = base.__class__.__name__

        has_unit = (
            hasattr(primary, "operand") and primary.operand and len(primary.operand) > 0
        )

        if has_unit:
            unit = primary.operand[0]
            unit_name = None
            if hasattr(unit, "relationship"):
                unit_expr = unit.relationship.expression
                if hasattr(unit_expr, "operands") and unit_expr.operands:
                    primary2 = unit_expr.operands[0]
                    if hasattr(primary2, "implies"):
                        primary2 = (
                            primary2.implies.orexpression.xor.andexpression.equality.classification.relational.range.additive.left_hand.exponential.unary.extent.primary
                        )
                    if hasattr(primary2, "base"):
                        unit_rel = primary2.base.relationship
                        if hasattr(unit_rel, "children") and unit_rel.children:
                            unit_name = unit_rel.children[0].memberElement.dump()
                        elif hasattr(unit_rel, "dump"):
                            unit_name = unit_rel.dump()
            if unit_name:
                if base_name == "LiteralInteger":
                    return int(base.dump()) * ureg(unit_name)
                elif base_name == "LiteralReal":
                    return float(base.dump()) * ureg(unit_name)

        base_dump = base.dump()

        if base_name == "LiteralString":
            return base_dump.strip('"')
        elif base_name == "LiteralInteger":
            return int(base_dump)
        elif base_name == "LiteralReal":
            return float(base_dump)
        elif base_name == "LiteralBoolean":
            # Issue #187: booleans used to come back as 'true'/'false'
            # strings; type them as Python bools.
            return base_dump == "true"
        elif base_name in ("LiteralTrue", "LiteralFalse"):
            return base_name == "LiteralTrue"
        elif base_name == "LiteralNull":
            return None
        elif base_name == "FeatureReferenceExpression":
            # Issue #187: a reference (`attribute :>> x = otherAttribute`)
            # used to return the referenced *name*; when the reference
            # resolves to exactly one attribute in the model, return that
            # attribute's value instead.  Unresolvable or ambiguous
            # references keep the historical behavior (the name text).
            resolved = self._resolve_reference_value(base_dump, _seen=None)
            return resolved if resolved is not _UNRESOLVED else base_dump
        else:
            return base_dump

    def _resolve_reference_value(self, ref_text, _seen):
        """Resolve a feature-reference default to its value, or _UNRESOLVED.

        Uses the same lazy, unambiguous-only name resolution as the
        ``*_elements`` endpoint properties (issue #23): a reference that
        matches zero or several elements — or a circular reference — stays
        unresolved, and the caller falls back to the name-as-written.
        Guards against reference cycles via *_seen*.
        """
        if not ref_text or not isinstance(ref_text, str):
            return _UNRESOLVED
        if _seen is None:
            _seen = set()
        if ref_text in _seen:
            return _UNRESOLVED
        _seen = _seen | {ref_text}
        try:
            matches = [
                el
                for el in _resolve_names_to_elements(self, [ref_text])
                if el is not self
            ]
        except Exception:
            return _UNRESOLVED
        if len(matches) != 1:
            return _UNRESOLVED
        target = matches[0]
        if target.__class__.__name__ != "Attribute":
            return _UNRESOLVED
        try:
            # Re-run the literal/reference extraction on the target,
            # carrying the cycle guard for chained references.
            valuepart = target.grammar.usage.completion.valuepart
            if valuepart is None:
                return _UNRESOLVED
            feature_value = valuepart.relationships[0]
            primary = feature_value.element.expression.operands[
                0
            ].implies.orexpression.xor.andexpression.equality.classification.relational.range.additive.left_hand.exponential.unary.extent.primary
            base = primary.base.relationship
            base_name2 = base.__class__.__name__
            base_dump2 = base.dump()
            if base_name2 == "FeatureReferenceExpression":
                return self._resolve_reference_value(base_dump2, _seen)
            return target.get_value()
        except (AttributeError, IndexError, TypeError, ValueError):
            return _UNRESOLVED


class Part(Usage):
    """SysML v2 Part usage/definition.

    Represents a physical or conceptual component within a system structure.

    Usage:
        Part()                                 # part ;
        Part(name='engine')                    # part engine;
        Part(definition=True, name='Engine')   # part def Engine;
        Part(name='wheel', shortname='w')      # part w : Wheel;
    """

    sysml_type = "part"

    def __init__(self, definition=False, name=None, shortname=None):
        """Initialize a Part usage or definition.

        Parameters
        ----------
        definition : bool
            If True, creates a PartDefinition. Otherwise creates PartUsage.
        name : str, optional
            Element name.
        shortname : str, optional
            Abbreviated name (rendered as `<shortname>`).
        """
        Usage.__init__(self)
        if definition:
            self.grammar = PartDefinition()
        else:
            self.grammar = PartUsage()

        if name is not None:
            self._set_name(name)
        if shortname is not None:
            self._set_name(shortname, short=True)


class Occurrence(Usage):
    """SysML v2 Occurrence usage/definition.

    Base kind for anything with a lifetime: ``occurrence def Event;`` and
    ``occurrence sample;``. Issue #62: both forms used to vanish from the
    model because neither the visitor nor the grammar had an
    OccurrenceDefinition/OccurrenceUsage class.
    """

    sysml_type = "occurrence"

    def __init__(self, definition=False, name=None, shortname=None):
        Usage.__init__(self)
        if definition:
            self.grammar = OccurrenceDefinition()
        else:
            self.grammar = OccurrenceUsage()
        if name is not None:
            self._set_name(name)
        if shortname is not None:
            self._set_name(shortname, short=True)


class Interaction(Usage):
    """SysML v2 Interaction usage/definition.

    Represents a scenario of parts exchanging messages and flows
    (the KerML Interaction type). The children carry the interaction's
    parts and messages.
    """

    sysml_type = "interaction"

    def __init__(self, definition=False, name=None, shortname=None):
        Usage.__init__(self)
        if definition:
            self.grammar = InteractionDefinition()
        else:
            self.grammar = InteractionUsage()
        if name is not None:
            self._set_name(name)
        if shortname is not None:
            self._set_name(shortname, short=True)


class Binding:
    """SysML binding connector usage (``bind feature = feature``)."""

    sysml_type = "binding"

    def __init__(self, name=None):
        self.grammar = None
        self.name = name  # anonymous members keep name=None (issue #27)
        self.children = []
        self.parent = None

    def load_from_grammar(self, grammar):
        self.grammar = grammar
        declaration = getattr(grammar, "declaration", None)
        declared = getattr(declaration, "declaration", None)
        ident = getattr(declared, "identification", None)
        if ident is not None and getattr(ident, "declaredName", None):
            self.name = ident.declaredName
        return self

    def _get_definition(self, child=None):
        """Serialize the binding back into a definition-body member."""
        if child == "PackageBody":
            # OVERLAY (#347): a package member needs the PackageMember shape
            # (_ensure_body -> _package_member_def expects it).
            return {
                "name": "PackageMember",
                "prefix": None,
                "ownedRelatedElement": {
                    "name": "UsageElement",
                    "ownedRelatedElement": {
                        "name": "NonOccurrenceUsageElement",
                        "ownedRelatedElement": self.grammar.get_definition(),
                    },
                },
            }
        return {
            "name": "DefinitionBodyItem",
            "ownedRelationship": [
                {
                    "name": (
                        "VariantUsageMember"
                        if getattr(self, "is_variant", False)
                        else "NonOccurrenceUsageMember"
                    ),
                    "prefix": None,
                    "ownedRelatedElement": [
                        {
                            "name": "NonOccurrenceUsageElement",
                            "ownedRelatedElement": self.grammar.get_definition(),
                        }
                    ],
                }
            ],
        }


class Succession:
    """SysML succession connector (``first a then b;`` / ``succession …``).

    Issue #41: a succession in a body with other members was dropped — the
    loader built no child for it, and ``_ensure_body`` rebuilds a parsed body
    from ``self.children``, so the member vanished from the dump.  ``Binding``
    is modelled the same way (a non-occurrence usage kept in the element tree so
    structural renderers can see the connection).
    """

    sysml_type = "succession"

    def __init__(self, name=None):
        self.grammar = None
        self.name = name  # anonymous members keep name=None (issue #27)
        self.children = []
        self.parent = None
        self.ends = []

    def load_from_grammar(self, grammar):
        self.grammar = grammar
        declaration = getattr(grammar, "declaration", None)
        declared = getattr(declaration, "declaration", None)
        ident = getattr(declared, "identification", None)
        if ident is not None and getattr(ident, "declaredName", None):
            self.name = ident.declaredName
        ends = []
        for member in getattr(grammar, "children", None) or []:
            text = member.dump() if hasattr(member, "dump") else str(member)
            text = text.strip().rstrip(";").strip()
            if text:
                ends.append(text)
        self.ends = ends
        return self

    @property
    def source(self):
        return self.ends[0] if len(self.ends) > 0 else None

    @property
    def target(self):
        return self.ends[1] if len(self.ends) > 1 else None

    def _get_definition(self, child=None):
        """Serialize the succession back into a definition-body member."""
        if child == "PackageBody":
            # OVERLAY (#348): same PackageMember shape as Binding.
            return {
                "name": "PackageMember",
                "prefix": None,
                "ownedRelatedElement": {
                    "name": "UsageElement",
                    "ownedRelatedElement": {
                        "name": "NonOccurrenceUsageElement",
                        "ownedRelatedElement": self.grammar.get_definition(),
                    },
                },
            }
        return {
            "name": "DefinitionBodyItem",
            "ownedRelationship": [
                {
                    "name": "NonOccurrenceUsageMember",
                    "prefix": None,
                    "ownedRelatedElement": [
                        {
                            "name": "NonOccurrenceUsageElement",
                            "ownedRelatedElement": self.grammar.get_definition(),
                        }
                    ],
                }
            ],
        }


class Item(Usage):
    """SysML v2 Item usage/definition.

    Represents a discrete entity that can flow through connectors or be
    contained within parts.

    Usage:
        Item()                                # item ;
        Item(name='fuel')                     # item fuel;
        Item(definition=True, name='Fuel')    # item def Fuel;
    """

    sysml_type = "item"

    def __init__(self, definition=False, name=None, shortname=None):
        """Initialize an Item usage or definition.

        Parameters
        ----------
        definition : bool
            If True, creates an ItemDefinition. Otherwise creates ItemUsage.
        name : str, optional
            Element name.
        shortname : str, optional
            Abbreviated name.
        """
        Usage.__init__(self)
        if definition:
            self.grammar = ItemDefinition()
        else:
            self.grammar = ItemUsage()

        if name is not None:
            self._set_name(name)
        if shortname is not None:
            self._set_name(shortname, short=True)


class Port(Usage):
    """SysML v2 Port usage/definition.

    Represents an interaction point through which a part exchanges flows,
    signals, or other interactions with its environment.

    Usage:
        Port()                                  # port ;
        Port(name='input')                      # port input;
        Port(definition=True, name='PowerPort') # port def PowerPort;
        Port(name='ctrl', conjugated=True)      # port ~ctrl;  (conjugated)
    """

    sysml_type = "port"

    def __init__(self, definition=False, name=None, shortname=None, conjugated=False):
        """Initialize a Port usage or definition.

        Parameters
        ----------
        definition : bool
            If True, creates a PortDefinition. Otherwise creates PortUsage.
        name : str, optional
            Element name.
        shortname : str, optional
            Abbreviated name.
        conjugated : bool
            If True, marks the port as conjugated (reversed direction).
        """
        Usage.__init__(self)
        if definition:
            self.grammar = PortDefinition()
        else:
            self.grammar = PortUsage()

        self.is_definition = definition
        self.conjugated = conjugated
        self.port_attributes = []  # list of (name, type_name)
        self.port_in_items = []  # list of (name, type_name)
        self.port_out_items = []  # list of (name, type_name)
        self.port_inout_items = []  # list of (name, type_name)

        if name is not None:
            self._set_name(name)
        if shortname is not None:
            self._set_name(shortname, short=True)

    def add_attribute(self, name, type_name=None):
        """Add an attribute to the port definition.

        Args:
            name: Attribute name
            type_name: Optional type
        """
        _touch()  # issue #304: parse tree is stale
        self.port_attributes.append((name, type_name))
        return self

    def add_in_item(self, name, type_name=None):
        """Add an input item to the port definition.

        Args:
            name: Item name
            type_name: Optional type
        """
        _touch()  # issue #304: parse tree is stale
        self.port_in_items.append((name, type_name))
        return self

    def add_out_item(self, name, type_name=None):
        """Add an output item to the port definition.

        Args:
            name: Item name
            type_name: Optional type
        """
        _touch()  # issue #304: parse tree is stale
        self.port_out_items.append((name, type_name))
        return self

    def add_inout_item(self, name, type_name=None):
        """Add an inout item to the port definition.

        Args:
            name: Item name
            type_name: Optional type
        """
        _touch()  # issue #304: parse tree is stale
        self.port_inout_items.append((name, type_name))
        return self

    def dump(self, child=None):
        # Check if we have enhanced features
        has_port_features = (
            self.port_attributes
            or self.port_in_items
            or self.port_out_items
            or self.port_inout_items
        )

        if not has_port_features:
            # Use standard grammar dump for basic ports
            return classtree(self._get_definition(child)).dump()

        # Enhanced dump with in/out items
        keyword = "port def" if self.is_definition else "port"
        name_str = getattr(self, "name", "") or ""

        body_items = []
        for attr_name, attr_type in self.port_attributes:
            if attr_type:
                body_items.append(f"attribute {attr_name} : {attr_type}")
            else:
                body_items.append(f"attribute {attr_name}")

        for item_name, item_type in self.port_out_items:
            if item_type:
                body_items.append(f"out item {item_name} : {item_type}")
            else:
                body_items.append(f"out item {item_name}")

        for item_name, item_type in self.port_in_items:
            if item_type:
                body_items.append(f"in item {item_name} : {item_type}")
            else:
                body_items.append(f"in item {item_name}")

        for item_name, item_type in self.port_inout_items:
            if item_type:
                body_items.append(f"inout item {item_name} : {item_type}")
            else:
                body_items.append(f"inout item {item_name}")

        return f"{keyword} {name_str} {{\n   " + ";\n   ".join(body_items) + ";\n}"


class Interface(Usage):
    """SysML v2 Interface usage/definition.

    Represents a set of interaction points (ends) and the connections
    between them, defining how parts interact.

    Usage:
        Interface()                                    # interface ;
        Interface(name='PowerInterface')               # interface PowerInterface;
        Interface(definition=True, name='DataLink')    # interface def DataLink;
    """

    sysml_type = "interface"

    def __init__(self, definition=False, name=None, shortname=None):
        """Initialize an Interface usage or definition.

        Parameters
        ----------
        definition : bool
            If True, creates an interface definition. Otherwise creates usage.
        name : str, optional
            Element name.
        shortname : str, optional
            Abbreviated name.
        """
        # Base-Usage state — see Requirement.__init__ (v0.82.0).
        Usage.__init__(self)
        self.is_definition = definition
        # v0.101.0 (issue #27): anonymous members keep name=None
        self.name = name
        self.children = []
        self.typedby = None
        self.parent = None
        self.grammar = None
        self.iface_shortname = shortname
        self.ends = []  # list of (name, type_name, multiplicity)
        self.iface_connections = []  # list of (from_path, to_path)
        # Issue #64/#65: the CONNECT form (``interface a.x to b.y``) keeps its
        # ends in the interface part, not in the body.  They are mirrored into
        # ``self.ends`` on load and remembered here so dump() can re-emit the
        # declaration form instead of a bare ``interface ;``.
        self._declaration_ends = []
        self._declaration_form = None

        if definition:
            self.keyword = "interface def"
        else:
            self.keyword = "interface"

    def add_end(self, name, type_name=None, multiplicity=None):
        """Add an end to the interface definition.

        Args:
            name: End name
            type_name: Optional type (e.g., 'FuelOutPort')
            multiplicity: Optional multiplicity (e.g., '1', '1..*')
        """
        _touch()  # issue #304: parse tree is stale
        self.ends.append((name, type_name, multiplicity))
        return self

    def add_connection(self, from_path, to_path):
        """Add a connection between ends.

        Args:
            from_path: Source path (e.g., 'suppliedBy.hot')
            to_path: Target path (e.g., 'deliveredTo.hot')
        """
        _touch()  # issue #304: parse tree is stale
        self.iface_connections.append((from_path, to_path))
        return self

    def _set_typed_by(self, typed):
        """Set typing (`:`) for interface usage."""
        self._typed_by_name = typed.name if hasattr(typed, "name") else str(typed)
        return self

    set_typed_by = _set_typed_by

    def _set_specializes(self, *parents):
        """Set specialization (`:>`) for interface definitions."""
        self._specializes_names = [
            p.name if hasattr(p, "name") else str(p) for p in parents
        ]
        return self

    set_specializes = _set_specializes

    def _empty_grammar(self):
        """A body-less grammar object for a programmatically built interface.

        ``Interface.__init__`` leaves ``grammar = None``; ``Model.dump()``
        goes through ``Usage._get_definition``, which needs a grammar object
        to hold the rebuilt body — so a programmatic interface raised
        ``AttributeError: 'NoneType' object has no attribute
        'get_definition'`` on dump (pre-existing, fixed with issue #29).
        """
        ident = {
            "name": "Identification",
            "declaredShortName": self.iface_shortname,
            "declaredName": self.name,
        }
        if self.is_definition:
            return InterfaceDefinition(
                {
                    "name": "InterfaceDefinition",
                    "prefix": None,
                    "definition": {
                        "name": "Definition",
                        "declaration": {
                            "name": "DefinitionDeclaration",
                            "identification": ident,
                            "subclassificationpart": None,
                        },
                        "body": {"name": "DefinitionBody", "ownedRelatedElement": []},
                    },
                }
            )
        return InterfaceUsage(
            {
                "name": "InterfaceUsage",
                "prefix": None,
                "declaration": {
                    "name": "InterfaceUsageDeclaration",
                    "declaration": {
                        "name": "UsageDeclaration",
                        "declaration": {
                            "name": "FeatureDeclaration",
                            "identification": ident,
                            "specialization": None,
                        },
                    },
                    "part1": None,
                    "part2": None,
                },
                "body": {"name": "InterfaceBody", "item": []},
            }
        )

    def _get_definition(self, child=None):
        """Serialize for the model tree, synthesizing grammar if needed."""
        if self.grammar is None:
            self.grammar = self._empty_grammar()
        return super()._get_definition(child)

    def dump(self):
        name_str = getattr(self, "name", "") or ""
        keyword = getattr(self, "keyword", "interface")

        # Build type/specialization suffix
        suffix_parts = []
        if getattr(self, "_typed_by_name", None):
            suffix_parts.append(f" : {self._typed_by_name}")
        if getattr(self, "_specializes_names", None):
            suffix_parts.append(" :> " + ", ".join(self._specializes_names))
        if getattr(self, "_redefined_refs", None):
            suffix_parts.append(" :>> " + ", ".join(self._redefined_refs))
        if getattr(self, "_referenced_refs", None):
            suffix_parts.append(" ::> " + ", ".join(self._referenced_refs))
        type_suffix = "".join(suffix_parts)

        body_items = []

        if getattr(self, "doc", None):
            if "\n" in self.doc:
                lines = self.doc.split("\n")
                doc_block = ["doc /*"] + [f" * {l}" for l in lines] + [" */"]
                body_items.append("\n".join(doc_block))
            else:
                body_items.append(f"doc /* {self.doc} */")

        # Issue #65: keep the ``::>`` target of each body end with its end.
        end_targets = {}
        for conn in getattr(self, "iface_connections", None) or []:
            if isinstance(conn, tuple) and len(conn) == 2 and conn[1]:
                end_targets.setdefault(conn[0], conn[1])

        # Issue #65: the CONNECT form keeps its ends in the declaration rather
        # than the body; those are mirrored into self.ends for the analyzer, so
        # skip them here and re-emit the declaration form instead of writing
        # every end twice.  The n-ary form is parenthesized and comma separated
        # (SysML 2.0 8.2.2.14.2).
        decl_ends = list(getattr(self, "_declaration_ends", None) or [])
        decl_text = ""
        if decl_ends:
            if (
                len(decl_ends) > 2
                or getattr(self, "_declaration_form", None) == "NaryInterfacePart"
            ):
                decl_text = "connect (" + ", ".join(decl_ends) + ")"
            elif len(decl_ends) == 2:
                decl_text = "connect " + " to ".join(decl_ends)
            else:
                decl_text = decl_ends[0]

        # The mirrored ends are appended last, one per declaration end, so
        # skip that many trailing entries (names repeat in the n-ary form, so
        # a name set would skip the wrong ones).
        skip_from = len(self.ends) - len(decl_ends) if decl_ends else len(self.ends)

        for pos, end in enumerate(self.ends):
            if pos >= skip_from:
                continue
            end_name, end_type, end_mult = end[0], end[1], end[2]
            mult_str = f"[{end_mult}]" if end_mult else ""
            target = end_targets.get(end_name)
            if target:
                body_items.append(f"end {end_name} ::> {target};")
            elif end_type:
                body_items.append(f"end {end_name} : {end_type}{mult_str};")
            else:
                body_items.append(f"end {end_name}{mult_str};")

        header = keyword
        if name_str:
            header += " " + name_str
        header += type_suffix
        if decl_text:
            header += " " + decl_text

        if body_items:
            body = " {\n   " + "\n   ".join(body_items) + "\n}"
            return f"{header}{body}"
        else:
            return f"{header};"

    def load_from_grammar(self, grammar):
        """Load interface from a parsed grammar object.

        Parameters
        ----------
        grammar : InterfaceUsage or InterfaceDefinition
            Parsed grammar object.

        Returns
        -------
        Interface
            Self for chaining.
        """
        self.grammar = grammar

        class_name = grammar.__class__.__name__
        if class_name == "InterfaceDefinition":
            self.is_definition = True
            self.keyword = "interface def"
            if hasattr(grammar, "declaration") and grammar.declaration:
                if (
                    hasattr(grammar.declaration, "identification")
                    and grammar.declaration.identification
                ):
                    self.name = grammar.declaration.identification.declaredName
        else:
            # InterfaceUsage
            self.is_definition = False
            self.keyword = "interface"
            if hasattr(grammar, "declaration") and grammar.declaration:
                decl = grammar.declaration
                if hasattr(decl, "declaration") and decl.declaration:
                    inner_decl = decl.declaration
                    if hasattr(inner_decl, "declaration") and inner_decl.declaration:
                        feat_decl = inner_decl.declaration
                        if (
                            hasattr(feat_decl, "identification")
                            and feat_decl.identification
                        ):
                            self.name = feat_decl.identification.declaredName

        # v0.96.1: parse the interface body's ends —
        #   InterfaceUsage.body (InterfaceBody)
        #     -> items [InterfaceBodyItem]
        #       -> children [InterfaceOccurrenceUsageMember]
        #         -> elements [InterfaceOccurrenceUsageElement]
        #           -> element [DefaultInterfaceEnd]
        #             -> usage (name; ::> target as a feature chain)
        # previously the ends stayed in the grammar only and
        # ``self.ends`` was always empty.
        body = getattr(grammar, "body", None)
        for body_item in getattr(body, "items", None) or []:
            # v0.96.1: doc comments on the interface body —
            #   DefinitionMember -> DefinitionElement -> AnnotatingElement
            #     -> Documentation / CommentSysML (single object in
            #        .children)
            for member in getattr(body_item, "children", None) or []:
                if member.__class__.__name__ == "DefinitionMember":
                    for element in getattr(member, "children", None) or []:
                        for annotating in getattr(element, "children", None) or []:
                            if annotating.__class__.__name__ != "AnnotatingElement":
                                continue
                            doc_obj = getattr(annotating, "children", None)
                            if doc_obj is not None and doc_obj.__class__.__name__ in (
                                "Documentation",
                                "CommentSysML",
                            ):
                                text = _comment_body_to_text(
                                    getattr(doc_obj, "body", "")
                                )
                                if text:
                                    self.doc = text
                    continue
                for element in getattr(member, "elements", None) or []:
                    de = getattr(element, "element", None)
                    if de is None or de.__class__.__name__ != "DefaultInterfaceEnd":
                        continue
                    usage_g = getattr(de, "usage", None)
                    if usage_g is None:
                        continue
                    end_name = None
                    decl = getattr(usage_g, "declaration", None)
                    fd = getattr(decl, "declaration", None)
                    ident = getattr(fd, "identification", None)
                    if ident is not None:
                        end_name = getattr(ident, "declaredName", None)
                    # Issue #29: the end's declared typing (`: PD`) and
                    # multiplicity (`[1..*] ordered`) were never read, so the
                    # dump degraded to `end e1;`.  Typings/TypedBy dump as
                    # ``: PD``; the multiplicity part as ``[1..*] ordered``.
                    type_name = None
                    end_mult = None
                    is_ordered = False
                    is_nonunique = False
                    spec_part = getattr(fd, "specialization", None)
                    if spec_part is not None:
                        mp = getattr(spec_part, "multiplicity", None)
                        if mp is not None:
                            try:
                                end_mult = mp.dump().strip()
                            except Exception:
                                end_mult = None
                            is_ordered = bool(getattr(mp, "isOrdered", False))
                            is_nonunique = bool(getattr(mp, "isNonunique", False))
                        for fs in getattr(spec_part, "specializations", None) or []:
                            fs_rel = getattr(fs, "relationship", None)
                            if fs_rel is None or type(fs_rel).__name__ != "Typings":
                                continue
                            try:
                                typed_text = fs_rel.dump().strip()
                            except Exception:
                                continue
                            if typed_text.startswith(":"):
                                type_name = typed_text[1:].strip() or None
                    # ::> target: FeatureSpecializationPart ->
                    # specializations -> relationship children ->
                    # OwnedReferenceSubsetting (+ OwnedFeatureChain)
                    target = None
                    for fs in getattr(spec_part, "specializations", None) or []:
                        rel = getattr(fs, "relationship", None)
                        for child in getattr(rel, "children", None) or []:
                            qn = getattr(child, "referencedFeature", None) or getattr(
                                child, "redefinedFeature", None
                            )
                            segments = []
                            if qn is not None and getattr(qn, "names", None):
                                segments.extend(qn.names)
                            for el2 in getattr(child, "elements", None) or []:
                                feat = getattr(el2, "feature", None)
                                for seg2 in getattr(feat, "children", None) or []:
                                    cf = getattr(seg2, "chainingFeature", None)
                                    if cf is not None and getattr(cf, "names", None):
                                        segments.extend(cf.names)
                            if segments:
                                target = ".".join(segments)
                    if end_name is not None:
                        self.add_end(end_name, type_name, end_mult)
                        end = InterfaceEnd(
                            end_name,
                            type_name,
                            end_mult,
                            target,
                            is_ordered,
                            is_nonunique,
                        )
                        end.parent = self
                        self.children.append(end)
                    if target:
                        self.iface_connections.append((end_name, target))

        # Issue #64: the CONNECT form keeps its ends in the interface part
        # (InterfacePart -> BinaryInterfacePart / NaryInterfacePart ->
        # InterfaceEndMember -> InterfaceEnd) and has no interface body, so
        # ``self.ends`` stayed empty and RELATED_ELEMENTS rejected a perfectly
        # well formed interface.  Issue #65: dump() rebuilt the statement from
        # ``self.ends`` alone, so those ends and the body ends' ``::>`` targets
        # vanished on the way out; remember the declaration form for dump().
        decl = getattr(grammar, "declaration", None)
        part = getattr(decl, "part", None) if decl is not None else None
        holder = getattr(part, "children", None) if part is not None else None
        if holder is not None:
            self._declaration_form = holder.__class__.__name__
            for member in getattr(holder, "children", None) or []:
                end_g = getattr(member, "child", None)
                if end_g is None:
                    continue
                try:
                    text = (end_g.dump() or "").strip()
                except Exception:
                    text = ""
                if text:
                    self._declaration_ends.append(text)
        if self._declaration_ends:
            # Count each end once: a body that already declares the same
            # target must not gain a duplicate.
            known = {target for _, target in self.iface_connections}
            for text in self._declaration_ends:
                if text in known:
                    continue
                end_name = text.rsplit(".", 1)[-1]
                self.add_end(end_name, None, None)
                # No InterfaceEnd child here: the declaration part already
                # carries these ends, and a synthesized child made the grammar
                # dump write them a second time as body ends whose ``::>``
                # target was the whole declaration text (`end p ::> [1] a.p;`,
                # `end a ::> a.;`), which does not reparse.  The tuple in
                # ``self.ends`` is enough for the analyzer.
                self.iface_connections.append((end_name, text))

        self._extract_specialization_info(grammar)

        return self


#: One action parameter in declaration order (issue #193): ``direction``
#: is ``'in'``, ``'out'`` or ``'inout'``; ``type`` is the declared type
#: name or ``None``.  Returned by :attr:`Action.action_parameters`.
ActionParameter = namedtuple("ActionParameter", ["name", "type", "direction"])


class Action(Usage):
    """SysML v2 Action usage/definition.

    Represents a behavior that transforms inputs to outputs, potentially
    with nested sub-actions and control flow.

    Parameter views (v0.106.29, issue #193): ``action_inputs`` and
    ``action_outputs`` keep their historical ``(name, type_name)`` shape;
    an ``inout`` parameter now appears in BOTH (it used to vanish from
    each because the extractor only matched ``in``/``out``).  The new
    :attr:`action_parameters` property lists every parameter in
    declaration order as :class:`ActionParameter` ``(name, type,
    direction)`` entries, so bidirectional parameters are discoverable
    and their direction is preserved.

    Usage:
        Action()                                  # action ;
        Action(name='compute')                    # action compute;
        Action(definition=True, name='Compute')   # action def Compute;
        Action(name='start', shortname='s')       # action s : StartAction;
    """

    sysml_type = "action"

    def __init__(self, definition=False, name=None, shortname=None, grammar=None):
        """Initialize an Action usage or definition.

        Parameters
        ----------
        definition : bool
            If True, creates an ActionDefinition. Otherwise creates ActionUsage.
        name : str, optional
            Element name.
        shortname : str, optional
            Abbreviated name.
        grammar : object, optional
            Pre-parsed grammar object (used by load_from_grammar).
        """
        if grammar is not None:
            self.grammar = grammar
        else:
            # Initialize grammar properly (like Part does)
            if definition:
                self.grammar = ActionDefinition()
                self.grammar.declaration.identification.declaredName = (
                    name if name else None
                )
            else:
                self.grammar = ActionUsage(None)
                if (
                    self.grammar.declaration
                    and hasattr(self.grammar.declaration, "declaration")
                    and self.grammar.declaration.declaration
                ):
                    if (
                        hasattr(self.grammar.declaration.declaration, "identification")
                        and self.grammar.declaration.declaration.identification
                    ):
                        self.grammar.declaration.declaration.identification.declaredName = (
                            name if name else None
                        )

        self.is_definition = definition
        self.action_shortname = shortname
        # v0.101.0 (issue #27): anonymous members keep name=None
        self.name = name
        self.children = []
        self.typedby = None
        self.parent = None
        self.action_inputs = []  # List of (name, type_name)
        self.action_outputs = []
        # Issue #193: ordered (name, type, direction) for every parameter,
        # including 'inout' (which joins both lists above).
        self._action_parameters = []
        self._succession_source = None
        self._succession_targets = []
        self._succession_condition = None
        self._control_flow_nodes = []
        # Re-declaration chains captured from grammar (v0.41.0)
        self._typed_by_name = None
        self._specializes_names = []
        self._redefined_refs = []
        self._referenced_refs = []

        if definition:
            self.keyword = "action def"
        else:
            self.keyword = "action"

    def add_input(self, name, type_name=None):
        """Add an input parameter (in) to the action.

        Args:
            name: Name of the input
            type_name: Optional type (e.g., 'Scene')
        """
        _touch()  # issue #304: parse tree is stale
        self.action_inputs.append((name, type_name))
        self._action_parameters.append(ActionParameter(name, type_name, "in"))
        return self

    def add_output(self, name, type_name=None):
        """Add an output parameter (out) to the action.

        Args:
            name: Name of the output
            type_name: Optional type (e.g., 'Image')
        """
        _touch()  # issue #304: parse tree is stale
        self.action_outputs.append((name, type_name))
        self._action_parameters.append(ActionParameter(name, type_name, "out"))
        return self

    @property
    def action_parameters(self):
        """All parameters in declaration order, direction included (issue #193).

        Returns a list of :class:`ActionParameter` ``(name, type,
        direction)`` entries.  ``direction`` is ``'in'``, ``'out'`` or
        ``'inout'`` — the bidirectional parameters that used to be absent
        from both ``action_inputs`` and ``action_outputs``.
        """
        return list(self._action_parameters)

    def load_from_grammar(self, grammar):
        # Set the grammar
        self.grammar = grammar

        self.is_definition = False
        self.action_inputs = []
        self.action_outputs = []
        self._action_parameters = []
        self._nested_actions = []
        # Issue #122: Action.__init__ does not chain to Usage.__init__, so
        # the attribute was absent entirely instead of just empty.
        self.doc = None

        # Check for 'declaration' directly (for definitions like ActionDefinition, RequirementDefinition)
        decl = getattr(grammar, "declaration", None)
        if decl and hasattr(decl, "identification") and decl.identification:
            self.name = decl.identification.declaredName
            self.is_definition = True
            self.keyword = "action def"
        elif hasattr(grammar, "declaration") and grammar.declaration:
            # Handle nested declaration structure (ActionUsageDeclaration -> UsageDeclaration -> FeatureDeclaration)
            decl = getattr(grammar.declaration, "declaration", None)
            if decl:
                # Try nested: declaration.declaration.declaration.identification (for ANTLR)
                nested_decl = getattr(decl, "declaration", None)
                if (
                    nested_decl
                    and hasattr(nested_decl, "identification")
                    and nested_decl.identification
                ):
                    self.name = nested_decl.identification.declaredName
                    self.is_definition = False
                    self.keyword = "action"
                elif hasattr(decl, "identification") and decl.identification:
                    self.name = decl.identification.declaredName
                    self.is_definition = False
                    self.keyword = "action"

        # Extract parameters and nested actions from body
        body = getattr(grammar, "body", None)
        if body and hasattr(body, "children"):
            for item in body.children:
                if hasattr(item, "children"):
                    for child in item.children:
                        child_name = child.__class__.__name__
                        # Issue #122: comments in an action body were never
                        # dispatched here, so ``doc`` stayed None while the
                        # grammar (and dump) kept the comment.
                        if child_name in ("Documentation", "CommentSysML"):
                            self._record_annotation(child)
                        # Extract in/out parameters from NonOccurrenceUsageMember -> DefaultReferenceUsage
                        elif child_name == "NonOccurrenceUsageMember":
                            self._extract_parameter_from_non_occurrence(child)
                            # Issue #150: `attribute sampleX : MissingTypeX;`
                            # in a definition body is not an in/out parameter
                            # (no RefPrefix direction); the NonOccurrenceUsageMember
                            # dispatch above only records directed members, so
                            # surface plain attributes as children too.
                            self._extract_plain_attribute_from_non_occurrence(child)
                            # Issue #305: `bind x = y;` is a BindingConnector
                            # under the same NonOccurrenceUsageMember, and
                            # neither extractor above surfaces it, so `bind`
                            # never reached ``children``/``find()`` (dump kept
                            # it only through the retained grammar).
                            self._extract_binding_from_non_occurrence(child)
                        elif child_name == "OccurrenceUsageMember":
                            # Issue #113: `flow f;` / `succession flow;` arrive
                            # as ActionBodyItem -> OccurrenceUsageMember ->
                            # OccurrenceUsageElement -> StructureUsageElement.
                            # This dispatch only knew the parameter-bearing
                            # NonOccurrenceUsageMember, so both flow kinds were
                            # skipped: the grammar kept them (dump was right)
                            # but Action.children never saw them.
                            # Issue #368: `in item request;` is an
                            # OccurrenceUsageMember too, so the parameter
                            # extractor has to run here as well; it records
                            # nothing for undirected occurrences and flows.
                            self._extract_parameter_from_non_occurrence(child)
                            self._extract_occurrence_member(child)
                        elif child_name == "BehaviorUsageMember":
                            self._extract_behavior_usage(child)
                        elif child_name == "ActionNodeMember":
                            self._extract_nested_action(child)
                        elif child_name == "InitialNodeMember":
                            self._extract_initial_node(child)
                        elif child_name == "ActionTargetSuccessionMember":
                            self._extract_action_target_succession(child)
                        elif child_name == "GuardedSuccessionMember":
                            self._extract_guarded_succession(child)
                        elif child_name == "VariantUsageMember":
                            # Issue #32: `variation action g : A { variant g1; }`
                            # — the variant members of an action body live in
                            # ActionBodyItem -> VariantUsageMember, which this
                            # loader never dispatched, so they vanished from the
                            # element tree (the grammar kept them, so only the
                            # dump survived).  Route them through the shared
                            # body dispatch like any other member.
                            payload = getattr(child, "children", None)
                            if not isinstance(payload, list):
                                payload = [payload] if payload is not None else []
                            for member in payload:
                                if member is not None:
                                    _mark_variant_chain(member)
                            self._load_body_members(payload)

        self._extract_specialization_info(grammar)

        return self

    def _extract_initial_node(self, node):
        """Extract the source name from an InitialNodeMember."""
        if hasattr(node, "child") and node.child:
            name = getattr(node.child, "declaredName", None)
            if name:
                if not hasattr(self, "_succession_source"):
                    self._succession_source = name

    def _extract_action_target_succession(self, node):
        """Extract the target name from an ActionTargetSuccessionMember."""
        if hasattr(node, "child") and node.child:
            name = getattr(node.child, "declaredName", None)
            if name:
                if not hasattr(self, "_succession_targets"):
                    self._succession_targets = []
                self._succession_targets.append(name)

    def _extract_guarded_succession(self, node):
        """Extract source, condition, target from a GuardedSuccessionMember."""
        if hasattr(node, "child") and node.child:
            gs = node.child
            source = getattr(gs, "sourceName", None)
            condition = getattr(gs, "condition", None)
            target = getattr(gs, "targetName", None)
            self._succession_source = source
            self._succession_condition = condition
            if not hasattr(self, "_succession_targets"):
                self._succession_targets = []
            if target:
                self._succession_targets.append(target)

    def _extract_occurrence_member(self, member):
        """Surface a non-parameter occurrence member (issue #113).

        ``flow f;`` and ``succession flow;`` in an action body are
        ActionBodyItem -> OccurrenceUsageMember -> OccurrenceUsageElement ->
        StructureUsageElement -> FlowConnectionUsage /
        SuccessionFlowConnectionUsage.  The parameters ride the sibling
        NonOccurrenceUsageMember, so nothing here is an in/out item: route the
        payload through the shared body dispatch, which knows both flow kinds.
        """
        elements = getattr(member, "children", None)
        if not isinstance(elements, list):
            elements = [elements] if elements is not None else []
        payload = []
        for element in elements:
            usage = getattr(element, "children", None)
            if usage is not None:
                payload.append(usage)
        if payload:
            self._load_body_members(payload)

    def _extract_plain_attribute_from_non_occurrence(self, non_occ_member):
        """Surface undirected attributes (`attribute x : T;`) as children (#150).

        `_extract_parameter_from_non_occurrence` only records members that
        carry a direction prefix (in/out), so a plain data-typed attribute in
        an action/part/definition body never reached ``Action.children`` even
        though the grammar and dump kept it.  Walk the same
        NonOccurrenceUsageMember -> NonOccurrenceUsageElement -> ... ->
        FeatureDeclaration chain, skip directed members, and append an
        AttributeUsage element for each plain one.
        """
        elements = getattr(non_occ_member, "children", None)
        if not isinstance(elements, list):
            elements = [elements] if elements is not None else []
        for element in elements:
            usage = getattr(element, "children", None)
            if isinstance(usage, list):
                usage = usage[0] if usage else None
            if usage is None or type(usage).__name__ != "AttributeUsage":
                continue
            decl = getattr(getattr(usage, "usage", None), "declaration", None)
            feat_decl = getattr(decl, "declaration", None) if decl else None
            if feat_decl is None:
                continue
            # Directed members (in/out/inout) are parameters, not attributes.
            # Issue #368: the direction rides the usage prefix chain, not the
            # FeatureDeclaration, so read it the shared way.
            if self._usage_direction(usage) is not None:
                continue
            ident = getattr(feat_decl, "identification", None)
            name = getattr(ident, "declaredName", None) if ident else None
            if not name:
                continue
            if any(getattr(c, "name", None) == name for c in self.children):
                continue
            attr = AttributeUsage.__new__(AttributeUsage)
            attr.grammar = usage
            attr._is_definition = False
            attr.name = name
            attr.keyword = "attribute"
            attr.parent = self
            self.children.append(attr)

    def _extract_binding_from_non_occurrence(self, non_occ_member):
        """Surface `bind x = y;` in an action body as a ``Binding`` (#305).

        Binding connectors ride NonOccurrenceUsageMember ->
        NonOccurrenceUsageElement -> BindingConnector, the same shape the
        parameter and plain-attribute extractors read; neither of them
        accepts a connector, so the member stayed grammar-only.  Hand the
        connector to the shared body dispatch, which owns the Binding arm.
        """
        elements = getattr(non_occ_member, "children", None)
        if not isinstance(elements, list):
            elements = [elements] if elements is not None else []
        for element in elements:
            usage = getattr(element, "children", None)
            if isinstance(usage, list):
                usage = usage[0] if usage else None
            if usage is None or type(usage).__name__ != "BindingConnector":
                continue
            if any(getattr(c, "grammar", None) is usage for c in self.children):
                continue
            self._load_body_members([usage])

    #: Usage-element wrappers that only forward to a single child usage.
    _MEMBER_USAGE_WRAPPERS = (
        "NonOccurrenceUsageElement",
        "OccurrenceUsageElement",
        "StructureUsageElement",
    )

    def _unwrap_member_usage(self, element):
        """Return the usage grammar node nested in a usage-element wrapper.

        ``NonOccurrenceUsageMember``/``OccurrenceUsageMember`` children are
        wrapper nodes that hold the real usage one or two levels down, and
        the depth differs per kind: ``in request;`` reaches a
        ``DefaultReferenceUsage`` in one step while ``in item request;``
        passes through ``OccurrenceUsageElement`` -> ``StructureUsageElement``
        -> ``ItemUsage`` (issue #368).
        """
        guard = 0
        while element is not None and guard < 5:
            if type(element).__name__ not in self._MEMBER_USAGE_WRAPPERS:
                break
            nested = getattr(element, "children", None)
            if isinstance(nested, list):
                element = nested[0] if nested else None
            else:
                element = nested
            guard += 1
        return element

    def _usage_direction(self, usage):
        """Direction declared on a usage, read through its prefix chain (#368).

        The direction sits on a ``RefPrefix`` that is the prefix itself for
        ``DefaultReferenceUsage`` but is nested two levels deep for
        ``ItemUsage`` (``OccurrenceUsagePrefix`` -> ``BasicUsagePrefix`` ->
        ``RefPrefix``) and for ``AttributeUsage`` (``UsagePrefix`` ->
        ``BasicUsagePrefix`` -> ``RefPrefix``).
        """
        prefix = getattr(usage, "prefix", None)
        guard = 0
        while prefix is not None and guard < 6:
            direction = getattr(prefix, "direction", None)
            if direction is not None:
                if getattr(direction, "isInOut", False):
                    return "inout"
                if getattr(direction, "isIn", False):
                    return "in"
                if getattr(direction, "isOut", False):
                    return "out"
                return None
            prefix = getattr(prefix, "prefix", None)
            guard += 1
        return None

    def _usage_feature_declaration(self, usage):
        """The ``FeatureDeclaration`` of a parameter usage (#368).

        ``DefaultReferenceUsage`` owns ``declaration`` directly, while
        ``ItemUsage`` and ``AttributeUsage`` wrap a ``Usage`` that does.
        """
        for holder in (usage, getattr(usage, "usage", None)):
            if holder is None:
                continue
            decl = getattr(holder, "declaration", None)
            if decl is None:
                continue
            feature = getattr(decl, "declaration", None)
            if feature is not None:
                return feature
        return None

    def _record_parameter_usage(self, usage):
        """Record one directed parameter from its grammar node (#368).

        Returns ``True`` when the usage carried a direction and a name, so
        callers can tell a parameter from an undirected occurrence.
        """
        direction = self._usage_direction(usage)
        if direction is None:
            return False
        feat_decl = self._usage_feature_declaration(usage)
        if feat_decl is None:
            return False
        ident = getattr(feat_decl, "identification", None)
        name = getattr(ident, "declaredName", None) if ident else None
        if not name:
            return False
        type_name = None
        if getattr(feat_decl, "specialization", None):
            for spec in feat_decl.specialization.specializations:
                rel = getattr(spec, "relationship", None)
                if rel is not None:
                    type_name = self._extract_type_from_typings(rel)
        if direction == "in":
            self.action_inputs.append((name, type_name))
        elif direction == "out":
            self.action_outputs.append((name, type_name))
        else:
            # Issue #193: an inout parameter is both an input and an output.
            self.action_inputs.append((name, type_name))
            self.action_outputs.append((name, type_name))
        self._action_parameters.append(ActionParameter(name, type_name, direction))
        return True

    def _extract_parameter_from_non_occurrence(self, non_occ_member):
        """Record directed parameters from an action-body member (#193, #368).

        The member may be a ``NonOccurrenceUsageMember`` (``in request;``,
        ``in attribute count;``) or an ``OccurrenceUsageMember``
        (``in item request;``); the usage nested inside carries the
        direction, name and type.  Undirected members carry no direction and
        are ignored here.
        """
        elements = getattr(non_occ_member, "children", None)
        if not isinstance(elements, list):
            elements = [elements] if elements is not None else []
        for element in elements:
            usage = self._unwrap_member_usage(element)
            if usage is None:
                continue
            self._record_parameter_usage(usage)

    def _extract_type_from_typings(self, rel):
        """Extract type name from a Typings relationship."""
        if not hasattr(rel, "typing") or not rel.typing:
            return None

        typing = rel.typing

        # Direct type attribute (simple case)
        if hasattr(typing, "type") and typing.type:
            return typing.type.dump()

        # TypedBy case: typing.relationships -> FeatureTyping -> relationship -> OwnedFeatureTyping -> type
        if hasattr(typing, "relationships") and typing.relationships:
            for ft in typing.relationships:
                if hasattr(ft, "relationship") and ft.relationship:
                    owned = ft.relationship
                    if hasattr(owned, "type") and owned.type:
                        return owned.type.dump()

        return None

    def _extract_nested_action(self, action_node_member):
        """Extract nested action from ActionNodeMember."""
        if hasattr(action_node_member, "children"):
            node = action_node_member.children
            if hasattr(node, "children"):
                action_node = node.children
                node_type = action_node.__class__.__name__

                # Handle control flow nodes (if/while/for/control)
                # Issue #142: `terminate stop;` arrives as a TerminateNode and
                # matched none of the branches below, so it was dropped from
                # Action.children entirely — the grammar kept it, only the dump
                # survived.  It is a control node like the others, so it joins
                # them here.
                if node_type in (
                    "IfNode",
                    "WhileLoopNode",
                    "ForLoopNode",
                    "ControlNode",
                    "TerminateNode",
                ):
                    # Issue #195: the grammar node doubles as the model
                    # element in ``children``, but the grammar classes never
                    # defined ``parent`` and this branch returned without
                    # linking it, so ``fork f;`` raised AttributeError on
                    # ``.parent``.  Graft the containing action here.
                    action_node.parent = self
                    self._control_flow_nodes.append(action_node)
                    self.children.append(action_node)
                    return

                # Handle SendNode - extract signal name from nodeParameter
                if node_type == "SendNode":
                    name = None
                    if hasattr(action_node, "declaration") and action_node.declaration:
                        decl = action_node.declaration
                        if hasattr(decl, "nodeParameter") and decl.nodeParameter:
                            name = self._extract_signal_name_from_node_parameter(
                                decl.nodeParameter
                            )
                    if name:
                        nested_action = Action(name=f"send_{name}")
                        nested_action.load_from_grammar(action_node)
                        self._nested_actions.append(nested_action)
                        self.children.append(nested_action)
                    return

                # Handle AcceptNode - extract event name from acceptParameter
                if node_type == "AcceptNode":
                    name = None
                    if hasattr(action_node, "declaration") and action_node.declaration:
                        decl = action_node.declaration
                        if hasattr(decl, "acceptParameter") and decl.acceptParameter:
                            name = self._extract_event_name_from_accept_parameter(
                                decl.acceptParameter
                            )
                    if name:
                        nested_action = Action(name=f"accept_{name}")
                        nested_action.load_from_grammar(action_node)
                        self._nested_actions.append(nested_action)
                        self.children.append(nested_action)
                    return

                # Handle action nodes with declaration (send/accept/assignment)
                if hasattr(action_node, "declaration"):
                    decl = action_node.declaration
                    if hasattr(decl, "identification") and decl.identification:
                        name = decl.identification.declaredName
                        if name:
                            nested_action = Action(name=name)
                            nested_action.load_from_grammar(action_node)
                            self._nested_actions.append(nested_action)
                            self.children.append(nested_action)

    def _extract_signal_name_from_node_parameter(self, node_param):
        """Extract signal/event name from NodeParameterMember."""
        if not hasattr(node_param, "children") or not node_param.children:
            return None
        # NodeParameterMember.children -> NodeParameter
        node_parameter = node_param.children
        if not hasattr(node_parameter, "children") or not node_parameter.children:
            return None
        # NodeParameter.children -> FeatureBinding
        feature_binding = node_parameter.children
        if not hasattr(feature_binding, "children") or not feature_binding.children:
            return None
        # FeatureBinding.children -> OwnedExpression
        owned_expr = feature_binding.children
        if not hasattr(owned_expr, "expression") or not owned_expr.expression:
            return None
        # Navigate through expression tree to find FeatureReferenceMember
        expr = owned_expr.expression
        depth = 0
        while expr and depth < 30:
            depth += 1
            # Check for PrimaryExpression with FeatureReferenceMember
            if hasattr(expr, "primary") and expr.primary:
                primary = expr.primary
                if hasattr(primary, "base") and primary.base:
                    base = primary.base
                    # BaseExpression has 'relationship' not 'ownedRelationship'
                    if hasattr(base, "relationship") and base.relationship:
                        fr_expr = base.relationship
                        # FeatureReferenceExpression has 'children' list
                        if (
                            hasattr(fr_expr, "children")
                            and fr_expr.children
                            and len(fr_expr.children) > 0
                        ):
                            fr_member = fr_expr.children[0]
                            if (
                                hasattr(fr_member, "memberElement")
                                and fr_member.memberElement
                            ):
                                qname = fr_member.memberElement
                                if (
                                    hasattr(qname, "names")
                                    and qname.names
                                    and len(qname.names) > 0
                                ):
                                    return qname.names[-1]
            # Navigate through expression chain - try all possible attributes
            next_expr = None
            for attr in [
                "operands",
                "operand",
                "operations",
                "left_hand",
                "right_hand",
                "or",
                "orexpression",
                "xor",
                "andexpression",
                "and",
                "equality",
                "classification",
                "relational",
                "range",
                "additive",
                "multiplicitive",
                "exponential",
                "unary",
                "extent",
                "implies",
            ]:
                if hasattr(expr, attr):
                    val = getattr(expr, attr)
                    if val:
                        if isinstance(val, list) and len(val) > 0:
                            next_expr = val[0]
                            break
                        elif not isinstance(val, list):
                            next_expr = val
                            break
            expr = next_expr
        return None

    def _extract_event_name_from_accept_parameter(self, accept_param):
        """Extract event name from AcceptParameterPart."""
        if (
            not hasattr(accept_param, "children")
            or not accept_param.children
            or len(accept_param.children) == 0
        ):
            return None
        # AcceptParameterPart.children[0] -> PayloadParameterMember
        payload_param_member = accept_param.children[0]
        if (
            not hasattr(payload_param_member, "children")
            or not payload_param_member.children
        ):
            return None
        # PayloadParameterMember.children -> PayloadParameter
        payload_param = payload_param_member.children
        if not hasattr(payload_param, "children") or not payload_param.children:
            return None
        # PayloadParameter.children -> PayloadFeature
        payload_feature = payload_param.children
        if not hasattr(payload_feature, "children") or not payload_feature.children:
            return None
        # PayloadFeature.children -> OwnedFeatureTyping
        owned_typing = payload_feature.children
        if not hasattr(owned_typing, "type") or not owned_typing.type:
            return None
        # OwnedFeatureTyping.type -> FeatureType
        feature_type = owned_typing.type
        if not hasattr(feature_type, "type") or not feature_type.type:
            return None
        # FeatureType.type -> QualifiedName
        qname = feature_type.type
        if hasattr(qname, "names") and qname.names and len(qname.names) > 0:
            return qname.names[-1]
        return None

    def _extract_behavior_usage(self, behavior_usage_member):
        """Extract behavior usage (nested action/state) from BehaviorUsageMember."""
        if hasattr(behavior_usage_member, "children"):
            for child in behavior_usage_member.children:
                if hasattr(child, "children"):
                    # child is BehaviorUsageElement, its children contain the actual usage
                    behavior_element = child.children
                    if isinstance(behavior_element, list):
                        usage_list = behavior_element
                    else:
                        usage_list = [behavior_element]
                    for usage in usage_list:
                        if not usage:
                            continue
                        # Check if BehaviorUsageElement has children with the actual usage
                        if hasattr(usage, "children") and usage.children:
                            inner = usage.children
                            if isinstance(inner, list):
                                inner_list = inner
                            else:
                                inner_list = [inner]
                            for actual_usage in inner_list:
                                if not actual_usage:
                                    continue
                                self._process_nested_usage(actual_usage)
                        elif hasattr(usage, "declaration"):
                            self._process_nested_usage(usage)

    #: Model class for each grammar usage nonterminal that can appear as a
    #: nested action-body member.  ``_process_nested_usage`` used to build an
    #: ``Action`` for anything whose grammar class contained ``Action`` and
    #: drop every other kind, so ``state s;``, ``calc c;``, ``constraint k;``
    #: and ``requirement r;`` inside an action body never reached the element
    #: tree — ``find("r")``, ``find(sysml_type="requirement")`` and
    #: ``extract_traceability()`` all came back empty while ``dump()`` was
    #: right, because the grammar had kept them (issue #138).
    @staticmethod
    def _nested_usage_class(usage_type):
        """Model class for a nested usage's grammar nonterminal, or ``None``."""
        return {
            "ActionUsage": Action,
            "PerformActionUsage": Action,
            "StateUsage": State,
            "CalculationUsage": Calculation,
            "ConstraintUsage": Constraint,
            "RequirementUsage": Requirement,
            "AttributeUsage": Attribute,
        }.get(usage_type)

    def _process_nested_usage(self, usage):
        """Process a nested usage element (ActionUsage, StateUsage, etc.)."""
        usage_type = usage.__class__.__name__

        # Get name from declaration
        name = None
        if hasattr(usage, "declaration") and usage.declaration:
            decl = usage.declaration
            # Handle nested declaration structure
            while hasattr(decl, "declaration") and not hasattr(decl, "identification"):
                decl = decl.declaration
            if hasattr(decl, "identification") and decl.identification:
                name = decl.identification.declaredName

        if not name:
            return

        cls = self._nested_usage_class(usage_type)
        if cls is None:
            return
        # ``satisfy``/``verify`` members reference a requirement rather than
        # owning one; they ride the requirement's own body extraction.
        if usage_type in ("SatisfyRequirementUsage", "VerifyRequirementUsage"):
            return

        nested = cls(name=name)
        nested.parent = self
        nested.load_from_grammar(usage)
        if isinstance(nested, Action):
            self._nested_actions.append(nested)
        self.children.append(nested)

    def _get_definition(self, child=None):
        # Sync self.name to grammar before getting definition
        if hasattr(self.grammar, "declaration") and hasattr(
            self.grammar.declaration, "identification"
        ):
            self.grammar.declaration.identification.declaredName = self.name

        # Get the grammar's get_definition output
        if hasattr(self.grammar, "get_definition"):
            grammar_def = self.grammar.get_definition()
        else:
            # Fallback - shouldn't happen now
            grammar_def = {"name": "ActionDefinition", "declaration": {}, "body": {}}

        if self.is_definition:
            package = {
                "name": "DefinitionElement",
                "ownedRelatedElement": grammar_def,
            }
        else:
            package = {
                "name": "BehaviorUsageElement",
                "ownedRelationship": grammar_def,
            }
            package = {"name": "OccurrenceUsageElement", "ownedRelatedElement": package}

        if child == "DefinitionBody":
            if self.is_definition:
                package = {
                    "name": "DefinitionMember",
                    "prefix": None,
                    "ownedRelatedElement": [package],
                }
            else:
                package = {
                    "name": "OccurrenceUsageMember",
                    "prefix": None,
                    "ownedRelatedElement": [package],
                }
            package = {"name": "DefinitionBodyItem", "ownedRelationship": [package]}
        elif child == "PackageBody" or child == None:
            if self.is_definition:
                package = {
                    "name": "PackageMember",
                    "ownedRelatedElement": package,
                    "prefix": None,
                }
            else:
                package = {"name": "UsageElement", "ownedRelatedElement": package}
                package = {
                    "name": "PackageMember",
                    "ownedRelatedElement": package,
                    "prefix": None,
                }

        return package

    def dump(self):
        name_str = getattr(self, "name", "") or ""
        keyword = getattr(self, "keyword", "action")

        # Build output with in/out parameters
        params = []
        for inp_name, inp_type in self.action_inputs:
            if inp_type:
                params.append(f"in {inp_name} : {inp_type}")
            else:
                params.append(f"in {inp_name}")

        for out_name, out_type in self.action_outputs:
            if out_type:
                params.append(f"out {out_name} : {out_type}")
            else:
                params.append(f"out {out_name}")

        # Build type/specialization suffix
        suffix_parts = []
        if getattr(self, "_typed_by_name", None):
            suffix_parts.append(f" : {self._typed_by_name}")
        if getattr(self, "_specializes_names", None):
            suffix_parts.append(" :> " + ", ".join(self._specializes_names))
        if getattr(self, "_redefined_refs", None):
            suffix_parts.append(" :>> " + ", ".join(self._redefined_refs))
        if getattr(self, "_referenced_refs", None):
            suffix_parts.append(" ::> " + ", ".join(self._referenced_refs))
        type_suffix = "".join(suffix_parts)

        # Issue #114: the parsed body is authoritative. ``children`` holds the
        # nested members, but ``end x;`` and other body items that are not
        # public-API children only survive in the grammar, so rebuilding the
        # body from ``params`` silently truncated it. Dump the retained body
        # text and keep the synthesized header, which stays correct for
        # programmatically built actions (empty grammar body).
        body = getattr(self.grammar, "body", None)
        if body is not None and getattr(body, "children", None):
            return f"{keyword} {name_str}{type_suffix} {body.dump()}"

        if params:
            return f"{keyword} {name_str}{type_suffix} {{ " + "; ".join(params) + "; }"
        else:
            return f"{keyword} {name_str}{type_suffix};"

    def _set_typed_by(self, typed):
        """Set typing (`:`) for action usage typed by action definition."""
        self._typed_by_name = typed.name if hasattr(typed, "name") else str(typed)
        return self

    set_typed_by = _set_typed_by

    def _set_specializes(self, *parents):
        """Set specialization (`:>`) for action definitions."""
        self._specializes_names = [
            p.name if hasattr(p, "name") else str(p) for p in parents
        ]
        return self

    set_specializes = _set_specializes


class UseCase(Usage):
    """SysML v2 UseCase usage/definition.

    Represents a scenario describing interactions between actors and the
    system to achieve a specific goal.

    Usage:
        UseCase()                                      # use case ;
        UseCase(name='login')                          # use case login;
        UseCase(definition=True, name='Login')         # use case def Login;
    """

    sysml_type = "use_case"

    def __init__(self, definition=False, name=None, shortname=None):
        if definition:
            self.grammar = UseCaseDefinition()
            self.grammar.declaration.identification.declaredName = (
                name if name else None
            )
        else:
            self.grammar = None

        self.is_definition = definition
        # v0.101.0 (issue #27): anonymous members keep name=None
        self.name = name
        self.children = []
        self.typedby = None
        self.parent = None
        self.subject = None  # (name, type_name)
        self.actors = []  # list of (name, type_name)
        self.includes = []  # list of use case names
        # Re-declaration chains captured from grammar (v0.41.0) —
        # _extract_specialization_info (usage.py:1174/1255) appends to
        # these unconditionally, so they must exist before any load
        self._typed_by_name = None
        self._specializes_names = []
        self._redefined_refs = []
        self._referenced_refs = []

        if definition:
            self.keyword = "use case def"
        else:
            self.keyword = "use case"

    def _get_definition(self, child=None):
        # Sync name to grammar
        if hasattr(self.grammar, "declaration") and hasattr(
            self.grammar.declaration, "identification"
        ):
            self.grammar.declaration.identification.declaredName = self.name

        if hasattr(self.grammar, "get_definition"):
            grammar_def = self.grammar.get_definition()
        else:
            grammar_def = {"name": "UseCaseDefinition", "declaration": {}, "body": {}}

        # Wrap based on whether this is a definition or usage
        if self.is_definition:
            package = {
                "name": "DefinitionElement",
                "ownedRelatedElement": grammar_def,
            }
        else:
            # Issue #129: a use case *usage* (e.g. `include use case u;`
            # inside a part definition body) was wrapped as a
            # DefinitionElement and then as a DefinitionMember, so the
            # body rebuild produced a definition-shaped member for a
            # usage and the enclosing definition dropped it.  Mirror
            # Action._get_definition: OccurrenceUsageElement ->
            # OccurrenceUsageMember inside a definition body.
            package = {
                "name": "BehaviorUsageElement",
                "ownedRelationship": grammar_def,
            }
            package = {"name": "OccurrenceUsageElement", "ownedRelatedElement": package}

        if child == "DefinitionBody":
            package = {
                "name": (
                    "DefinitionMember"
                    if self.is_definition
                    else "OccurrenceUsageMember"
                ),
                "prefix": None,
                "ownedRelatedElement": [package],
            }
            package = {"name": "DefinitionBodyItem", "ownedRelationship": [package]}
        elif child == "PackageBody" or child == None:
            if self.is_definition:
                package = {
                    "name": "PackageMember",
                    "ownedRelatedElement": package,
                    "prefix": None,
                }
            else:
                package = {"name": "UsageElement", "ownedRelatedElement": package}
                package = {
                    "name": "PackageMember",
                    "ownedRelatedElement": package,
                    "prefix": None,
                }

        return package

    def set_subject(self, name, type_name=None):
        """Set the subject of the use case.

        Args:
            name: Name of the subject
            type_name: Optional type (e.g., 'Vehicle')
        """
        _touch()  # issue #304: parse tree is stale
        self.subject = (name, type_name)
        return self

    def add_actor(self, name, type_name=None):
        """Add an actor to the use case.

        Args:
            name: Name of the actor
            type_name: Optional type (e.g., 'Driver')
        """
        _touch()  # issue #304: parse tree is stale
        self.actors.append((name, type_name))
        return self

    def add_include(self, use_case):
        """Add an included use case.

        Args:
            use_case: UseCase object or name string to include
        """
        _touch()  # issue #304: parse tree is stale
        name = use_case.name if hasattr(use_case, "name") else str(use_case)
        self.includes.append(name)
        return self

    def _set_typed_by(self, typed):
        """Set typing (`:`) for use case usage."""
        self._typed_by_name = typed.name if hasattr(typed, "name") else str(typed)
        return self

    set_typed_by = _set_typed_by

    def _set_specializes(self, *parents):
        """Set specialization (`:>`) for use case definitions."""
        self._specializes_names = [
            p.name if hasattr(p, "name") else str(p) for p in parents
        ]
        return self

    set_specializes = _set_specializes

    def dump(self):
        name_str = getattr(self, "name", "") or ""
        keyword = getattr(self, "keyword", "use case")
        # `include use case visit;` (issue #89) is carried on this node with
        # include_kind True, or "ref" for the `include someRef;` spelling
        # which has no keyword of its own.
        include_kind = getattr(self, "include_kind", None)
        head_parts = []
        if include_kind:
            head_parts.append("include")
        if include_kind != "ref":
            head_parts.append(keyword)
        head = " ".join(head_parts)

        # Build type/specialization suffix
        suffix_parts = []
        if getattr(self, "_typed_by_name", None):
            suffix_parts.append(f" : {self._typed_by_name}")
        if getattr(self, "_specializes_names", None):
            suffix_parts.append(" :> " + ", ".join(self._specializes_names))
        if getattr(self, "_redefined_refs", None):
            suffix_parts.append(" :>> " + ", ".join(self._redefined_refs))
        if getattr(self, "_referenced_refs", None):
            suffix_parts.append(" ::> " + ", ".join(self._referenced_refs))
        type_suffix = "".join(suffix_parts)

        # Build body members
        body_items = []

        if self.subject:
            subj_name, subj_type = self.subject
            if subj_type:
                body_items.append(f"subject {subj_name} : {subj_type};")
            else:
                body_items.append(f"subject {subj_name};")

        for actor_name, actor_type in self.actors:
            if actor_type:
                body_items.append(f"actor {actor_name} : {actor_type};")
            else:
                body_items.append(f"actor {actor_name};")

        for inc in self.includes:
            body_items.append(f"include use case {inc};")

        if body_items:
            body = " {\n   " + "\n   ".join(body_items) + "\n}"
            return f"{head} {name_str}{type_suffix}{body}"
        else:
            return f"{head} {name_str}{type_suffix};"

    def load_from_grammar(self, grammar):
        """Load use case from a parsed grammar object.

        Parameters
        ----------
        grammar : UseCaseUsage or UseCaseDefinition
            Parsed grammar object.

        Returns
        -------
        UseCase
            Self for chaining.
        """
        self.grammar = grammar

        class_name = grammar.__class__.__name__
        if class_name == "UseCaseDefinition":
            self.is_definition = True
            self.keyword = "use case def"
            if hasattr(grammar, "declaration") and grammar.declaration:
                if (
                    hasattr(grammar.declaration, "identification")
                    and grammar.declaration.identification
                ):
                    self.name = grammar.declaration.identification.declaredName
        else:
            # UseCaseUsage
            self.is_definition = False
            self.keyword = "use case"
            if hasattr(grammar, "declaration") and grammar.declaration:
                decl = grammar.declaration
                if hasattr(decl, "declaration") and decl.declaration:
                    inner_decl = decl.declaration
                    if hasattr(inner_decl, "declaration") and inner_decl.declaration:
                        feat_decl = inner_decl.declaration
                        if (
                            hasattr(feat_decl, "identification")
                            and feat_decl.identification
                        ):
                            self.name = feat_decl.identification.declaredName

        self._extract_specialization_info(grammar)
        self.include_kind = getattr(grammar, "include", None)

        # Issue #105: the case body never reached ``children`` — this loader
        # only recorded the name, so a body with `actor engineer : Person;`
        # analysed and navigated as empty while `dump()` re-emitted it from the
        # grammar.  Route the body items through the shared member dispatch.
        body = getattr(grammar, "body", None)
        items = getattr(body, "items", None) or getattr(body, "children", None) or []
        members = [getattr(item, "child", item) for item in items]
        members = [m for m in members if m is not None]
        if members:
            self._load_body_members(members)
            self.actors = [
                (c.name, c._typed_by_name)
                for c in self.children
                if type(c).__name__ == "Actor"
            ]

        return self


class Requirement(Usage):
    sysml_type = "requirement"
    """SysML v2 Requirement usage/definition.

    Represents a condition or capability that must be satisfied by a system,
    including textual documentation, attributes, and constraints.

    Usage:
        Requirement()                                          # requirement ;
        Requirement(name='R1')                                 # requirement R1;
        Requirement(definition=True, name='SafetyRequirement') # requirement def SafetyRequirement;
    """

    def __init__(self, definition=False, name=None, shortname=None):
        # Base-Usage state (_typed_by_name / _specializes_names /
        # _redefined_refs / _referenced_refs) — without it
        # _extract_specialization_info crashes on grammar loads with
        # redefinitions/subsettings (e.g. ``requirement r2 :>> r1;``).
        Usage.__init__(self)
        if definition:
            self.grammar = RequirementDefinition(None)
            if self.grammar.declaration is not None and hasattr(
                self.grammar.declaration, "identification"
            ):
                self.grammar.declaration.identification.declaredName = (
                    name if name else None
                )
        else:
            self.grammar = None

        self.is_definition = definition
        # v0.101.0 (issue #27): anonymous members keep name=None
        self.name = name
        self.children = []
        self.typedby = None
        self.parent = None
        self.req_shortname = shortname
        self.subject = None
        self.actors = []
        self.verified_by = []
        self.doc = None
        # Issue #127: `frame concern c;` members.  Names go in
        # ``framed_concerns``; the member text is kept alongside so the
        # element-level dump can re-emit it.
        self.framed_concerns = []
        self._framed_concern_dumps = []
        self.req_attributes = []
        self.req_constraints = []
        self.assume_constraints = []
        # Issue #23: a `satisfy <req> by <subjects>;` usage loads as a
        # Requirement element; `requirement` is the referenced requirement's
        # name as written and `satisfying` the `by` subjects.
        self.requirement = None
        self.satisfying = []

        if definition:
            self.keyword = "requirement def"
        else:
            self.keyword = "requirement"

    def _get_definition(self, child=None):
        # Sync name to grammar
        if hasattr(self.grammar, "declaration") and hasattr(
            self.grammar.declaration, "identification"
        ):
            self.grammar.declaration.identification.declaredName = self.name

        if hasattr(self.grammar, "get_definition"):
            grammar_def = self.grammar.get_definition()
        else:
            grammar_def = {
                "name": "RequirementDefinition",
                "declaration": {},
                "body": {},
            }

        package = {
            "name": "DefinitionElement",
            "ownedRelatedElement": grammar_def,
        }

        if child == "DefinitionBody":
            package = {
                "name": "DefinitionMember",
                "prefix": None,
                "ownedRelatedElement": [package],
            }
            package = {"name": "DefinitionBodyItem", "ownedRelationship": [package]}
        elif child == "PackageBody" or child == None:
            package = {
                "name": "PackageMember",
                "ownedRelatedElement": package,
                "prefix": None,
            }

        return package

    def set_subject(self, name, type_name=None):
        """Set the subject of the requirement.

        Args:
            name: Name of the subject
            type_name: Optional type (e.g., 'Vehicle')
        """
        _touch()  # issue #304: parse tree is stale
        self.subject = (name, type_name)
        return self

    def add_actor(self, name, type_name=None):
        """Add an actor to the requirement.

        Args:
            name: Name of the actor
            type_name: Optional type
        """
        _touch()  # issue #304: parse tree is stale
        self.actors.append((name, type_name))
        return self

    def set_doc(self, text):
        """Set the documentation string.

        Args:
            text: Documentation text
        """
        _touch()  # issue #304: parse tree is stale
        self.doc = text
        return self

    def add_attribute(self, name, type_name=None):
        """Add an attribute to the requirement.

        Args:
            name: Attribute name
            type_name: Optional type
        """
        _touch()  # issue #304: parse tree is stale
        self.req_attributes.append((name, type_name))
        return self

    def add_constraint(self, expr):
        """Add a require constraint expression.

        Args:
            expr: Constraint expression string (e.g., 'massActual <= massReqd')
        """
        _touch()  # issue #304: parse tree is stale
        self.req_constraints.append(expr)
        return self

    def add_assume_constraint(self, expr):
        """Add an assume constraint expression.

        Args:
            expr: Assume constraint expression string
        """
        _touch()  # issue #304: parse tree is stale
        self.assume_constraints.append(expr)
        return self

    def _set_typed_by(self, typed):
        """Set typing (`:`) for requirement usage."""
        self._typed_by_name = typed.name if hasattr(typed, "name") else str(typed)
        return self

    set_typed_by = _set_typed_by

    def _set_specializes(self, *parents):
        """Set specialization (`:>`) for requirement definitions."""
        self._specializes_names = [
            p.name if hasattr(p, "name") else str(p) for p in parents
        ]
        return self

    set_specializes = _set_specializes

    def dump(self):
        name_str = getattr(self, "name", "") or ""
        keyword = getattr(self, "keyword", "requirement")

        # Add shortname
        shortname_str = ""
        if self.req_shortname:
            shortname_str = f" <{self.req_shortname}>"

        # Build type/specialization suffix
        suffix_parts = []
        if getattr(self, "_typed_by_name", None):
            suffix_parts.append(f" : {self._typed_by_name}")
        if getattr(self, "_specializes_names", None):
            suffix_parts.append(" :> " + ", ".join(self._specializes_names))
        if getattr(self, "_redefined_refs", None):
            suffix_parts.append(" :>> " + ", ".join(self._redefined_refs))
        if getattr(self, "_referenced_refs", None):
            suffix_parts.append(" ::> " + ", ".join(self._referenced_refs))
        type_suffix = "".join(suffix_parts)

        # Build body members
        body_items = []

        if self.doc:
            if "\n" in self.doc:
                lines = self.doc.split("\n")
                doc_block = ["doc /*"] + [f" * {l}" for l in lines] + [" */"]
                body_items.append("\n".join(doc_block))
            else:
                body_items.append(f"doc /* {self.doc} */")

        if self.subject:
            subj_name, subj_type = self.subject
            if subj_type:
                body_items.append(f"subject {subj_name} : {subj_type};")
            else:
                body_items.append(f"subject {subj_name};")

        for actor_name, actor_type in self.actors:
            if actor_type:
                body_items.append(f"actor {actor_name} : {actor_type};")
            else:
                body_items.append(f"actor {actor_name};")

        # Issue #130: attributes now live in `children` *and* in
        # `req_attributes`; dump from the child (it carries type, default and
        # body) and only fall back to the tuple for attributes added
        # programmatically via `req_attributes`.
        _attr_child_names = {
            getattr(c, "name", None)
            for c in self.children
            if c.__class__.__name__ == "Attribute"
        }
        for attr_name, attr_type in self.req_attributes:
            if attr_name in _attr_child_names:
                continue
            if attr_type:
                body_items.append(f"attribute {attr_name} : {attr_type};")
            else:
                body_items.append(f"attribute {attr_name};")

        for expr in self.req_constraints:
            body_items.append(f"require constraint {{ {expr} }}")

        for expr in self.assume_constraints:
            body_items.append(f"assume constraint {{ {expr} }}")

        # Issue #127: `frame concern c;` lives on the grammar (there is no
        # dedicated model class for it), so the element-level dump has to
        # re-emit the recorded member text itself.
        for framed in self._framed_concern_dumps:
            body_items.append(framed)

        for child in self.children:
            body_items.append(child.dump())

        if body_items:
            indented = [item.replace("\n", "\n   ") for item in body_items]
            body = " {\n   " + "\n   ".join(indented) + "\n}"
            return f"{keyword}{shortname_str} {name_str}{type_suffix}{body}"
        else:
            return f"{keyword}{shortname_str} {name_str}{type_suffix};"

    def load_from_grammar(self, grammar):
        """Load requirement from a parsed grammar object.

        Parameters
        ----------
        grammar : RequirementUsage or RequirementDefinition
            Parsed grammar object.

        Returns
        -------
        Requirement
            Self for chaining.
        """
        self.grammar = grammar

        # Check if this is a definition or usage
        class_name = grammar.__class__.__name__
        if class_name == "RequirementDefinition":
            self.is_definition = True
            self.keyword = "requirement def"
            # Extract name from declaration.identification
            if hasattr(grammar, "declaration") and grammar.declaration:
                if (
                    hasattr(grammar.declaration, "identification")
                    and grammar.declaration.identification
                ):
                    ident = grammar.declaration.identification
                    self.name = ident.declaredName
                    sn = getattr(ident, "declaredShortName", None)
                    if sn:
                        sn = sn.strip("<>").strip()
                        if sn:
                            self.req_shortname = sn
        else:
            # RequirementUsage
            self.is_definition = False
            self.keyword = "requirement"
            # Navigate nested declaration structure
            if hasattr(grammar, "declaration") and grammar.declaration:
                decl = grammar.declaration
                if hasattr(decl, "declaration") and decl.declaration:
                    inner_decl = decl.declaration
                    if hasattr(inner_decl, "declaration") and inner_decl.declaration:
                        feat_decl = inner_decl.declaration
                        if (
                            hasattr(feat_decl, "identification")
                            and feat_decl.identification
                        ):
                            ident = feat_decl.identification
                            self.name = ident.declaredName
                            sn = getattr(ident, "declaredShortName", None)
                            if sn:
                                sn = sn.strip("<>").strip()
                                if sn:
                                    self.req_shortname = sn

        # Extract body content
        body = getattr(grammar, "body", None)
        if body and hasattr(body, "items"):
            for item in body.items:
                if hasattr(item, "child") and item.child:
                    child_class = item.child.__class__.__name__
                    if child_class == "DefinitionBodyItem":
                        self._extract_nested_requirements(item.child)
                        self._extract_doc_from_body_item(item.child)
                    elif child_class == "RequirementConstraintMember":
                        # Issue #186: `require constraint { ... }` /
                        # `assume constraint { ... }` members parsed fine
                        # (the grammar kept them, so the package dump still
                        # carried the text) but reached no arm here, so the
                        # Requirement element dropped them and its own
                        # dump() lost them on round trip.
                        self._extract_constraint_member(item.child)
                    elif child_class == "SubjectMember":
                        self._extract_subject_member(item.child)
                    elif child_class == "ActorMember":
                        # Issue #105: surface the actor instead of dropping it.
                        actor = Actor().load_from_grammar(item.child)
                        actor.parent = self
                        self.children.append(actor)
                    elif child_class == "StakeholderMember":
                        # Issue #118: `stakeholder boss : Person;` in a
                        # requirement body is legal grammar but reached no
                        # arm, so it vanished from the model with no
                        # diagnostic.  Stakeholder wraps a plain Usage like
                        # Actor does.
                        stakeholder = Stakeholder().load_from_grammar(item.child)
                        stakeholder.parent = self
                        self.children.append(stakeholder)
                    elif child_class == "FramedConcernMember":
                        # Issue #127: `frame concern c;` parsed fine but
                        # reached no arm here, so the concern vanished from
                        # the model even though the grammar (and therefore
                        # dump()) carried it.  Record the name for
                        # navigation and the member text for the
                        # element-level dump().
                        framed = getattr(item.child, "child", None)
                        framed_name = self._framed_concern_name(framed)
                        if framed_name:
                            self.framed_concerns.append(framed_name)
                        self._framed_concern_dumps.append(item.child.dump())
                    elif child_class == "RequirementVerificationMember":
                        self._extract_verification_member(item.child)

        self._extract_specialization_info(grammar)

        # Issue #23: `satisfy R by S;` loads as a Requirement element whose
        # grammar is a SatisfyRequirementUsage; the endpoints lived only on
        # the grammar object (traceability already read them there).
        if grammar.__class__.__name__ == "SatisfyRequirementUsage":
            ors = getattr(grammar, "ors", None)
            if ors is not None:
                req_ref = ors.dump().strip().rstrip(";").strip()
                self.requirement = req_ref or None
            ssm = getattr(grammar, "ssm", None)
            if ssm is not None:
                subj = ssm.dump().strip().rstrip(";").strip()
                if subj and subj not in self.satisfying:
                    self.satisfying.append(subj)

        # Issue #24: `#M` prefix metadata (`#M requirement def R;`)
        _pm = getattr(getattr(grammar, "prefix", None), "prefixMetadata", None)
        for mf in _pm or []:
            self._attach_metadata_feature(mf, is_prefix=True)

        return self

    @property
    def is_satisfy(self) -> bool:
        """True when this element wraps a ``satisfy`` usage."""
        return (
            getattr(self, "grammar", None) is not None
            and self.grammar.__class__.__name__ == "SatisfyRequirementUsage"
        )

    def satisfy_elements(self):
        """The `by` subjects resolved to elements (unambiguous names only)."""
        if self.is_satisfy:
            return _resolve_names_to_elements(self, self.satisfying)
        return []

    @staticmethod
    def _framed_concern_name(framed):
        """Name of a ``FramedConcernUsage`` grammar node (issue #127).

        Alt 1 (``frame concern c;``, ``frame concern c :> Safety;``) carries
        the name in its ``constraintUsageDeclaration``; the reference-first
        alt 0 (``frame concern :> SafetyConcern;``) has no declaration, so
        the reference text is the closest thing to a name.
        """
        if framed is None:
            return None
        decl = getattr(framed, "declaration", None)
        if decl is not None:
            node = getattr(decl, "declaration", None) or decl
            ident = getattr(node, "identification", None)
            if ident is not None:
                name = getattr(ident, "declaredName", None)
                if name:
                    return name
        ors = getattr(framed, "owned_reference_subsetting", None)
        if ors is not None and hasattr(ors, "dump"):
            text = (ors.dump() or "").strip().rstrip(";").strip()
            if text and text != ":>":
                return text
        return None

    def _extract_constraint_member(self, member):
        """Extract the expression of a ``require``/``assume`` constraint
        member into ``req_constraints`` / ``assume_constraints`` (issue #186).

        The grammar keeps the member text (``member.child`` is the
        ``RequirementConstraintUsage``); here we surface the constraint
        expression itself as a string so the element-level ``dump()`` can
        re-emit it and consumers can read it off the Requirement object.
        """
        kind = getattr(member, "kind", None)
        usage = getattr(member, "child", None)
        if usage is None:
            return
        expr = None
        if getattr(usage, "reference", None) is not None:
            # Reference form: `require constraint <ref>;`
            expr = usage.reference.dump().strip()
        else:
            body = getattr(usage, "body", None)
            if body is not None:
                # CalculationBody dumps as `{ ... }`; keep the inner text.
                text = body.dump().strip()
                if text.startswith("{") and text.endswith("}"):
                    text = text[1:-1].strip()
                # Normalize line breaks/indentation inside the braces to
                # single spaces (`{ a <= b }` dumps multi-line).
                expr = " ".join(text.split())
        if not expr:
            return
        if kind is not None and kind.requirement is False:
            self.assume_constraints.append(expr)
        else:
            self.req_constraints.append(expr)

    def _extract_subject_member(self, subject_member):
        """Extract (name, type) from a SubjectMember grammar object (v0.62.0).

        ``subject v : Vehicle;`` → ("v", "Vehicle"); anonymous
        ``subject : Vehicle;`` → ("Vehicle", "Vehicle") so traceability
        reports still have a usable identifier.
        """
        try:
            usage = subject_member.child  # SubjectUsage
            usage_child = getattr(usage, "child", None)  # Usage
            if usage_child is None:
                return
            name = None
            typed = None
            decl = getattr(usage_child, "declaration", None)
            feat = getattr(decl, "declaration", None)
            ident = getattr(feat, "identification", None)
            if ident is not None:
                name = getattr(ident, "declaredName", None)
            # Declared type lives in FeatureDeclaration.specialization
            # (FeatureSpecializationPart dumping like ": Vehicle").
            spec = getattr(feat, "specialization", None)
            if spec is not None and hasattr(spec, "dump"):
                text = (spec.dump() or "").strip().rstrip(";").strip()
                if text.startswith(":"):
                    text = text[1:].strip()
                typed = text or None
            if name or typed:
                self.subject = (name or typed, typed)
        except Exception as e:
            print(f"[Requirement._extract_subject_member] {e}")

    def _extract_verification_member(self, verification_member):
        """Extract the verified target from a `verify <ref>` member (v0.62.0)."""
        try:
            child = verification_member.child
            if child is None:
                return
            target = None
            if getattr(child, "ors", None) is not None:
                target = child.ors.dump().strip()
            elif getattr(child, "declaration", None) is not None:
                target = _declaration_name(child.declaration)
            if target:
                self.verified_by.append(target)
        except Exception as e:
            print(f"[Requirement._extract_verification_member] {e}")

    def _extract_nested_requirements(self, def_body_item):
        """Find nested requirement usages/definitions inside a DefinitionBodyItem.

        Traversal path (per grammar/classes.py):
            DefinitionBodyItem
              -> OccurrenceUsageMember | NonOccurrenceUsageMember | DefinitionMember
                -> OccurrenceUsageElement | NonOccurrenceUsageElement | DefinitionElement
                  -> BehaviorUsageElement | StructureUsageElement | <Definition>
                    -> RequirementUsage | RequirementDefinition | ...

        Only RequirementUsage and RequirementDefinition are instantiated as
        children; other nested element types are ignored (future work).
        """
        for member in getattr(def_body_item, "children", []) or []:
            for element in getattr(member, "children", []) or []:
                inner = getattr(element, "children", None)
                if inner is None:
                    continue
                # OccurrenceUsageElement / NonOccurrenceUsageElement wrap a
                # single child class in `.children`; DefinitionElement wraps
                # a Definition subclass in `.children`.
                target = getattr(inner, "children", None) or inner
                target_cls = (
                    target.__class__.__name__ if not isinstance(target, list) else None
                )

                if target_cls == "RequirementUsage":
                    c = Requirement().load_from_grammar(target)
                    c.parent = self
                    self.children.append(c)
                elif target_cls == "RequirementDefinition":
                    c = Requirement(definition=True).load_from_grammar(target)
                    c.parent = self
                    self.children.append(c)
                elif target_cls in (
                    "SatisfyRequirementUsage",
                    "VerifyRequirementUsage",
                ):
                    # satisfy members are extracted from the grammar
                    # dicts by traceability/semantic (nested verify
                    # members ride _extract_verification_member); no
                    # Requirement child belongs here.
                    pass
                elif target_cls == "AttributeUsage":
                    # Issue #130: `attribute x;` inside a requirement body
                    # arrived as AttributeUsage, which had no arm here, so
                    # the attribute never reached `children` and
                    # `req_attributes` stayed empty; dump() then dropped the
                    # declaration entirely.  Both are populated so the
                    # model-side API and the text agree.
                    attr = Attribute().load_from_grammar(target)
                    attr.parent = self
                    self.children.append(attr)
                    self.req_attributes.append(
                        (attr.name, getattr(attr, "_typed_by_name", None))
                    )
                elif target_cls and "Requirement" in target_cls:
                    print(
                        f"[Requirement] Unhandled nested requirement type: {target_cls}"
                    )

    def _extract_doc_from_body_item(self, def_body_item):
        """Find a Documentation node inside a DefinitionBodyItem and set self.doc.

        Traversal path (per grammar/classes.py):
            DefinitionBodyItem
              -> DefinitionMember          (other member types hold requirements, not docs)
                -> DefinitionElement
                  -> AnnotatingElement
                    -> Documentation  (stored as .children, single object)
        """
        for member in getattr(def_body_item, "children", []) or []:
            if member.__class__.__name__ != "DefinitionMember":
                continue
            for element in getattr(member, "children", []) or []:
                for ae in getattr(element, "children", []) or []:
                    if ae.__class__.__name__ != "AnnotatingElement":
                        continue
                    doc = getattr(ae, "children", None)
                    if doc is None:
                        continue
                    doc_cls = doc.__class__.__name__
                    if doc_cls in ("Documentation", "CommentSysML"):
                        text = _comment_body_to_text(getattr(doc, "body", ""))
                        if text:
                            self.doc = text


def _apply_member_visibility(member, inner):
    """Carry a body member's `MemberPrefix` visibility onto the flattened
    inner grammar object so the semantic dispatch can stamp it on the
    element (v0.100.1, issue #25: `private ref #M z1;`).

    The member wrapper (NonOccurrenceUsageMember/DefinitionMember class)
    holds ``prefix``; the flatten drops wrappers, so copy the object.
    """
    if member is None or inner is None:
        return
    mp = getattr(member, "prefix", None)
    if mp is not None and mp.__class__.__name__ == "MemberPrefix":
        try:
            setattr(inner, "_member_visibility", mp)
        except Exception:  # pragma: no cover
            pass


def _mark_variant_chain(obj):
    """Depth-mark an object chain as belonging to a variant member (v0.99.0).

    The body flatten tags the flattened class object AND every single-child
    descendant so the semantic loader (which receives an inner object of
    that chain) can set ``is_variant``.
    """
    seen = 0
    cur = obj
    while cur is not None and seen < 12:
        try:
            setattr(cur, "_sysml_variant_member", True)
        except Exception:  # pragma: no cover
            pass
        seen += 1
        nxt = getattr(cur, "children", None)
        if isinstance(nxt, list) and len(nxt) == 1:
            cur = nxt[0]
        elif isinstance(nxt, list) and nxt:
            # multiple children: mark each subtree head too
            for x in nxt:
                try:
                    setattr(x, "_sysml_variant_member", True)
                except Exception:  # pragma: no cover
                    pass
            cur = None
        else:
            cur = nxt


def _comment_body_to_text(body):
    """Extract plain text from a SysML comment body like '/* ... */'.

    Strips the comment delimiters and the leading '*' marker from each line,
    then collapses to non-empty lines joined by newlines.
    """
    if not body:
        return None
    s = body.strip()
    if s.startswith("/*"):
        s = s[2:]
    if s.endswith("*/"):
        s = s[:-2]
    lines = []
    for line in s.splitlines():
        line = line.strip()
        if line.startswith("*"):
            line = line[1:].lstrip()
        if line:
            lines.append(line)
    return "\n".join(lines) if lines else None


def _body_item_holds_dependency(item):
    """True when a definition-body grammar item is a direct dependency
    member (issue #246).

    The dependency reaches the member through the
    ``DefinitionBodyItem -> DefinitionMember -> DefinitionElement ->
    Dependency`` chain only; members nested deeper than that belong to
    nested elements (each with a body of its own) and must not be
    treated as members of the outer body.
    """
    if type(item).__name__ != "DefinitionBodyItem":
        return False
    for member in getattr(item, "children", None) or []:
        for element in getattr(member, "children", None) or []:
            if type(element).__name__ != "DefinitionElement":
                continue
            for dep in getattr(element, "children", None) or []:
                if type(dep).__name__ == "Dependency":
                    return True
    return False


def _collect_dependency_body_items(grammar, subgrammar):
    """Collect the Dependency-carrying items of a definition body before
    the children-driven rebuild replaces it (issue #246).

    A ``dependency`` member never becomes a semantic child, so
    ``Usage._ensure_body`` erases it whenever the rebuilt body is
    non-empty (any usage/action sibling, or a doc/annotation sibling).
    The body about to be replaced may live at
    ``grammar.<subgrammar>.body`` (definitions),
    ``grammar.<subgrammar>.completion.body.body`` (usage completions) or
    ``grammar.body`` (views); duplicates are removed by identity in case
    more than one slot aliases the same item.
    """
    target = getattr(grammar, subgrammar, None) if subgrammar else None
    candidates = (
        getattr(
            getattr(getattr(target, "completion", None), "body", None), "body", None
        ),
        getattr(target, "body", None),
        getattr(grammar, "body", None),
    )
    items, seen = [], set()
    for body in candidates:
        for item in getattr(body, "children", None) or []:
            key = id(item)
            if key in seen or not _body_item_holds_dependency(item):
                continue
            seen.add(key)
            items.append(item)
    return items


def _annotation_body_item(annotating, body_item_name="DefinitionBodyItem"):
    """Serialize a doc/comment grammar object back into a body-item dict.

    Issues #177-#179, #183: the annotating element is re-emitted exactly
    as parsed (kind, identification name, locale and the verbatim comment
    body), so ``dump()`` never turns a ``comment`` into a ``doc``, never
    drops an empty comment, and keeps the member's name.
    """
    inner = annotating.get_definition()
    # Issue #179: an anonymous comment rebuilt by the semantic loaders
    # emits the ``comment`` keyword on dump so it cannot be re-read as
    # documentation; raw grammar-tree dumps stay verbatim.
    if (
        annotating.__class__.__name__ == "CommentSysML"
        and inner.get("identification") is None
    ):
        inner["force_keyword"] = True
    return {
        "name": body_item_name,
        "ownedRelationship": [
            {
                "name": "DefinitionMember",
                "prefix": None,
                "ownedRelatedElement": [
                    {
                        "name": "DefinitionElement",
                        "ownedRelatedElement": {
                            "name": "AnnotatingElement",
                            "ownedRelatedElement": inner,
                        },
                    }
                ],
            }
        ],
    }


def _merge_annotations(items, annotations, make_item):
    """Interleave doc/comment annotation items into ``items`` in source order.

    ``annotations`` is a list of ``(position, grammar_object)`` entries
    where position counts the elements serialized *before* the annotation
    in the source body; entries at the same position keep record order and
    positions past the end append at the tail.
    """
    if not annotations:
        return items
    by_pos = {}
    for pos, annotating in annotations:
        by_pos.setdefault(pos, []).append(annotating)
    merged = []
    for index, item in enumerate(items):
        for annotating in by_pos.pop(index, []):
            merged.append(make_item(annotating))
        merged.append(item)
    for pos in sorted(by_pos):
        for annotating in by_pos[pos]:
            merged.append(make_item(annotating))
    return merged


class Message(Usage):
    sysml_type = "message"

    def __init__(self, name=None, from_port=None, to_port=None, of_type=None):
        """Create a message.

        Args:
            name: Optional message name
            from_port: Source port/part path (e.g., 'sensor')
            to_port: Target port/part path (e.g., 'controller')
            of_type: Optional item type (e.g., 'SensorData')
        """
        # Base-Usage state — see Requirement.__init__ (v0.82.0).
        Usage.__init__(self)
        # v0.101.0 (issue #27): anonymous members keep name=None
        self.name = name
        self.children = []
        self.typedby = None
        self.parent = None
        self.grammar = None
        self.from_port = from_port
        self.to_port = to_port
        self.of_type = of_type

    def set_from(self, from_port):
        """Set the source of the message.

        Args:
            from_port: Source path string or element with .name
        """
        _touch()  # issue #304: parse tree is stale
        self.from_port = (
            from_port.name if hasattr(from_port, "name") else str(from_port)
        )
        return self

    def set_to(self, to_port):
        """Set the target of the message.

        Args:
            to_port: Target path string or element with .name
        """
        _touch()  # issue #304: parse tree is stale
        self.to_port = to_port.name if hasattr(to_port, "name") else str(to_port)
        return self

    def set_of(self, of_type):
        """Set the item type of the message.

        Args:
            of_type: Item type string or element with .name
        """
        _touch()  # issue #304: parse tree is stale
        self.of_type = of_type.name if hasattr(of_type, "name") else str(of_type)
        return self

    def dump(self):
        parts = ["message"]

        # Name (if not a UUID)
        name_str = getattr(self, "name", "") or ""
        try:
            import uuid as _uuid

            _uuid.UUID(name_str)
            # It's a UUID - anonymous message, skip name
        except ValueError:
            parts.append(name_str)

        if self.of_type:
            parts.append(f"of {self.of_type}")

        if self.from_port and self.to_port:
            parts.append(f"from {self.from_port} to {self.to_port}")
        elif self.to_port:
            parts.append(f"to {self.to_port}")

        return " ".join(parts) + ";"

    def load_from_grammar(self, grammar):
        """Load message from a parsed grammar object.

        Parameters
        ----------
        grammar : Message
            Parsed grammar object.

        Returns
        -------
        Message
            Self for chaining.
        """
        self.grammar = grammar
        if hasattr(grammar, "declaration") and grammar.declaration:
            decl = grammar.declaration
            if hasattr(decl, "declaration") and decl.declaration:
                inner_decl = decl.declaration
                if hasattr(inner_decl, "declaration") and inner_decl.declaration:
                    feat_decl = inner_decl.declaration
                    if (
                        hasattr(feat_decl, "identification")
                        and feat_decl.identification
                    ):
                        self.name = feat_decl.identification.declaredName
            # v0.97: the from/to refs + the 'of' payload - classes
            # MessageDeclaration carries from_event/to_event (each a
            # MessageEventMember of OwnedReferenceSubsetting children)
            # and of_item (the payload name string)
            for attr, target in (
                ("from_event", self.set_from),
                ("to_event", self.set_to),
            ):
                ev = getattr(decl, attr, None)
                if ev is None:
                    continue
                names = []
                for me_child in getattr(ev, "children", None) or []:
                    for c in getattr(me_child, "children", None) or []:
                        rf = getattr(c, "referencedFeature", None)
                        if rf is not None:
                            names.append(rf.dump())
                if names:
                    target(".".join(names))
            of = getattr(decl, "of_item", None)
            if of:
                self.of_type = (
                    of if isinstance(of, str) else (getattr(of, "declaredName", None))
                )

        return self


class _BehaviorUsage(Usage):
    """Base class for behavior-style usages (state, action, etc.).

    These get wrapped in BehaviorUsageElement rather than StructureUsageElement.
    """

    # Subclasses should set _is_definition_grammar based on grammar class
    _is_definition_grammar = False

    def _get_definition(self, child=None):
        # Determine if this is a definition or usage based on grammar class name
        grammar_cls_name = type(self.grammar).__name__
        is_def = grammar_cls_name.endswith("Definition")

        if is_def:
            package = self.behavior_definition_dump(child)
        else:
            package = self.usage_dump(child)

        if child is None:
            package = {
                "name": "PackageBodyElement",
                "ownedRelationship": [package],
                "prefix": None,
            }
        return package

    def usage_dump(self, child):
        # This is a behavior usage, not a structure usage.
        package = {
            "name": "BehaviorUsageElement",
            "ownedRelationship": self.grammar.get_definition(),
        }
        package = {"name": "OccurrenceUsageElement", "ownedRelatedElement": package}

        if child == "DefinitionBody":
            package = {
                "name": "OccurrenceUsageMember",
                "prefix": None,
                "ownedRelatedElement": [package],
            }
            package = {"name": "DefinitionBodyItem", "ownedRelationship": [package]}
        else:
            package = {"name": "UsageElement", "ownedRelatedElement": package}
            package = {
                "name": "PackageMember",
                "ownedRelatedElement": package,
                "prefix": None,
            }
        return package

    def behavior_definition_dump(self, child):
        package = {
            "name": "DefinitionElement",
            "ownedRelatedElement": self.grammar.get_definition(),
        }

        if child == "DefinitionBody":
            package = {
                "name": "DefinitionMember",
                "prefix": None,
                "ownedRelatedElement": [package],
            }
            package = {"name": "DefinitionBodyItem", "ownedRelationship": [package]}
        else:
            package = {
                "name": "PackageMember",
                "ownedRelatedElement": package,
                "prefix": None,
            }
        return package


class _NonOccurrenceUsage(Usage):
    """Base class for non-occurrence usages (attribute, calculation, constraint, etc.).

    These get wrapped in NonOccurrenceUsageElement rather than StructureUsageElement.
    """

    def _get_definition(self, child=None):
        grammar_cls_name = type(self.grammar).__name__
        is_def = grammar_cls_name.endswith("Definition")

        if is_def:
            package = self.nonocc_definition_dump(child)
        else:
            package = self.usage_dump(child)

        if child is None:
            package = {
                "name": "PackageBodyElement",
                "ownedRelationship": [package],
                "prefix": None,
            }
        return package

    def usage_dump(self, child):
        # Add packaging for non-occurrence usage
        package = {
            "name": "NonOccurrenceUsageElement",
            "ownedRelatedElement": self.grammar.get_definition(),
        }

        if child == "DefinitionBody":
            package = {
                "name": (
                    "VariantUsageMember"
                    if getattr(self, "is_variant", False)
                    else "NonOccurrenceUsageMember"
                ),
                "prefix": None,
                "ownedRelatedElement": [package],
            }
            package = {"name": "DefinitionBodyItem", "ownedRelationship": [package]}
        else:
            package = {"name": "UsageElement", "ownedRelatedElement": package}
            package = {
                "name": "PackageMember",
                "ownedRelatedElement": package,
                "prefix": None,
            }
        return package

    def nonocc_definition_dump(self, child):
        package = {
            "name": "DefinitionElement",
            "ownedRelatedElement": self.grammar.get_definition(),
        }

        if child == "DefinitionBody":
            package = {
                "name": "DefinitionMember",
                "prefix": None,
                "ownedRelatedElement": [package],
            }
            package = {"name": "DefinitionBodyItem", "ownedRelationship": [package]}
        else:
            package = {
                "name": "PackageMember",
                "ownedRelatedElement": package,
                "prefix": None,
            }
        return package


class Transition(Searchable):
    """Represents a state machine transition.

    Also a :class:`~sysmlpy.navigate.Searchable`, so ``find``/``find_all`` and
    ``isinstance(x, Searchable)`` agree with ``state.transitions`` (issue #126
    item 3: transitions were invisible to the search API).  It has no SysML
    children of its own.

    Attributes:
        name: Transition name (if any)
        source: Source state name (for explicit transitions)
        trigger: Trigger event (accept parameter)
        guard: Guard condition expression
        target: Target state name
        effect: Effect action
        is_entry: Whether this is an entry transition
        parent: Parent State element
    """

    sysml_type = "transition"
    is_definition = False

    def __init__(self):
        self.name = None
        self.source = None
        self.trigger = None
        self.guard = None
        self.target = None
        self.effect = None
        self.is_entry = False
        self.children = []
        self.grammar = None
        self.parent = None
        self.typed_by_name = None

    def load_from_grammar(self, grammar, is_entry=False):
        """Load transition from grammar element.

        Args:
            grammar: TargetTransitionUsage, EntryTransitionMember, TransitionUsageMember, or similar
            is_entry: Whether this is an entry transition
        """
        self.grammar = grammar
        self.is_entry = is_entry

        if grammar.__class__.__name__ == "EntryTransitionMember":
            self.is_entry = True
            self._load_from_entry_transition(grammar)
        elif grammar.__class__.__name__ == "TargetTransitionUsageMember":
            self._load_from_target_transition(grammar)
        elif grammar.__class__.__name__ == "TargetTransitionUsage":
            self._load_from_target_transition_usage(grammar)
        elif grammar.__class__.__name__ == "TransitionUsageMember":
            self._load_from_transition_usage_member(grammar)

        return self

    def _load_from_transition_usage_member(self, member):
        """Load from TransitionUsageMember (explicit `transition name first X then Y;`)."""
        if hasattr(member, "children") and member.children:
            usage = member.children
            if (
                hasattr(usage, "__class__")
                and usage.__class__.__name__ == "TransitionUsage"
            ):
                self._load_from_transition_usage(usage)

    def _load_from_transition_usage(self, usage):
        """Load from TransitionUsage."""
        # Extract name from declaration
        if hasattr(usage, "declaration") and usage.declaration:
            decl = usage.declaration
            while hasattr(decl, "declaration") and not hasattr(decl, "identification"):
                decl = decl.declaration
            if hasattr(decl, "identification") and decl.identification:
                self.name = decl.identification.declaredName

        # Extract source and target from ownedRelationship
        if hasattr(usage, "children"):
            for child in usage.children:
                child_name = child.__class__.__name__
                if child_name == "TransitionSourceMember":
                    self._extract_source(child)
                elif child_name == "TransitionSuccessionMember":
                    self._extract_target(child)
                elif child_name == "TriggerActionMember":
                    self._extract_trigger(child)
                elif child_name == "GuardExpressionMember":
                    self._extract_guard(child)
                elif child_name == "EffectBehaviorMember":
                    self._extract_effect(child)

    def _extract_source(self, source_member):
        """Extract source from TransitionSourceMember."""
        if hasattr(source_member, "children") and source_member.children:
            qname = source_member.children
            if isinstance(qname, list):
                qname = qname[0]
            if hasattr(qname, "names"):
                self.source = ".".join(qname.names)

    def _load_from_entry_transition(self, entry_member):
        """Load from EntryTransitionMember."""
        if hasattr(entry_member, "children") and entry_member.children:
            child = entry_member.children
            if child.__class__.__name__ == "GuardedTargetSuccession":
                self._load_from_guarded_succession(child)
            elif child.__class__.__name__ == "TransitionSuccession":
                self._extract_target_from_succession(child)

    def _load_from_target_transition(self, target_member):
        """Load from TargetTransitionUsageMember."""
        if hasattr(target_member, "children") and target_member.children:
            usage = target_member.children
            if (
                hasattr(usage, "__class__")
                and usage.__class__.__name__ == "TargetTransitionUsage"
            ):
                self._load_from_target_transition_usage(usage)

    def _load_from_target_transition_usage(self, usage):
        """Load from TargetTransitionUsage."""
        if hasattr(usage, "children"):
            for child in usage.children:
                child_name = child.__class__.__name__
                if child_name == "TriggerActionMember":
                    self._extract_trigger(child)
                elif child_name == "GuardExpressionMember":
                    self._extract_guard(child)
                elif child_name == "EffectBehaviorMember":
                    self._extract_effect(child)
                elif child_name == "TransitionSuccessionMember":
                    self._extract_target(child)

    def _load_from_guarded_succession(self, guarded):
        """Load from GuardedTargetSuccession."""
        if hasattr(guarded, "children"):
            for child in guarded.children:
                if child.__class__.__name__ == "GuardExpressionMember":
                    self._extract_guard(child)
                elif child.__class__.__name__ == "TransitionSuccessionMember":
                    self._extract_target(child)

    def _extract_trigger(self, trigger_member):
        """Extract trigger from TriggerActionMember."""
        if hasattr(trigger_member, "children") and trigger_member.children:
            trigger = trigger_member.children
            if hasattr(trigger, "children") and trigger.children:
                accept_param = trigger.children
                if hasattr(accept_param, "children"):
                    for param in accept_param.children:
                        if param.__class__.__name__ == "PayloadParameterMember":
                            if hasattr(param, "children") and param.children:
                                payload = param.children
                                # PayloadParameter can have .children (PayloadFeature) or .identification
                                if hasattr(payload, "children") and payload.children:
                                    feat = payload.children
                                    if (
                                        hasattr(feat, "identification")
                                        and feat.identification
                                    ):
                                        self.trigger = feat.identification.declaredName
                                    elif hasattr(feat, "dump"):
                                        self.trigger = feat.dump()
                                elif (
                                    hasattr(payload, "identification")
                                    and payload.identification
                                ):
                                    self.trigger = payload.identification.declaredName

    def _extract_guard(self, guard_member):
        """Extract guard from GuardExpressionMember."""
        if hasattr(guard_member, "children") and guard_member.children:
            self.guard = guard_member.children.dump()

    def _extract_effect(self, effect_member):
        """Extract effect from EffectBehaviorMember.

        Issue #121: the member wraps a single ``EffectBehaviorUsage`` (a list
        in some grammar revisions), and that wrapper never carries a
        ``declaration`` of its own — the performed action hangs off its
        ``usage`` child. Guarding on the wrapper's attribute left
        ``self.effect`` at None even though ``dump()`` re-emitted the text.
        """
        payload = getattr(effect_member, "children", None)
        if isinstance(payload, list):
            payload = payload[0] if payload else None
        if payload is None:
            return
        for candidate in (getattr(payload, "usage", None), payload):
            if candidate is None:
                continue
            node = getattr(candidate, "declaration", None)
            if node is None:
                node = candidate
            dump = getattr(node, "dump", None)
            if not callable(dump):
                continue
            text = (dump() or "").strip()
            if text:
                self.effect = text
                return

    def _extract_target(self, succession_member):
        """Extract target from TransitionSuccessionMember."""
        if hasattr(succession_member, "children") and succession_member.children:
            succession = succession_member.children
            if hasattr(succession, "children") and succession.children:
                self._extract_target_from_succession(succession)

    def _extract_target_from_succession(self, succession):
        """Extract target from TransitionSuccession."""
        if hasattr(succession, "children") and succession.children:
            connector = succession.children
            if hasattr(connector, "children"):
                target_list = connector.children
                if isinstance(target_list, list) and target_list:
                    target = target_list[0]
                    if hasattr(target, "dump"):
                        self.target = target.dump()
                elif hasattr(target_list, "dump"):
                    self.target = target_list.dump()

    def __repr__(self):
        parts = []
        if self.trigger:
            parts.append(f"trigger={self.trigger!r}")
        if self.guard:
            parts.append(f"guard={self.guard!r}")
        if self.target:
            parts.append(f"target={self.target!r}")
        if self.is_entry:
            parts.append("entry=True")
        return f"Transition({', '.join(parts)})"


class _PerformedActionGrammar:
    """``do action run { ... }`` seen as a single action usage (issue #138).

    ``entry``/``exit``/``do`` members wrap a ``StateActionUsage``, whose
    ``pau`` holds the performed action's declaration and whose ``body`` holds
    its statements.  ``Action.load_from_grammar()`` wants both on one object,
    so this shim joins them.
    """

    def __init__(self, usage):
        performed = getattr(usage, "pau", None)
        declaration = getattr(performed, "declaration", None)
        # ``PerformActionUsageDeclaration`` wraps the ``UsageDeclaration`` that
        # actually carries the name; unwrap it so the generic loader's
        # ``declaration.declaration.identification`` path finds it.
        for child in getattr(declaration, "children", None) or ():
            if getattr(child, "declaration", None) is not None:
                declaration = child
                break
        self.declaration = declaration
        self.body = getattr(usage, "body", None)
        self.prefix = getattr(usage, "prefix", None)
        self.keyword = "action"

    def dump(self):
        return ""


class State(_BehaviorUsage):
    sysml_type = "state"
    """SysML v2 State Machine state usage/definition.
    
    Usage:
        State()                              # state ;
        State(name='Idle')                   # state Idle;
        State(definition=True, name='Mode')  # state def Mode;
    """

    def _search_extras(self):
        """Expose ``transitions`` to ``find``/``find_all``/``traverse`` (issue #126 item 3).

        Transitions are parsed into ``self.transitions`` rather than
        ``self.children`` so that ``dump()`` and the child-count accessors keep
        describing only SysML members.  Search, however, is about "everything
        reachable from here", and a state machine's edges are exactly that.
        """
        return list(getattr(self, "transitions", []))

    def __init__(self, definition=False, name=None, shortname=None):
        """Initialize a State usage or definition.

        Parameters
        ----------
        definition : bool
            If True, creates a StateDefinition. Otherwise creates StateUsage.
        name : str, optional
            Element name.
        shortname : str, optional
            Abbreviated name.
        """
        Usage.__init__(self)
        if definition:
            self.grammar = StateDefinition()
        else:
            self.grammar = StateUsage()

        self.transitions = []
        self.entry_actions = []
        self.exit_actions = []
        self.do_actions = []

        if name is not None:
            self._set_name(name)
        if shortname is not None:
            self._set_name(shortname, short=True)

    def load_from_grammar(self, grammar):
        """Load state from grammar, extracting nested states, transitions, and actions."""
        self.grammar = grammar
        self.children = []
        self.transitions = []
        self.entry_actions = []
        self.exit_actions = []
        self.do_actions = []

        # Extract name
        if hasattr(grammar, "declaration") and grammar.declaration:
            decl = grammar.declaration
            # Handle nested declaration structure
            while hasattr(decl, "declaration") and not hasattr(decl, "identification"):
                decl = decl.declaration
            if hasattr(decl, "identification") and decl.identification:
                self.name = decl.identification.declaredName

        self._extract_specialization_info(grammar)

        # Extract nested states, transitions, and actions from body
        # StateDefinition: grammar.body -> StateDefBody -> children -> StateBodyPart -> children -> items
        # StateUsage: grammar.body -> StateUsageBody -> children -> StateDefBody -> children -> StateBodyPart -> children -> items
        body = getattr(grammar, "body", None)
        if body is None:
            return self

        # Handle StateUsageBody wrapper (has .children -> StateDefBody)
        body_type = body.__class__.__name__
        if body_type == "StateUsageBody":
            body = body.children
        if body is None:
            return self

        if not hasattr(body, "children"):
            return self

        state_body_part = body.children
        if state_body_part is None:
            return self

        if hasattr(state_body_part, "children"):
            items = state_body_part.children
        elif isinstance(state_body_part, list):
            items = state_body_part
        else:
            items = []

        if not items:
            return self

        for item in items:
            if not hasattr(item, "children") or not item.children:
                continue
            # Each StateBodyItem can have multiple members (e.g., state + transition)
            for member in item.children:
                member_name = member.__class__.__name__

                if member_name in ("Documentation", "CommentSysML"):
                    # Issue #122: the state body loader hand-rolls its
                    # dispatch and never routed comments through
                    # _load_body_members, so ``doc`` stayed None while
                    # dump() still re-emitted the comment.
                    text = _comment_body_to_text(getattr(member, "body", ""))
                    if text:
                        self.doc = text
                elif member_name == "BehaviorUsageMember":
                    self._extract_state_from_behavior_member(member)
                elif member_name == "TargetTransitionUsageMember":
                    self._extract_transition(member)
                elif member_name == "EntryTransitionMember":
                    self._extract_entry_transition(member)
                elif member_name == "TransitionUsageMember":
                    self._extract_transition(member)
                elif member_name == "EntryActionMember":
                    self._extract_entry_action(member)
                elif member_name == "ExitActionMember":
                    self._extract_exit_action(member)
                elif member_name == "DoActionMember":
                    self._extract_do_action(member)
                elif member_name in (
                    "OccurrenceUsageMember",
                    "NonOccurrenceUsageMember",
                ):
                    # Issue #188/#190: `view v;` / `attribute x;` inside a
                    # state body ride StateBodyItem ->
                    # (Non)OccurrenceUsageMember wrappers that matched no
                    # branch above, so they never reached children/find().
                    payload = _member_payloads(member)
                    if payload:
                        self._load_body_members(payload)
                elif member_name == "DefinitionMember":
                    # TODO F5: a nested `state def C { ... }` (or any other
                    # definition) inside a state body rides StateBodyItem ->
                    # DefinitionMember -> DefinitionElement -> <Definition>.
                    # Flatten every DefinitionElement's children (the inner
                    # grammar objects — StateDefinition for `state def C`)
                    # into the shared _load_body_members dispatch, which
                    # builds State(definition=True).  Without this arm the
                    # member matched nothing above and the nested state
                    # stayed out of children/find()/sim even though the
                    # grammar-level dump kept it.
                    payload = []
                    for element in getattr(member, "children", None) or []:
                        inner = getattr(element, "children", None)
                        if not isinstance(inner, list):
                            inner = [inner] if inner is not None else []
                        payload.extend(inner)
                    if payload:
                        self._load_body_members(payload)

        return self

    def _extract_state_from_behavior_member(self, behavior_member):
        """Extract nested state from BehaviorUsageMember."""
        if hasattr(behavior_member, "children"):
            for child in behavior_member.children:
                if hasattr(child, "children"):
                    # child is BehaviorUsageElement, its children is the actual usage (StateUsage, etc.)
                    usage = child.children
                    if not usage:
                        continue

                    usage_type = usage.__class__.__name__
                    if usage_type in ("StateUsage", "StateDefinition"):
                        is_def = usage_type == "StateDefinition"
                        nested_state = State(definition=is_def)
                        nested_state.parent = self
                        nested_state.load_from_grammar(usage)
                        self.children.append(nested_state)
                    else:
                        # v0.88.1: non-state usages inside a state body
                        # (``state s1 { action a1 : A; }``) were silently
                        # dropped from the API tree — route through the
                        # shared helper like definition bodies do.
                        nested = _load_behavior_child(self, usage, usage_type)
                        if nested is not None:
                            nested.parent = self
                            self.children.append(nested)

    def _extract_transition(self, target_member):
        """Extract transition from TargetTransitionUsageMember."""
        transition = Transition()
        transition.parent = self
        transition.load_from_grammar(target_member)
        # v0.88.1: typed transitions (``transition t1 : T first ...``)
        # — Transition is not a Usage subclass, so extract the typing
        # inline from the declaration chain
        # (TransitionUsage -> declaration -> FeatureDeclaration).
        inner = getattr(target_member, "children", None)
        if inner is not None:
            fd = getattr(getattr(inner, "declaration", None), "declaration", None)
            fsp = getattr(fd, "specialization", None)
            for fs in getattr(fsp, "specializations", None) or []:
                rel = getattr(fs, "relationship", None)
                if rel is not None and rel.__class__.__name__ == "Typings":
                    tb = getattr(rel, "typing", None)
                    for ft in getattr(tb, "relationships", []) or []:
                        ftype = getattr(getattr(ft, "relationship", None), "type", None)
                        names = getattr(getattr(ftype, "type", None), "names", None)
                        if names:
                            transition.typed_by_name = "::".join(names)
                            break
                if transition.typed_by_name is not None:
                    break
        self.transitions.append(transition)

    def _extract_entry_transition(self, entry_member):
        """Extract entry transition from EntryTransitionMember."""
        transition = Transition()
        transition.parent = self
        transition.load_from_grammar(entry_member, is_entry=True)
        self.transitions.append(transition)

    def _extract_entry_action(self, entry_member):
        """Extract entry action from EntryActionMember."""
        usage = getattr(entry_member, "children", None)
        if usage:
            self.entry_actions.append(usage)
            self._attach_performed_action(usage)

    def _extract_exit_action(self, exit_member):
        """Extract exit action from ExitActionMember."""
        usage = getattr(exit_member, "children", None)
        if usage:
            self.exit_actions.append(usage)
            self._attach_performed_action(usage)

    def _extract_do_action(self, do_member):
        """Extract do action from DoActionMember."""
        usage = getattr(do_member, "children", None)
        if usage:
            self.do_actions.append(usage)
            self._attach_performed_action(usage)

    def _attach_performed_action(self, usage):
        """Load an ``entry``/``exit``/``do`` action as a child (issue #138).

        The grammar node used to be parked in ``entry_actions`` /
        ``exit_actions`` / ``do_actions`` and never turned into a model
        element, so ``find('run')`` and ``extract_traceability()`` could not
        reach the action or anything in its body.  The grammar node stays in
        its list (the dump re-emits it from there); the loaded ``Action`` is
        what search and traversal walk.
        """
        action = Action()
        action.load_from_grammar(_PerformedActionGrammar(usage))
        action.parent = self
        self.children.append(action)
        return action


class Constraint(_NonOccurrenceUsage):
    sysml_type = "constraint"
    """SysML v2 Constraint usage/definition.
    
    Usage:
        Constraint()                              # constraint ;
        Constraint(name='PowerLimit')             # constraint PowerLimit;
        Constraint(definition=True, name='Limit') # constraint def Limit;
    """

    def __init__(self, definition=False, name=None, shortname=None):
        """Initialize a Constraint usage or definition.

        Parameters
        ----------
        definition : bool
            If True, creates a ConstraintDefinition. Otherwise creates ConstraintUsage.
        name : str, optional
            Element name.
        shortname : str, optional
            Abbreviated name.
        """
        Usage.__init__(self)
        if definition:
            self.grammar = ConstraintDefinition()
        else:
            self.grammar = ConstraintUsage()

        Usage.__init__(self)
        if definition:
            self.grammar = ConstraintDefinition()
        else:
            self.grammar = ConstraintUsage()

        if name is not None:
            self._set_name(name)
        if shortname is not None:
            self._set_name(shortname, short=True)

    def textual_representations(self):
        """[(language, text), ...] from `rep language "..." /* ... */` bodies.

        A constraint body expressed in another language (e.g. natural
        language) is a TextualRepresentation inside the CalculationBody.
        The text has the /* */ comment markers stripped.
        """
        out = []
        g = getattr(self, "grammar", None)
        body = getattr(g, "body", None)
        if body is None:
            return out
        for part in getattr(body, "children", []) or []:
            for item in getattr(part, "children", []) or []:
                for abi in getattr(item, "children", []) or []:
                    for ch in getattr(abi, "children", []) or []:
                        if ch.__class__.__name__ == "TextualRepresentation":
                            text = str(ch.body or "")
                            if text.startswith("/*") and text.endswith("*/"):
                                text = text[2:-2].strip()
                            out.append((ch.language or "", text))
        return out

    @property
    def body_text(self):
        """Raw text of the constraint's textual body, or None.

        Populated for natural-language bodies (``rep language "English"
        /* ... */`` and bodies salvaged by the parser's rescue pass).
        """
        reps = self.textual_representations()
        return reps[0][1] if reps else None

    @property
    def body_language(self):
        """Language tag of the constraint's textual body, or None."""
        reps = self.textual_representations()
        return reps[0][0] or None if reps else None


class InterfaceEnd(Usage):
    """One ``end`` member of an interface (issue #29).

    First-class child of an :class:`Interface`, so a consumer sees the end
    in ``iface.children`` instead of only in ``iface.ends``:

    .. code-block:: sysml

        interface def I {
            end e1 : PD [1..*] ::> part1.p;
        }

    -> ``InterfaceEnd(name='e1', typed_by_name='PD', multiplicity='[1..*]',
    reference='part1.p')``.

    ``typed_elements`` / ``reference_elements`` resolve the names-as-written
    against the model (same lazy, unambiguous-only rule as the
    ``*_elements`` endpoint properties from issue #23); resolution is never
    implied by ``load``.
    """

    sysml_type = "interface end"

    def __init__(
        self,
        name=None,
        type_name=None,
        multiplicity=None,
        reference=None,
        is_ordered=False,
        is_nonunique=False,
    ):
        Usage.__init__(self)
        self.name = name
        self.is_definition = False
        self._typed_by_name = type_name
        self.multiplicity = multiplicity
        self.reference = reference
        self.is_ordered = bool(is_ordered)
        self.is_nonunique = bool(is_nonunique)

    def _dump_end(self):
        mult = f" {self.multiplicity}" if self.multiplicity else ""
        typed = f" : {self.typed_by_name}" if self.typed_by_name else ""
        referenced = f" ::> {self.reference}" if self.reference else ""
        return f"end {self.name or ''}{typed}{mult}{referenced};".strip()

    def _get_definition(self, child=None):
        """Serialize as the interface end body item (issue #29)."""
        return _interface_end_body_item(
            self.name,
            self.typed_by_name,
            self.multiplicity,
            self.reference,
            self.is_ordered,
            self.is_nonunique,
            body_item_name=(
                "InterfaceBodyItem"
                if child in (None, "", "InterfaceBody")
                else "DefinitionBodyItem"
            ),
        )

    @property
    def typed_elements(self):
        """The declared type resolved to an element (unambiguous names only)."""
        return _resolve_names_to_elements(
            self, [self.typed_by_name] if self.typed_by_name else []
        )

    @property
    def reference_elements(self):
        """The head of the ``::>`` chain resolved to an element."""
        if not self.reference:
            return []
        head = str(self.reference).split(".")[0]
        return _resolve_names_to_elements(self, [head])


class Connection(Usage):
    sysml_type = "connection"
    """SysML v2 Connection usage/definition.
    
    Usage:
        Connection()                                  # connection ;
        Connection(name='wire')                       # connection wire;
        Connection(definition=True, name='DataLink')  # connection def DataLink;
    """

    def __init__(self, definition=False, name=None, shortname=None):
        """Initialize a Connection usage or definition.

        Parameters
        ----------
        definition : bool
            If True, creates a ConnectionDefinition. Otherwise creates ConnectionUsage.
        name : str, optional
            Element name.
        shortname : str, optional
            Abbreviated name.
        """
        Usage.__init__(self)
        if definition:
            self.grammar = ConnectionDefinition()
        else:
            self.grammar = ConnectionUsage()

        if name is not None:
            self._set_name(name)
        if shortname is not None:
            self._set_name(shortname, short=True)

    def load_from_grammar(self, grammar):
        """Load a parsed connection, keeping the parsed body authoritative.

        The shared loader populates ``children`` (and reads prefix metadata),
        but it models no child for an untyped ``end a;`` — rebuilding the body
        from ``children`` would erase those ends (#98). Marking the body as
        parsed keeps the text verbatim while the read side stays available.
        """
        element = super().load_from_grammar(grammar)
        self._body_loaded_from_grammar = True
        return element

    def _ensure_body(self, subgrammar="usage"):
        """Serialize children into the grammar body, except after a parse."""
        if getattr(self, "_body_loaded_from_grammar", False):
            return self
        return super()._ensure_body(subgrammar)


class Flow(Usage):
    sysml_type = "flow"
    """SysML v2 Flow connection usage/definition.
    
    Usage:
        Flow()                                       # flow ;
        Flow(name='fuelFlow')                        # flow fuelFlow;
        Flow(definition=True, name='WaterFlow')      # flow def WaterFlow;
    """

    def __init__(self, definition=False, name=None, shortname=None):
        """Initialize a Flow connection usage or definition.

        Parameters
        ----------
        definition : bool
            If True, creates a FlowConnectionDefinition. Otherwise creates FlowConnectionUsage.
        name : str, optional
            Element name.
        shortname : str, optional
            Abbreviated name.
        """
        Usage.__init__(self)
        if definition:
            self.grammar = FlowConnectionDefinition()
        else:
            self.grammar = FlowConnectionUsage()

        if name is not None:
            self._set_name(name)
        if shortname is not None:
            self._set_name(shortname, short=True)

    def load_from_grammar(self, grammar):
        """Load a parsed flow, keeping the parsed body authoritative.

        Issue #108: an untyped ``end`` declaration (``end x;``) is not a
        public-API child, so a body rebuilt from ``children`` drops it while
        keeping the sibling members, and ``flow f { end x; attribute a; }``
        reloaded as ``flow f { attribute a; }``. As with connections (#98)
        the parsed body serializes verbatim and the children stay the read
        side of the same text.
        """
        element = super().load_from_grammar(grammar)
        self._body_loaded_from_grammar = True
        return element

    def _ensure_body(self, subgrammar="usage"):
        """Serialize children into the grammar body, except after a parse."""
        if getattr(self, "_body_loaded_from_grammar", False):
            return self
        return super()._ensure_body(subgrammar)


class Calculation(_NonOccurrenceUsage):
    sysml_type = "calculation"
    """SysML v2 Calculation usage/definition.
    
    Usage:
        Calculation()                                   # calc ;
        Calculation(name='computeArea')                 # calc computeArea;
        Calculation(definition=True, name='Distance')   # calc def Distance;
    """

    def __init__(self, definition=False, name=None, shortname=None):
        """Initialize a Calculation usage or definition.

        Parameters
        ----------
        definition : bool
            If True, creates a CalculationDefinition. Otherwise creates CalculationUsage.
        name : str, optional
            Element name.
        shortname : str, optional
            Abbreviated name.
        """
        Usage.__init__(self)
        if definition:
            self.grammar = CalculationDefinition()
        else:
            self.grammar = CalculationUsage()

        if name is not None:
            self._set_name(name)
        if shortname is not None:
            self._set_name(shortname, short=True)

    def load_from_grammar(self, grammar):
        """Load a calc def/usage from grammar, surfacing body members.

        Calc bodies ride ``CalculationBody -> CalculationBodyPart ->
        CalculationBodyItem -> ActionBodyItem`` wrappers that the shared
        body flatten in ``Usage.load_from_grammar`` never cracked, so
        members like ``view v;`` (issue #188) and ``attribute x;`` (issue
        #190) were silently dropped from ``children``/``find()``.
        """
        self.grammar = grammar
        self.children = []
        decl = getattr(grammar, "declaration", None)
        depth = 0
        while decl is not None and not hasattr(decl, "identification") and depth < 8:
            decl = getattr(decl, "declaration", None)
            depth += 1
        ident = getattr(decl, "identification", None) if decl is not None else None
        if ident is not None and getattr(ident, "declaredName", None):
            self.name = ident.declaredName
        self._extract_specialization_info(grammar)
        body = getattr(grammar, "body", None)
        parts = getattr(body, "children", None) if body is not None else None
        if not isinstance(parts, list):
            parts = [parts] if parts is not None else []
        for part in parts:
            items = getattr(part, "children", None)
            if not isinstance(items, list):
                items = [items] if items is not None else []
            for item in items:
                members = getattr(item, "children", None)
                if not isinstance(members, list):
                    members = [members] if members is not None else []
                for member in members:
                    member_name = member.__class__.__name__
                    if member_name in ("Documentation", "CommentSysML"):
                        text = _comment_body_to_text(getattr(member, "body", ""))
                        if text:
                            self.doc = text
                    elif member_name == "ActionBodyItem":
                        # CalculationBodyItem children are ActionBodyItem
                        # wrappers; the actual usage member is one hop
                        # further down (same shape as Action bodies).
                        for inner_member in getattr(member, "children", None) or []:
                            self._load_calc_member(inner_member)
                    else:
                        self._load_calc_member(member)
        return self

    def _load_calc_member(self, member):
        """Add one unwrapped calc-body member as a child (#188/#190)."""
        member_name = member.__class__.__name__
        if member_name in ("Documentation", "CommentSysML"):
            text = _comment_body_to_text(getattr(member, "body", ""))
            if text:
                self.doc = text
        elif member_name in ("OccurrenceUsageMember", "NonOccurrenceUsageMember"):
            payload = _member_payloads(member)
            if payload:
                self._load_body_members(payload)
        elif member_name == "BehaviorUsageMember":
            for element in getattr(member, "children", None) or []:
                usage = getattr(element, "children", None)
                if usage is None or isinstance(usage, list):
                    continue
                nested = _load_behavior_child(self, usage, usage.__class__.__name__)
                if nested is not None:
                    nested.parent = self
                    self.children.append(nested)


class Enumeration(Usage):
    sysml_type = "enumeration"
    """SysML v2 Enumeration definition.
    
    Note: SysML v2 only has EnumerationDefinition, no EnumerationUsage.
    
    Usage:
        Enumeration(name='Color')  # enum def Color;
    """

    def __init__(self, definition=True, name=None, shortname=None):
        """Initialize an Enumeration definition.

        Note: SysML v2 only has EnumerationDefinition, no EnumerationUsage.

        Parameters
        ----------
        definition : bool
            Always True (ignored). Only definitions are supported.
        name : str, optional
            Enumeration name.
        shortname : str, optional
            Abbreviated name.
        """
        Usage.__init__(self)
        # EnumerationDefinition is the only form
        self.grammar = EnumerationDefinition()

        if name is not None:
            self._set_name(name)
        if shortname is not None:
            self._set_name(shortname, short=True)


class EnumeratedValue(Usage):
    sysml_type = "enumerated value"
    """An enumerated value of an `enum def` (v0.100.1, issue #25).

    §7.8.2: enumerated values are owned enumeration usages — `enum def
    Color { red; enum blue; }` carries one child per value.  ``keyword``
    is ``'enum'`` when the member spelled it out, otherwise None.  Values
    are derived members: the enumeration's grammar body keeps the
    serialization, so these children carry no grammar of their own (same
    contract as Verify for `verify R;`).
    """

    def __init__(self, name=None, keyword=None):
        Usage.__init__(self)
        self.grammar = None
        self.name = name
        self.keyword = keyword

    def usage_dump(self, child):
        """Derived-member shape (mirrors the grammar-less Reference dump).

        The owning Enumeration never rebuilds its body from children
        (EnumerationDefinition carries no rebuild target), so this only
        has to be safe when a caller serializes the value directly.
        """
        if self.grammar is None:
            inner = {
                "name": "NonOccurrenceUsageElement",
                "ownedRelatedElement": {
                    "name": "ReferenceUsage",
                    "prefix": None,
                    "usage": {
                        "name": "Usage",
                        "declaration": {
                            "name": "UsageDeclaration",
                            "declaration": {
                                "name": "FeatureDeclaration",
                                "identification": {
                                    "name": "Identification",
                                    "declaredShortName": None,
                                    "declaredName": self.name,
                                },
                                "specialization": None,
                            },
                        },
                    },
                },
            }
        else:
            inner = {
                "name": "NonOccurrenceUsageElement",
                "ownedRelatedElement": self.grammar.get_definition(),
            }
        if child == "DefinitionBody":
            package = {
                "name": "NonOccurrenceUsageMember",
                "prefix": None,
                "ownedRelatedElement": [inner],
            }
            package = {"name": "DefinitionBodyItem", "ownedRelationship": [package]}
        else:
            package = {"name": "UsageElement", "ownedRelatedElement": inner}
            package = {
                "name": "PackageMember",
                "ownedRelatedElement": package,
                "prefix": None,
            }
        return package

    def dump(self, child=None):
        kw = self.keyword + " " if self.keyword else ""
        return f"{kw}{self.name};" if self.name else f"{kw};"


class Allocation(Usage):
    sysml_type = "allocation"
    """SysML v2 Allocation usage/definition.
    
    Allocation represents mapping from one model element to another.
    
    Usage:
        Allocation()                                  # allocation ;
        Allocation(name='alloc1')                     # allocation alloc1;
        Allocation(definition=True, name='AllocSpec') # allocation def AllocSpec;
    """

    def __init__(self, definition=False, name=None, shortname=None):
        """Initialize an Allocation usage or definition.

        Parameters
        ----------
        definition : bool
            If True, creates an AllocationDefinition. Otherwise creates AllocationUsage.
        name : str, optional
            Element name.
        shortname : str, optional
            Abbreviated name.
        """
        Usage.__init__(self)
        if definition:
            self.grammar = AllocationDefinition()
        else:
            self.grammar = AllocationUsage()

        if name is not None:
            self._set_name(name)
        if shortname is not None:
            self._set_name(shortname, short=True)
        #: True when this element was built from a parsed grammar object —
        #  its body is then authoritative for serialization (issue #30)
        self._body_loaded_from_grammar = False

    def load_from_grammar(self, grammar):
        """Load a parsed allocation, keeping the parsed body authoritative."""
        element = super().load_from_grammar(grammar)
        self._body_loaded_from_grammar = True
        return element

    def _ensure_body(self, subgrammar="usage"):
        """Serialize children into the grammar body — except after a parse.

        Issue #30: rebuilding from ``self.children`` loses everything a
        child element does not model — redefinition-carrying ends
        (``end :>> source : Wheel;``, the #23 regression) and inner
        ``allocate a.b to c.d;`` statements.  A parsed allocation therefore
        serializes its parsed body verbatim; the public children are the
        read side of the same text.
        """
        if getattr(self, "_body_loaded_from_grammar", False):
            return self
        return super()._ensure_body(subgrammar)

    # -- endpoints (issue #23) ----------------------------------------------
    def _allocation_ends(self):
        """Endpoint names as written, from ``grammar.connectorPart``.

        The ends have been on the grammar object since issue #5 / PR #6;
        the public model simply never read them.  Names use the connector
        end's own dump text, so chains (``allocate a.p to b.q;``) survive
        as written.
        """
        cp = getattr(self.grammar, "connectorPart", None)
        if cp is None:
            return []
        ends = []
        for member in getattr(getattr(cp, "part", None), "children", None) or []:
            text = member.dump() if hasattr(member, "dump") else str(member)
            text = text.strip().rstrip(";").strip()
            if text:
                ends.append(text)
        return ends

    @property
    def source(self):
        """Allocation source(s): first end of a binary ``allocate``, all
        ends of an n-ary ``allocate (a, b, c);`` (there is no distinguished
        target then)."""
        ends = self._allocation_ends()
        if len(ends) == 2:
            return ends[:1]
        return ends

    @property
    def target(self):
        """Allocation target(s): second end of a binary ``allocate``;
        empty for an n-ary form."""
        ends = self._allocation_ends()
        if len(ends) == 2:
            return ends[1:]
        return []

    @property
    def source_elements(self):
        return _resolve_names_to_elements(self, self.source)

    @property
    def target_elements(self):
        return _resolve_names_to_elements(self, self.target)


class Subject(Usage):
    """Subject usage — ``subject device;`` in a case or requirement body.

    Issue #357: a use case body's ``subject`` member was parsed and dumped but
    never turned into a model child, so the use case owned no namespace at all
    and ``selected :> testCase.specimen;`` reported ``UNDEFINED_SYMBOL``.  The
    requirement side had ``_extract_subject_member``, the case body had
    nothing.  ``self.grammar`` keeps the ``SubjectUsage`` wrapper so ``dump()``
    re-emits the ``subject`` keyword.
    """

    sysml_type = "subject"

    def load_from_grammar(self, grammar):
        """Load the wrapped ``Usage`` grammar, keeping the subject wrapper."""
        if type(grammar).__name__ == "SubjectMember":
            grammar = getattr(grammar, "child", None) or grammar
        inner = getattr(grammar, "child", None)
        if inner is not None and type(inner).__name__ == "Usage":
            super().load_from_grammar(inner)
            self.grammar = grammar
        else:
            super().load_from_grammar(grammar)
            self.keyword = "subject"
        return self


class Actor(Usage):
    """Actor usage — ``actor engineer : Person;`` in a case body.

    Issue #105: the case body used to lose actor declarations entirely.  The
    grammar side now carries them (``ActorMember`` → ``ActorUsage`` → ``Usage``),
    and this element is the public model child; ``self.grammar`` keeps the
    ``ActorUsage`` wrapper so ``dump()`` re-emits the ``actor`` keyword.
    """

    sysml_type = "actor"

    def load_from_grammar(self, grammar):
        """Load the wrapped ``Usage`` grammar, keeping the actor wrapper."""
        if type(grammar).__name__ == "ActorMember":
            grammar = getattr(grammar, "child", None) or grammar
        inner = getattr(grammar, "child", None)
        if inner is not None and type(inner).__name__ == "Usage":
            super().load_from_grammar(inner)
            self.grammar = grammar
        else:
            super().load_from_grammar(grammar)
            self.keyword = getattr(grammar, "actor", None) or "actor"
        return self


class Stakeholder(Usage):
    """Stakeholder usage — ``stakeholder boss : Person;`` in a requirement body.

    Issue #118: ``stakeholder`` was dropped from every requirement body with no
    diagnostic.  Only ``requirementBodyItem`` admits the member in the SysML v2
    grammar, so this is the counterpart of :class:`Actor` on the requirement
    side.  ``self.grammar`` keeps the ``StakeholderUsage`` wrapper so
    ``dump()`` re-emits the ``stakeholder`` keyword.
    """

    sysml_type = "stakeholder"

    def load_from_grammar(self, grammar):
        """Load the wrapped ``Usage`` grammar, keeping the stakeholder wrapper."""
        if type(grammar).__name__ == "StakeholderMember":
            grammar = getattr(grammar, "child", None) or grammar
        inner = getattr(grammar, "child", None)
        if inner is not None and type(inner).__name__ == "Usage":
            super().load_from_grammar(inner)
            self.grammar = grammar
        else:
            super().load_from_grammar(grammar)
            self.keyword = getattr(grammar, "stakeholder", None) or "stakeholder"
        return self


class Metadata(_NonOccurrenceUsage):
    sysml_type = "metadata"
    """SysML v2 Metadata usage/definition.
    
    Metadata attaches additional information to model elements.
    
    Usage:
        Metadata()                                       # metadata ;
        Metadata(name='tag1')                            # metadata tag1;
        Metadata(definition=True, name='AuthorMeta')     # metadata def AuthorMeta;
    """

    def __init__(self, definition=False, name=None, shortname=None):
        """Initialize a Metadata usage or definition.

        Parameters
        ----------
        definition : bool
            If True, creates a MetadataDefinition. Otherwise creates MetadataUsage.
        name : str, optional
            Element name.
        shortname : str, optional
            Abbreviated name.
        """
        Usage.__init__(self)
        if definition:
            self.grammar = MetadataDefinition()
        else:
            self.grammar = MetadataUsage()

        if name is not None:
            self._set_name(name)
        if shortname is not None:
            self._set_name(shortname, short=True)

        # Issue #24: the application record — annotated elements (`about …`)
        # and the metadata body feature values.
        self.annotated = []
        self.values = {}
        self.value_text = {}
        #: feature name -> structured value expression (issue #42)
        self.value_expressions = {}
        #: True when the application was written as a prefix (`#M part def Y;`)
        self.is_prefix = False

    @property
    def annotated_elements(self):
        """The `about` targets resolved to elements (unambiguous only)."""
        return _resolve_names_to_elements(self, self.annotated)

    @property
    def type_name(self):
        """The metadata definition this application instantiates (``M``)."""
        return self._typed_by_name


class Rendering(Usage):
    sysml_type = "rendering"
    """SysML v2 Rendering usage/definition.
    
    Rendering specifies how views should be rendered.
    
    Usage:
        Rendering()                                    # rendering ;
        Rendering(name='myRender')                     # rendering myRender;
        Rendering(definition=True, name='DefRender')   # rendering def DefRender;
    """

    def __init__(self, definition=False, name=None, shortname=None):
        """Initialize a Rendering usage or definition.

        Parameters
        ----------
        definition : bool
            If True, creates a RenderingDefinition. Otherwise creates RenderingUsage.
        name : str, optional
            Element name.
        shortname : str, optional
            Abbreviated name.
        """
        Usage.__init__(self)
        if definition:
            self.grammar = RenderingDefinition()
        else:
            self.grammar = RenderingUsage()

        if name is not None:
            self._set_name(name)
        if shortname is not None:
            self._set_name(shortname, short=True)


def _render_body_items(payload):
    """Return the grammar members inside a ``viewRenderingUsage`` body.

    Issue #81: the explicit form (``rendering name : Type :>> ...
    { ... }``) nests its body under ``payload.rendering_usage.completion
    .body``, while the reference form (``render reference { ... }``)
    carries it on ``payload.body``.
    """
    if payload is None:
        return []
    body = getattr(payload, "body", None)
    if body is None:
        inner = getattr(payload, "rendering_usage", None)
        if inner is None:
            inner = getattr(payload, "usage", None)
        completion = getattr(inner, "completion", None) if inner is not None else None
        body = getattr(completion, "body", None) if completion is not None else None
    if body is None:
        return []
    inner_body = getattr(body, "body", None)
    if inner_body is None:
        inner_body = getattr(body, "definition_body", None)
    if inner_body is not None and hasattr(inner_body, "children"):
        body_items = list(inner_body.children or [])
    else:
        body_items = list(getattr(body, "children", None) or [])
    # The body holds nested ``*BodyItem``/``*Member``/``*Element`` wrappers
    # (``DefinitionBodyItem`` -> ``OccurrenceUsageMember`` -> ``ViewUsage``)
    # and ``_load_body_members`` dispatches on the payload class, turning a
    # wrapper into its ``children`` list instead, so unwrap them here.
    wrappers = ("Member", "BodyItem", "Element")
    members = []
    for item in body_items:
        inner = item
        for _ in range(4):
            if not inner.__class__.__name__.endswith(wrappers):
                break
            nested = getattr(inner, "children", None)
            if not isinstance(nested, list) or len(nested) != 1:
                break
            inner = nested[0]
        members.append(inner)
    return members


class RenderMember(Usage):
    sysml_type = "render"
    """A ``render`` member of a view body (issue #81).

    The grammar models this as ``viewRenderingMember : 'render'
    viewRenderingUsage``, where the payload is either a rendering usage
    declaration (``rendering tableX : GridX :>> Views::View::viewRendering
    { ... }``) or a reference (``render gridX { ... }``).  Unlike ordinary
    body members the grammar member owns no ``*BodyItem``/``*Member``/
    ``*Element`` wrappers, so the loader has to hand it over directly.

    The element serializes from its stored grammar member, which keeps the
    ``rendering`` keyword, the declared type, the redefinition target and
    any nested view body byte for byte.  Nested members (``view panelX :
    ColumnX { ... }``) load as ordinary model children, so they are
    reachable with ``model.find('panelX')``.

    Examples
    --------
    >>> render = RenderMember()
    >>> render.grammar.__class__.__name__
    'ViewRenderingMember'
    """

    def __init__(self, definition=False, name=None, shortname=None):
        """Initialize a render member.

        Parameters
        ----------
        definition : bool
            Unused; the rendering member is always a usage-shaped member.
        name : str, optional
            Declared element name (``tableX``).
        shortname : str, optional
            Abbreviated name.
        """
        Usage.__init__(self)
        self.grammar = ViewRenderingMember()
        self.render_member = None
        self.rendering_usage = None
        if name is not None:
            self.name = name
        if shortname is not None:
            self._short_name = shortname

    def load_from_grammar(self, grammar):
        """Load the member and its nested view body from the grammar."""
        self.__init__()
        self.grammar = grammar
        self.render_member = grammar
        payload = getattr(grammar, "usage", None)
        self.rendering_usage = payload
        declared = getattr(payload, "usage_name", None) if payload is not None else None
        if declared is None and payload is not None:
            # Reference form: ``render gridX`` names the rendering usage it
            # refers to instead of declaring one.
            reference = getattr(payload, "reference", None)
            names = getattr(reference, "names", None) if reference is not None else None
            if isinstance(names, list) and names:
                last = names[-1]
                declared = (
                    last if isinstance(last, str) else getattr(last, "name", None)
                )
        if declared is not None:
            self.name = declared
        self.is_definition = False
        # Issue #99: the member's own `rendering … :>> grid` sits on the inner
        # rendering usage, which the generic loader never visited, so the
        # redefinition target was never recorded and the inherited body was
        # unreachable from the nested view.
        inner_usage = getattr(payload, "rendering_usage", None)
        if inner_usage is not None:
            self._extract_specialization_info(inner_usage)
        if payload is not None and getattr(payload, "usage_name", None) is None:
            reference = getattr(payload, "reference", None)
            names = getattr(reference, "names", None) if reference is not None else None
            if isinstance(names, list) and names:
                # `render gridX` names another rendering; its body supplies the
                # members the nested view sees.
                self._referenced_refs = ["::".join(str(n) for n in names)]
        members = _render_body_items(payload)
        if members:
            self._load_body_members(members)
        return self

    @property
    def rendering_name(self):
        """Name of the rendering this member refers to or declares (#268).

        Reference form ``render gridX`` yields the last segment of the
        qualified name (``'gridX'``); the declaration form yields the
        declared usage name.  Falls back to ``self.name``.
        """
        payload = self.rendering_usage
        if payload is not None:
            declared = getattr(payload, "usage_name", None)
            if declared:
                return declared
            reference = getattr(payload, "reference", None)
            names = getattr(reference, "names", None) if reference is not None else None
            if isinstance(names, list) and names:
                last = names[-1]
                if isinstance(last, str):
                    return last
                name = getattr(last, "name", None)
                if name:
                    return name
        return getattr(self, "name", None)

    @property
    def rendering_path(self):
        """Qualified name of the referenced rendering, or ``None`` (#268)."""
        payload = self.rendering_usage
        reference = getattr(payload, "reference", None) if payload is not None else None
        names = getattr(reference, "names", None) if reference is not None else None
        if isinstance(names, list) and names:
            return "::".join(str(n) for n in names)
        return None

    def dump(self, child=None):
        """Serialize this member standalone (#268).

        ``Usage.dump`` walks ``_get_definition`` through ``classtree``,
        whose root accepts only package/namespace bodies; a view-body
        member rooted at ``DefinitionBodyItem`` made that raise
        ``ValueError('Not expecting any other root node names.')``.
        The stored grammar member already knows how to emit itself.
        """
        grammar = self.render_member if self.render_member is not None else self.grammar
        if grammar is not None and hasattr(grammar, "dump"):
            return grammar.dump()
        return ""

    def __repr__(self):
        return f"RenderMember(name={self.name!r})"

    def _get_definition(self, child=None):
        """Re-emit the rendering member (#268).

        `_ensure_body` expects a `DefinitionBodyItem`-shaped dict here.
        """
        grammar = self.render_member if self.render_member is not None else self.grammar
        if grammar is None or not hasattr(grammar, "get_definition"):
            return None
        return {
            "name": "DefinitionBodyItem",
            "ownedRelationship": [grammar.get_definition()],
        }


class ViewExpose(Searchable):
    sysml_type = "expose"
    """An ``expose`` member of a view body (issues #265, #266).

    The grammar models an expose as ``expose : 'expose' ( membershipExpose |
    namespaceExpose ) relationshipBody``.  Both forms own no model
    children of their own, so the body flatten path handed the raw member
    to the loader (as for ``RenderMember``, issue #81).

    Examples
    --------
    >>> expose = ViewExpose()
    >>> expose.is_membership
    True
    """

    def __init__(self):
        self.grammar = None
        self.children = []
        self.parent = None
        self.name = None
        self._kind = None
        self._path = None
        self._is_recursive = False

    def load_from_grammar(self, grammar):
        """Load the expose payload (membership or namespace form)."""
        self.grammar = grammar
        self.children = []
        payload = grammar.children[0] if getattr(grammar, "children", None) else None
        payload_name = payload.__class__.__name__ if payload is not None else None
        if payload_name == "MembershipExpose":
            self._kind = "membership"
            imported = getattr(payload, "membership", None)
            qualified = getattr(imported, "name", None)
            self._is_recursive = bool(getattr(imported, "isRecursive", False))
        elif payload_name == "NamespaceExpose":
            self._kind = "namespace"
            imported = getattr(payload, "namespace", None)
            qualified = getattr(imported, "namespaces", None)
            self._is_recursive = bool(getattr(imported, "isRecursive", False))
        else:
            qualified = None
        names = getattr(qualified, "names", None) if qualified is not None else None
        if isinstance(names, list) and names:
            self._path = "::".join(str(n) for n in names)
            self.name = str(names[-1])
        return self

    @property
    def is_membership(self):
        """True for the ``expose Sensor;`` (membership) form."""
        return self._kind == "membership"

    @property
    def is_namespace(self):
        """True for the ``expose P::*;`` (namespace) form."""
        return self._kind == "namespace"

    @property
    def is_wildcard(self):
        """True when the expose imports a whole namespace (``P::*``)."""
        return self.is_namespace

    @property
    def is_recursive(self):
        """True for the recursive ``::**`` suffix of the imported name."""
        return self._is_recursive

    @property
    def qualified_name(self):
        """Dotted-out qualified name path, e.g. ``'P'`` or ``'A::B'``."""
        return self._path

    @property
    def path(self):
        """Alias of :attr:`qualified_name`."""
        return self._path

    def dump(self, child=None):
        """Serialize the expose member (``expose Sensor;``)."""
        grammar = self.grammar
        if grammar is not None and hasattr(grammar, "dump"):
            return grammar.dump()
        return ""

    def _get_definition(self, child=None):
        """Re-emit the expose member (#266).

        `_ensure_body` expects a `DefinitionBodyItem`-shaped dict here.
        """
        grammar = self.grammar
        if grammar is None or not hasattr(grammar, "get_definition"):
            return None
        return {
            "name": "DefinitionBodyItem",
            "ownedRelationship": [grammar.get_definition()],
        }

    def __repr__(self):
        return (
            f"ViewExpose(kind={self._kind!r}, path={self._path!r}, "
            f"recursive={self._is_recursive!r})"
        )


class ViewFilter(Searchable):
    sysml_type = "filter"
    """An ``filter`` member of a view body (issue #267).

    The grammar models a filter as ``elementFilterMember : memberPrefix?
    'filter' ownedExpression ';'``.  Its payload owns no model children,
    so the body flatten path hands the member itself to the loader.

    Examples
    --------
    >>> view_filter = ViewFilter()
    >>> view_filter.expression_name is None
    True
    """

    def __init__(self):
        self.grammar = None
        self.children = []
        self.parent = None
        self.name = None
        self.prefix = None
        self.expression = None
        self._expression_name = None

    def load_from_grammar(self, grammar):
        """Load the filter expression and its optional member prefix."""
        self.grammar = grammar
        self.children = []
        self.prefix = getattr(grammar, "prefix", None)
        self.expression = getattr(grammar, "filter_expression", None)
        if self.expression is not None and hasattr(self.expression, "dump"):
            text = self.expression.dump()
            self._expression_name = text
            self.name = text
        return self

    @property
    def expression_name(self):
        """Text of the filter expression, e.g. ``'@f1'``."""
        return self._expression_name

    @property
    def filter_expression(self):
        """The underlying grammar ``OwnedExpression`` node, or ``None``."""
        return self.expression

    def dump(self, child=None):
        """Serialize the filter member (``filter @f1;``)."""
        grammar = self.grammar
        if grammar is not None and hasattr(grammar, "dump"):
            return grammar.dump()
        return ""

    def _get_definition(self, child=None):
        """Re-emit the filter member (#267).

        `_ensure_body` expects a `DefinitionBodyItem`-shaped dict here.
        """
        grammar = self.grammar
        if grammar is None or not hasattr(grammar, "get_definition"):
            return None
        return {
            "name": "DefinitionBodyItem",
            "ownedRelationship": [grammar.get_definition()],
        }

    def __repr__(self):
        return f"ViewFilter(expression_name={self._expression_name!r})"


class Individual(Usage):
    sysml_type = "individual"
    """SysML v2 Individual usage/definition.
    
    Individual represents a specific instance or occurrence.
    
    Usage:
        Individual()                                     # individual ;
        Individual(name='instance1')                     # individual instance1;
        Individual(definition=True, name='DefIndiv')     # individual def DefIndiv;
    """

    def __init__(self, definition=False, name=None, shortname=None):
        """Initialize an Individual usage or definition.

        Parameters
        ----------
        definition : bool
            If True, creates an IndividualDefinition. Otherwise creates IndividualUsageSimple.
        name : str, optional
            Element name.
        shortname : str, optional
            Abbreviated name.
        """
        Usage.__init__(self)
        if definition:
            self.grammar = IndividualDefinition()
        else:
            self.grammar = IndividualUsageSimple()

        if name is not None:
            self._set_name(name)
        if shortname is not None:
            self._set_name(shortname, short=True)


class FlowDef(Usage):
    sysml_type = "flow"
    """SysML v2 FlowDefinition alternate form.
    
    Note: This is the simpler 'flow def' form (distinct from FlowConnectionDefinition).
    Usage already provides Flow class for flowConnectionUsage/Definition.
    
    Usage:
        FlowDef(name='DataStream')   # flow def DataStream;
    """

    def __init__(self, name=None, shortname=None):
        """Initialize a FlowDefinition (alternate simpler form).

        Note: This is the simpler 'flow def' form, distinct from FlowConnectionDefinition.

        Parameters
        ----------
        name : str, optional
            Flow name.
        shortname : str, optional
            Abbreviated name.
        """
        Usage.__init__(self)
        self.grammar = FlowDefinition()

        if name is not None:
            self._set_name(name)
        if shortname is not None:
            self._set_name(shortname, short=True)


class View(Usage):
    sysml_type = "view"
    """SysML v2 View usage/definition.
    
    Views define how models are presented and filtered.
    
    Usage:
        View()                                  # view ;
        View(name='systemOverview')             # view systemOverview;
        View(definition=True, name='SysView')   # view def SysView;
    """

    def __init__(self, definition=False, name=None, shortname=None):
        """Initialize a View usage or definition.

        Parameters
        ----------
        definition : bool
            If True, creates a ViewDefinition. Otherwise creates ViewUsage.
        name : str, optional
            Element name.
        shortname : str, optional
            Abbreviated name.
        """
        Usage.__init__(self)
        if definition:
            self.grammar = ViewDefinition()
        else:
            self.grammar = ViewUsage()

        if name is not None:
            self._set_name(name)
        if shortname is not None:
            self._set_name(shortname, short=True)


class Viewpoint(_BehaviorUsage):
    sysml_type = "viewpoint"
    """SysML v2 Viewpoint usage/definition.
    
    Viewpoints specify viewing perspectives with stakeholder concerns.
    
    Usage:
        Viewpoint()                                   # viewpoint ;
        Viewpoint(name='stakeholderVP')               # viewpoint stakeholderVP;
        Viewpoint(definition=True, name='VPDef')      # viewpoint def VPDef;
    """

    def __init__(self, definition=False, name=None, shortname=None):
        """Initialize a Viewpoint usage or definition.

        Parameters
        ----------
        definition : bool
            If True, creates a ViewpointDefinition. Otherwise creates ViewpointUsage.
        name : str, optional
            Element name.
        shortname : str, optional
            Abbreviated name.
        """
        Usage.__init__(self)
        if definition:
            self.grammar = ViewpointDefinition()
        else:
            self.grammar = ViewpointUsage()

        if name is not None:
            self._set_name(name)
        if shortname is not None:
            self._set_name(shortname, short=True)


class Concern(_BehaviorUsage):
    sysml_type = "concern"
    """SysML v2 Concern usage/definition.
    
    Concerns represent stakeholder concerns for viewpoints.
    
    Usage:
        Concern()                                  # concern ;
        Concern(name='security')                   # concern security;
        Concern(definition=True, name='Safety')    # concern def Safety;
    """

    def __init__(self, definition=False, name=None, shortname=None):
        """Initialize a Concern usage or definition.

        Parameters
        ----------
        definition : bool
            If True, creates a ConcernDefinition. Otherwise creates ConcernUsage.
        name : str, optional
            Element name.
        shortname : str, optional
            Abbreviated name.
        """
        Usage.__init__(self)
        if definition:
            self.grammar = ConcernDefinition()
        else:
            self.grammar = ConcernUsage()

        if name is not None:
            self._set_name(name)
        if shortname is not None:
            self._set_name(shortname, short=True)


class Case(_BehaviorUsage):
    sysml_type = "case"
    """SysML v2 Case usage/definition.
    
    A case is a broad classifier for analysis, verification, and use cases.
    
    Usage:
        Case()                                  # case ;
        Case(name='scenario1')                  # case scenario1;
        Case(definition=True, name='CaseSpec')  # case def CaseSpec;
    """

    def __init__(self, definition=False, name=None, shortname=None):
        """Initialize a Case usage or definition.

        Parameters
        ----------
        definition : bool
            If True, creates a CaseDefinition. Otherwise creates CaseUsage.
        name : str, optional
            Element name.
        shortname : str, optional
            Abbreviated name.
        """
        Usage.__init__(self)
        if definition:
            self.grammar = CaseDefinition()
        else:
            self.grammar = CaseUsage()

        if name is not None:
            self._set_name(name)
        if shortname is not None:
            self._set_name(shortname, short=True)


class AnalysisCase(_BehaviorUsage):
    sysml_type = "analysis"
    """SysML v2 AnalysisCase usage/definition.
    
    Analysis cases represent analytical scenarios or studies.
    
    Usage:
        AnalysisCase()                                  # analysis ;
        AnalysisCase(name='thermal1')                   # analysis thermal1;
        AnalysisCase(definition=True, name='Thermal')   # analysis def Thermal;
    """

    def __init__(self, definition=False, name=None, shortname=None):
        """Initialize an AnalysisCase usage or definition.

        Parameters
        ----------
        definition : bool
            If True, creates an AnalysisCaseDefinition. Otherwise creates AnalysisCaseUsage.
        name : str, optional
            Element name.
        shortname : str, optional
            Abbreviated name.
        """
        Usage.__init__(self)
        if definition:
            self.grammar = AnalysisCaseDefinition()
        else:
            self.grammar = AnalysisCaseUsage()

        if name is not None:
            self._set_name(name)
        if shortname is not None:
            self._set_name(shortname, short=True)


class VerificationCase(_BehaviorUsage):
    sysml_type = "verification"
    """SysML v2 VerificationCase usage/definition.
    
    Verification cases represent verification scenarios or tests.
    
    Usage:
        VerificationCase()                                    # verification ;
        VerificationCase(name='test1')                        # verification test1;
        VerificationCase(definition=True, name='Verify1')     # verification case def Verify1;
    """

    def __init__(self, definition=False, name=None, shortname=None):
        """Initialize a VerificationCase usage or definition.

        Parameters
        ----------
        definition : bool
            If True, creates a VerificationCaseDefinition. Otherwise creates VerificationCaseUsage.
        name : str, optional
            Element name.
        shortname : str, optional
            Abbreviated name.
        """
        Usage.__init__(self)
        if definition:
            self.grammar = VerificationCaseDefinition()
        else:
            self.grammar = VerificationCaseUsage()

        if name is not None:
            self._set_name(name)
        if shortname is not None:
            self._set_name(shortname, short=True)

    def _load_case_body_members(self, grammar):
        """Surface CaseBody procedure actions/view usages as children.

        Issues #189/#188: ``action run : Test;`` and ``view v;`` inside a
        ``verification def`` body ride ``CaseBody -> CaseBodyItem ->
        CalculationBodyItem -> ActionBodyItem`` wrappers the definition
        loader never visited, so they were parsed but invisible to
        ``children``/``find()``.
        """
        body = getattr(grammar, "body", None)
        action_body_items = []
        for item in getattr(body, "items", None) or []:
            child = getattr(item, "child", None)
            kind = child.__class__.__name__ if child is not None else None
            if kind == "CalculationBodyItem":
                for inner in getattr(child, "children", None) or []:
                    if inner.__class__.__name__ == "ActionBodyItem":
                        action_body_items.append(inner)
            elif kind == "ActionBodyItem":
                action_body_items.append(child)
        for abi in action_body_items:
            members = getattr(abi, "children", None)
            if not isinstance(members, list):
                members = [members] if members is not None else []
            for member in members:
                member_name = member.__class__.__name__
                if member_name in ("Documentation", "CommentSysML"):
                    text = _comment_body_to_text(getattr(member, "body", ""))
                    if text:
                        self.doc = text
                elif member_name in (
                    "OccurrenceUsageMember",
                    "NonOccurrenceUsageMember",
                ):
                    payload = _member_payloads(member)
                    if payload:
                        self._load_body_members(payload)
                elif member_name == "BehaviorUsageMember":
                    for element in getattr(member, "children", None) or []:
                        usage = getattr(element, "children", None)
                        if usage is None or isinstance(usage, list):
                            continue
                        nested = _load_behavior_child(
                            self, usage, usage.__class__.__name__
                        )
                        if nested is not None:
                            nested.parent = self
                            self.children.append(nested)

    # -- verified requirements (issue #23) ----------------------------------
    @staticmethod
    def _verify_usage_reference(member):
        """Name the requirement a ``VerifyRequirementUsage`` references.

        Issue #124: the long spelling ``verify requirement X;`` carries no
        ``ors`` — the reference is a declared name nested three levels down
        (CalculationUsageDeclaration → UsageDeclaration → FeatureDeclaration
        → Identification). Only the shorter ``verify X;`` spelling was read,
        so ``verified_requirements`` came back empty for the long form.
        """
        ors = getattr(member, "ors", None)
        if ors is not None:
            ref = ors.dump().strip().rstrip(";").strip()
            if ref:
                return ref
        decl = getattr(member, "declaration", None)
        depth = 0
        while decl is not None and depth < 5:
            ident = getattr(decl, "identification", None)
            name = getattr(ident, "declaredName", None) if ident is not None else None
            if name:
                return name
            decl = getattr(decl, "declaration", None)
            depth += 1
        return None

    @staticmethod
    def _verification_requirement_names(body):
        """Collect `verify <ref>` targets from a requirement-like body.

        Walks ``RequirementBody.items`` for
        ``RequirementBodyItem(ownedRelationship=RequirementVerificationMember
        → VerifyRequirementUsage(.ors))`` and returns each referenced
        requirement name as written.
        """
        names = []
        for item in getattr(body, "items", None) or []:
            member = getattr(item, "child", None)
            if member is None:
                continue
            if member.__class__.__name__ == "RequirementVerificationMember":
                member = getattr(member, "child", None)
            if (
                member is not None
                and member.__class__.__name__ == "VerifyRequirementUsage"
            ):
                ref = VerificationCase._verify_usage_reference(member)
                if ref and ref not in names:
                    names.append(ref)
        return names

    @property
    def verified_requirements(self):
        """Requirements this case verifies, as written.

        The only grammatical home for `verify R;` is inside the case's
        ``objective`` (``CaseBody → CaseBodyItem → ObjectiveMember →
        ObjectiveRequirementUsage → RequirementBody``); direct `verify`
        members in a verification body are not in the grammar.
        """
        names = []
        for ci in getattr(getattr(self.grammar, "body", None), "items", None) or []:
            child = getattr(ci, "child", None)
            if child is None:
                continue
            if child.__class__.__name__ == "ObjectiveMember":
                obj_body = getattr(getattr(child, "child", None), "body", None)
                for ref in self._verification_requirement_names(obj_body):
                    if ref not in names:
                        names.append(ref)
            elif child.__class__.__name__ == "RequirementVerificationMember":
                # direct verify member, if a grammar revision ever allows it
                member = getattr(child, "child", None)
                if (
                    member is not None
                    and member.__class__.__name__ == "VerifyRequirementUsage"
                ):
                    ref = self._verify_usage_reference(member)
                    if ref and ref not in names:
                        names.append(ref)
        return names


class Verify(Usage):
    sysml_type = "verify"
    """A `verify <requirement>` member (issue #23).

    Appears inside a verification case's `objective`.  `requirement` names
    the verified requirement as written; the element carries no declared
    name of its own (never uuid-named), matching how satisfy usages load.
    """

    def __init__(self, requirement=None):
        Usage.__init__(self)
        self.grammar = None
        # Anonymous members keep name=None (Dependency sets the same shape);
        # a uuid name here would churn downstream identity maps (issue #27).
        self.name = None
        self.requirement = requirement

    def dump(self):
        return f"verify {self.requirement};" if self.requirement else "verify;"


class Reference(Usage):
    """SysML v2 Reference usage.

    Represents a reference to another element, optionally with redefinition
    or type specification.

    Usage:
        Reference(name='ref1')                     # ref ref1;
        Reference(name='r', redefines='original')  # ref r :>> original;
    """

    sysml_type = "reference"

    def __init__(self, name=None, shortname=None, redefines=None):
        # Initialize the full base-Usage state (_is_definition,
        # _typed_by_name, _specializes_names, ...).  Reference used to
        # set only a handful of attributes here, so is_definition/repr
        # crashed with AttributeError on freshly built objects.
        Usage.__init__(self)
        if name is not None:
            self.name = name
        self.shortname = shortname
        self.redefines = redefines  # for redefinition like ref :>> name :
        self.ref_type = None  # type reference
        # §7.6.4: a usage without a kind keyword is a reference usage —
        # every Reference element is referential by construction.
        self.is_reference = True
        # v0.100.1: the MemberPrefix grammar object for a member-level
        # visibility (`private ref …`); None unless loaded from grammar.
        self.member_prefix = None
        # Issue #136: `:>> name` (redefinition target) and `: Type` (typing)
        # are separate facts.  Default them so callers can read the
        # attributes without a getattr guard; the grammar loader overwrites
        # both when the declaration carries a specialization part.  A
        # subclass may have recorded them already, so never clobber.
        if not hasattr(self, "_redefined_by_name"):
            self._redefined_by_name = None
        if not hasattr(self, "_typed_by_name"):
            self._typed_by_name = None

    def set_type(self, type_obj):
        """Set the type this reference points to.

        Args:
            type_obj: Another element (Item, Part, etc.) to reference
        """
        _touch()  # issue #304: parse tree is stale
        self.ref_type = type_obj
        return self

    def _set_typed_by(self, type_obj):
        """Alias for set_type for consistency with other classes."""
        return self.set_type(type_obj)

    set_typed_by = _set_typed_by

    def load_from_grammar(self, grammar):
        """Populate from a parsed grammar ``ReferenceUsage`` object.

        The grammar node (``grammar_classes.ReferenceUsage``) keeps the
        full parse (prefix, usage declaration, specialization); the
        public object extracts name / shortname / typing / redefinition
        for navigation, while ``usage_dump`` re-serializes from the
        grammar so ``dump()`` round-trips byte-identically.

        Parameters
        ----------
        grammar : sysmlpy.grammar.classes.ReferenceUsage
            Parsed grammar object for this reference.

        Returns
        -------
        Reference
            Self for chaining.
        """
        self.__init__()
        self.grammar = grammar

        # v0.99.4: `:>> feature = value;` members parse as
        # DefaultReferenceUsage (RefPrefix + declaration + valuepart).
        # They used to drop from the semantic model whenever they
        # shared a body with siblings (issue #19).
        if grammar.__class__.__name__ in ("DefaultReferenceUsage", "EndFeatureUsage"):
            decl = getattr(grammar, "declaration", None)
            decl_decl = getattr(decl, "declaration", None) if decl else None
            ident = getattr(decl_decl, "identification", None) if decl_decl else None
            if ident is not None and getattr(ident, "declaredName", None):
                self.name = ident.declaredName
            # The redefined feature chain rides the declaration's
            # FeatureSpecializationPart (`:>> description`); the bare
            # redefinition form has no identification, so the chain's
            # first name becomes the member name (same convention as
            # the ReferenceUsage path above).
            _spec = getattr(decl_decl, "specialization", None) if decl_decl else None
            if _spec is not None:
                import re as _re

                spec_text = _spec.dump()
                # Issue #136: the two parts of `:>> peer : Node` say
                # different things.  `:>>` names the feature being
                # redefined; only the bare `: Type` part is a typing.
                # Reading every name off one pattern made the redefinition
                # target come back as the type, so `typed_by_name` answered
                # `peer` and a chained access (`peer.code`) was resolved
                # against the wrong element.
                _redef = _re.findall(r"(?::>>|:>)\s*([A-Za-z_][\w:]*)", spec_text)
                _typing = _re.findall(
                    r"(?<![:>]):(?![:>])\s*([A-Za-z_][\w:]*)", spec_text
                )
                self._redefined_by_name = _redef[0] if _redef else None
                # A bare `:>> X` redefinition is typed by the feature it
                # redefines, which is the historical contract for value
                # members (`ref :>> description`); an explicit `: Type`
                # always wins.  Writing None here erased the inherited
                # typing and broke that contract.
                if _typing:
                    self._typed_by_name = _typing[0]
                elif _redef:
                    self._typed_by_name = _redef[0]
                if not getattr(ident, "declaredName", None):
                    self.name = _redef[0] if _redef else self.name
            self.is_definition = False
            self._attach_nested_prefix_metadata(grammar)
            return self

        if grammar.__class__.__name__ == "VariantReference":
            # v0.100.1 (issue #25): `variant automatic;` / `variant 'six
            # cyl' { … }` — an unnamed variant usage referencing the
            # like-named feature (ownedReferenceSubsetting chain).
            # OpenSysML's reading: "a bare `variant X` is a VariantReference:
            # a reference usage subsetting the like-named feature visible
            # outside".  The element keeps the chain as written; the name
            # follows the same bare-reference convention (the chain makes
            # the member addressable).
            parts = (
                getattr(
                    getattr(
                        getattr(grammar, "specialization", None),
                        "referencedFeature",
                        None,
                    ),
                    "names",
                    None,
                )
                or []
            )
            chain_elems = (
                getattr(getattr(grammar, "specialization", None), "elements", None)
                or []
            )
            for el in chain_elems:
                sub = getattr(getattr(el, "chainingFeature", None), "names", None)
                if sub:
                    parts.extend(sub)
            self.name = parts[-1] if parts else None
            self.variant_reference = parts or None
            self.is_definition = False
            self.is_reference = True
            # the variant marker rides the flattened grammar chain tag
            # (v0.99.0 convention) — set it here because this branch
            # returns before the shared load tail
            self.is_variant = bool(getattr(grammar, "_sysml_variant_member", False))
            # `variant 'six cyl' { body }` keeps its body via the grammar's
            # UsageBody; expose it through the standard body dispatch so
            # members of the variant body load like any usage body.
            self._attach_nested_prefix_metadata(grammar)
            body = getattr(grammar, "body", None)
            if body is not None and not getattr(body, "children", None):
                body = getattr(body, "body", None)
            body_children = list(getattr(body, "children", None) or [])
            if body_children:
                # Issue #32: unpack each DefinitionBodyItem the way the usage
                # path does (the member carries the element one level down) and
                # hand the members to the shared dispatch so the variant gets
                # real children, not just grammar-level text.
                members = []
                for body_item in body_children:
                    member = getattr(body_item, "children", None)
                    if not member:
                        continue
                    member = member[0] if isinstance(member, list) else member
                    if member.__class__.__name__ == "VariantUsageMember":
                        for inner2 in getattr(member, "children", None) or []:
                            if inner2 is not None:
                                _mark_variant_chain(inner2)
                    inner_list = getattr(member, "children", None)
                    if not isinstance(inner_list, list):
                        inner_list = [inner_list] if inner_list is not None else []
                    for inner in inner_list:
                        if inner is None:
                            continue
                        if inner.__class__.__name__ == "DefinitionElement" and getattr(
                            inner, "children", None
                        ):
                            inner = inner.children[0]
                        members.append(inner)
                self._load_body_members(members)
            return self

        usage = getattr(grammar, "child", None)  # grammar classes.Usage
        if usage is None:
            return self
        decl = getattr(usage, "declaration", None)
        decl_decl = getattr(decl, "declaration", None)
        ident = getattr(decl_decl, "identification", None) if decl_decl else None
        if ident is not None:
            name = getattr(ident, "declaredName", None)
            short = getattr(ident, "declaredShortName", None)
            if short:
                self._set_name(short, short=True)
            if name:
                self.name = name
        # Typing / subsetting / redefinition names from the specialization
        # (sets _typed_by_name, _redefined_refs, ...).
        self._extract_specialization_info(usage)
        if getattr(self, "_redefined_refs", None):
            # `ref :>> payload : Fuel;` — dump() renders the :>> form
            self.redefines = True
            if not name:
                # For the bare redefinition form declaredName is null in
                # the grammar; the usage's name is the redefined feature.
                self.name = self._redefined_refs[0]
        # v0.100.1: `#M` metadata on a kind-less prefixed usage
        # (`private ref #M z1;` — the ReferenceUsage grammar object).
        self._attach_nested_prefix_metadata(grammar)
        return self

    def usage_dump(self, child):
        """Serialize as a NonOccurrenceUsageElement (mirrors Attribute).

        Re-serializes from the stored grammar ``ReferenceUsage`` so the
        round-trip preserves prefix, specialization and value parts.
        """
        if self.grammar is None:
            # Programmatic object without grammar: minimal member dict
            inner = {
                "name": "NonOccurrenceUsageElement",
                "ownedRelatedElement": {
                    "name": "ReferenceUsage",
                    "prefix": None,
                    "usage": {
                        "name": "Usage",
                        "declaration": {
                            "name": "UsageDeclaration",
                            "declaration": {
                                "name": "FeatureDeclaration",
                                "identification": {
                                    "name": "Identification",
                                    "declaredShortName": self.shortname,
                                    "declaredName": self.name,
                                },
                                "specialization": None,
                            },
                        },
                        "completion": None,
                    },
                },
            }
        else:
            inner = {
                "name": "NonOccurrenceUsageElement",
                "ownedRelatedElement": self.grammar.get_definition(),
            }

        if child == "DefinitionBody":
            mp = getattr(self, "member_prefix", None)
            # v0.100.1: the keyword-less variant member re-emits its
            # `variant` keyword through the VariantUsageMember wrapper
            # (the same switch the other usage_dump overrides carry)
            member_name = (
                "VariantUsageMember"
                if getattr(self, "is_variant", False)
                else "NonOccurrenceUsageMember"
            )
            package = {
                "name": member_name,
                "prefix": (
                    mp.get_definition()
                    if mp is not None and mp.__class__.__name__ == "MemberPrefix"
                    else None
                ),
                "ownedRelatedElement": [inner],
            }
            package = {"name": "DefinitionBodyItem", "ownedRelationship": [package]}
        else:
            # "PackageBody" and standalone: package-member wrapping
            package = {"name": "UsageElement", "ownedRelatedElement": inner}
            package = {
                "name": "PackageMember",
                "ownedRelatedElement": package,
                "prefix": None,
            }
        return package

    def dump(self, child=None):
        # Issue #136: a parsed reference still holds its grammar, so
        # serialize from it.  The synthesized form below only emits
        # `ref <name> : <type>` and silently dropped the written `:>>`
        # redefinition, so `:>> peer : Node` came back as `ref peer;`.
        # A reference built in code has no grammar at all.
        grammar = getattr(self, "grammar", None)
        if grammar is not None:
            return super().dump(child)
        name_str = getattr(self, "name", "") or ""
        type_str = ""

        # NOTE: `is not None`, not truthiness — elements are falsy when
        # they have no children (Searchable.__len__), so a freshly built
        # typed-by Item would evaluate False and drop the ": Type".
        if self.ref_type is not None:
            type_name = getattr(self.ref_type, "name", str(self.ref_type))
            type_str = f" : {type_name}"

        if self.redefines:
            return f"ref :>> {name_str}{type_str};"

        return f"ref {name_str}{type_str};"


class DefaultReference(Usage):
    """SysML v2 DefaultReference usage.

    Represents a default reference, typically used for input/output parameters
    in actions and behaviors.

    Usage:
        DefaultReference().set_direction('in')   # in ;
        DefaultReference().set_direction('out')  # out ;
    """

    def __init__(self):
        Usage.__init__(self)
        self.grammar = DefaultReferenceUsage()

    def set_direction(self, direction):
        _touch()  # issue #304: parse tree is stale
        r = RefPrefix()
        if direction == "in":
            r.direction.isIn = True
        elif direction == "out":
            r.direction.isOut = True
        elif direction == "inout":
            r.direction.isInOut = True
        else:
            raise ValueError
        self.grammar.prefix = r
        return self

    def usage_dump(self, child):
        # This is a usage.

        self._ensure_body("definition")

        # Add packaging
        package = {
            "name": "NonOccurrenceUsageElement",
            "ownedRelatedElement": self.grammar.get_definition(),
        }

        if child == "DefinitionBody":
            package = {
                "name": "NonOccurrenceUsageMember",
                "prefix": None,
                "ownedRelatedElement": [package],
            }

            package = {"name": "DefinitionBodyItem", "ownedRelationship": [package]}
        elif "PackageBody":
            package = {"name": "UsageElement", "ownedRelatedElement": package}
            package = {
                "name": "PackageMember",
                "ownedRelatedElement": package,
                "prefix": None,
            }

        return package

    def _get_definition(self, child=None):
        package = self.usage_dump(child)

        if child is None:
            package = {
                "name": "PackageBodyElement",
                "ownedRelationship": [package],
                "prefix": None,
            }

        # Add the typed by definition to the package output — but only
        # when it is not already part of the tree (a parsed model whose
        # ``typedby`` was filled in by ``Model.resolve_types()`` already
        # serializes the definition from its own package; inserting it
        # again would duplicate it).
        if self.typedby is not None and not self._typedby_serialized_elsewhere():
            if child is None:
                package["ownedRelationship"].insert(
                    0, self.typedby._get_definition(child="PackageBody")
                )
            elif child == "PackageBody":
                package = [self.typedby._get_definition(child="PackageBody"), package]
            else:
                package["ownedRelationship"].insert(
                    0, self.typedby._get_definition(child=child)["ownedRelationship"][0]
                )

        return package

    # def dump(self, child=None):
    #     package = self.usage_dump(child)

    #     if child is None:
    #         package = {
    #             "name": "PackageBodyElement",
    #             "ownedRelationship": [package],
    #             "prefix": None,
    #         }

    #     # Add the typed by definition to the package output
    #     if self.typedby is not None:
    #         if child is None:
    #             package["ownedRelationship"].insert(
    #                 0, self.typedby.dump(child="PackageBody")
    #             )
    #         elif child == "PackageBody":
    #             package = [self.typedby.dump(child="PackageBody"), package]
    #         else:
    #             package["ownedRelationship"].insert(
    #                 0, self.typedby.dump(child=child)["ownedRelationship"][0]
    #             )

    #     return package


class Dependency(Usage):
    """SysML v2 Dependency usage.

    Represents a UML-style dependency between model elements.
    Usage:
        Dependency()                                  # dependency ;
        Dependency(name='D')                         # dependency D from x to y;
    """

    sysml_type = "dependency"

    def __init__(self, name=None, clients=None, suppliers=None, shortname=None):
        Usage.__init__(self)
        self.grammar = None
        self.clients = clients or []
        self.suppliers = suppliers or []
        # Usage.__init__ assigns a UUID-based name; override to None when
        # the dependency is anonymous (the common case for
        # `dependency b to A;`).
        self.name = name
        if shortname is not None:
            self._set_name(shortname, short=True)

    def dump(self):
        # Issue #4: dependencies are emitted from the grammar tree; this
        # method exists for compatibility with the Usage API.
        if self.grammar is not None and hasattr(self.grammar, "dump"):
            return self.grammar.dump()
        return "dependency"

    @property
    def client_elements(self):
        """Clients resolved to elements (unambiguous names only, issue #23)."""
        return _resolve_names_to_elements(self, self.clients or [])

    @property
    def supplier_elements(self):
        """Suppliers resolved to elements (unambiguous names only, issue #23)."""
        return _resolve_names_to_elements(self, self.suppliers or [])

    def _get_definition(self, child=None):
        """Build a PackageMember-wrapped Dependency dict for the model tree.

        The Dependency grammar class returns the bare inner shape
        (`{"name": "Dependency", "identification": ..., "clients": ...,
        "suppliers": ..., "body": ...}`). For inclusion in a package body
        we wrap it the same way other definitions are wrapped:
        `PackageMember -> DefinitionElement -> Dependency`.
        """
        if self.grammar is not None and hasattr(self.grammar, "get_definition"):
            grammar_def = self.grammar.get_definition()
        else:
            grammar_def = {
                "name": "Dependency",
                "identification": None,
                "clients": [],
                "suppliers": [],
                "body": None,
            }
        # Sync identification name
        if self.name is not None and grammar_def.get("identification"):
            grammar_def["identification"]["declaredName"] = self.name
        elif self.name is not None:
            grammar_def["identification"] = {
                "name": "Identification",
                "declaredName": self.name,
                "declaredShortName": None,
            }
        return {
            "name": "PackageMember",
            "prefix": None,
            "ownedRelatedElement": {
                "name": "DefinitionElement",
                "ownedRelatedElement": grammar_def,
            },
        }
