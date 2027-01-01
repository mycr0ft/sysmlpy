"""Write SysML v2 and KerML models back out as EMF/XMI resources.

This module is the write side of the interchange pair: :mod:`sysmlpy.xmi_io`
reads EMF/XMI into an :class:`~sysmlpy.xmi_io.XMIModel` (and, on request, into
the regular :class:`sysmlpy.definition.Model` object tree); this module turns
either of those back into SysML-v2-Pilot-shaped XMI text.

Public API
----------
``write_xmi(source, path=None, ...)``
    Serialise one resource and return the text (optionally writing ``path``).
    ``source`` is an :class:`~sysmlpy.xmi_io.XMIModel`, an
    :class:`~sysmlpy.xmi_io.XMIElement`, a :class:`sysmlpy.definition.Model`,
    a :class:`sysmlpy.definition.Package`, or a path to an existing resource.
``write_xmi_files(model, directory)``
    Write every resource of an :class:`~sysmlpy.xmi_io.XMIModel` into a
    directory, keeping the original basenames so cross-resource ``href``
    references keep resolving.
``xmi_structure(source)`` / ``xmi_signature(source)``
    Canonical, order-insensitive structural description of what the reader
    would import from ``source`` (and a SHA-256 over it).  This is the
    round-trip gate: read a resource, write it back, re-read the export, and
    compare signatures.
``model_structure(model)`` / ``model_signature(model)``
    The same idea one level up, over the ``sysmlpy`` object tree.

Wire format
-----------
The output follows the convention the reader consumes and that the SysML v2
pilot release emits:

* an XMI 2.0 envelope, ``xmlns:xmi="http://www.omg.org/XMI"`` and
  ``xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance"``, with the
  metamodel namespace bound to ``sysml`` or ``kerml``;
* the metaclass of a nested element is carried by
  ``xsi:type="sysml:PartUsage"`` and the *tag* is the containment feature it
  fills (``ownedRelationship``, ``ownedRelatedElement``, ``memberElement``,
  ...);
* identity is ``xmi:id``, and the pilot repeats the same UUID in
  ``elementId``.  Both are written for every identified element, so
  ``elementId`` always equals ``xmi:id``;
* references are written as a bare UUID attribute when the target lives in
  the same resource and the feature is a single-valued typed reference
  (``type="..."``), and as a child element carrying ``href`` otherwise
  (``<memberElement href="#uuid"/>``, ``<type href="relative/path.ext#uuid"/>``,
  or the original unresolvable href for external content).

Identity
--------
``xmi:id`` never comes from import order or from ``id()``:

* for a source produced by :mod:`sysmlpy.xmi_io`, the id is the element's own
  ``xmi:id``/``elementId`` (and, for a source that went through the object
  tree, the ``elementId`` stamped on the object by the reader);
* for a model built textually, ids are UUIDv5 values derived from the
  element's qualified name and metaclass, so the same model always exports to
  the same ids.

Documented limitations
----------------------
1.  *Reference spelling is normalised.*  The reader accepts a bare UUID,
    ``xmi:idref``, and ``relative/path.ext#uuid``; the writer picks one
    canonical spelling per situation (see above).  The resolved target is
    identical, so structural signatures match, but the original spelling is
    not reproduced byte for byte.
2.  *Reference order.*  Containment features keep their document order;
    references are written after the containment children of their owner,
    grouped by feature.  The structure (which feature points at which id) is
    preserved, the interleaving with containment is not.
3.  *Object-tree fidelity.*  Exporting a :class:`sysmlpy.definition.Model`
    round-trips everything the object tree keeps: kinds, names, nesting,
    typing by name, imports and documentation on packages.  What the reader
    already documents as degraded stays degraded (expressions and literal
    values, the ``isAbstract``/``isComposite``/``isDerived``/``isEnd`` flags
    and multiplicities, documentation attached to definitions and usages,
    and kinds that never entered the object tree).  Export the
    :class:`~sysmlpy.xmi_io.XMIModel` instead of the object tree when those
    matter: that path is lossless apart from the two points above.
"""

