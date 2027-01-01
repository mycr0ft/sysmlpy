"""Read EMF/XMI resources of SysML v2 and KerML and load them into sysmlpy.

The reader is intentionally small and dependency free: it uses only
``xml.etree.ElementTree`` (with ``iterparse`` for streaming), in the same
spirit as the UML 2.5.1 XMI reader in ``umlmeta.xmi21``.  It does not try to
re-implement the SysML v2 interchange machinery; instead it rebuilds the
grammar dict that ``antlr_visitor.parse_to_dict`` would have produced for the
equivalent textual model, and hands that dict to the regular grammar classes
(``sysmlpy.definition.Package.load_from_grammar``).  Imported content therefore
lands in exactly the same object tree as content read with ``loads``.

Public API
----------
``read_xmi(path)``
    Parse a single resource, returning an :class:`XMIModel`.
``read_xmi_files(paths)``
    Parse several resources into one model so cross-resource ``href``
    references resolve.
``xmi_to_grammar(element)``
    Convert a package element into the grammar dict shape.
``loads_xmi(path)`` / ``load_xmi_files(paths)``
    Return a :class:`sysmlpy.definition.Model`.

Wire format notes
-----------------
* The envelope is XMI 2.0 (``xmlns:xmi="http://www.omg.org/XMI"``).  Metaclasses
  are named with ``xsi:type="sysml:PartUsage"``; the *tag* of a child element
  is the containment feature it fills (``ownedRelationship``,
  ``ownedRelatedElement``, ``memberElement``, ``type``, ``superclassifier``,
  ...).  Untagged children such as ``<type href="..."/>`` are references.
* Identity is the ``xmi:id`` attribute; pilot files repeat the same UUID in
  ``elementId``.  ``xmi:idref`` is accepted as an alternative reference form.
* References are either a bare UUID (local id), an ``xmi:idref``, or an
  ``href`` of the form ``relative/path.ext#uuid`` with percent-encoded path
  segments.  Hrefs in the pilot corpus are written against a different
  directory layout than the one the files sit in, so a href is resolved by
  matching its basename against the resources loaded into the model, then by
  fragment.  Anything unresolved becomes an :class:`ExternalRef` recorded in
  ``model.unresolved``.

Degradations (deliberate, documented)
------------------------------------
1.  *Kinds without an interchange skeleton.*  Only metaclasses that
    :func:`sysmlpy.interchange._skeleton_node` can build are convertible.
    Others (for example ``Function``, ``DataType``, ``Classifier``) are kept in
    the XMI layer, reachable through :attr:`XMIModel.elements`, but are not
    inserted into the object tree; they are listed in
    :attr:`XMIModel.skipped`.  Their names still appear in
    :func:`xmi_element_names`.

2.  *Expressions and literals.*  Feature values (``<value .../>``) and all
    literal/expression subtrees are not converted.  The raw text is preserved
    on :attr:`XMIElement.attrs` (``body``, ``value`` ...), so nothing is lost
    on the XMI side, but ``dump()`` of an imported model will not reproduce
    them.

3.  *isAbstract, isComposite, isDerived, isEnd, isVariable, direction.*  These
    are carried in :attr:`XMIElement.attrs` and surfaced through
    :meth:`XMIElement.get`, but the grammar dicts built here do not encode
    them, because the parse-tree spelling of each prefix differs per kind.
    ``dump()`` therefore loses these flags; member structure does not.

4.  *Documentation and comments.*  They are converted into ``Documentation``
    wrappers, but ``Package.load_from_grammar`` ignores ``AnnotatingElement``
    members, exactly as it does for textually parsed models, so they are not
    visible in the resulting ``Model``.  The bodies remain available in the
    XMI layer.

5.  *Imports.*  ``MembershipImport`` / ``NamespaceImport`` are converted to
    ``Import`` grammar dicts.  Import targets that are external hrefs keep
    their qualified name only.
"""

from __future__ import annotations

import os
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import (
    Any,
    Dict,
    Iterable,
    List,
    Optional,
    Sequence,
    Set,
    Tuple,
    TYPE_CHECKING,
    Union,
)
from urllib.parse import unquote

from .interchange import _skeleton_node

if TYPE_CHECKING:  # pragma: no cover - typing only
    from .definition import Model

__all__ = [
    "XMI_NS",
    "XSI_NS",
    "SYSML_NS",
    "KERML_NS",
    "XMIError",
    "UnsupportedDialect",
    "ExternalRef",
    "XMIElement",
    "XMIModel",
    "read_xmi",
    "read_xmi_files",
    "xmi_to_grammar",
    "loads_xmi",
    "load_xmi_files",
    "xmi_element_names",
]

XMI_NS = "http://www.omg.org/XMI"
XSI_NS = "http://www.w3.org/2001/XMLSchema-instance"
SYSML_NS = "https://www.omg.org/spec/SysML/20250201"
KERML_NS = "https://www.omg.org/spec/KerML/20250201"

