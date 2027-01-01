#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Created on Tue Jul 11 10:14:18 2023

@author: mycr0ft
"""

from sysmlpy._revision import touch as _touch
from sysmlpy import _revision
import uuid as uuidlib

from typing import TypeVar

from sysmlpy.formatting import classtree
from sysmlpy.antlr_parser import SysMLSyntaxError
from sysmlpy.navigate import Searchable, check_traverse_callback
from sysmlpy.grammar.classes import (
    AnnotatingElement,
    Identification,
    PackageMember,
    PackageBody,
    RootNamespace,
)
from sysmlpy.grammar.classes import Package as PackageGrammar

from sysmlpy import (
    Part,
    Item,
    Port,
    Requirement,
    UseCase,
    Attribute,
    Action,
    Case,
    AnalysisCase,
    VerificationCase,
    Interface,
    Message,
    Dependency,
    Occurrence,
)
from sysmlpy.usage import (
    Binding,
    Succession,
    State,
    Constraint,
    Connection,
    Flow,
    Calculation,
    Enumeration,
    Allocation,
    Metadata,
    Rendering,
    Individual,
    FlowDef,
    View,
    Viewpoint,
    Concern,
    Reference,
    Interaction,
    Verify,
    EnumeratedValue,
)
from sysmlpy.usage import _comment_body_to_text as _comment_body_to_text_package
from sysmlpy.usage import _metadata_from_feature
from sysmlpy.usage import _load_behavior_child

ModelType = TypeVar("Model", bound="Model")


class Model(Searchable):
    """Root model container.  Exposes typed accessors and ``find()`` / ``all()``
    across all child packages and their contents."""

    sysml_type = None  # Model is the root, not a SysML element itself

    def _children_of_type(self, *sysml_types):
        """Model-level kind accessors descend through the top-level packages.

        Issue #125: ``loads()`` always wraps source in a Model whose only
        children are Packages, so the direct-children accessors inherited from
        :class:`~sysmlpy.navigate.Searchable` returned ``[]`` for every model
        the loader can produce (``package.requirements`` worked,
        ``model.requirements`` did not).  Package lookups stay direct; every
        other kind aggregates the top-level packages' direct children, which
        keeps the documented "one level below" contract.
        """
        direct = super()._children_of_type(*sysml_types)
        if "package" in sysml_types:
            return direct
        for package in self.packages:
            direct.extend(package._children_of_type(*sysml_types))
        return direct

    def __init__(self):
        """Initialize an empty root model container.

        Creates a UUID-based name and empty children list. The model serves
        as the root namespace for all packages and their contents.
        """
        self.name = str(uuidlib.uuid4())
        self.children = []
        self.typedby = None
        self.grammar = None
        self.parent = None
        # Issue #349: ordered root-level doc/comment annotations —
        # (position, grammar object) where position counts the model children
        # (packages) loaded before it, so dump() re-emits every root comment
        # in place.  Mirrors ``Package._body_annotations`` (issues
        # #177-#183); the annotations are deliberately not `children`, which
        # stay packages-only (issue #125).
        self._body_annotations = []
        # Issue #304: revision of the object tree the grammar body was last
        # built from; the evaluator re-parses when an edit moved it on.
        self._synced_revision = _revision.current()

    def __repr__(self):
        """Return a developer-friendly string representation.

        Returns
        -------
        str
            String showing child elements for debugging.
        """
        cls_name = self.__class__.__name__
        if self.children:
            children_repr = ", ".join(repr(c) for c in self.children)
            return f"{cls_name}(children=[{children_repr}])"
        return f"{cls_name}()"

    def load(
        self: type[ModelType], s: str, library=None, rescue_language="English"
    ) -> ModelType:
        """Load a SysML model from a string using ANTLR4 parser.

        Parameters
        ----------
        s : str
            The SysML source code to parse.
        library : str or Path, optional
            Path to SysML v2 library files for resolving imports.

        Returns
        -------
        Model
            The loaded model.
        """
        from sysmlpy import load_grammar_antlr

        # Issue #185: remember the ``library`` argument so that a later
        # ``analyze(model)`` (without an explicit ``library=``) resolves
        # imports against the same directory the model was loaded with.
        # Previously the parameter was threaded down to the parser and
        # silently dropped, so ``loads(src, library='.')`` never resolved
        # an import of a package defined in another file in that directory.
        if library is not None:
            from pathlib import Path

            paths = [library] if isinstance(library, (str, Path)) else list(library)
            self._load_library_paths = [Path(p) for p in paths]

        # Model requires the input to be a package declaration
        # Check if the string starts with a valid SysML keyword that's not 'package' or 'library'
        s_stripped = s.strip() if isinstance(s, str) else s
        if isinstance(s_stripped, str):
            # List of known SysML top-level keywords (definitions and usages that must be wrapped)
            invalid_starts = [
                "item",
                "part",
                "port",
                "attribute",
                "action",
                "state",
                "connection",
                "interface",
                "requirement",
                "case",
                "use",
                "calc",
                "constraint",
                "concern",
                "ref",
                "flow",
                "allocation",
                "view",
                "viewpoint",
                "rendering",
                "metadata",
                "individual",
            ]
            first_word = s_stripped.split(None, 1)[0] if s_stripped.split() else ""
            if first_word in invalid_starts:
                raise ValueError("Base Model must be encapsulated by a package.")

        kerml_source = None
        try:
            definition = load_grammar_antlr(
                s, library=library, rescue_language=rescue_language
            )["ownedRelationship"]
        except SysMLSyntaxError:
            # KerML notation: the SysML grammar has no productions for the
            # KerML classifier/feature head keywords, so retry once with the
            # heads rewritten to their SysML equivalents (PLAN-gaps 1c).
            from sysmlpy.kerml.bridge import to_sysml_text

            kerml_source = to_sysml_text(s) if isinstance(s, str) else None
            if kerml_source is None or not kerml_source.units:
                raise
            definition = load_grammar_antlr(
                kerml_source.text, library=library, rescue_language=rescue_language
            )["ownedRelationship"]
        model = self._load_definition(definition)
        if kerml_source is not None:
            model._kerml_source = s
            model._kerml_units = list(kerml_source.units)

        # Issue #187: ``library=`` made imports resolve for validation but
        # the library files themselves were never parsed into the object
        # tree, so evaluation-time name resolution (``get_value`` /
        # ``evaluate_expression``) could not see a library-defined element
        # and fell back to the reference text (a default of ``priceA``
        # stayed ``'priceA'`` instead of evaluating to 640).  Merge the
        # namespaces the source imports from the library into the model.
        # Done last so packages defined by the loaded source win.
        if library is not None and isinstance(s, str):
            from sysmlpy.project import merge_library_namespaces

            merge_library_namespaces(
                model, kerml_source.text if kerml_source is not None else s, library
            )

        return model

    def _load_definition(self: type[ModelType], definition) -> ModelType:
        """Build the model from a parsed definition-dict member list.

        Shared by :meth:`load` (fresh parse) and the JSON interchange
        importer (v0.63.0 — ``from_interchange`` feeds the rebuilt dict
        straight into this path).
        """
        member_grammar = []
        found_package = False
        for member in definition:
            if "ownedRelatedElement" not in member:
                if member.get("name") in ("Import", "AliasMember"):
                    member_grammar.append(member)
                continue
            elem_type = member["ownedRelatedElement"]["name"]
            if elem_type == "DefinitionElement":
                de = member["ownedRelatedElement"]
                elem_class = de["ownedRelatedElement"]["name"]
                if elem_class == "Package":
                    found_package = True
                    p = Package().load_from_grammar(
                        PackageGrammar(de["ownedRelatedElement"])
                    )
                    p.parent = self
                    self.children.append(p)
                    member_grammar.append(p._get_definition(child="PackageBody"))
                elif elem_class == "AnnotatingElement" and self._remember_annotation(
                    de["ownedRelatedElement"]
                ):
                    # Issue #349: a root-level ``comment``/``doc`` annotates
                    # the model, not a package.  A leading one used to be
                    # skipped outright by the ``found_package`` guard below,
                    # and a trailing one was appended to the *last package's*
                    # body grammar, where ``_ensure_body``'s member template
                    # dropped it — dump() lost both.  Record it at its source
                    # position instead (``_remember_annotation`` returns
                    # False for an annotating element it cannot re-emit, which
                    # falls through to the historical handling).
                    member_grammar.append(member)
                elif found_package:
                    member_grammar.append(member)
                    p.grammar.body.children.append(PackageMember(member))
            elif elem_type == "UsageElement" and found_package:
                member_grammar.append(member)
                p.grammar.body.children.append(PackageMember(member))

        if not found_package:
            # Wrap bare top-level definitions in a synthetic package
            synthetic_relationships = []
            for member in definition:
                if "ownedRelatedElement" not in member:
                    if member.get("name") in ("Import", "AliasMember"):
                        member_grammar.append(member)
                    continue
                if member["ownedRelatedElement"]["name"] == "DefinitionElement":
                    de = member["ownedRelatedElement"]
                    if de["ownedRelatedElement"]["name"] == "AnnotatingElement":
                        continue
                    synthetic_relationships.append(
                        {
                            "name": "PackageMember",
                            "prefix": None,
                            "ownedRelatedElement": de,
                        }
                    )

            if synthetic_relationships:
                synthetic_definition = {
                    "name": "Package",
                    "declaration": {
                        "name": "PackageDeclaration",
                        "identification": {
                            "name": "Identification",
                            "declaredName": None,
                            "declaredShortName": None,
                        },
                    },
                    "body": {
                        "name": "PackageBody",
                        "ownedRelationship": synthetic_relationships,
                    },
                    "ownedRelationship": [],
                }
                p = Package().load_from_grammar(PackageGrammar(synthetic_definition))
                p.parent = self
                self.children.append(p)
                member_grammar.append(p._get_definition(child="PackageBody"))
            else:
                raise ValueError("Base Model must be encapsulated by a package.")

        self.grammar = RootNamespace(
            {"name": "PackageBodyElement", "ownedRelationship": member_grammar}
        )

        return self

    def _remember_annotation(self, annotating_definition):
        """Record a root-level doc/comment at its source position (#349).

        ``position`` counts the model children (packages) loaded before the
        annotation, plus the annotations already recorded, so a root comment
        keeps its place relative to its sibling packages.  ``_ensure_body``
        re-emits every recorded annotation through the same
        ``_package_annotation_member`` helper a package body uses.

        Parameters
        ----------
        annotating_definition : dict
            ``AnnotatingElement`` grammar dict taken from a root member.

        Returns
        -------
        bool
            True when the annotation was recorded.  False for an annotating
            element the root cannot re-emit (e.g. a ``MetadataFeature``
            annotation, which the model root has no object-tree slot for);
            the caller then keeps the historical handling.
        """
        annotating = AnnotatingElement(annotating_definition)
        inner = getattr(annotating, "children", None)
        if inner is None or inner.__class__.__name__ not in (
            "CommentSysML",
            "Documentation",
            "TextualRepresentation",
        ):
            return False
        self._body_annotations.append(
            (len(self.children) + len(self._body_annotations), inner)
        )
        return True

    def _ensure_body(self):
        """Rebuild the grammar body from current children and imports.

        Serializes all child elements into PackageMember wrappers while
        preserving ``Import`` and ``AliasMember`` declarations **at their
        original source positions** (v0.58.0).  The existing grammar body
        is used as the ordering template: each ``PackageMember`` slot is
        refilled with the fresh serialization of the next child, and any
        children beyond the recorded slots are appended at the end.

        Returns
        -------
        Model
            Self for chaining.
        """
        # Serialize all current children into PackageMember definitions
        child_defs = []
        for abc in self.children:
            v = abc._get_definition(child="PackageBody")
            # Issue #258: the child's own serialization carries no member
            # prefix (it lives on the member wrapper this loop rebuilds),
            # so re-attach the prefix captured at load time.
            mp = getattr(abc, "member_prefix", None)
            if isinstance(v, list):
                for subchild in v:
                    child_defs.append(_package_member_def(subchild, mp))
            else:
                child_defs.append(_package_member_def(v, mp))

        # Issue #349: root-level ``comment``/``doc`` members recorded at load
        # time merge into child_defs at their source positions — the same
        # mechanism a package body uses (issues #177-#183).  Without this the
        # import/member template below runs out of members at a trailing root
        # comment and drops it.
        for pos, annotating in getattr(self, "_body_annotations", None) or []:
            child_defs.insert(
                min(pos, len(child_defs)), _package_annotation_member(annotating)
            )

        existing = getattr(getattr(self, "grammar", None), "children", None)

        body = []
        if existing:
            member_iter = iter(child_defs)
            for item in existing:
                cn = item.__class__.__name__
                if cn in ("Import", "AliasMember"):
                    body.append(item.get_definition())
                elif cn == "PackageMember":
                    try:
                        body.append(next(member_iter))
                    except StopIteration:
                        break  # children shrank; drop stale members
            # children added programmatically beyond recorded slots
            body.extend(member_iter)
        else:
            body = child_defs

        if len(body) > 0:
            self.grammar = RootNamespace(
                {"name": "PackageBodyElement", "ownedRelationship": body}
            )

        # Issue #304: the grammar now matches the object tree.
        if isinstance(self, Model):
            self._synced_revision = _revision.current()

        return self

    def _get_definition(self):
        """Return the serialized grammar tree for the model.

        Returns
        -------
        dict
            Grammar tree dict ready for serialization.
        """
        return self.grammar.get_definition()

    def dump(self) -> str:
        """Serialize the model to SysML v2 textual notation.

        Returns
        -------
        str
            SysML v2 source code representing the model.

        Raises
        ------
        ValueError
            If the model has no children to serialize.

        Examples
        --------
        >>> model = sysmlpy.loads('package P { part def Wheel; }')
        >>> print(model.dump())
        package P {
           part def Wheel ;
        }
        """
        if len(self.children) == 0:
            raise ValueError("Base Model has no elements to output.")

        self._ensure_body()
        return classtree(self._get_definition()).dump()

    def __str__(self) -> str:
        """Return the SysML v2 text representation of the model."""
        try:
            return self.dump()
        except Exception:
            return repr(self)

    def _set_child(self, child):
        """Add a child package or element to the model.

        Parameters
        ----------
        child : Package or Usage
            Child element to add.

        Returns
        -------
        Model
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
            Dot-separated path like "pkg.element".

        Returns
        -------
        element or None
            The matching child element, or None if not found.
        """
        if isinstance(featurechain, str):
            fc = featurechain.split(".")
        else:
            raise TypeError

        if fc[0] == self.name:
            featurechain = ".".join(fc[1:])

        for child in self.children:
            fcs = featurechain.split(".")
            if child.name == fcs[0]:
                if len(fcs) == 1:
                    return child
                else:
                    return child._get_child(featurechain)

    get_child = _get_child

    # ── Convenience functions ───────────────────────────────────────────

    def find_all(self, type=None, name=None, sysml_type=None):
        """Recursively find all matching elements across all packages.

        Parameters
        ----------
        type : str or class, optional
            Filter by SysML type (e.g. 'part', Part).
        name : str, optional
            Filter by element name.
        sysml_type : str or class, optional
            Keyword alias for *type* (issue #126).

        Returns
        -------
        list
            All matching elements across the full tree.
        """
        if sysml_type is not None:
            type = sysml_type
        results = []
        for child in self.children:
            if hasattr(child, "find_all"):
                results.extend(child.find_all(type=type, name=name))
        return results

    def count(self, type=None):
        """Count elements by type across all packages.

        Parameters
        ----------
        type : str or class, optional
            Count only this type. If None, returns a dict of all types.

        Returns
        -------
        int or dict
            Count of matching elements, or dict of {type: count}.
        """
        if type is not None:
            return len(self.find_all(type=type))

        counts = {}
        for child in self.children:
            if hasattr(child, "count"):
                child_counts = child.count()
                for k, v in child_counts.items():
                    counts[k] = counts.get(k, 0) + v
        return counts

    def traverse(self, callback, depth=0):
        """Walk all packages and their trees, calling callback for each element.

        ``callback`` is called as ``callback(element, depth)`` — two positional
        arguments (issue #126 item 2; the old docstring claimed one).
        """
        if depth == 0:
            check_traverse_callback(callback)
        for child in list(self.children) + list(self._search_extras()):
            callback(child, depth)
            if hasattr(child, "traverse"):
                child.traverse(callback, depth + 1)

    def to_dict(self):
        """Export the model as a nested dictionary."""
        return {
            "name": "Model",
            "children": [
                (
                    c.to_dict()
                    if hasattr(c, "to_dict")
                    else {"name": getattr(c, "name", None)}
                )
                for c in self.children
            ],
        }

    def to_graph(self):
        """Export the model as a NetworkX graph.

        Requires: pip install networkx (or: pip install sysmlpy[graph])
        """
        from sysmlpy.store import NetworkXStore, new_id

        store = NetworkXStore()

        def _add_element(elem, parent_id=None):
            eid = new_id()
            data = {
                "name": getattr(elem, "name", None),
                "sysml_type": getattr(elem, "sysml_type", None),
                "python_type": type(elem).__name__,
            }
            store.put(eid, data, parent_id=parent_id)
            if hasattr(elem, "children"):
                for child in elem.children:
                    _add_element(child, eid)

        for child in self.children:
            _add_element(child)
        return store

    def path_between(self, source_name, target_name):
        """Find the path between two elements by name across all packages."""
        for child in self.children:
            if hasattr(child, "path_between"):
                path = child.path_between(source_name, target_name)
                if path is not None:
                    return path
        return None

    def resolve_types(self) -> int:
        """Resolve every usage's declared type name to its definition object.

        ``loads()`` preserves the *declared type name* on usages
        (``usage.typed_by_name``), but the resolved definition *object*
        (``usage.typedby``) is only set when the model is wired
        programmatically via ``set_type()`` / ``set_typed_by()``.  This
        pass closes that gap: it indexes every definition in the model
        (by simple name and by ``::``-qualified namespace path) and
        links each usage's typing to the matching definition object.

        Returns
        -------
        int
            The number of usages resolved by this call.

        Notes
        -----
        - Library typings (e.g. ``ScalarValues::Real``) match no
          definition in the model and are left untouched —
          :func:`~sysmlpy.analyze` already reports those as unresolved.
        - Names that resolve to no definition are left untouched.
        - An ambiguous simple name (same definition name in several
          packages) resolves to the definition in the usage's own
          package when one exists, otherwise to the first definition
          in document order.
        - Resolution is idempotent: already-linked elements are
          skipped, and a second call returns ``0``.
        - ``Reference``-kind elements store the link in ``ref_type``
          (mirroring ``set_type``); other usages store it in
          ``typedby``.  Serialization is unaffected either way —
          ``dump()`` output is identical before and after resolution.
        """
        # ---- index definitions -------------------------------------
        by_qualified = {}  # "Pkg::Engine" -> definition
        by_simple = {}  # "Engine" -> [definitions in doc order]
        pkg_paths = {}  # id(package) -> qualified name parts

        def _index(elem, path):
            for child in getattr(elem, "children", []) or []:
                name = getattr(child, "name", None)
                is_package = getattr(child, "sysml_type", None) == "package"
                is_definition = getattr(child, "is_definition", False)
                if not (is_package or is_definition):
                    continue
                if not name:
                    _index(child, path)
                    continue
                child_path = path + [name]
                by_qualified.setdefault("::".join(child_path), child)
                by_simple.setdefault(name, []).append(child)
                if is_package:
                    pkg_paths[id(child)] = child_path
                _index(child, child_path)

        _index(self, [])

        def _lookup(type_name, packages):
            """Resolve a declared type name to a definition.

            Tries the name as an absolute qualified path first, then as
            a path relative to each enclosing package (nearest first) —
            ``Types::Wheel`` declared inside package ``Vehicle`` matches
            ``Vehicle::Types::Wheel``.
            """
            if "::" in type_name:
                hit = by_qualified.get(type_name)
                if hit is not None:
                    return hit
                parts = type_name.split("::")
                for pkg in reversed(packages):
                    prefix = pkg_paths.get(id(pkg), [])
                    hit = by_qualified.get("::".join(prefix + parts))
                    if hit is not None:
                        return hit
                return None
            if "." in type_name:
                # Feature-chain (dotted) names are not type paths.
                return None
            candidates = by_simple.get(type_name, [])
            if len(candidates) == 1:
                return candidates[0]
            if len(candidates) > 1:
                # Prefer the definition in the usage's own package
                # (nearest enclosing scope), else first in doc order.
                for pkg in reversed(packages):
                    for cand in candidates:
                        if getattr(cand, "parent", None) is pkg:
                            return cand
                return candidates[0]
            return None

        # ---- link usages --------------------------------------------
        resolved = 0

        def _walk(elem, packages):
            nonlocal resolved
            for child in getattr(elem, "children", []) or []:
                type_name = getattr(child, "_typed_by_name", None)
                if type_name and not isinstance(type_name, str):
                    type_name = None
                if type_name:
                    has_typedby = hasattr(child, "typedby")
                    has_ref = hasattr(child, "ref_type")
                    already = (has_typedby and child.typedby is not None) or (
                        has_ref and child.ref_type is not None
                    )
                    if not already:
                        target = _lookup(type_name, packages)
                        if target is not None:
                            if has_ref:
                                child.ref_type = target
                            if has_typedby:
                                child.typedby = target
                            resolved += 1
                child_packages = packages
                if getattr(child, "sysml_type", None) == "package":
                    child_packages = packages + [child]
                _walk(child, child_packages)

        _walk(self, [])
        return resolved


def _package_member_def(subchild, member_prefix=None):
    """Re-serialize a body child as a ``PackageMember`` dict (issue #258).

    The member prefix (``private``/``public``/``protected`` — a
    ``MemberPrefix`` grammar object) lives on the member wrapper, which is
    re-created on every dump; the child's own serialization always yields
    ``prefix: None``, so the prefix captured at load time — stamped on the
    child as ``member_prefix`` by ``Package.load_from_grammar`` — is
    re-attached here, keeping the visibility across a load/dump round trip.
    """
    wrapper = PackageMember(subchild)
    if member_prefix is not None and member_prefix.__class__.__name__ == "MemberPrefix":
        wrapper.prefix = member_prefix
    return wrapper.get_definition()


def _package_annotation_member(annotating):
    """Serialize a doc/comment grammar object into a PackageMember dict.

    Issues #177-#179, #182, #183: the annotating element is re-emitted
    exactly as parsed (kind, identification name, locale and the verbatim
    comment body), so ``dump()`` never turns a ``comment`` into a
    ``doc``, never drops an empty comment, and keeps the member's name
    and position.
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
        "name": "PackageMember",
        "prefix": None,
        "ownedRelatedElement": {
            "name": "DefinitionElement",
            "ownedRelatedElement": {
                "name": "AnnotatingElement",
                "ownedRelatedElement": inner,
            },
        },
    }


class Package(Searchable):
    """SysML v2 Package.  Exposes typed accessors and ``find()`` / ``all()``
    across its direct and nested children."""

    sysml_type = "package"

    #: True only for packages merged in from a ``library=`` directory
    #: (issue #187).  Evaluation-time name resolution walks the model, so a
    #: package the loaded source imports from the library has to be a member
    #: of it; the flag keeps such a package from being merged twice (and
    #: from being re-merged once per file by the multi-file loaders).
    #: Every package parsed from the loaded source leaves this False.
    is_library_namespace = False

    def __init__(self, name=None, shortname=None):
        """Initialize a SysML v2 Package.

        Parameters
        ----------
        name : str, optional
            Package name.
        shortname : str, optional
            Abbreviated name.
        """
        # v0.101.0 (issue #27): an unnamed package keeps name=None; the
        # Model root's per-parse uuid is documented identity state and
        # never serializes as member content.
        self.name = name
        self.children = []
        self._imports = []
        self.typedby = None
        self.grammar = PackageGrammar()
        self.parent = None
        # v0.96.1: doc text from a package-level ``doc /* ... */`` comment.
        self.doc = None
        # Issues #177-#179, #182, #183: ordered package-level doc/comment
        # annotations — (position, grammar object) where position counts
        # the PackageMember slots (children plus earlier annotations)
        # loaded before it, so dump() re-emits every entry in place.
        self._body_annotations = []

        if name is not None:
            self._set_name(name)
        if shortname is not None:
            self._set_name(shortname, short=True)

    def __repr__(self):
        """Return a constructor-mirroring string representation.

        Returns
        -------
        str
        """
        name = getattr(self, "name", None)
        # Suppress auto-generated UUID names
        if name and len(name) == 36 and name.count("-") == 4:
            name = None

        try:
            shortname = getattr(
                self.grammar.declaration.identification, "declaredShortName", None
            )
            if shortname:
                shortname = shortname.strip("<").strip(">")
        except (AttributeError, TypeError):
            shortname = None

        cls_name = self.__class__.__name__
        parts = []
        if name:
            parts.append(f"name={name!r}")
        if shortname:
            parts.append(f"shortname={shortname!r}")
        return f"{cls_name}({', '.join(parts)})"

    def _set_name(self, name, short=False):
        """Set the declared name or short name on the package grammar.

        Parameters
        ----------
        name : str
            The name to set.
        short : bool
            If True, sets the short name. Otherwise sets the declared name.

        Returns
        -------
        Package
            Self for chaining.
        """
        _touch()  # issue #304
        if short:
            if self.grammar.declaration.identification is None:
                self.grammar.declaration.identification = Identification()
            self.grammar.declaration.identification.declaredShortName = name
        else:
            self.name = name
            if self.grammar.declaration.identification is None:
                self.grammar.declaration.identification = Identification()
            self.grammar.declaration.identification.declaredName = name

        return self

    set_name = _set_name

    def _get_name(self):
        """Retrieve the declared name from the package grammar.

        Returns
        -------
        str
            The declared name.
        """
        return self.grammar.declaration.identification.declaredName

    def _set_child(self, child):
        """Add a child element to this package.

        Parameters
        ----------
        child : Usage or Package
            Child element to add.

        Returns
        -------
        Package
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
            Dot-separated path like "pkg.element".

        Returns
        -------
        element or None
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

    def _ensure_body(self):
        """Rebuild the package grammar body from current children and imports.

        Serializes all child elements into PackageMember wrappers while
        preserving ``Import`` and ``AliasMember`` declarations **at their
        original source positions** (v0.58.0).  The existing grammar body
        is used as the ordering template: each ``PackageMember`` slot is
        refilled with the fresh serialization of the next child, and any
        children beyond the recorded slots are appended at the end.
        """
        # Serialize all current children into PackageMember definitions
        child_defs = []
        for abc in self.children:
            v = abc._get_definition(child="PackageBody")
            # Issue #258: the child's own serialization carries no member
            # prefix (it lives on the member wrapper this loop rebuilds),
            # so re-attach the prefix captured at load time.
            mp = getattr(abc, "member_prefix", None)
            if isinstance(v, list):
                for subchild in v:
                    child_defs.append(_package_member_def(subchild, mp))
            else:
                child_defs.append(_package_member_def(v, mp))

        # RC1 (issues #177-#179, #182, #183): doc/comment annotations
        # recorded at load time merge into child_defs at their source
        # positions — every entry survives verbatim (kind, name, locale,
        # empty body) at its original spot; the import/alias ordering
        # template below then re-emits doc before an import that came
        # after it (issue #182).  A doc set programmatically (no
        # annotation record) keeps the legacy trailing append.
        annotations = getattr(self, "_body_annotations", None) or []
        for pos, annotating in annotations:
            child_defs.insert(
                min(pos, len(child_defs)), _package_annotation_member(annotating)
            )

        # v0.96.1: keep the package-level doc comment in the rebuilt
        # body — captured as ``self.doc`` at load time (the doc member
        # has no public-API child to re-serialize, so emit it directly).
        if getattr(self, "doc", None) and not annotations:
            doc_dict = {
                "name": "Documentation",
                "body": "/* %s */" % self.doc,
                "identification": None,
                "ownedRelationship": [],
            }
            child_defs.append(
                {
                    "name": "PackageMember",
                    "prefix": None,
                    "ownedRelatedElement": {
                        "name": "DefinitionElement",
                        "ownedRelatedElement": {
                            "name": "AnnotatingElement",
                            "ownedRelatedElement": {
                                "name": "Documentation",
                                "body": "/* %s */" % self.doc,
                                "identification": None,
                                "ownedRelationship": [],
                            },
                        },
                    },
                }
            )

        body_children = getattr(
            getattr(getattr(self, "grammar", None), "body", None), "children", None
        )

        body = []
        if body_children:
            member_iter = iter(child_defs)
            for item in body_children:
                cn = item.__class__.__name__
                if cn in ("Import", "AliasMember"):
                    body.append(item.get_definition())
                elif cn == "PackageMember":
                    try:
                        body.append(next(member_iter))
                    except StopIteration:
                        break  # children shrank; drop stale members
            # children added programmatically beyond recorded slots
            body.extend(member_iter)
        else:
            body = child_defs

        if len(body) > 0:
            self.grammar.body = PackageBody(
                {"name": "PackageBody", "ownedRelationship": body}
            )

    def _get_definition(self, child=None):
        """Build the grammar tree dict for this package.

        Parameters
        ----------
        child : bool, optional
            If False, wraps output in a PackageBodyElement.

        Returns
        -------
        dict
            Nested dict ready for serialization.
        """
        self._ensure_body()

        package = {
            "name": "DefinitionElement",
            "ownedRelatedElement": self.grammar.get_definition(),
        }
        package = {
            "name": "PackageMember",
            "ownedRelatedElement": package,
            "prefix": None,
        }
        if not child:
            package = {
                "name": "PackageBodyElement",
                "ownedRelationship": [package],
                "prefix": None,
            }

        # Packages cannot be typed; they should import from other packages.
        # If typedby is set, print a warning and ignore it.
        if self.typedby is not None:
            print(
                f"[Package] Warning: Packages cannot be typed. Ignoring typedby '{self.typedby.name}'. Use imports instead."
            )  # pragma: no cover

        return package

    def dump(self, child=None) -> str:
        """Serialize the package to SysML v2 textual notation.

        Parameters
        ----------
        child : bool, optional
            If False, wraps output in a PackageBodyElement. Default is None.

        Returns
        -------
        str
            SysML v2 source code representing the package.
        """
        return classtree(self._get_definition(child=False)).dump()

    def __str__(self) -> str:
        """Return the SysML v2 text representation of the package."""
        try:
            return self.dump()
        except Exception:
            return repr(self)

    def add_import(
        self, namespace, visibility="private", recursive=False, membership=None
    ):
        """Add an import declaration to this package.

        Parameters
        ----------
        namespace : str or list
            Namespace to import (e.g., 'ScalarValues' or ['ISQ', 'Mechanics']).
            For namespace imports, use '::' suffix for wildcard (e.g., 'ScalarValues::*').
        visibility : str, optional
            Visibility keyword: 'private', 'public', or 'protected'. Default is 'private'.
        recursive : bool, optional
            If True, imports recursively (adds '::**' suffix). Default is False.
        membership : str, optional
            If provided, creates a membership import for a specific element
            (e.g., 'SomeElement' imports 'namespace::SomeElement').

        Returns
        -------
        Package
            Self for chaining.

        Examples
        --------
        >>> pkg.add_import('ScalarValues', visibility='private')
        >>> pkg.add_import('ISQ::Mechanics', visibility='public')
        >>> pkg.add_import('BaseTypes', visibility='protected', membership='SomeElement')
        """
        _touch()  # issue #304: parse tree is stale
        from sysmlpy.grammar.classes import (
            Import,
            NamespaceImport,
            MembershipImport,
            ImportPrefix,
            ImportedNamespace,
            ImportedMembership,
            RelationshipBody,
            QualifiedName,
        )

        if visibility not in ("private", "public", "protected"):
            raise ValueError(
                f"visibility must be 'private', 'public', or 'protected', not '{visibility}'"
            )

        # Parse namespace string
        if isinstance(namespace, str):
            # Handle wildcard suffix
            is_wildcard = namespace.endswith("::*")
            if is_wildcard:
                namespace = namespace[:-3]  # Remove '::*'
            parts = namespace.split("::")
        elif isinstance(namespace, (list, tuple)):
            parts = list(namespace)
            is_wildcard = False
        else:
            raise TypeError("namespace must be str or list/tuple")

        # Create visibility indicator
        vis_def = {
            "name": "VisibilityIndicator",
            "private": "private" if visibility == "private" else "",
            "protected": "protected" if visibility == "protected" else "",
            "public": "public" if visibility == "public" else "",
        }

        # Create import prefix
        prefix_def = {
            "name": "ImportPrefix",
            "visibility": vis_def,
            "isImportAll": False,
        }
        prefix = ImportPrefix(prefix_def)

        if membership is not None:
            # Membership import: import visibility namespace::membership
            if isinstance(membership, str):
                mem_parts = membership.split("::")
            else:
                mem_parts = list(membership)

            mem_name = QualifiedName(
                {"name": "QualifiedName", "names": parts + mem_parts}
            )
            imported_mem = ImportedMembership(
                {
                    "name": "ImportedMembership",
                    "importedMembership": {
                        "name": "QualifiedName",
                        "names": parts + mem_parts,
                    },
                    "isRecursive": recursive,
                }
            )
            imported_mem.name = mem_name

            mem_import = MembershipImport(
                {
                    "name": "MembershipImport",
                    "prefix": prefix_def,
                    "membership": imported_mem.get_definition(),
                }
            )
            mem_import.prefix = prefix
            mem_import.membership = imported_mem

            import_rel = Import(
                {
                    "name": "Import",
                    "body": {"name": "RelationshipBody", "ownedRelationship": []},
                    "ownedRelationship": mem_import.get_definition(),
                }
            )
            import_rel.body = RelationshipBody(
                {"name": "RelationshipBody", "ownedRelationship": []}
            )
            import_rel.children = [mem_import]
        else:
            # Namespace import: import visibility namespace::* or namespace
            ns_name = QualifiedName({"name": "QualifiedName", "names": parts})
            imported_ns = ImportedNamespace(
                {
                    "name": "ImportedNamespace",
                    "namespace": {"name": "QualifiedName", "names": parts},
                    "isRecursive": recursive,
                }
            )
            imported_ns.namespaces = ns_name
            imported_ns.isRecursive = recursive

            ns_import = NamespaceImport(
                {
                    "name": "NamespaceImport",
                    "prefix": prefix_def,
                    "ownedRelatedElement": [],
                    "namespace": imported_ns.get_definition(),
                }
            )
            ns_import.prefix = prefix
            ns_import.namespace = imported_ns
            ns_import.children = []

            import_rel = Import(
                {
                    "name": "Import",
                    "body": {"name": "RelationshipBody", "ownedRelationship": []},
                    "ownedRelationship": ns_import.get_definition(),
                }
            )
            import_rel.body = RelationshipBody(
                {"name": "RelationshipBody", "ownedRelationship": []}
            )
            import_rel.children = [ns_import]

        # Add to grammar body
        if not hasattr(self.grammar, "body") or self.grammar.body is None:
            self.grammar.body = PackageBody(
                {"name": "PackageBody", "ownedRelationship": []}
            )

        self.grammar.body.children.append(import_rel)
        self._imports.append(import_rel)
        return self

    @property
    def imports(self):
        """Import and AliasMember declarations in this package.

        Returns
        -------
        list
            Grammar objects (Import or AliasMember) that belong to this package.
        """
        return list(self._imports)

    def _add_metadata_child(self, mf):
        """Surface a MetadataFeature grammar object as a Metadata child.

        Package-level ``metadata m1 : MD;`` members parse into a
        MetadataFeature (the ``@``-annotation form) which the public-API
        tree previously dropped (v0.88.0).  Issue #24 also surfaces the
        annotated elements (``about X, W``) and the metadata body values.
        """
        md_obj = _metadata_from_feature(mf)
        md_obj.parent = self
        self.children.append(md_obj)
        return md_obj

    def load_from_grammar(self, grammar):
        """Load package structure from a parsed grammar object.

        Populates the package's name, children, and imports from the
        ANTLR-parsed grammar tree.

        Parameters
        ----------
        grammar : PackageGrammar
            Parsed grammar object representing a SysML v2 package.

        Returns
        -------
        Package
            Self for chaining.
        """
        # Get the identification values
        declared_name = grammar.declaration.identification.declaredName
        declared_shortname = (
            grammar.declaration.identification.declaredShortName
            if hasattr(grammar.declaration.identification, "declaredShortName")
            else None
        )

        # Handle the different cases:
        if declared_shortname and declared_name:
            # Both short and long name provided
            self.name = declared_name
            self._set_name(declared_shortname, short=True)
        elif declared_shortname and not declared_name:
            # Only short name is provided - use it as name
            self.name = declared_shortname
            self._set_name(declared_shortname, short=True)
        elif declared_name:
            # Only long name provided
            self.name = declared_name

        self.grammar = grammar
        for child in grammar.body.children:
            # Navigate the nested structure:
            # DefinitionBodyItem -> NonOccurrenceUsageMember -> NonOccurrenceUsageElement -> StructureUsageElement/BehaviorUsageElement
            # Or: DefinitionBodyItem -> PackageMember -> DefinitionElement -> ItemDefinition/PartDefinition
            # Or: DefinitionBodyItem -> PackageMember -> UsageElement -> OccurrenceUsageElement -> StructureUsageElement -> ItemUsage/PartUsage
            # Or: PackageBody -> UsageElement directly (for analysis cases in packages)
            if not hasattr(child, "children") or not child.children:
                continue

            # Handle case where child.children is a single object (not a list)
            if isinstance(child.children, list):
                first_child = child.children[0]
            else:
                first_child = child.children

            # Handle NonOccurrenceUsageMember (for usages like item, attribute)
            if first_child.__class__.__name__ == "NonOccurrenceUsageMember":
                if hasattr(first_child, "children") and first_child.children:
                    second = first_child.children[0]
                    if hasattr(second, "children"):
                        # NonOccurrenceUsageElement -> StructureUsageElement or BehaviorUsageElement
                        inner_element = second.children
                    else:
                        inner_element = second
                else:
                    continue
            # Handle OccurrenceUsageMember (for ports, parts, items as occurrence usages)
            elif first_child.__class__.__name__ == "OccurrenceUsageMember":
                if hasattr(first_child, "children") and first_child.children:
                    second = first_child.children[0]
                    if hasattr(second, "children"):
                        # OccurrenceUsageElement -> StructureUsageElement -> PortUsage/PartUsage/etc
                        struct_elem = second.children
                        if hasattr(struct_elem, "children"):
                            inner_element = struct_elem.children
                        else:
                            inner_element = struct_elem
                    else:
                        inner_element = second
                else:
                    continue
            # Handle DefinitionElement (for definitions like item def, part def)
            elif first_child.__class__.__name__ == "DefinitionElement":
                if hasattr(first_child, "children") and first_child.children:
                    inner_element = first_child.children[0]
                else:
                    continue
            # Handle UsageElement (for usages like item Hydrogen : Fuel, action Act1)
            # and the bare-element case: the visitor emits a `flow`/`allocation`
            # member as UsageElement -> OccurrenceUsageElement ->
            # StructureUsageElement *without* the PackageMember wrapper every
            # other member carries, so the body item IS the UsageElement and nav
            # has to start at the element one level down.  Without this branch
            # `flow x from p to q;` at package level fell through to `continue`
            # and never reached its dispatch (issue #26).
            elif first_child.__class__.__name__ in (
                "UsageElement",
                "OccurrenceUsageElement",
                "NonOccurrenceUsageElement",
            ):
                if first_child.__class__.__name__ == "UsageElement":
                    if not (hasattr(first_child, "children") and first_child.children):
                        continue
                    # Navigate: UsageElement -> OccurrenceUsageElement/NonOccurrenceUsageElement -> Usage
                    # first_child.children can be an object (not a list)
                    occ = first_child.children
                else:
                    occ = first_child

                # Check if it's OccurrenceUsageElement (has children containing Structure/Behavior element)
                if hasattr(occ, "children") and occ.children:
                    inner = occ.children
                    # Check if it's StructureUsageElement or BehaviorUsageElement
                    if hasattr(inner, "children"):
                        # OVERLAY (#347/#348): a connector's ``children`` are its
                        # ends, not a wrapped usage element - dispatch on the
                        # connector itself instead of descending into the ends.
                        if inner.__class__.__name__ in (
                            "BindingConnector",
                            "Succession",
                        ):
                            inner_element = inner
                        else:
                            inner_element = inner.children
                    else:
                        inner_element = inner
                # Check if it's NonOccurrenceUsageElement
                elif hasattr(occ, "ownedRelationship") or hasattr(occ, "declaration"):
                    inner_element = occ
                else:
                    continue
            else:
                continue

            # Issue #258: the member wrapper (PackageMember grammar class)
            # carries the member prefix (`private`/`public`/`protected`).
            # The wrapper is discarded when the public child below is
            # built, and dump() re-serializes from the public children
            # (_ensure_body), so remember the prefix — the dispatch chain
            # stamps it on every child it appends, whichever branch
            # created it.
            wrapper_prefix = getattr(child, "prefix", None)
            children_before = len(self.children)

            inner_class = inner_element.__class__.__name__

            if inner_class == "ItemUsage":
                child = Item().load_from_grammar(inner_element)
                child.parent = self
                self.children.append(child)
            elif inner_class == "PartUsage":
                child = Part().load_from_grammar(inner_element)
                child.parent = self
                self.children.append(child)
            elif inner_class == "PortUsage":
                child = Port().load_from_grammar(inner_element)
                child.parent = self
                self.children.append(child)
            elif inner_class == "Package":
                child = Package().load_from_grammar(inner_element)
                child.parent = self
                self.children.append(child)
            elif inner_class == "ItemDefinition":
                child = Item().load_from_grammar(inner_element)
                child.parent = self
                self.children.append(child)
            elif inner_class == "PartDefinition":
                child = Part(definition=True).load_from_grammar(inner_element)
                child.parent = self
                self.children.append(child)
            elif inner_class == "OccurrenceUsage":
                child = Occurrence().load_from_grammar(inner_element)
                child.parent = self
                self.children.append(child)
            elif inner_class == "OccurrenceDefinition":
                child = Occurrence(definition=True).load_from_grammar(inner_element)
                child.parent = self
                self.children.append(child)
            elif inner_class == "PortDefinition":
                child = Port(definition=True).load_from_grammar(inner_element)
                child.parent = self
                self.children.append(child)
            elif inner_class == "AttributeDefinition":
                child = Attribute(definition=True).load_from_grammar(inner_element)
                child.parent = self
                self.children.append(child)
            elif inner_class == "AttributeUsage":
                child = Attribute().load_from_grammar(inner_element)
                child.parent = self
                self.children.append(child)
            elif inner_class == "ReferenceUsage":
                # v0.79.1: package-level `ref r : Engine;` was dropped
                # from the object tree (visitor had no dispatch either).
                child = Reference().load_from_grammar(inner_element)
                child.parent = self
                self.children.append(child)
            elif inner_class == "DefaultReferenceUsage":
                # Issue #166: package-level `r : T;` parses as
                # DefaultReferenceUsage and used to fall to the else branch,
                # deleting the declaration; load it as a Reference exactly
                # like the nested definition-body path does (v0.99.4).
                child = Reference().load_from_grammar(inner_element)
                child.member_prefix = getattr(inner_element, "_member_visibility", None)
                child.parent = self
                self.children.append(child)
            elif inner_class == "ActionDefinition":
                child = Action(definition=True).load_from_grammar(inner_element)
                child.parent = self
                self.children.append(child)
            elif inner_class == "InteractionDefinition":
                child = Interaction(definition=True).load_from_grammar(inner_element)
                child.parent = self
                self.children.append(child)
            elif inner_class == "InteractionUsage":
                child = Interaction().load_from_grammar(inner_element)
                child.parent = self
                self.children.append(child)
            elif inner_class == "RequirementDefinition":
                child = Requirement(definition=True).load_from_grammar(inner_element)
                child.parent = self
                self.children.append(child)
            elif inner_class == "UseCaseDefinition":
                child = UseCase(definition=True).load_from_grammar(inner_element)
                child.parent = self
                self.children.append(child)
            elif inner_class == "UseCaseUsage":
                child = UseCase().load_from_grammar(inner_element)
                child.parent = self
                self.children.append(child)
            elif inner_class == "Message":
                m = Message().load_from_grammar(inner_element)
                m.parent = self
                self.children.append(m)
            elif inner_class == "ActionUsage":
                child = Action(grammar=inner_element).load_from_grammar(inner_element)
                child.parent = self
                self.children.append(child)
            elif inner_class == "PerformActionUsage":
                # Issue #352: a package-level ``perform action takeSample {
                # out item reading; }`` had no branch in this loader, so the
                # member was skipped (with a printed warning) and the following
                # ``item savedReading = takeSample.reading;`` reported an
                # undefined reference while dump() lost the perform entirely.
                # Share the definition-body path so the declared name, the
                # reference subsetting and the action body all survive.
                child = _load_behavior_child(self, inner_element, inner_class)
                if child is not None:
                    child.parent = self
                    self.children.append(child)
            elif inner_class == "RequirementUsage":
                child = Requirement().load_from_grammar(inner_element)
                child.parent = self
                self.children.append(child)
            elif inner_class == "SatisfyRequirementUsage":
                child = Requirement().load_from_grammar(inner_element)
                # v0.88.1: the ``satisfy s1 : R`` form is the ors+fsp
                # alternative (no UsageDeclaration) — the member is
                # *anonymous* by design: ``ors`` is the requirement
                # being satisfied (the trace target), not the member's
                # name, so it stays UUID-named (reverting the initial
                # ors-as-name wiring, which broke resolve/trace
                # semantics).  The declaration form
                # (``satisfy requirement r1 { ... }``) carries a real
                # declared name — extract it.  The typing on ``fsp`` is
                # extracted by load_from_grammar
                # (_extract_specialization_info).
                ident = getattr(
                    getattr(
                        getattr(inner_element, "declaration", None), "declaration", None
                    ),
                    "identification",
                    None,
                )
                if ident is not None and getattr(ident, "declaredName", None):
                    child.name = ident.declaredName
                child.parent = self
                self.children.append(child)
            elif inner_class == "ConstraintDefinition":
                c = Constraint(definition=True)
                c.grammar = inner_element
                if (
                    hasattr(inner_element, "declaration")
                    and hasattr(inner_element.declaration, "identification")
                    and inner_element.declaration.identification
                ):
                    c.name = inner_element.declaration.identification.declaredName
                c.parent = self
                self.children.append(c)
            elif inner_class == "ConstraintUsage":
                c = Constraint()
                c.grammar = inner_element
                try:
                    if (
                        hasattr(inner_element, "declaration")
                        and inner_element.declaration
                    ):
                        decl = inner_element.declaration
                        if hasattr(decl, "declaration") and decl.declaration:
                            inner_decl = decl.declaration
                            if (
                                hasattr(inner_decl, "declaration")
                                and inner_decl.declaration
                            ):
                                feat_decl = inner_decl.declaration
                                if (
                                    hasattr(feat_decl, "identification")
                                    and feat_decl.identification
                                ):
                                    c.name = feat_decl.identification.declaredName
                except AttributeError:
                    pass
                c.parent = self
                self.children.append(c)
            elif inner_class == "StateDefinition":
                s = State(definition=True).load_from_grammar(inner_element)
                s.parent = self
                self.children.append(s)
            elif inner_class == "StateUsage":
                s = State().load_from_grammar(inner_element)
                s.parent = self
                self.children.append(s)
            elif inner_class == "CalculationDefinition":
                # Issues #188/#190: routed through the calc loader so
                # `view v;` / `attribute x;` members of calc-body
                # `ActionBodyItem`s become children (same precedent as the
                # ConnectionDefinition branch below, #96/#98).
                c = Calculation(definition=True).load_from_grammar(inner_element)
                c.parent = self
                self.children.append(c)
            elif inner_class == "CalculationUsage":
                # Issues #188/#190: same as the definition branch above.
                c = Calculation().load_from_grammar(inner_element)
                c.parent = self
                self.children.append(c)
            elif inner_class == "ConnectionDefinition":
                # Use the shared loader rather than assigning ``grammar``: the
                # loader is what reads the prefix metadata and creates child
                # objects, so a package-level ``connection def`` otherwise had
                # empty ``children`` and lost ``#M`` annotations (#96, #98).
                c = Connection(definition=True)
                c.load_from_grammar(inner_element)
                if (
                    hasattr(inner_element, "definition")
                    and hasattr(inner_element.definition, "declaration")
                    and inner_element.definition.declaration
                ):
                    decl = inner_element.definition.declaration
                    if hasattr(decl, "identification") and decl.identification:
                        c.name = decl.identification.declaredName
                c.parent = self
                self.children.append(c)
            elif inner_class == "ConnectionUsage":
                c = Connection()
                c.load_from_grammar(inner_element)
                if hasattr(inner_element, "declaration") and inner_element.declaration:
                    decl = inner_element.declaration
                    if hasattr(decl, "declaration") and decl.declaration:
                        feat_decl = decl.declaration
                        if (
                            hasattr(feat_decl, "identification")
                            and feat_decl.identification
                        ):
                            c.name = feat_decl.identification.declaredName
                c.parent = self
                self.children.append(c)
            elif inner_class == "FlowConnectionDefinition":
                f = Flow(definition=True)
                f.grammar = inner_element
                if (
                    hasattr(inner_element, "definition")
                    and hasattr(inner_element.definition, "declaration")
                    and inner_element.definition.declaration
                ):
                    decl = inner_element.definition.declaration
                    if hasattr(decl, "identification") and decl.identification:
                        f.name = decl.identification.declaredName
                f.parent = self
                self.children.append(f)
            elif inner_class == "FlowConnectionUsage":
                # Go through load_from_grammar (not a bare grammar assignment):
                # the loader is what populates the flow's body members
                # (`flow x from p to q { attribute note : String; }`), and it
                # already digs through FlowConnectionDeclaration to the
                # declaration's identification for the name (issue #26).
                f = Flow().load_from_grammar(inner_element)
                # FlowConnectionUsage.declaration is a FlowConnectionDeclaration,
                # one level deeper than the plain UsageDeclaration the loader
                # expects, so dig through ``.declaration`` for the
                # FeatureDeclaration's identification; without this the element
                # keeps its uuid name.
                if not getattr(f, "name", None) or len(str(f.name)) == 36:
                    decl = getattr(inner_element, "declaration", None)
                    while decl is not None:
                        ident = getattr(decl, "identification", None)
                        if ident is not None and getattr(ident, "declaredName", None):
                            f.name = ident.declaredName
                            break
                        decl = getattr(decl, "declaration", None)
                f.parent = self
                self.children.append(f)
            elif inner_class == "EnumerationDefinition":
                e = Enumeration(name=None)
                e.grammar = inner_element
                if (
                    hasattr(inner_element, "declaration")
                    and hasattr(inner_element.declaration, "identification")
                    and inner_element.declaration.identification
                ):
                    e.name = inner_element.declaration.identification.declaredName
                # Issue #25: enumerated values are owned enumeration usages
                # (§7.8.2) — surface them as children.  The grammar body
                # keeps the serialization; these are semantic children.
                for member in (
                    getattr(getattr(inner_element, "body", None), "relationships", None)
                    or []
                ):
                    if member.__class__.__name__ != "EnumerationUsageMember":
                        continue
                    for value in getattr(member, "relationships", None) or []:
                        usage_obj = getattr(value, "usage", None)
                        vname = getattr(
                            getattr(
                                getattr(
                                    getattr(usage_obj, "declaration", None),
                                    "declaration",
                                    None,
                                ),
                                "identification",
                                None,
                            ),
                            "declaredName",
                            None,
                        )
                        ev = EnumeratedValue(
                            name=vname, keyword=getattr(value, "keyword", None)
                        )
                        ev.parent = e
                        e.children.append(ev)
                e.parent = self
                self.children.append(e)
            elif inner_class == "AllocationDefinition":
                # issue #30: go through the shared loader — setting
                # ``grammar`` directly skipped body flattening, so
                # ``allocation def`` members never became children
                a = Allocation(definition=True).load_from_grammar(inner_element)
                a.parent = self
                self.children.append(a)
            elif inner_class == "AllocationUsage":
                # issue #30: same — the body members used to vanish
                a = Allocation().load_from_grammar(inner_element)
                a.parent = self
                self.children.append(a)
            elif inner_class == "MetadataDefinition":
                # Issue #111: go through the shared loader like the item and
                # allocation branches do.  Assigning ``grammar`` directly left
                # ``children`` empty, so no body expression was ever reachable
                # and an undefined call (`attribute x = Missing();`) analysed
                # clean.
                m = Metadata(definition=True).load_from_grammar(inner_element)
                if (
                    m.name is None
                    and hasattr(inner_element, "definition")
                    and inner_element.definition
                ):
                    if (
                        hasattr(inner_element.definition, "declaration")
                        and inner_element.definition.declaration
                    ):
                        decl = inner_element.definition.declaration
                        if hasattr(decl, "identification") and decl.identification:
                            m.name = decl.identification.declaredName
                m.parent = self
                self.children.append(m)
            elif inner_class == "MetadataUsage":
                m = Metadata().load_from_grammar(inner_element)
                if (
                    m.name is None
                    and hasattr(inner_element, "declaration")
                    and inner_element.declaration
                ):
                    decl = inner_element.declaration
                    if hasattr(decl, "declaration") and decl.declaration:
                        feat_decl = decl.declaration
                        if (
                            hasattr(feat_decl, "identification")
                            and feat_decl.identification
                        ):
                            m.name = feat_decl.identification.declaredName
                m.parent = self
                self.children.append(m)
            elif inner_class in ("CaseUsage", "AnalysisCaseUsage"):
                # Issue #40: `case c1 : CD;` / `analysis a1 : AD;` at package
                # level were reported as unknown and skipped — the member
                # vanished from the model and from the dump, and the skip
                # printed to stdout on every load.
                c = Case() if inner_class == "CaseUsage" else AnalysisCase()
                c.grammar = inner_element
                decl = getattr(inner_element, "declaration", None)
                usage_decl = getattr(decl, "declaration", None)
                if usage_decl is not None:
                    feat_decl = getattr(usage_decl, "declaration", usage_decl)
                    ident = getattr(feat_decl, "identification", None)
                    if ident is not None and getattr(ident, "declaredName", None):
                        c.name = ident.declaredName
                c.parent = self
                self.children.append(c)
            elif inner_class == "AnnotatingElement":
                # v0.88.0: a package-level ``metadata m1 : MD;`` member
                # parses as DefinitionElement -> AnnotatingElement ->
                # MetadataFeature (the ``@``-annotation form). Surface it
                # as a navigable Metadata public-API object — previously
                # it was silently skipped and find('m1') failed. The
                # dump path already round-trips it through the grammar
                # tree, so this is purely API-side. Other annotating
                # elements (Documentation, CommentSysML,
                # TextualRepresentation) keep their existing handling.
                mf = getattr(inner_element, "children", None)
                if mf is not None and mf.__class__.__name__ == "MetadataFeature":
                    self._add_metadata_child(mf)
                elif mf is not None and mf.__class__.__name__ in (
                    "Documentation",
                    "CommentSysML",
                ):
                    # v0.96.1: package-level ``doc /* ... */`` — capture
                    # the text as ``self.doc`` (previously silently
                    # dropped).
                    # RC1 (issues #177-#179, #182, #183): also record the
                    # annotation verbatim at its source position so
                    # dump() re-emits every entry in place — names,
                    # empty bodies and multiple entries included —
                    # including before imports that follow it.
                    pos = len(self.children) + len(self._body_annotations)
                    self._body_annotations.append((pos, mf))
                    if mf.__class__.__name__ == "Documentation":
                        text = _comment_body_to_text_package(getattr(mf, "body", ""))
                        if text:
                            self.doc = text
                else:
                    print(
                        f"[Package.load_from_grammar] Unknown class: {inner_class} - skipping"
                    )  # pragma: no cover
            elif inner_class == "NonOccurrenceUsageElement":
                # v0.88.0: the rebuilt shape after _ensure_body wraps a
                # MetadataFeature the same way attribute usages are
                # wrapped — surface it like the AnnotatingElement form.
                mf = getattr(inner_element, "children", None)
                if mf is not None and mf.__class__.__name__ == "MetadataFeature":
                    self._add_metadata_child(mf)
                else:
                    print(
                        f"[Package.load_from_grammar] Unknown class: {inner_class} - skipping"
                    )  # pragma: no cover
            elif inner_class == "RenderingDefinition":
                r = Rendering()
                # Issue #81: only the name used to be copied, so a rendering
                # body (nested `view`, `render`) vanished on load. Let the
                # usage loader populate name, type and body.
                r.load_from_grammar(inner_element)
                r.parent = self
                self.children.append(r)
            elif inner_class == "RenderingUsage":
                r = Rendering()
                # Issue #81: see the RenderingDefinition branch above.
                r.load_from_grammar(inner_element)
                r.parent = self
                self.children.append(r)
            elif inner_class == "IndividualDefinition":
                i = Individual(definition=True)
                i.grammar = inner_element
                if hasattr(inner_element, "definition") and inner_element.definition:
                    if (
                        hasattr(inner_element.definition, "declaration")
                        and inner_element.definition.declaration
                    ):
                        decl = inner_element.definition.declaration
                        if hasattr(decl, "identification") and decl.identification:
                            i.name = decl.identification.declaredName
                i.parent = self
                self.children.append(i)
            elif (
                inner_class == "IndividualUsage"
                or inner_class == "IndividualUsageSimple"
            ):
                i = Individual()
                i.grammar = inner_element
                if hasattr(inner_element, "declaration") and inner_element.declaration:
                    decl = inner_element.declaration
                    if hasattr(decl, "declaration") and decl.declaration:
                        feat_decl = decl.declaration
                        if (
                            hasattr(feat_decl, "identification")
                            and feat_decl.identification
                        ):
                            i.name = feat_decl.identification.declaredName
                i.parent = self
                self.children.append(i)
            elif inner_class == "FlowDefinition":
                f = FlowDef(name=None)
                f.grammar = inner_element
                if hasattr(inner_element, "definition") and inner_element.definition:
                    if (
                        hasattr(inner_element.definition, "declaration")
                        and inner_element.definition.declaration
                    ):
                        decl = inner_element.definition.declaration
                        if hasattr(decl, "identification") and decl.identification:
                            f.name = decl.identification.declaredName
                f.parent = self
                self.children.append(f)
            elif inner_class == "ViewDefinition":
                v = View(definition=True).load_from_grammar(inner_element)
                v.parent = self
                self.children.append(v)
            elif inner_class == "ViewUsage":
                v = View().load_from_grammar(inner_element)
                v.parent = self
                self.children.append(v)
            elif inner_class == "ViewpointDefinition":
                vp = Viewpoint(definition=True)
                vp.grammar = inner_element
                if hasattr(inner_element, "declaration") and inner_element.declaration:
                    decl = inner_element.declaration
                    if hasattr(decl, "identification") and decl.identification:
                        vp.name = decl.identification.declaredName
                vp.parent = self
                self.children.append(vp)
            elif inner_class == "ViewpointUsage":
                vp = Viewpoint()
                vp.grammar = inner_element
                if hasattr(inner_element, "declaration") and inner_element.declaration:
                    decl = inner_element.declaration
                    if hasattr(decl, "declaration") and decl.declaration:
                        feat_decl = decl.declaration
                        if (
                            hasattr(feat_decl, "identification")
                            and feat_decl.identification
                        ):
                            vp.name = feat_decl.identification.declaredName
                vp.parent = self
                self.children.append(vp)
            elif inner_class == "ConcernDefinition":
                c = Concern(definition=True)
                c.grammar = inner_element
                if hasattr(inner_element, "declaration") and inner_element.declaration:
                    decl = inner_element.declaration
                    if hasattr(decl, "identification") and decl.identification:
                        c.name = decl.identification.declaredName
                c.parent = self
                self.children.append(c)
            elif inner_class == "ConcernUsage":
                c = Concern()
                c.grammar = inner_element
                if hasattr(inner_element, "declaration") and inner_element.declaration:
                    decl = inner_element.declaration
                    if hasattr(decl, "declaration") and decl.declaration:
                        feat_decl = decl.declaration
                        if (
                            hasattr(feat_decl, "identification")
                            and feat_decl.identification
                        ):
                            c.name = feat_decl.identification.declaredName
                c.parent = self
                self.children.append(c)
            elif inner_class == "CaseDefinition":
                c = Case(definition=True)
                c.grammar = inner_element
                if hasattr(inner_element, "declaration") and inner_element.declaration:
                    decl = inner_element.declaration
                    if hasattr(decl, "identification") and decl.identification:
                        c.name = decl.identification.declaredName
                c.parent = self
                self.children.append(c)
            elif inner_class == "AnalysisCaseDefinition":
                c = AnalysisCase(definition=True)
                c.grammar = inner_element
                if hasattr(inner_element, "declaration") and inner_element.declaration:
                    decl = inner_element.declaration
                    if hasattr(decl, "identification") and decl.identification:
                        c.name = decl.identification.declaredName
                c.parent = self
                self.children.append(c)
            elif inner_class == "VerificationCaseDefinition":
                c = VerificationCase(definition=True)
                c.grammar = inner_element
                if hasattr(inner_element, "declaration") and inner_element.declaration:
                    decl = inner_element.declaration
                    if hasattr(decl, "identification") and decl.identification:
                        c.name = decl.identification.declaredName
                # Issue #23: surface each `verify R;` member as a Verify child
                for ref in c.verified_requirements:
                    v = Verify(requirement=ref)
                    v.parent = c
                    c.children.append(v)
                # Issues #189/#188: walk the case body so procedure actions
                # (`action run : Test;`) and view usages become children too.
                c._load_case_body_members(inner_element)
                c.parent = self
                self.children.append(c)
            elif inner_class == "VerificationCaseUsage":
                # v0.62.0: `verification <name> : <Type>` usage at package
                # level (requirement traceability support).
                c = VerificationCase()
                c.grammar = inner_element
                if hasattr(inner_element, "declaration") and inner_element.declaration:
                    decl = inner_element.declaration
                    # CalculationUsageDeclaration → UsageDeclaration →
                    # FeatureDeclaration → Identification
                    usage_decl = getattr(decl, "declaration", None)
                    if (
                        usage_decl := getattr(usage_decl, "declaration", None)
                        or usage_decl
                    ):
                        feat_decl = usage_decl
                        if (
                            hasattr(feat_decl, "identification")
                            and feat_decl.identification
                        ):
                            c.name = feat_decl.identification.declaredName
                c.parent = self
                self.children.append(c)
            elif inner_class == "AnnotatingElement":
                wrapper = _GrammarAnnotationWrapper(inner_element)
                wrapper.parent = self
                self.children.append(wrapper)
            elif inner_class == "InterfaceDefinition":
                i = Interface(definition=True).load_from_grammar(inner_element)
                i.parent = self
                self.children.append(i)
            elif inner_class == "InterfaceUsage":
                i = Interface().load_from_grammar(inner_element)
                i.parent = self
                self.children.append(i)
            elif inner_class == "UseCaseDefinition":
                child = UseCase(definition=True).load_from_grammar(inner_element)
                child.parent = self
                self.children.append(child)
            elif inner_class == "UseCaseUsage":
                child = UseCase().load_from_grammar(inner_element)
                child.parent = self
                self.children.append(child)
            elif inner_class == "Message":
                m = Message().load_from_grammar(inner_element)
                m.parent = self
                self.children.append(m)
            elif inner_class == "AssertConstraintUsage":
                c = Constraint()
                c.grammar = inner_element
                if hasattr(inner_element, "declaration") and inner_element.declaration:
                    decl = inner_element.declaration
                    if hasattr(decl, "declaration") and decl.declaration:
                        feat_decl = decl.declaration
                        if (
                            hasattr(feat_decl, "identification")
                            and feat_decl.identification
                        ):
                            c.name = feat_decl.identification.declaredName
                c.parent = self
                self.children.append(c)
            elif inner_class == "RequirementUsage":
                r = Requirement()
                r.grammar = inner_element
                if hasattr(inner_element, "declaration") and inner_element.declaration:
                    decl = inner_element.declaration
                    if hasattr(decl, "declaration") and decl.declaration:
                        feat_decl = decl.declaration
                        if (
                            hasattr(feat_decl, "identification")
                            and feat_decl.identification
                        ):
                            r.name = feat_decl.identification.declaredName
                r.parent = self
                self.children.append(r)
            elif inner_class == "SatisfyRequirementUsage":
                r = Requirement()
                r.grammar = inner_element
                if hasattr(inner_element, "declaration") and inner_element.declaration:
                    decl = inner_element.declaration
                    if hasattr(decl, "declaration") and decl.declaration:
                        feat_decl = decl.declaration
                        if (
                            hasattr(feat_decl, "identification")
                            and feat_decl.identification
                        ):
                            r.name = feat_decl.identification.declaredName
                # v0.88.1: the ors+fsp form carries no member name
                # (``ors`` is the requirement reference — see the
                # package-level branch above).
                r.parent = self
                self.children.append(r)
            elif inner_class == "Dependency":
                # Issue #4: dependency statements were silently dropped
                # because no visitor dispatch produced a Dependency dict and
                # Package.load_from_grammar had no branch for it.
                d = Dependency()
                d.grammar = inner_element
                if (
                    hasattr(inner_element, "identification")
                    and inner_element.identification
                ):
                    d.name = inner_element.identification.declaredName
                # Issue #23: the grammar carries the endpoints as
                # QualifiedName lists; the public model dropped them, which
                # is what pushed a downstream integrator to a text scanner.
                d.clients = [
                    c.dump()
                    for c in getattr(inner_element, "clients", None) or []
                    if c is not None and getattr(c, "dump", None)
                ]
                d.suppliers = [
                    s.dump()
                    for s in getattr(inner_element, "suppliers", None) or []
                    if s is not None and getattr(s, "dump", None)
                ]
                d.parent = self
                self.children.append(d)
            elif inner_class in ("BindingConnector", "Succession"):
                # OVERLAY (#347/#348): the package-level member reaches the
                # grammar dict now; give it a public child so _ensure_body's
                # member template keeps its slot instead of breaking.
                c = Binding() if inner_class == "BindingConnector" else Succession()
                c.load_from_grammar(inner_element)
                c.parent = self
                self.children.append(c)
            else:
                print(
                    f"[Package.load_from_grammar] Unknown class: {inner_class} - skipping"
                )  # pragma: no cover

            # Issue #258: stamp the member prefix captured above onto
            # every child the dispatch appended (the same mechanism the
            # DefaultReferenceUsage branch uses); _ensure_body() re-emits
            # it as the rebuilt PackageMember's prefix on dump.
            if wrapper_prefix is not None:
                for new_child in self.children[children_before:]:
                    setattr(new_child, "member_prefix", wrapper_prefix)

        # Collect Import and AliasMember grammar objects for public API access
        self._imports = []
        for child in grammar.body.children:
            if child.__class__.__name__ in ("Import", "AliasMember"):
                self._imports.append(child)

        # v0.87.0: several dispatch branches above assign ``grammar``
        # manually instead of going through Usage.load_from_grammar, so
        # _extract_specialization_info never ran for those kinds and
        # typed_by_name stayed None (viewpoint, concern, allocation,
        # rendering, metadata, individual, constraint, calculation,
        # connection, flow, satisfy...). Run it once over the built
        # children; kinds that went through the full load path already
        # carry their typing and are skipped by the _typed_by_name guard.
        for child in self.children:
            g = getattr(child, "grammar", None)
            if g is None or getattr(child, "_typed_by_name", None) is not None:
                continue
            extract = getattr(child, "_extract_specialization_info", None)
            if extract is not None:
                try:
                    extract(g)
                except Exception as exc:  # pragma: no cover
                    print(
                        f"[Package.load_from_grammar] specialization extraction failed for {getattr(child, 'name', child)!r}: {exc}"
                    )

        # Issue #304: loading a model rebuilds its children (and bumps the
        # edit revision); the grammar just loaded is the current state.
        if isinstance(self, Model):
            self._synced_revision = _revision.current()
        return self

    def _get_grammar(self):
        """Ensure the grammar body is up to date and return the grammar object.

        Returns
        -------
        PackageGrammar
            The underlying grammar instance.
        """
        # Force updates to grammar if something has changed.
        self._ensure_body()
        return self.grammar

    # ── Convenience functions ───────────────────────────────────────────

    def find_all(self, type=None, name=None, sysml_type=None):
        """Recursively find all matching elements in this package and children.

        Parameters
        ----------
        type : str or class, optional
            Filter by SysML type (e.g. 'part', Part).
        name : str, optional
            Filter by element name.
        sysml_type : str or class, optional
            Keyword alias for *type* (issue #126).

        Returns
        -------
        list
            All matching elements across the full tree.
        """
        if sysml_type is not None:
            type = sysml_type
        results = []
        for child in self.children:
            match = True
            if name is not None and getattr(child, "name", None) != name:
                match = False
            if type is not None:
                child_type = getattr(child, "sysml_type", None)
                if isinstance(type, str):
                    if child_type != type:
                        match = False
                else:
                    if not isinstance(child, type):
                        match = False
            if match:
                results.append(child)
            if hasattr(child, "find_all"):
                results.extend(child.find_all(type=type, name=name))
        return results

    def count(self, type=None):
        """Count elements by type across the full tree.

        Parameters
        ----------
        type : str or class, optional
            Count only this type. If None, returns a dict of all types.

        Returns
        -------
        int or dict
            Count of matching elements, or dict of {type: count}.
        """
        if type is not None:
            return len(self.find_all(type=type))

        counts = {}
        for child in self.children:
            t = getattr(child, "sysml_type", "unknown")
            counts[t] = counts.get(t, 0) + 1
            if hasattr(child, "count"):
                child_counts = child.count()
                for k, v in child_counts.items():
                    counts[k] = counts.get(k, 0) + v
        return counts

    def traverse(self, callback, depth=0):
        """Walk the element tree, calling callback for each element.

        Parameters
        ----------
        callback : callable
            Called as ``callback(element, depth)`` for each element — two
            positional arguments (issue #126 item 2).
        depth : int
            Current depth level (internal use).
        """
        if depth == 0:
            check_traverse_callback(callback)
        for child in list(self.children) + list(self._search_extras()):
            callback(child, depth)
            if hasattr(child, "traverse"):
                child.traverse(callback, depth + 1)

    def to_dict(self):
        """Export the package and all children as a nested dictionary.

        Returns
        -------
        dict
            Nested dict representation of the package tree.
        """
        result = {
            "name": getattr(self, "name", None),
            "sysml_type": getattr(self, "sysml_type", None),
            "children": [],
        }
        for child in self.children:
            if hasattr(child, "to_dict"):
                result["children"].append(child.to_dict())
            else:
                result["children"].append(
                    {
                        "name": getattr(child, "name", None),
                        "sysml_type": getattr(child, "sysml_type", None),
                    }
                )
        return result

    def to_graph(self):
        """Export the package tree as a NetworkX graph.

        Requires: pip install networkx (or: pip install sysmlpy[graph])

        Returns
        -------
        NetworkXStore
            A graph store with elements as nodes and parent-child
            relationships as edges.
        """
        from sysmlpy.store import NetworkXStore, new_id

        store = NetworkXStore()
        id_map = {}

        def _add_element(elem, parent_id=None):
            eid = new_id()
            id_map[id(elem)] = eid
            data = {
                "name": getattr(elem, "name", None),
                "sysml_type": getattr(elem, "sysml_type", None),
                "python_type": type(elem).__name__,
            }
            store.put(eid, data, parent_id=parent_id)
            if hasattr(elem, "children"):
                for child in elem.children:
                    _add_element(child, eid)
            return eid

        _add_element(self)
        return store

    def path_between(self, source_name, target_name):
        """Find the path between two elements by name.

        Parameters
        ----------
        source_name : str
            Name of the source element.
        target_name : str
            Name of the target element.

        Returns
        -------
        list or None
            List of element names forming the path, or None if no path exists.
        """
        source = self.find(name=source_name, recursive=True)
        target = self.find(name=target_name, recursive=True)
        if source is None or target is None:
            return None
        # find() returns a list
        if isinstance(source, list):
            source = source[0] if source else None
        if isinstance(target, list):
            target = target[0] if target else None
        if source is None or target is None:
            return None

        # Build parent chain for both
        def parent_chain(elem):
            chain = [elem]
            current = elem
            while hasattr(current, "parent") and current.parent is not None:
                chain.append(current.parent)
                current = current.parent
            return chain

        source_chain = parent_chain(source)
        target_chain = parent_chain(target)

        # Find common ancestor
        source_set = {id(e): e for e in source_chain}
        for e in target_chain:
            if id(e) in source_set:
                common = e
                break
        else:
            return None

        # Build path: source -> ... -> common -> ... -> target
        path = []
        current = source
        while current is not common:
            path.append(getattr(current, "name", "?"))
            current = getattr(current, "parent", None)
        path.append(getattr(common, "name", "?"))

        target_to_common = []
        current = target
        while current is not common:
            target_to_common.append(getattr(current, "name", "?"))
            current = getattr(current, "parent", None)
        path.extend(reversed(target_to_common))

        return path


class _GrammarAnnotationWrapper:
    """Minimal wrapper for grammar-only elements (doc/comment) that need _get_definition."""

    def __init__(self, grammar_obj):
        self.grammar = grammar_obj
        self.name = None

    def _get_definition(self, child=None):
        if hasattr(self.grammar, "get_definition"):
            inner = self.grammar.get_definition()
        else:
            inner = {"name": type(self.grammar).__name__}
        return {
            "name": "PackageMember",
            "prefix": None,
            "ownedRelatedElement": {
                "name": "DefinitionElement",
                "ownedRelatedElement": inner,
            },
        }