from __future__ import annotations

import hashlib
import os
import re
import uuid
from dataclasses import dataclass, field
from typing import Dict, Iterable, List, Optional, Sequence, Tuple, Union

from .xmi_io import (
    KERML_NS,
    SYSML_NS,
    SUPPORTED_NAMESPACES,
    XMI_NS,
    XSI_NS,
    ExternalRef,
    XMIDocument,
    XMIElement,
    XMIError,
    XMIModel,
    read_xmi,
    _REFERENCE_FEATURES,
)

__all__ = [
    "XMINode",
    "write_xmi",
    "write_xmi_files",
    "xmi_structure",
    "xmi_signature",
    "model_structure",
    "model_signature",
]

#: Namespace used for the deterministic UUIDv5 ids handed to elements that do
#: not carry an ``elementId`` of their own.
_ID_NAMESPACE = uuid.UUID("6f1b0c76-9d3d-5c1e-8f52-2f3c3a5e4b19")

_SYSML_PREFIX = "sysml"
_KERML_PREFIX = "kerml"


# ---------------------------------------------------------------------------
# Node model
# ---------------------------------------------------------------------------


@dataclass
class XMINode:
    """A wire-format node: tag, optional metaclass, id, attributes, children."""

    tag: str
    type: Optional[str] = None
    id: str = ""
    attrs: Dict[str, str] = field(default_factory=dict)
    children: List["XMINode"] = field(default_factory=list)

    def add(self, child: "XMINode") -> "XMINode":
        self.children.append(child)
        return child

    def set(self, name: str, value: str) -> "XMINode":
        if value is not None:
            self.attrs[name] = str(value)
        return self


def _prefix_for(namespace: str) -> str:
    return _KERML_PREFIX if namespace == KERML_NS else _SYSML_PREFIX


# ---------------------------------------------------------------------------
# Reading a source into nodes
# ---------------------------------------------------------------------------


def _as_model(source) -> XMIModel:
    if isinstance(source, XMIModel):
        return source
    if isinstance(source, XMIElement):
        model = XMIModel()
        path = source.document or ""
        if not path:
            raise XMIError("element %r does not belong to a document" % (source.id,))
        root = source
        while root.parent is not None:
            root = root.parent
        model.add_document(XMIDocument(path=path, namespace=SYSML_NS, root=root))
        return model
    if isinstance(source, (str, bytes, os.PathLike)):
        return read_xmi(source)
    raise XMIError("cannot export %r as XMI" % (type(source).__name__,))


def _reference_stubs(document) -> Dict[str, str]:
    """Map an href to the metaclass declared on its unresolvable stub.

    The pilot writes an unresolvable reference as
    ``<memberElement xsi:type="sysml:DataType" href="...#uuid"/>``.  The reader
    keeps that stub as an element that no containment feature reaches, so it
    has to be harvested here to be reproduced on the way out.  The stub's
    metaclass is a property of the target, so the href alone keys the map.
    """
    reachable = set()
    stack = [document.root]
    while stack:
        current = stack.pop()
        for _feature, child in current.features:
            if id(child) not in reachable:
                reachable.add(id(child))
                stack.append(child)
    stubs: Dict[str, str] = {}
    for element in document.elements:
        if id(element) in reachable:
            continue
        href = element.attrs.get("href")
        if not href:
            continue
        declared = element.attrs.get("xsi:type") or ""
        if ":" in declared:
            declared = declared.split(":", 1)[1]
        if not declared and element.type != element.container_feature:
            declared = element.type
        if declared:
            stubs[href] = declared
    return stubs