SUPPORTED_NAMESPACES = (SYSML_NS, KERML_NS)

_XSI_TYPE = "{%s}type" % XSI_NS
_XMI_ID = "{%s}id" % XMI_NS
_XMI_IDREF = "{%s}idref" % XMI_NS

#: Metaclasses that are containers, not members, when met at the top level.
_CONTAINER_TYPES = {
    "Namespace",
    "RootNamespace",
    "PackageBodyElement",
    "PackageBody",
    "DefinitionBody",
    "UsageBody",
}

#: Metaclass name -> grammar class name, where the two differ.
_KIND_ALIASES = {
    "LibraryPackage": "Package",
    "Package": "Package",
    "Function": "FunctionDefinition",
    "Predicate": "PredicateDefinition",
    "Class": "ClassDefinition",
    "Structure": "StructureDefinition",
    "Association": "AssociationDefinition",
    "Behavior": "BehaviorDefinition",
    "DataType": "DataTypeDefinition",
    "Classifier": "ClassifierDefinition",
    "Multiplicity": "MultiplicityRange",
}

#: Metaclasses whose instances are definitions.
_DEFINITION_TYPES = {
    "PartDefinition",
    "AttributeDefinition",
    "ItemDefinition",
    "PortDefinition",
    "OccurrenceDefinition",
    "ActionDefinition",
    "StateDefinition",
    "ConstraintDefinition",
    "RequirementDefinition",
    "UseCaseDefinition",
    "CalculationDefinition",
    "AnalysisCaseDefinition",
    "VerificationCaseDefinition",
    "ConnectionDefinition",
    "InterfaceDefinition",
    "FlowDefinition",
    "AllocationDefinition",
    "MetadataDefinition",
    "EnumerationDefinition",
    "ConcernDefinition",
    "ViewDefinition",
    "RenderingDefinition",
    "ClassDefinition",
    "StructureDefinition",
    "BehaviorDefinition",
    "FunctionDefinition",
    "PredicateDefinition",
    "DataTypeDefinition",
    "ClassifierDefinition",
    "InteractionDefinition",
    "Message",
}

#: Relationships that own their target (everything else with a memberElement
#: is treated as a plain membership).
_OWNING_MEMBERSHIP_TYPES = {
    "OwningMembership",
    "OwningMembership_Owned",
    "FeatureMembership",
    "NonOwningMembership",
    "Membership",
    "AnnotatingMembership",
}

_IMPORT_TYPES = {"MembershipImport", "NamespaceImport", "Import"}

_ANNOTATION_TYPES = {"Documentation", "Comment", "TextualRepresentation"}

_REFERENCE_FEATURES = {
    "type",
    "subsets",
    "redefines",
    "superclassifier",
    "memberElement",
    "importedMembership",
    "importedNamespace",
    "annotatedElement",
    "owningType",
    "owningNamespace",
    "featuringType",
    "referencedFeature",
    "source",
    "target",
    "subsettedFeature",
    "redefinedFeature",
    "crossSubsetting",
    "inverse",
    "multiplicity",
    "lowerBound",
    "upperBound",
}

#: Containment features that carry an owned element directly.
_ELEMENT_FEATURES = {
    "ownedRelatedElement",
    "ownedMemberElement",
    "memberElement",
    "ownedElement",
    "ownedFeature",
    "nestedElement",
}

_BOOL_FEATURES = {
    "isAbstract",
    "isComposite",
    "isDerived",
    "isEnd",
    "isVariable",
    "isOrdered",
    "isNonunique",
    "isStandard",
    "isLibrary",
    "isSufficient",
    "isImpliedIncluded",
    "isConjugated",
}

#: Metaclasses that end their name with "Usage" or are otherwise usages.
_USAGE_SUFFIX = "Usage"


class XMIError(Exception):
    """Raised when a resource cannot be read as an XMI model."""


class UnsupportedDialect(XMIError):
    """Raised when the XML is well formed but is not a supported dialect."""


@dataclass(frozen=True)
class ExternalRef:
    """A reference that could not be resolved inside the loaded resources."""

    href: Optional[str]
    target: str

    def __str__(self) -> str:  # pragma: no cover - cosmetic
        return self.href or self.target