def _node_from_element(
    element: XMIElement, prefix: str, stubs: Optional[Dict[str, str]] = None
) -> XMINode:
    document = element.document or ""
    node = XMINode(tag=element.type or "", type=element.type, id=element.id or "")
    for name, value in element.attrs.items():
        if name in ("xmi:id", "xmi:version", "elementId", "xsi:type"):
            continue
        node.attrs[name] = value
    for feature, child in element.features:
        sub = _node_from_element(child, prefix, stubs)
        sub.tag = feature
        node.add(sub)
    for feature, values in element.references.items():
        if feature in element.attr_references and values:
            # The resource spelled this reference as an attribute; keep it so.
            target = (
                values[0].id
                if isinstance(values[0], XMIElement)
                else getattr(values[0], "target", None)
            )
            if target:
                node.attrs[feature] = target
                continue
        for value in values:
            _append_reference(node, feature, value, document, stubs)
    return node


def _reference_href(value, document: str) -> str:
    """Pilot-style href for a reference: ``#id`` at home, ``file#id`` abroad."""
    if isinstance(value, ExternalRef):
        target = value.target or ""
        if value.href:
            return (
                value.href
                if "#" in value.href or not target
                else "%s#%s" % (value.href, target)
            )
        return "#" + target if target else "#"
    target = value.id or ""
    home = value.document or ""
    if not target:
        return "#"
    if not home or os.path.basename(home) == os.path.basename(document or ""):
        return "#" + target
    return "%s#%s" % (os.path.basename(home), target)


def _append_reference(
    node: XMINode,
    feature: str,
    value,
    document: str,
    stubs: Optional[Dict[str, str]] = None,
) -> int:
    """Attach one reference value to ``node``, returning the feature it used."""
    if isinstance(value, (XMIElement, ExternalRef)):
        href = _reference_href(value, document)
        stub_type = (stubs or {}).get(href)
        node.add(XMINode(tag=feature, type=stub_type, attrs={"href": href}))
        return 1
    if isinstance(value, str) and value:
        node.attrs[feature] = value
        return 0
    return 0


def _is_local_name(value: str) -> bool:
    return bool(re.match(r"^[A-Za-z_][\w.-]*$", value or ""))


# ---------------------------------------------------------------------------
# Object-tree source
# ---------------------------------------------------------------------------

#: Python API class -> SysML metaclass stem (``Usage``/``Definition`` suffix
#: appended depending on ``is_definition``).
_METACLASS_STEMS = {
    "Part": "Part",
    "Attribute": "Attribute",
    "Item": "Item",
    "Port": "Port",
    "Action": "Action",
    "State": "State",
    "Connection": "Connection",
    "Interface": "Interface",
    "Flow": "Flow",
    "Allocation": "Allocation",
    "Requirement": "Requirement",
    "Constraint": "Constraint",
    "Calculation": "Calculation",
    "UseCase": "UseCase",
    "Case": "Case",
    "AnalysisCase": "AnalysisCase",
    "VerificationCase": "VerificationCase",
    "Concern": "Concern",
    "View": "View",
    "Rendering": "Rendering",
    "Enumeration": "Enumeration",
    "Occurrence": "Occurrence",
    "Metadata": "Metadata",
    "Connection": "Connection",
}

_IMPORT_RE = re.compile(
    r"^\s*(?P<visibility>private|public|protected)?\s*import\s+(?P<target>.+?)\s*;?\s*$"
)


def _metaclass_for(obj) -> Optional[str]:
    name = type(obj).__name__
    if name in ("Package", "LibraryPackage"):
        return name
    if name in ("Model", "RootNamespace"):
        return None
    stem = _METACLASS_STEMS.get(name)
    if stem is None:
        if name.endswith("Definition") or name.endswith("Usage"):
            return name
        stem = name
    is_definition = getattr(obj, "is_definition", None)
    if is_definition is None:
        is_definition = name.endswith("Definition")
    return "%s%s" % (stem, "Definition" if is_definition else "Usage")


def _stable_id(namespace: str, *parts: str) -> str:
    return str(uuid.uuid5(_ID_NAMESPACE, namespace + "::" + "::".join(parts)))