@dataclass
class XMIElement:
    """One XMI instance (a metaclass instance)."""

    type: str
    id: str
    attrs: Dict[str, str] = field(default_factory=dict)
    features: List[Tuple[str, Any]] = field(default_factory=list)
    references: Dict[str, List[Any]] = field(default_factory=dict)
    #: Reference features that the resource spelled as attributes rather than
    #: as child elements; kept so a round trip can reproduce the same shape.
    attr_references: Set[str] = field(default_factory=set)
    document: str = ""
    container_feature: str = ""
    parent: Optional["XMIElement"] = None

    # -- generic accessors (xget-style, as in the UML reader) ----------------
    def get(self, name: str, default: Optional[str] = None) -> Optional[str]:
        """Return a scalar attribute value."""
        return self.attrs.get(name, default)

    def get_bool(self, name: str, default: bool = False) -> bool:
        value = self.attrs.get(name)
        if value is None:
            return default
        return value.strip().lower() in ("true", "1")

    def children(self, feature: Optional[str] = None) -> List["XMIElement"]:
        """Return owned child elements, optionally filtered by feature name."""
        return [
            value
            for name, value in self.features
            if isinstance(value, XMIElement) and (feature is None or name == feature)
        ]

    def refs(self, feature: str) -> List[Any]:
        """Return the resolved values of a reference feature."""
        return list(self.references.get(feature, []))

    def ref_ids(self, feature: str) -> List[Any]:
        """Return the identifiers named by a reference feature."""
        out: List[Any] = []
        for value in self.references.get(feature, []):
            if isinstance(value, ExternalRef):
                out.append(value.target)
            elif isinstance(value, XMIElement):
                out.append(value.id)
            else:
                out.append(value)
        return out

    @property
    def declared_name(self) -> Optional[str]:
        return self.attrs.get("declaredName")

    @property
    def declared_short_name(self) -> Optional[str]:
        return self.attrs.get("declaredShortName")


@dataclass
class XMIDocument:
    """One parsed resource."""

    path: str
    namespace: str
    root: Optional[XMIElement]
    elements: List[XMIElement] = field(default_factory=list)


class XMIModel:
    """A set of loaded XMI resources plus an id index."""

    def __init__(self) -> None:
        self.documents: Dict[str, XMIDocument] = {}
        self.by_id: Dict[str, XMIElement] = {}
        self.unresolved: List[Tuple[str, str]] = []
        self.skipped: List[Tuple[str, str]] = []
        self._by_basename: Dict[str, str] = {}

    # -- construction -------------------------------------------------------
    def add_document(self, document: XMIDocument) -> None:
        self.documents[document.path] = document
        self._by_basename.setdefault(os.path.basename(document.path), document.path)
        for element in document.elements:
            if element.id:
                self.by_id.setdefault(element.id, element)

    # -- queries ------------------------------------------------------------
    @property
    def elements(self) -> List[XMIElement]:
        out: List[XMIElement] = []
        for document in self.documents.values():
            out.extend(document.elements)
        return out

    def elements_of_type(self, *types: str) -> List[XMIElement]:
        wanted = set(types)
        return [element for element in self.elements if element.type in wanted]

    def packages(self) -> List[XMIElement]:
        return self.elements_of_type("Package", "LibraryPackage", "Namespace")

    def document_for(self, href: str) -> Optional[XMIDocument]:
        """Resolve the resource part of a href against the loaded documents."""
        path = unquote(href.split("#", 1)[0])
        basename = os.path.basename(path)
        if basename in self._by_basename:
            return self.documents[self._by_basename[basename]]
        direct = os.path.normpath(os.path.join(os.getcwd(), path))
        if direct in self.documents:
            return self.documents[direct]
        return None

    def resolve_href(self, href: str) -> Union[XMIElement, ExternalRef]:
        fragment = ""
        if "#" in href:
            href, fragment = href.split("#", 1)
        if not fragment:
            return ExternalRef(href or None, href)
        document = self.document_for(href) if href else None
        element = self.by_id.get(fragment)
        if element is not None and (
            document is None or element.document == document.path
        ):
            return element
        if document is not None:
            for candidate in document.elements:
                if candidate.id == fragment:
                    return candidate
        return ExternalRef(href or None, fragment)


# ---------------------------------------------------------------------------
# Parsing
# ---------------------------------------------------------------------------


def _local(tag: str) -> str:
    if tag.startswith("{"):
        return tag.split("}", 1)[1]
    return tag


def _namespace(tag: str) -> str:
    if tag.startswith("{"):
        return tag[1:].split("}", 1)[0]
    return ""


def _qname_text(value: str) -> str:
    """Strip an XML prefix from a QName such as ``sysml:PartUsage``."""
    return value.split(":", 1)[1] if ":" in value else value


def _is_reference_value(value: str) -> bool:
    """Heuristic: a UUID-like string in a feature position is a reference."""
    if not value or len(value) < 32:
        return False
    dashes = value.count("-")
    if dashes not in (4, 0):
        return False
    body = value.replace("-", "")
    return all(ch in "0123456789abcdefABCDEF" for ch in body)


def _is_reference_name(value: str) -> bool:
    """A bare value that could name another element rather than a literal.

    Reference features such as ``lowerBound`` carry plain literals in some
    resources, so numeric and boolean values stay attributes; anything else
    (``Real``, ``ScalarValues``, ``Base.kermlx#m-real``) denotes a target.
    """
    text = value.strip()
    if not text or text in ("true", "false"):
        return False
    try:
        float(text)
    except ValueError:
        return True
    return False