class _ModelExporter:
    """Turn a ``sysmlpy`` object tree into :class:`XMINode` values."""

    def __init__(self, prefix: str = _SYSML_PREFIX) -> None:
        self.prefix = prefix
        self._used: Dict[str, int] = {}
        self._ids: Dict[int, str] = {}

    # -- identity ---------------------------------------------------------
    def _claim(self, candidate: str) -> str:
        seen = self._used.get(candidate, 0)
        self._used[candidate] = seen + 1
        if not seen:
            return candidate
        return "%s-%d" % (candidate, seen + 1)

    def _element_id(self, obj, path: str, metaclass: str) -> str:
        known = self._ids.get(id(obj))
        if known:
            return known
        source_id = getattr(obj, "_xmi_id", None) or getattr(obj, "elementId", None)
        if isinstance(source_id, str) and source_id:
            identifier = self._claim(source_id)
        else:
            identifier = self._claim(_stable_id("element", path, metaclass))
        self._ids[id(obj)] = identifier
        return identifier

    def _membership_id(self, path: str, metaclass: str) -> str:
        return self._claim(
            _stable_id("membership", path, "OwningMembership", metaclass)
        )

    # -- membership -------------------------------------------------------
    def _membership(self, owner_path: str, child, kind_override: str = "") -> XMINode:
        metaclass = kind_override or _metaclass_for(child) or "Element"
        name = getattr(child, "name", "") or ""
        path = "%s/%s:%s" % (owner_path, name, metaclass)
        element = XMINode(
            tag="ownedRelatedElement",
            type=metaclass,
            id=self._element_id(child, path, metaclass),
        )
        if name:
            element.set("declaredName", name)
        self._fill_element(element, child, path)
        return XMINode(
            tag="ownedRelationship",
            type="OwningMembership",
            id=self._membership_id(path, metaclass),
            children=[element],
        )

    def _fill_element(self, node: XMINode, obj, path: str) -> None:
        if getattr(obj, "is_abstract", False):
            node.set("isAbstract", "true")
        typed = getattr(obj, "typed_by_name", None)
        if typed:
            target = (
                self._ids.get(id(self._named.get(typed)))
                if hasattr(self, "_named")
                else None
            )
            if target:
                node.set("type", target)
            else:
                # A name the model never defines stays a name: the reader turns an
                # unqualified attribute value into an external reference, and a
                # child stub element would add an identity-less element record.
                node.set("type", typed)
        doc = getattr(obj, "doc", None)
        if isinstance(doc, str) and doc.strip():
            node.add(
                XMINode(
                    tag="ownedRelationship",
                    type="OwningMembership",
                    id=self._membership_id(path, "Documentation"),
                    children=[
                        XMINode(
                            tag="ownedRelatedElement",
                            type="Documentation",
                            attrs={"body": doc},
                        )
                    ],
                )
            )
        for child in getattr(obj, "children", []) or []:
            if _metaclass_for(child) is None:
                continue
            node.add(self._membership(path, child))

    def _imports(self, package) -> Iterable[XMINode]:
        for item in getattr(package, "imports", []) or []:
            text = ""
            try:
                text = item.dump()
            except Exception:  # pragma: no cover - defensive
                text = ""
            match = _IMPORT_RE.match(text)
            if not match:
                continue
            target = match.group("target").rstrip(";").strip()
            visibility = (match.group("visibility") or "private").strip()
            wildcard = target.endswith("::*")
            if wildcard:
                target = target[: -len("::*")]
            metaclass = "NamespaceImport" if wildcard else "MembershipImport"
            node = XMINode(
                tag="ownedRelationship",
                type=metaclass,
                id=self._membership_id(
                    "import/" + visibility, "%s:%s" % (metaclass, target)
                ),
            )
            node.set("visibility", visibility)
            # Name-only import targets stay attributes, like the type reference
            # above: a child stub would import as an identity-less element.
            node.set("importedNamespace" if wildcard else "importedMembership", target)
            yield node

    def _package(self, package, path: str) -> XMINode:
        metaclass = (
            "LibraryPackage"
            if getattr(package, "is_standard_library", False)
            else "Package"
        )
        node = XMINode(
            tag="ownedRelatedElement",
            type=metaclass,
            id=self._element_id(package, path, metaclass),
        )
        name = getattr(package, "name", "") or ""
        if name:
            node.set("declaredName", name)
        if metaclass == "LibraryPackage":
            node.set("isStandard", "true")
        for import_node in self._imports(package):
            node.add(import_node)
        doc = getattr(package, "doc", None)
        if isinstance(doc, str) and doc.strip():
            node.add(
                XMINode(
                    tag="ownedRelationship",
                    type="OwningMembership",
                    id=self._membership_id(path, "Documentation"),
                    children=[
                        XMINode(
                            tag="ownedRelatedElement",
                            type="Documentation",
                            attrs={"body": doc},
                        )
                    ],
                )
            )
        for child in getattr(package, "children", []) or []:
            if _metaclass_for(child) is None:
                continue
            node.add(self._membership(path, child))
        return node

    def export(self, source) -> XMINode:
        members = _top_level(source)
        self._named: Dict[str, object] = {}
        for obj in members:
            self._collect_names(obj)
        root = XMINode(
            tag=self.prefix + ":Namespace",
            type=None,
            id=self._claim(_stable_id("root", "/")),
        )
        for obj in members:
            if type(obj).__name__ in ("Package", "LibraryPackage"):
                path = package_import_path(obj)
                root.add(
                    self._wrap_membership(
                        self._package(obj, path), path, "OwningMembership"
                    )
                )
            else:
                root.add(self._membership("/", obj))
        return root

    def _wrap_membership(self, element: XMINode, path: str, metaclass: str) -> XMINode:
        return XMINode(
            tag="ownedRelationship",
            type=metaclass,
            id=self._membership_id(path, element.type or "Element"),
            children=[element],
        )

    def _collect_names(self, obj) -> None:
        name = getattr(obj, "name", None)
        if name:
            self._named.setdefault(name, obj)
        for child in getattr(obj, "children", []) or []:
            self._collect_names(child)


def _top_level(source) -> List[object]:
    if hasattr(source, "packages") and not hasattr(source, "children"):
        return list(source.packages())
    children = list(getattr(source, "children", []) or [])
    if type(source).__name__ in ("Package", "LibraryPackage"):
        return [source]
    if type(source).__name__ in ("Model", "RootNamespace"):
        packages = [
            c for c in children if type(c).__name__ in ("Package", "LibraryPackage")
        ]
        return packages or children
    return [source] if children else []


# ---------------------------------------------------------------------------
# Serialisation
# ---------------------------------------------------------------------------


def _escape(value: str) -> str:
    text = str(value)
    text = text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
    text = text.replace('"', "&quot;")
    text = text.replace("\r", "&#xD;").replace("\n", "&#xA;").replace("\t", "&#x9;")
    return text


def _emit(
    node: XMINode, prefix: str, namespace: str, level: int, indent: str, out: List[str]
) -> None:
    pad = indent * level
    tag = node.tag
    if level == 0 and ":" not in tag:
        tag = "%s:%s" % (prefix, tag)
    attrs: List[str] = []
    if level == 0:
        attrs.append('xmi:version="2.0"')
        attrs.append('xmlns:xmi="%s"' % XMI_NS)
        attrs.append('xmlns:xsi="%s"' % XSI_NS)
        attrs.append('xmlns:%s="%s"' % (prefix, namespace))
    elif node.type:
        attrs.append('xsi:type="%s:%s"' % (prefix, node.type))
    if node.id:
        attrs.append('xmi:id="%s"' % _escape(node.id))
        attrs.append('elementId="%s"' % _escape(node.id))
    for name, value in node.attrs.items():
        attrs.append('%s="%s"' % (name, _escape(value)))
    if node.children:
        out.append("%s<%s %s>" % (pad, tag, " ".join(attrs)))
        for child in node.children:
            _emit(child, prefix, namespace, level + 1, indent, out)
        out.append("%s</%s>" % (pad, tag))
    else:
        out.append("%s<%s %s/>" % (pad, tag, " ".join(attrs)))