def _read_document(path: str) -> XMIDocument:
    built: Dict[int, XMIElement] = {}
    elements: List[XMIElement] = []
    namespace = ""
    root: Optional[XMIElement] = None

    try:
        context = ET.iterparse(path, events=("start", "end"))
        depth = 0
        for event, el in context:
            if event == "start":
                if depth == 0:
                    namespace = _namespace(el.tag)
                depth += 1
                continue
            depth -= 1
            name = _local(el.tag)
            declared = el.get(_XSI_TYPE)
            etype = _qname_text(declared) if declared else name
            attrs: Dict[str, str] = {}
            for key, value in el.attrib.items():
                if key in (_XMI_ID, _XMI_IDREF):
                    continue
                if key.startswith("{"):
                    continue
                attrs[key] = value
            element_id = el.get(_XMI_ID) or attrs.pop("elementId", "") or ""
            element = XMIElement(
                type=etype,
                id=element_id,
                attrs=attrs,
                container_feature="" if depth == 0 else name,
                document=path,
            )
            for child in el:
                child_name = _local(child.tag)
                href = child.get("href")
                idref = child.get(_XMI_IDREF)
                node = built.pop(id(child), None)
                if href:
                    element.references.setdefault(child_name, []).append(("href", href))
                    continue
                if idref:
                    element.references.setdefault(child_name, []).append(
                        ("idref", idref)
                    )
                    continue
                if node is not None:
                    node.parent = element
                    element.features.append((child_name, node))
            elements.append(element)
            if depth == 0:
                root = element
            built[id(el)] = element
    except ET.ParseError as exc:
        raise XMIError("%s is not well-formed XML: %s" % (path, exc)) from exc

    if root is None:
        raise XMIError("%s contains no XML elements" % path)
    if not namespace:
        raise UnsupportedDialect("%s has no XML namespace" % path)
    if namespace not in SUPPORTED_NAMESPACES:
        raise UnsupportedDialect(
            "%s uses namespace %s, expected one of %s"
            % (path, namespace, ", ".join(SUPPORTED_NAMESPACES))
        )
    document = XMIDocument(path=path, namespace=namespace, root=root, elements=elements)
    return document


def _resolve_references(model: XMIModel, document: XMIDocument) -> None:
    for element in document.elements:
        resolved: Dict[str, List[Any]] = {}
        for feature, values in element.references.items():
            target_list: List[Any] = []
            for value in values:
                if isinstance(value, tuple):
                    kind, target = value
                    if kind == "idref":
                        found = model.by_id.get(target)
                        if found is None:
                            model.unresolved.append((document.path, target))
                        target_list.append(
                            found if found is not None else ExternalRef(None, target)
                        )
                    else:
                        reference = model.resolve_href(target)
                        if isinstance(reference, ExternalRef):
                            model.unresolved.append((document.path, target))
                        target_list.append(reference)
                elif isinstance(value, str) and _is_reference_value(value):
                    found = model.by_id.get(value)
                    if found is None:
                        model.unresolved.append((document.path, value))
                    target_list.append(
                        found if found is not None else ExternalRef(None, value)
                    )
                else:
                    target_list.append(value)
            resolved[feature] = target_list
        element.references = resolved

        # Attributes that hold ids rather than nesting are references too.  The
        # value may be an identity or a plain name: SysML models routinely type
        # a feature as ``Real`` or import ``ScalarValues::*``, and a name the
        # resource never defines is a reference to a foreign element, not a
        # literal.  Resolving through ``by_id`` first keeps identity semantics.
        for key, value in list(element.attrs.items()):
            if key not in _REFERENCE_FEATURES or not isinstance(value, str):
                continue
            value = value.strip()
            if not _is_reference_name(value):
                continue
            target = model.by_id.get(value)
            if target is None and "#" in value:
                target = model.resolve_href(value)
            if isinstance(target, ExternalRef) or target is None:
                model.unresolved.append((document.path, value))
                target = (
                    target
                    if isinstance(target, ExternalRef)
                    else ExternalRef(None, value)
                )
            element.references.setdefault(key, []).append(target)
            element.attr_references.add(key)
            element.attrs.pop(key, None)


def read_xmi(path: Union[str, "os.PathLike[str]"]) -> XMIModel:
    """Parse one XMI resource into a model."""
    return read_xmi_files([path])


def read_xmi_files(paths: Iterable[Union[str, "os.PathLike[str]"]]) -> XMIModel:
    """Parse several XMI resources into one model, resolving hrefs between them."""
    model = XMIModel()
    documents = []
    for raw in paths:
        path = os.fspath(raw)
        document = _read_document(path)
        documents.append(document)
        model.add_document(document)
    for document in documents:
        _resolve_references(model, document)
    return model