def _serialise(
    root: XMINode,
    *,
    namespace: str,
    prefix: str,
    declaration: bool,
    indent: str,
    newline: str,
) -> str:
    out: List[str] = []
    if declaration:
        out.append('<?xml version="1.0" encoding="UTF-8"?>')
    _emit(root, prefix, namespace, 0, indent, out)
    return newline.join(out) + newline


# ---------------------------------------------------------------------------
# Public writer
# ---------------------------------------------------------------------------


def _select_document(model: XMIModel, document=None):
    documents = list(model.documents.values())
    if not documents:
        raise XMIError("model contains no documents to export")
    if document is None:
        if len(documents) > 1:
            raise XMIError(
                "model contains %d documents; pass document=... to choose one"
                % len(documents)
            )
        return documents[0]
    if isinstance(document, int):
        return documents[document]
    wanted = os.path.basename(os.fspath(document))
    for doc in documents:
        if os.path.basename(doc.path) == wanted or doc.path == document:
            return doc
    raise XMIError("model has no document named %r" % (document,))


def write_xmi(
    source,
    path: Optional[Union[str, os.PathLike]] = None,
    *,
    document=None,
    namespace: Optional[str] = None,
    declaration: bool = True,
    indent: str = "  ",
    newline: str = "\n",
    encoding: str = "utf-8",
) -> str:
    """Serialise ``source`` to XMI text, optionally writing it to ``path``.

    ``source`` may be an :class:`~sysmlpy.xmi_io.XMIModel`, an
    :class:`~sysmlpy.xmi_io.XMIElement`, a :class:`sysmlpy.definition.Model`,
    a :class:`sysmlpy.definition.Package`, or a path to an existing resource.
    ``namespace`` defaults to the namespace of the source document (so KerML
    resources stay KerML) or to the SysML v2 namespace for object trees.
    """
    if (
        isinstance(source, XMIModel)
        or isinstance(source, XMIElement)
        or isinstance(source, (str, bytes, os.PathLike))
    ):
        model = _as_model(source)
        doc = _select_document(model, document)
        resolved = namespace or doc.namespace or SYSML_NS
        if resolved not in SUPPORTED_NAMESPACES:
            raise XMIError("unsupported namespace %r" % (resolved,))
        prefix = _prefix_for(resolved)
        root = _node_from_element(doc.root, prefix, _reference_stubs(doc))
        text = _serialise(
            root,
            namespace=resolved,
            prefix=prefix,
            declaration=declaration,
            indent=indent,
            newline=newline,
        )
    else:
        resolved = namespace or SYSML_NS
        if resolved not in SUPPORTED_NAMESPACES:
            raise XMIError("unsupported namespace %r" % (resolved,))
        prefix = _prefix_for(resolved)
        exporter = _ModelExporter(prefix)
        root = exporter.export(source)
        text = _serialise(
            root,
            namespace=resolved,
            prefix=prefix,
            declaration=declaration,
            indent=indent,
            newline=newline,
        )
    if path is not None:
        with open(os.fspath(path), "w", encoding=encoding, newline="") as handle:
            handle.write(text)
    return text


def write_xmi_files(
    model: XMIModel,
    directory: Union[str, os.PathLike],
    *,
    namespace: Optional[str] = None,
    declaration: bool = True,
    indent: str = "  ",
    newline: str = "\n",
) -> List[str]:
    """Write every resource of ``model`` into ``directory``; return the paths."""
    model = _as_model(model)
    os.makedirs(os.fspath(directory), exist_ok=True)
    written: List[str] = []
    for doc in model.documents.values():
        name = os.path.basename(doc.path) or "resource%s" % _suffix_for(doc.namespace)
        target = os.path.join(os.fspath(directory), name)
        write_xmi(
            model,
            target,
            document=doc.path,
            namespace=namespace or doc.namespace or SYSML_NS,
            declaration=declaration,
            indent=indent,
            newline=newline,
        )
        written.append(target)
    return written


def _suffix_for(namespace: str) -> str:
    return ".kermlx" if namespace == KERML_NS else ".sysmlx"