# ---------------------------------------------------------------------------
# Grammar dict construction
# ---------------------------------------------------------------------------


def _identification(element: XMIElement) -> Dict[str, object]:
    return {
        "name": "Identification",
        "declaredName": element.declared_name,
        "declaredShortName": element.declared_short_name,
    }


def _name_path(element: XMIElement) -> List[str]:
    """Qualified-name parts of *element*, walking up its containers."""
    chain: List[str] = []
    node: Optional[XMIElement] = element
    guard = 0
    while node is not None and guard < 32:
        if node.declared_name:
            chain.append(node.declared_name)
        node = node.parent
        guard += 1
    chain.reverse()
    # Drop repeated names (a namespace body repeats its owner's name in some
    # pilot resources) while keeping declaration order.
    out: List[str] = []
    for part in chain:
        if not out or out[-1] != part:
            out.append(part)
    return out


def _enclosing_package_names(element: XMIElement) -> List[str]:
    names: List[str] = []
    node: Optional[XMIElement] = element
    guard = 0
    while node is not None and guard < 32:
        if node.type in ("Package", "LibraryPackage") and node.declared_name:
            names.append(node.declared_name)
        node = node.parent
        guard += 1
    names.reverse()
    return names


def _qualified_name(
    value: Union[XMIElement, ExternalRef, str, None],
) -> Optional[Dict[str, object]]:
    """Build a QualifiedName node for a reference value."""
    if value is None:
        return None
    if isinstance(value, XMIElement):
        member_name = value.attrs.get("memberName")
        if member_name:
            names = _enclosing_package_names(value) + [member_name]
        elif value.declared_name:
            names = [value.declared_name]
        else:
            names = _name_path(value) or [value.id]
        return {"name": "QualifiedName", "names": names}
    if isinstance(value, ExternalRef):
        target = value.href or value.target
        return {"name": "QualifiedName", "names": [target]}
    parts = [part for part in str(value).split("::") if part]
    return {"name": "QualifiedName", "names": parts}


def _visibility_node(value: str) -> Dict[str, object]:
    value = (value or "private").strip().lower()
    return {
        "name": "VisibilityIndicator",
        "private": "private" if value == "private" else "",
        "protected": "protected" if value == "protected" else "",
        "public": "public" if value == "public" else "",
    }


def _specialization_for(element: XMIElement) -> List[Dict[str, object]]:
    """Build FeatureSpecialization entries from typing/subsetting/redefinition."""
    out: List[Dict[str, object]] = []

    typing = [_qualified_name(value) for value in element.refs("type")]
    typing = [node for node in typing if node]
    if typing:
        out.append(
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
                                        "type": node,
                                        "ownedRelatedElement": [],
                                    },
                                },
                            }
                            for node in typing
                        ],
                    },
                    "ownedRelationship": [],
                },
            }
        )

    subsets = [_qualified_name(value) for value in element.refs("subsets")]
    subsets = [node for node in subsets if node]
    if subsets:
        out.append(
            {
                "name": "FeatureSpecialization",
                "ownedRelationship": {
                    "name": "Subsettings",
                    "ownedRelationship": [
                        {"name": "OwnedSubsetting", "subsettedFeature": node}
                        for node in subsets
                    ],
                },
            }
        )

    redefines = [_qualified_name(value) for value in element.refs("redefines")]
    redefines = [node for node in redefines if node]
    if redefines:
        out.append(
            {
                "name": "FeatureSpecialization",
                "ownedRelationship": {
                    "name": "Redefinitions",
                    "ownedRelationship": [
                        {"name": "OwnedRedefinition", "redefinedFeature": node}
                        for node in redefines
                    ],
                },
            }
        )
    return out


def _multiplicity(node: Optional[Dict[str, object]]) -> Optional[Dict[str, object]]:
    return node


def _multiplicity_part(element: XMIElement) -> Optional[Dict[str, object]]:
    """Build a MultiplicityPart from lowerBound/upperBound information."""
    lower = element.get("lowerBound")
    upper = element.get("upperBound")
    range_element = None
    for child in element.children("multiplicity"):
        if child.type in ("MultiplicityRange", "Multiplicity"):
            range_element = child
            break
    if range_element is not None:
        lower = lower or range_element.get("lowerBound")
        upper = upper or range_element.get("upperBound")

    def literal(
        value: Optional[str], default: Optional[int]
    ) -> Optional[Dict[str, object]]:
        if value is None:
            value = None if default is None else str(default)
        if value is None:
            return None
        value = value.strip()
        if value in ("*", "unbounded", "Infinity", "inf"):
            return {"name": "LiteralInfinity", "value": "*"}
        try:
            number = int(value)
        except ValueError:
            return None
        member = {
            "name": "MultiplicityExpressionMember",
            "ownedRelatedElement": [
                {
                    "name": "MultiplicityRelatedElement",
                    "ownedRelatedElement": {"name": "LiteralInteger", "value": number},
                }
            ],
        }
        return member

    low_node = literal(lower, 0)
    up_node = literal(upper, None)
    if low_node is None and up_node is None:
        return None
    bounds = [node for node in (low_node, up_node) if node]
    node: Dict[str, object] = {
        "name": "MultiplicityPart",
        "isOrdered": element.get_bool("isOrdered"),
        "isNonunique": (element.get("isNonunique") or "").strip().lower() == "true",
        "ownedRelationship": [
            {
                "name": "OwnedMultiplicity",
                "ownedRelatedElement": [
                    {"name": "MultiplicityRange", "ownedRelationship": bounds}
                ],
            }
        ],
    }
    return node


def _feature_declaration(element: XMIElement) -> Dict[str, object]:
    node: Dict[str, object] = {
        "name": "FeatureDeclaration",
        "identification": _identification(element),
        "specialization": None,
    }
    specializations = _specialization_for(element)
    multiplier = _multiplicity_part(element)
    if specializations or multiplier is not None:
        node["specialization"] = {
            "name": "FeatureSpecializationPart",
            "multiplicity": multiplier,
            "multiplicity2": None,
            "specialization": specializations,
            "specialization2": None,
        }
    return node


def _body_items(element: XMIElement) -> List[Dict[str, object]]:
    """Convert the owned members of a definition or usage body."""
    items: List[Dict[str, object]] = []
    for child in element.children("ownedRelationship"):
        member = _membership(child, in_body=True)
        if member is not None:
            items.append({"name": "DefinitionBodyItem", "ownedRelationship": [member]})
    for child in element.children():
        if child.container_feature == "ownedRelationship":
            continue
        member = _element_member(child, in_body=True)
        if member is not None:
            items.append({"name": "DefinitionBodyItem", "ownedRelationship": [member]})
    return items


def _usage_node(element: XMIElement, kind: str) -> Dict[str, object]:
    node: Any = _skeleton_node(kind)
    if node is None:  # pragma: no cover - caller checks first
        node = {"name": kind}
    usage = node.get("usage")
    if not isinstance(usage, dict):
        usage = {"name": "Usage"}
        node["usage"] = usage
    declaration = usage.get("declaration")
    if not isinstance(declaration, dict):
        declaration = {"name": "UsageDeclaration"}
        usage["declaration"] = declaration
    declaration["declaration"] = _feature_declaration(element)
    body_items = _body_items(element)
    if body_items:
        completion = usage.get("completion")
        if not isinstance(completion, dict):
            completion = {"name": "UsageCompletion"}
            usage["completion"] = completion
        body = completion.get("body")
        if not isinstance(body, dict):
            body = {"name": "UsageBody"}
            completion["body"] = body
        body["body"] = {
            "name": "DefinitionBody",
            "ownedRelatedElement": body_items,
        }
    return node


def _definition_node(element: XMIElement, kind: str) -> Dict[str, object]:
    node = _skeleton_node(kind)
    if node is None:  # pragma: no cover - caller checks first
        node = {"name": kind}
    definition = node.get("definition")
    if not isinstance(definition, dict):
        definition = {"name": "Definition"}
        node["definition"] = definition
    declaration = definition.get("declaration")
    if not isinstance(declaration, dict):
        declaration = {"name": "DefinitionDeclaration"}
        definition["declaration"] = declaration
    identification = declaration.get("identification")
    if isinstance(identification, dict):
        identification.clear()
        identification.update(_identification(element))
    else:
        declaration["identification"] = _identification(element)
    superclassifiers = [
        _qualified_name(value) for value in element.refs("superclassifier")
    ]
    superclassifiers = [item for item in superclassifiers if item]
    if superclassifiers:
        declaration["subclassificationpart"] = {
            "name": "SubclassificationPart",
            "ownedRelationship": [
                {"name": "OwnedSubclassification", "superclassifier": item}
                for item in superclassifiers
            ],
        }
    body_items = _body_items(element)
    if body_items:
        body = definition.get("body")
        if not isinstance(body, dict):
            body = {"name": "DefinitionBody"}
            definition["body"] = body
        body["ownedRelatedElement"] = body_items
    return node


def _documentation_node(element: XMIElement) -> Dict[str, object]:
    node: Dict[str, object] = {"name": "Documentation"}
    node["body"] = element.get("body") or ""
    node["identification"] = _identification(element)
    node["locale"] = element.get("locale") or "en_US"
    node["ownedRelationship"] = []
    return node


def _package_node(element: XMIElement) -> Optional[Dict[str, object]]:
    """Build the ``Package`` grammar dict for a package element."""
    skeleton = _skeleton_node("Package")
    if skeleton is None:  # pragma: no cover - defensive
        return None
    identification = skeleton.get("declaration", {}).get("identification")
    if isinstance(identification, dict):
        identification.clear()
        identification.update(_identification(element))
    else:
        skeleton["declaration"]["identification"] = _identification(element)
    skeleton["isStandardLibrary"] = element.get_bool("isStandard")
    skeleton["isLibrary"] = element.get_bool("isLibrary")
    body = skeleton.get("body")
    if isinstance(body, dict):
        body["ownedRelationship"] = _package_members(element)
    return skeleton