# ---------------------------------------------------------------------------
# Signatures
# ---------------------------------------------------------------------------


def _reference_text(values: Sequence) -> str:
    parts: List[str] = []
    for value in values:
        if isinstance(value, XMIElement):
            parts.append(value.id or "?")
        elif isinstance(value, ExternalRef):
            parts.append("external:%s" % (value.target or value.href or ""))
        else:
            parts.append(str(value))
    return ",".join(sorted(parts))


def xmi_structure(source, *, attributes: bool = True) -> List[str]:
    """Canonical, order-insensitive structure of what the reader imports.

    One record per resource (namespace and element count) followed by one
    record per element: document, id, metaclass, containment feature, parent
    id, declared name and short name, sorted attributes, and sorted reference
    targets per feature.  Records are sorted, so re-spelling references or
    interleaving them differently does not change the result.
    """
    model = _as_model(source)
    documents = sorted(
        model.documents.values(), key=lambda doc: os.path.basename(doc.path)
    )
    records: List[str] = []
    for doc in documents:
        base = os.path.basename(doc.path)
        elements = list(doc.elements)
        records.append(
            "%s|namespace=%s|elements=%d" % (base, doc.namespace, len(elements))
        )
        per_element: List[str] = []
        for element in elements:
            refs = ";".join(
                "%s=%s" % (feature, _reference_text(values))
                for feature, values in sorted(element.references.items())
            )
            attr_text = ""
            if attributes:
                attr_text = ";".join(
                    "%s=%s" % (name, element.attrs[name])
                    for name in sorted(element.attrs)
                )
            per_element.append(
                "%s|id=%s|type=%s|feature=%s|parent=%s|name=%s|short=%s|attrs=%s|refs=%s"
                % (
                    base,
                    element.id or "",
                    element.type or "",
                    element.container_feature or "",
                    element.parent.id if element.parent is not None else "",
                    element.declared_name or "",
                    element.declared_short_name or "",
                    attr_text,
                    refs,
                )
            )
        records.extend(sorted(per_element))
    return records


def xmi_signature(source, *, attributes: bool = True) -> str:
    """SHA-256 over :func:`xmi_structure`."""
    payload = "\n".join(xmi_structure(source, attributes=attributes))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def model_structure(model, *, include_dump: bool = False) -> List[str]:
    """Canonical structure of a ``sysmlpy`` object tree.

    One record per member: package path, grammar class, name, whether it is a
    definition, its declared type name, and (optionally) its ``dump()`` text
    with whitespace collapsed.
    """
    records: List[str] = []
    packages = _top_level(model)
    if not packages:
        packages = [model]

    def walk(obj, path: str) -> None:
        for child in getattr(obj, "children", []) or []:
            name = getattr(child, "name", "") or ""
            kind = type(child).__name__
            child_path = "%s/%s:%s" % (path, name, kind)
            typed = getattr(child, "typed_by_name", None) or ""
            record = "%s|definition=%s|type=%s" % (
                child_path,
                bool(getattr(child, "is_definition", False)),
                typed,
            )
            if include_dump:
                try:
                    text = " ".join(str(child.dump()).split())
                except Exception:  # pragma: no cover - defensive
                    text = ""
                record += "|dump=" + text
            records.append(record)
            walk(child, child_path)

    for package in packages:
        name = getattr(package, "name", "") or ""
        records.append(
            "package:%s|doc=%s|imports=%d"
            % (
                name,
                " ".join(str(getattr(package, "doc", "") or "").split()),
                len(getattr(package, "imports", []) or []),
            )
        )
        walk(package, package_import_path(package, name))
    return sorted(records)


def package_import_path(package, name: str = "") -> str:
    """Stable, human-readable path prefix for records of ``package``."""
    return "/%s" % (name or getattr(package, "name", "") or "Package")


def model_signature(model, *, include_dump: bool = False) -> str:
    """SHA-256 over :func:`model_structure`."""
    payload = "\n".join(model_structure(model, include_dump=include_dump))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