def _definition_element(node: Dict[str, object]) -> Dict[str, object]:
    return {"name": "DefinitionElement", "ownedRelatedElement": node}


_BEHAVIOR_KINDS = {
    "ActionUsage",
    "StateUsage",
    "CalculationUsage",
    "ConstraintUsage",
    "PerformUsage",
    "ExhibitUsage",
    "IncludeUsage",
    "AcceptUsage",
    "AssignUsage",
    "SendUsage",
    "TerminateUsage",
    "IfUsage",
    "WhileUsage",
    "ForLoopUsage",
    "MergeUsage",
    "DecisionUsage",
    "JoinUsage",
    "ForkUsage",
    "FlowUsage",
    "Message",
}


_NON_OCCURRENCE_KINDS = {
    "AttributeUsage",
    "ItemUsage",
    "ReferenceUsage",
    "EnumerationUsage",
    "MetadataUsage",
    "ConcernUsage",
    "ViewUsage",
}


def _usage_body(node: Dict[str, object], kind: str = "") -> Dict[str, object]:
    """Inner usage element: occurrence wrappers for occurrence kinds."""
    if kind in _BEHAVIOR_KINDS:
        return {
            "name": "OccurrenceUsageElement",
            "ownedRelatedElement": {
                "name": "BehaviorUsageElement",
                "ownedRelationship": node,
            },
        }
    if kind in _NON_OCCURRENCE_KINDS:
        return {"name": "NonOccurrenceUsageElement", "ownedRelatedElement": node}
    return {
        "name": "OccurrenceUsageElement",
        "ownedRelatedElement": {
            "name": "StructureUsageElement",
            "ownedRelatedElement": node,
        },
    }


def _element_member(
    element: XMIElement, in_body: bool = False
) -> Optional[Dict[str, object]]:
    """Wrap a package-or-definition member element in its membership chain."""
    kind = _KIND_ALIASES.get(element.type, element.type)
    if element.type in _ANNOTATION_TYPES:
        annotation = {
            "name": "AnnotatingElement",
            "ownedRelatedElement": _documentation_node(element),
        }
        if in_body:
            return {"name": "AnnotatingMember", "ownedRelatedElement": [annotation]}
        return {
            "name": "PackageMember",
            "prefix": None,
            "ownedRelatedElement": {
                "name": "DefinitionElement",
                "ownedRelatedElement": annotation,
            },
        }

    if kind == "Package":
        node = _package_node(element)
        if node is None:  # pragma: no cover - defensive
            return None
        wrapped = _definition_element(node)
        if in_body:
            return {
                "name": "DefinitionMember",
                "prefix": None,
                "ownedRelatedElement": [wrapped],
            }
        return {"name": "PackageMember", "prefix": None, "ownedRelatedElement": wrapped}

    if kind in _DEFINITION_TYPES or kind.endswith("Definition"):
        if _skeleton_node(kind) is None:
            return None
        wrapped = _definition_element(_definition_node(element, kind))
        if in_body:
            return {
                "name": "DefinitionMember",
                "prefix": None,
                "ownedRelatedElement": [wrapped],
            }
        return {"name": "PackageMember", "prefix": None, "ownedRelatedElement": wrapped}

    if kind.endswith(_USAGE_SUFFIX) or kind in ("ReferenceUsage", "OccurrenceUsage"):
        if _skeleton_node(kind) is None:
            return None
        node = _usage_node(element, kind)
        if in_body:
            member_name = (
                "NonOccurrenceUsageMember"
                if kind in _NON_OCCURRENCE_KINDS
                else "OccurrenceUsageMember"
            )
            return {
                "name": member_name,
                "prefix": None,
                "ownedRelatedElement": [_usage_body(node, kind)],
            }
        return {
            "name": "PackageMember",
            "prefix": None,
            "ownedRelatedElement": {
                "name": "UsageElement",
                "ownedRelatedElement": _usage_body(node, kind),
            },
        }
    return None


def _import_node(element: XMIElement) -> Optional[Dict[str, object]]:
    visibility = element.get("visibility") or "private"
    is_wildcard = element.type == "NamespaceImport"
    target: Optional[Dict[str, object]] = None
    for feature in (
        "importedMembership",
        "importedNamespace",
        "namespace",
        "memberElement",
    ):
        values = element.refs(feature)
        if values:
            target = _qualified_name(values[0])
            is_wildcard = is_wildcard or feature in ("importedNamespace", "namespace")
            break

    prefix = {
        "name": "ImportPrefix",
        "visibility": _visibility_node(visibility),
        "isImportAll": False,
    }
    if is_wildcard:
        inner: Dict[str, object] = {
            "name": "NamespaceImport",
            "prefix": prefix,
            "ownedRelatedElement": [],
            "namespace": {
                "name": "ImportedNamespace",
                "namespace": target,
                "isRecursive": False,
            },
        }
    else:
        inner = {
            "name": "MembershipImport",
            "prefix": prefix,
            "membership": {
                "name": "ImportedMembership",
                "importedMembership": target,
                "isRecursive": False,
            },
        }
    return {
        "name": "Import",
        "body": {"name": "RelationshipBody", "ownedRelationship": []},
        "ownedRelationship": inner,
    }


def _membership(
    element: XMIElement, in_body: bool = False
) -> Optional[Dict[str, object]]:
    """Convert an ownedRelationship instance into a package member dict."""
    if element.type in _IMPORT_TYPES:
        return _import_node(element)

    alias_name = element.get("memberName")
    target = None
    for feature, value in element.features:
        if feature in (
            "ownedRelatedElement",
            "ownedMemberElement",
            "ownedElement",
            "ownedFeature",
        ):
            if isinstance(value, XMIElement):
                return _element_member(value, in_body=in_body)
    for feature in ("memberElement", "importedMembership", "importedNamespace"):
        values = element.refs(feature)
        if values:
            target = values[0]
            break

    if alias_name is not None and target is not None:
        return {
            "name": "AliasMember",
            "prefix": None,
            "memberName": alias_name,
            "memberShortName": element.get("memberShortName"),
            "memberElement": _qualified_name(target),
            "body": {"name": "RelationshipBody", "ownedRelationship": []},
        }

    for feature in ("memberElement", "ownedMemberElement"):
        values = element.refs(feature)
        if values and isinstance(values[0], XMIElement):
            return _element_member(values[0], in_body=in_body)
    return None


def _package_members(element: XMIElement) -> List[Dict[str, object]]:
    members: List[Dict[str, object]] = []
    for child in element.children("ownedRelationship"):
        member = _membership(child)
        if member is not None:
            members.append(member)
    return members


def xmi_to_grammar(element: XMIElement) -> Optional[Dict[str, object]]:
    """Convert a package element into the grammar dict shape."""
    if element.type not in ("Package", "LibraryPackage", "Namespace"):
        return None
    node = _package_node(element)
    if node is None:
        return None
    return {
        "name": "PackageBodyElement",
        "ownedRelationship": [
            {
                "name": "PackageMember",
                "ownedRelatedElement": {
                    "name": "DefinitionElement",
                    "ownedRelatedElement": node,
                },
            }
        ],
        "ownedRelatedElement": node,
    }


# ---------------------------------------------------------------------------
# Model loading
# ---------------------------------------------------------------------------


def _load_members(members: List[Dict[str, object]], model=None):
    """Feed a member list through ``Model._load_definition``.

    ``Model._load_definition`` is the same funnel ``Model.load`` and the JSON
    interchange importer use, so imported packages go through exactly the
    object-tree construction path as textually parsed ones.
    """
    from .definition import Model

    instance = model if model is not None else Model()
    getattr(instance, "_load_definition")(members)
    for package in instance.children:
        package._xmi_imported = True
    return instance


def _package_members_for(element: XMIElement) -> List[Dict[str, object]]:
    member = _element_member(element)
    if member is None:
        return []
    return [member]


def loads_xmi(path: Union[str, "os.PathLike[str]"]) -> "Model":
    """Load the first package of an XMI resource into a :class:`Model`.

    The result is the same kind of object :func:`sysmlpy.loads` returns, built
    by the same ``Model._load_definition`` funnel.
    """
    model = read_xmi(path)
    packages = model.packages()
    if not packages:
        raise XMIError("%s contains no package" % os.fspath(path))
    return _load_members(_package_members_for(packages[0]))


def load_xmi_files(paths: Sequence[Union[str, "os.PathLike[str]"]]) -> List["Model"]:
    """Load every package across several XMI resources, one ``Model`` each."""
    model = read_xmi_files(paths)
    return load_xmi_model(model)


def load_xmi_model(model: XMIModel) -> List["Model"]:
    """Load every package of an already parsed model, one ``Model`` each."""
    models = []
    for element in model.packages():
        members = _package_members_for(element)
        if not members:
            continue
        models.append(_load_members(members))
    return models


def xmi_element_names(
    model: XMIModel, include_unnamed: bool = False
) -> Dict[str, List[str]]:
    """Return ``kind -> sorted declared names`` for the whole model."""
    names: Dict[str, List[str]] = {}
    for element in model.elements:
        name = element.declared_name or element.declared_short_name
        if name is None and not include_unnamed:
            continue
        names.setdefault(element.type, []).append(name or "")
    for key in names:
        names[key] = sorted(names[key])
    return names
