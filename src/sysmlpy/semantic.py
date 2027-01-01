#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Semantic analysis for SysML v2 models.

Provides undefined symbol detection by building a symbol table from the
parsed model tree and cross-referencing all qualified name references.
"""

from __future__ import annotations

import ast
import dataclasses
import os
import re
from pathlib import Path
from typing import Any, Iterable, Optional, Sequence

from sysmlpy.definition import Package


@dataclasses.dataclass
class SemanticIssue:
    """A single semantic issue found during analysis."""

    severity: str
    code: str
    message: str
    element: Any = None
    reference: str = ""


class AnalysisResult(list):
    """A list of SemanticIssue with convenience accessors.

    Backward-compatible with ``list[SemanticIssue]`` — existing code that
    iterates or checks ``isinstance(result, list)`` continues to work.
    """

    @property
    def errors(self) -> list[SemanticIssue]:
        """Return only error-severity issues."""
        return [i for i in self if i.severity == "error"]

    @property
    def warnings(self) -> list[SemanticIssue]:
        """Return only warning-severity issues."""
        return [i for i in self if i.severity == "warning"]

    def raise_on_errors(
        self, message: str = "Semantic errors found"
    ) -> "AnalysisResult":
        """Raise ValueError if any error-severity issues exist.

        Returns self for chaining when no errors are present.
        """
        if self.errors:
            details = "\n".join(f"  [{i.code}] {i.message}" for i in self.errors)
            raise ValueError(f"{message}:\n{details}")
        return self

    def __bool__(self) -> bool:
        """True when there are no errors (warnings are acceptable)."""
        return len(self.errors) == 0


# ---------------------------------------------------------------------------
# Library Symbol Index
# ---------------------------------------------------------------------------

# Regex patterns for extracting symbols from library files
_PACKAGE_RE = re.compile(
    r"(?:standard\s+library\s+)?package\s+(\w+)\s*\{",
    re.IGNORECASE,
)
#: KerML declarations, for the lexical leaf fingerprint (issue #34 step 7).
#  A KerML source can only be fingerprinted without a parse this way; the
#  truth decision stays with the visitor-dict table.
_KERML_DECL_RE = re.compile(
    r"^\s*(?:standard\s+)?(?:library\s+)?"
    # leading modifiers: abstract datatype VectorValue / in feature v / …
    r"(?:(?:abstract|variation|readonly|derived|constant|individual|ref|in|out|inout|end)\s+)*"
    # KerML also writes two-word declaration heads (``assoc struct
    # LinkObject``, ``assoc behavior``, ``assoc interaction``); matching only
    # the first word recorded ``struct`` as the declared name, so the type
    # was never fingerprinted and its lineage never crossed (issue #205).
    r"(?:package|class|structure|struct|association|"
    r"assoc(?:\s+(?:struct|structure|behavior|interaction|class|step))?|"
    r"behavior|function|"
    r"predicate|datatype|metaclass|type|feature|connector|binding|step|expr|"
    r"interaction|enum)\s+"
    r"(['\"][^'\"]+['\"]|[A-Za-z_]\w*)"
)
_DEFINITION_RE = re.compile(
    r"(?:abstract\s+)?"
    r"(?:datatype|class|metaclass|attribute\s+def|part\s+def|item\s+def|port\s+def|"
    r"action\s+def|state\s+def|constraint\s+def|calc\s+def|requirement\s+def|"
    r"interface\s+def|connection\s+def|flow\s+def|enumeration\s+def|enum\s+def|"
    r"use\s+case\s+def|case\s+def|analysis\s+case\s+def|verification\s+case\s+def|"
    r"view\s+def|viewpoint\s+def|concern\s+def|allocation\s+def|metadata\s+def|"
    r"rendering\s+def|individual\s+def|feature\s+def|reference\s+def|"
    r"structure\s+def|behavior\s+def|occurrence\s+def|assertion\s+def|"
    r"typedef|classifier|function)\s+"
    r"""(['"]?\w+['"]?)""",
    re.IGNORECASE,
)


class _LibrarySymbol:
    """A symbol declared by a loaded library source (issue #34).

    SysML sources yield real model elements; a ``.kerml`` source has no
    public ``Model`` loader (step 7), so its declarations are represented by
    this minimal stand-in — enough for the resolver, which only asks for
    existence and, in messages, for the name.
    """

    __slots__ = ("name", "kind", "typed_by", "shortname")

    def __init__(self, name, kind, typed_by=None, shortname=None):
        self.name = name
        self.kind = kind
        self.typed_by = list(typed_by or [])
        self.shortname = shortname

    def __repr__(self):
        return f"<{self.kind} {self.name}>"


class LibrarySymbolIndex:
    """Index of all symbols defined in the standard library.

    Scans .kerml and .sysml files to extract package-qualified symbol names.
    Results are cached to avoid repeated file I/O.
    """

    _cache: Optional[frozenset[str]] = None
    _simple_names_cache: Optional[frozenset[str]] = None
    _library_roots: Optional[list[Path]] = None
    #: side map filled during the walking extractors
    #  (issue #34: on-demand resolution needs the file, the index has it)
    _leaf_fp: "dict[str, set[str]]" = {}
    _leaf_fingerprint: Optional[dict[str, set[str]]] = None
    #: per-name resolution results (issue #34)
    _exists_cache: "dict[str, bool]" = {}
    #: resolved library namespace tables, per qn (issue #34)
    _namespace_tables: "dict[str, Any]" = {}
    #: filepath fingerprint -> loaded model (per process; issue #34)
    _loaded_models: "dict[str, Any]" = {}
    #: KerML file fingerprint -> symbol table built from its visitor dict
    #  (issue #34 step 7 — KerML has no public Model loader)
    _kerml_tables: "dict[str, Any]" = {}

    @classmethod
    def get_symbols(
        cls,
        library_roots: Optional[Path | Sequence[Path]] = None,
    ) -> frozenset[str]:
        """Return all known library symbol names as qualified strings.

        Parameters
        ----------
        library_roots : Path or sequence of Path, optional
            Root directory or directories of the standard library.
            Defaults to the bundled library shipped with sysmlpy.

        Returns
        -------
        frozenset[str]
            Set of qualified names like ``"ScalarValues::Integer"``,
            ``"ISQ::LengthValue"``, etc.
        """
        if cls._cache is not None:
            return cls._cache

        roots = cls._resolve_roots(library_roots)
        if not roots:
            # Fall back to minimal hardcoded set
            cls._cache = _KNOWN_LIBRARY_SYMBOLS
            return cls._cache

        # Issue #34: the library-wide facts index already knows every namespace,
        # member and short name, and its public star-imports are expanded to a
        # fixpoint — so re-exported members (`ISQ::mass` via ISQSpaceTime) count
        # as symbols.  That is both truer and much cheaper than walking each
        # file's lines: 41 s cold (the parse cost) against 53 s, and ~0.02 s from
        # the persisted facts cache against 29.6 s warm.
        symbols = cls._symbols_from_facts(library_roots)
        if symbols:
            cls._cache = frozenset(symbols)
            return cls._cache

        symbols = set()
        for root in roots:
            if not root.is_dir():
                continue
            for ext in ("*.kerml", "*.sysml"):
                for filepath in root.rglob(ext):
                    cls._extract_from_file(filepath, symbols)

        cls._cache = frozenset(symbols)
        return cls._cache

    @classmethod
    def _symbols_from_facts(
        cls,
        library_roots: Optional[Path | Sequence[Path]] = None,
    ) -> set[str]:
        """Qualified symbol names from the library-wide facts index."""
        try:
            from sysmlpy import library_facts

            facts = library_facts.get(library_roots)
        except Exception:
            return set()
        if not facts.facts:
            return set()
        symbols: set[str] = set()
        for qn, record in facts.facts.items():
            for name in record["members"]:
                symbols.add(f"{qn}::{name}")
            for name in record["reexports"]:
                symbols.add(f"{qn}::{name}")
            for short in record["shortnames"]:
                symbols.add(f"{qn}::{short}")
        return symbols

    @classmethod
    def _resolve_roots(
        cls,
        library_roots: Optional[Path | Sequence[Path]],
    ) -> list[Path]:
        """Resolve library roots from the given argument."""
        if library_roots is None:
            default = cls._default_library_root()
            return [default] if default is not None else []

        if isinstance(library_roots, Path):
            return [library_roots]

        return list(library_roots)

    @classmethod
    def _default_library_root(cls) -> Optional[Path]:
        """Find the bundled library directory."""
        try:
            import sysmlpy

            pkg_path = Path(sysmlpy.__file__).parent
            lib_path = pkg_path / "library"
            if lib_path.is_dir():
                return lib_path
        except ImportError:
            pass

        # Fallback: relative to this module
        module_path = Path(__file__).parent
        lib_path = module_path / "library"
        if lib_path.is_dir():
            return lib_path

        return None

    # issue #34: member USAGES also fingerprint — the unit members are
    # bare `attribute <kg> kilogram : MassUnit` lines (not defs), and
    # short-name/leaf resolution needs them
    _MEMBER_RE = re.compile(
        r"^\s*(?:public\s+|private\s+|protected\s+)?"
        r"(?:abstract\s+|variation\s+|constant\s+|derived\s+|)"
        r"(attribute|part|item|port|action|state|calc|requirement|"
        r"constraint|interface|connection|flow|actor|perform|exhibit)\b"
    )

    @classmethod
    def _leaves_on_line(cls, stripped: str) -> list[str]:
        """Leaf simple names a single source line declares (issue #34).

        Package / definition / member-usage names, plus any SHORT name
        written as ``<kg>`` (``attribute <kg> kilogram : MassUnit``
        declares both ``kilogram`` and ``kg``).  Shared by the index
        walk and the lexical fingerprint walk so the two cannot drift.
        """
        leaves: list[str] = []

        def _add(name: str) -> None:
            name = name.strip().strip("'\"").strip()
            if name and name not in leaves:
                leaves.append(name)

        matched = False
        pkg_match = _PACKAGE_RE.search(stripped)
        if pkg_match:
            _add(pkg_match.group(1))
            matched = True
        else:
            def_match = _DEFINITION_RE.search(stripped)
            if def_match:
                _add(def_match.group(1))
                matched = True
            else:
                mem_match = cls._MEMBER_RE.match(stripped)
                if mem_match:
                    tail = stripped[mem_match.end() :].strip()
                    m2 = re.match(
                        r"(?:<([^<>]+)>\s*\(?)?" r"('(?:[^'])+'|[A-Za-z_][\w']*)?", tail
                    )
                    if m2:
                        if m2.group(2):
                            _add(m2.group(2))
                            matched = True
                        if m2.group(1):
                            _add(m2.group(1))
                            matched = True
        if matched:
            _short = re.search(r"<([^<>]+)>", stripped)
            if _short:
                _add(_short.group(1))
        return leaves

    @classmethod
    def _extract_from_file(cls, filepath: Path, symbols: set[str]) -> None:
        """Extract symbol names from a single library file.

        .kerml files are parsed with the KerML parser
        (sysmlpy.kerml.parse_to_dict) and symbols harvested from the
        visitor-dict structure — real parses, not regex scraping.
        .sysml files keep the line-regex walk (the SysML grammar's
        notation is line-oriented enough for the same scraper and the
        full SysML pipeline is heavier than needed here).
        """
        try:
            content = filepath.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return

        if filepath.suffix == ".kerml":
            cls._extract_kerml_parsed(filepath, symbols)
            return

        # Track package nesting with brace depth
        package_stack: list[tuple[str, int]] = []  # (name, depth_at_open)
        brace_depth = 0

        for line in content.splitlines():
            # Strip comments
            stripped = line.strip()
            if (
                stripped.startswith("doc")
                or stripped.startswith("/*")
                or stripped.startswith("*")
            ):
                continue

            # Count braces in this line
            open_braces = stripped.count("{")
            close_braces = stripped.count("}")

            # Check for package opening (before updating depth)
            pkg_match = _PACKAGE_RE.search(stripped)
            if pkg_match:
                pkg_name = pkg_match.group(1)
                package_stack.append((pkg_name, brace_depth))
                # The package itself is a symbol
                if len(package_stack) > 1:
                    symbols.add("::".join(name for name, _ in package_stack))
                # issue #34: fingerprint the package leaf → this file
                cls._leaf_fp.setdefault(pkg_name, set()).add(str(filepath))

            # Check for definitions (use current package context)
            def_match = _DEFINITION_RE.search(stripped)
            if def_match and package_stack:
                def_name = def_match.group(1).strip("'\"")
                qualified = (
                    "::".join(name for name, _ in package_stack) + "::" + def_name
                )
                symbols.add(qualified)

            # issue #34: fingerprint every leaf this line declares — the
            # line's package/definition/member-usage name plus any SHORT
            # name in `<>` (SI's ``attribute <kg> kilogram : MassUnit``)
            for _leaf in cls._leaves_on_line(stripped):
                cls._leaf_fp.setdefault(_leaf, set()).add(str(filepath))

            # Update brace depth
            brace_depth += open_braces - close_braces

            # Pop packages that have been closed
            while package_stack and package_stack[-1][1] >= brace_depth:
                package_stack.pop()

    @classmethod
    def _leaf_fp_from_file(cls, filepath):
        """Fingerprint one library source lexically (no parse; issue #34).

        Every package name, definition name and member-usage name in the
        file's text — plus declared short names in `<>` — maps to this
        file, so a failing reference finds its defining file without a
        parse pass.  The truth decision stays with the loaded-model /
        KerML-table membership check that follows.  ``.kerml`` sources are
        fingerprinted with the KerML declaration keywords (issue #34
        step 7): their names used to arrive only from a full index walk.
        """
        try:
            content = filepath.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return
        fp = cls._leaf_fp
        file_key = str(filepath)
        is_kerml = str(filepath).endswith(".kerml")
        for raw in content.splitlines():
            stripped = raw.strip()
            if not stripped or stripped.startswith(("doc", "/*", "*", "//")):
                continue
            if is_kerml:
                match = _KERML_DECL_RE.match(stripped)
                if match:
                    leaf = match.group(1).strip("'\"").strip()
                    if leaf:
                        fp.setdefault(leaf, set()).add(file_key)
                    short = re.search(r"<([^<>]+)>", stripped)
                    if short:
                        fp.setdefault(short.group(1).strip("'\"<> "), set()).add(
                            file_key
                        )
                continue
            for leaf in cls._leaves_on_line(stripped):
                fp.setdefault(leaf, set()).add(file_key)

    @classmethod
    def _fingerprint_for(cls, roots) -> dict[str, set[str]]:
        """Leaf simple name → source path strings that mention it (issue #34).

        Populated as a side effect of the extractors
        (``_extract_from_file`` / ``_extract_kerml_parsed``), which
        ``get_symbols()`` drives over every candidate file — so when the
        symbol index is already built the fingerprint is just a snapshot
        of that walk.  Otherwise the same leaves are harvested by a
        lexical walk (no .kerml parse), which is what keeps a first
        resolver need cheap in a cold process (LSP analysis).
        """
        if cls._leaf_fingerprint is None:
            # Issue #82: ``get_symbols()`` is answered from the persisted facts
            # index when it is available, and that path never walks the
            # sources, so ``_leaf_fp`` is still empty here.  Snapshotting it
            # unconditionally cached an empty fingerprint for the rest of the
            # process, which left ``model_for_name`` unable to load any
            # library model, so every member access on a library-typed feature
            # was unresolvable during ``analyze()``.  Walk when the side map
            # is empty, whatever built the symbol cache.
            if not cls._leaf_fp:
                for filepath, _is_kerml in cls._candidate_files(roots):
                    cls._leaf_fp_from_file(filepath)
            cls._leaf_fingerprint = dict(cls._leaf_fp)
        return cls._leaf_fp

    @classmethod
    def _candidate_files(cls, roots) -> list[tuple[Path, bool]]:
        """(path, is_kerml) pairs for the default/current library roots."""
        out = []
        resolved = (
            cls._resolve_roots(None)
            if roots is None
            else ([roots] if isinstance(roots, Path) else list(roots))
        )
        for root in resolved or []:
            if not root.is_dir():
                continue
            for ext, is_kerml in (("*.kerml", True), ("*.sysml", False)):
                for filepath in root.rglob(ext):
                    out.append((filepath, is_kerml))
        return out

    @classmethod
    def _model_for_file(cls, fp_key: str) -> "Any | None":
        """Load (once per process) the model of a fingerprinted source file.

        Issue #34 shared helper for both ``model_for_name`` and
        :meth:`library_namespace_table` — .sysml sources only this phase.
        """
        if not fp_key.endswith(".sysml"):
            return None
        if fp_key in cls._loaded_models:
            return cls._loaded_models[fp_key]
        try:
            import sysmlpy as _sysmlpy

            model = _sysmlpy.loads(Path(fp_key).read_text(encoding="utf-8"))
        except Exception:
            cls._loaded_models[fp_key] = None
            return None
        cls._loaded_models[fp_key] = model
        return model

    @classmethod
    def _kerml_table_for_file(cls, fp_key: str) -> "Any | None":
        """Symbol table of a ``.kerml`` source, built from its visitor dict.

        Issue #34 step 7: KerML has no public ``Model`` loader, but its
        ``parse_to_dict`` output is already name-shaped — ``name`` carries the
        declaration KIND ("library package", "class", "function", "feature"),
        ``declaredName``/``declaredShortName`` the identifiers, and ``children``
        the nested members.  Walking that gives the same symbol table a SysML
        model gives, without inventing a model layer (and without the
        doc-comment noise the old regex scraper produced).

        Parsing is DFA-cached (#35), so the first call pays tokenization only.
        """
        if not fp_key.endswith(".kerml"):
            return None
        if fp_key in cls._kerml_tables:
            return cls._kerml_tables[fp_key]
        table = None
        try:
            from sysmlpy.kerml import kerml as _kerml

            doc = _kerml.parse_to_dict(Path(fp_key).read_text(encoding="utf-8"))
            table = type(SymbolTable())()
            cls._kerml_table_walk(doc.get("children") or [], table)
        except Exception:
            table = None
        cls._kerml_tables[fp_key] = table
        return table

    @classmethod
    def _kerml_table_walk(cls, nodes, table) -> None:
        """Register KerML dict nodes (and their members) into *table*."""
        for node in nodes or []:
            if not isinstance(node, dict):
                continue
            name = (node.get("declaredName") or "").strip("'\"")
            short = (node.get("declaredShortName") or "").strip("'\"<> ")
            kind = node.get("name") or "element"
            child_table = table
            if name:
                symbol = _LibrarySymbol(
                    name, kind, node.get("typed_by") or [], short or None
                )
                table.register(name, symbol)
                if short:
                    table.register(short, symbol)
                child_table = table._children.setdefault(name, type(table)())
                child_table._parent = table
            # members (parameters of a function, features of a class, nested
            # packages) belong to this node's namespace
            cls._kerml_table_walk(node.get("children") or [], child_table)

    @classmethod
    def _kerml_symbol_exists(cls, fp_key: str, name: str) -> bool:
        """Is *name* declared anywhere in this ``.kerml`` source?"""
        table = cls._kerml_table_for_file(fp_key)
        if table is None or not name:
            return False
        stack = [table]
        seen = set()
        while stack:
            current = stack.pop()
            if id(current) in seen:
                continue
            seen.add(id(current))
            if name in current._symbols:
                return True
            stack.extend(current._children.values())
        return False

    @classmethod
    def model_for_name(
        cls,
        lib_roots: Optional[Path | Sequence[Path]] = None,
        leaf_names: Optional[set[str]] = None,
    ) -> "list[Any]":
        """Load the smallest set of library models that declare *leaf_names*.

        Issue #34 (resolver truth): instead of asking a scraped index
        whether a name exists, actually load and check the declaring
        model.  Candidates come from the fingerprint (leaf → file);
        each candidate is loaded once per process through the public
        pipeline (DFA-cached, so warm parses are cheap) and cached by
        file fingerprint.

        Only .sysml files model-load this phase; .kerml sources stay
        index-only until #35 (their DFA cache) makes the cold cost sane.
        """
        # NB (issue #34): do NOT build the scraped name index here.  Its
        # .kerml parse costs ~55 s cold, and the fingerprint is now a
        # lexical walk (~0.3 s) — the resolver's later scraped-index
        # fallback still builds it when a name actually needs it.
        if cls._leaf_fingerprint is None:
            cls._fingerprint_for(lib_roots)
        fp = cls._leaf_fp
        wanted = leaf_names or set()
        files: set[str] = set()
        for leaf in wanted:
            files |= fp.get(leaf, set())
        models = []
        for fp_key in sorted(files):
            if not fp_key.endswith(".sysml"):
                continue
            cached = cls._loaded_models.get(fp_key)
            if cached is not None:
                models.append(cached)
                continue
            try:
                import sysmlpy as _sysmlpy

                model = _sysmlpy.loads(Path(fp_key).read_text(encoding="utf-8"))
            except Exception:
                cls._loaded_models[fp_key] = None
                continue
            cls._loaded_models[fp_key] = model
            models.append(model)
        return [m for m in models if m is not None]

    _kerml_docs: "dict[str, Any]" = {}
    _type_nodes: "dict[str, Any]" = {}

    @classmethod
    def kerml_doc(cls, filepath: str) -> "Any | None":
        """Parsed dict of a ``.kerml`` library source, cached (issue #137)."""
        if filepath in cls._kerml_docs:
            return cls._kerml_docs[filepath]
        doc = None
        try:
            from sysmlpy.kerml import parse_to_dict as _kerml_parse_to_dict

            doc = _kerml_parse_to_dict(Path(filepath).read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001 — an unreadable source answers nothing
            doc = None
        cls._kerml_docs[filepath] = doc
        return doc

    @classmethod
    def library_type_node(cls, type_name: str) -> "Any | None":
        """The raw KerML dict node declaring *type_name* (issue #137).

        The facts index records a namespace's member names but neither its
        supertypes nor the types of those members, so a resolver reading only
        ``library_namespace_table`` could not see that ``KerML::Root::Namespace``
        specializes ``Element`` (hence ``n.owner``) or that ``n.ownedMember``
        is itself an ``Element`` (hence ``n.ownedMember.owner``).  The visitor
        dict keeps both (``specializes``, per-feature ``typed_by``); read it for
        the declaring type only, on demand, and cache per qualified name.
        """
        if not type_name:
            return None
        if type_name in cls._type_nodes:
            return cls._type_nodes[type_name]
        result = None
        leaf = type_name.split("::")[-1]
        if cls._leaf_fingerprint is None:
            cls._fingerprint_for(None)
        for fp_key in sorted(cls._leaf_fp.get(leaf, ())):
            if not fp_key.endswith(".kerml"):
                continue
            doc = cls.kerml_doc(fp_key)
            if doc is None:
                continue

            def walk(el: Any, namespace: list[str]) -> "Any | None":
                if not isinstance(el, dict):
                    return None
                raw = el.get("declaredName") or el.get("declaredShortName")
                nm = raw.strip("'\"") if isinstance(raw, str) else ""
                here = namespace + ([nm] if nm else [])
                if nm == leaf and "::".join(here) == type_name:
                    return el
                for child in el.get("children", []) or []:
                    hit = walk(child, here)
                    if hit is not None:
                        return hit
                return None

            for child in doc.get("children", []) or []:
                result = walk(child, [])
                if result is not None:
                    break
            if result is not None:
                break
        cls._type_nodes[type_name] = result
        return result

    @classmethod
    def library_namespace_table(
        cls,
        qn_str: str,
        lib_roots: Optional[Path | Sequence[Path]] = None,
    ) -> "Any | None":
        """The SymbolTable of a library namespace (issue #34).

        Built from :mod:`sysmlpy.library_facts` — one library-wide facts index
        whose public star-imports are expanded to a fixpoint, so a facade
        package (``ISQ`` and friends) exposes what it re-exports and ``ISQ::time``
        resolves.  Direct members land in ``_symbols``, re-exports in
        ``_imported_symbols`` with ``public`` visibility, and child packages in
        ``_children``.

        The earlier per-namespace walk of loaded models is kept as a fallback
        for a namespace the facts index does not know.
        """
        if not qn_str:
            return None
        cached = cls._namespace_tables.get(qn_str)
        if cached is not None:
            # A table cached by :meth:`_model_namespace_table` (it caches the
            # nested subtable it walks to) is model-built but not yet
            # supplemented, so the completion below never depends on which
            # entry point ran first.
            cls._supplement_from_facts(cached, qn_str, lib_roots)
            return cached
        # A loaded model gives real elements and nested scopes, which is what
        # callers descending into a namespace need; the facts index is
        # name-only.  So the model path stays primary, and facts answer when no
        # model exists (the `.kerml` half, and any namespace the public loader
        # cannot open).
        table = cls._model_namespace_table(qn_str, lib_roots)
        if table is not None:
            cls._supplement_from_facts(table, qn_str, lib_roots)
            cls._namespace_tables[qn_str] = table
            return table
        table = cls._facts_table(qn_str, lib_roots)
        if table is not None:
            cls._namespace_tables[qn_str] = table
            return table
        cls._namespace_tables[qn_str] = None
        return None

    @classmethod
    def _facts_table(
        cls,
        qn_str: str,
        lib_roots: Optional[Path | Sequence[Path]] = None,
    ) -> "Any | None":
        """SymbolTable for *qn_str* from the library-wide facts index."""
        try:
            from sysmlpy import library_facts

            facts = library_facts.get(lib_roots)
        except Exception:
            return None
        namespace = facts.namespace(qn_str)
        if namespace is None:
            return None

        def build(qn: str) -> Optional[SymbolTable]:
            record = facts.namespace(qn)
            if record is None:
                return None
            table = SymbolTable()
            for name, kind in record["members"].items():
                table._symbols[name] = _LibrarySymbol(name, kind)
            # a declared SHORT name is a name: `SI::kg` is `SI::kilogram`
            for short, member in record.get("shortnames", {}).items():
                if member in table._symbols:
                    table._symbols[short] = table._symbols[member]
                else:
                    table._symbols[short] = _LibrarySymbol(short, "ShortName")
            for name, kind in record["reexports"].items():
                if name in table._symbols:
                    continue
                table._imported_symbols[name] = _LibrarySymbol(name, kind)
                table._import_visibility[name] = "public"
            for child in record["children"]:
                child_table = build(f"{qn}::{child}")
                if child_table is not None:
                    child_table._parent = table
                    table._children[child] = child_table
            return table

        table = build(qn_str)
        if table is None:
            return None
        # nested members resolve under their own scope, which the facts index
        # records as a `qn::member` namespace — give those a table too
        for name in list(table._symbols):
            nested = facts.namespace(f"{qn_str}::{name}")
            if nested is not None:
                child_table = build(f"{qn_str}::{name}")
                if child_table is not None:
                    child_table._parent = table
                    table._children[name] = child_table
        return table

    @classmethod
    def _supplement_from_facts(
        cls,
        table: "Any",
        qn_str: str,
        lib_roots: Optional[Path | Sequence[Path]] = None,
    ) -> None:
        """Fill in the names a loaded model cannot surface (issues #200, #201).

        The model-built table stays authoritative for element structure, but it
        is *incomplete* for name-only declarations:

        * ``SymbolTable.build_from_model`` does not emit ``alias X for Y;``
          members, so ``ISQSpaceTime`` lost its 25 alias names (``TimeValue``
          among them) — a wildcard import of it reported them unresolved
          (issue #200).
        * ``_kerml_table_walk`` registers a ``.kerml`` package's own
          declarations and child packages but never follows its
          ``public import`` re-export edges, so ``KerML`` held 3 entries and
          none of the 84 it re-exports (``Element``, ``Feature``, ...)
          (issue #201).

        The facts index carries both, so merge what is missing.  Existing
        model symbols are never replaced — callers descend into them for real
        element structure — and re-exports only ever land in
        ``_imported_symbols`` with ``public`` visibility.

        Runs once per table: the cache in :meth:`library_namespace_table` is
        consulted from several entry points, and a table that already went
        through this pass is left untouched.
        """
        if getattr(table, "_facts_supplemented", False):
            return
        table._facts_supplemented = True
        try:
            from sysmlpy import library_facts

            facts = library_facts.get(lib_roots)
        except Exception:
            return
        seen: set[str] = set()

        def merge(tbl: Any, qn: str) -> None:
            if qn in seen:
                return
            seen.add(qn)
            record = facts.namespace(qn)
            if record is not None:
                for name, kind in record["members"].items():
                    if name not in tbl._symbols:
                        tbl._symbols[name] = _LibrarySymbol(name, kind)
                for short, member in record.get("shortnames", {}).items():
                    if short in tbl._symbols:
                        continue
                    tbl._symbols[short] = tbl._symbols.get(member) or _LibrarySymbol(
                        short, "ShortName"
                    )
                for name, kind in record["reexports"].items():
                    if name in tbl._symbols or name in tbl._imported_symbols:
                        continue
                    tbl._imported_symbols[name] = _LibrarySymbol(name, kind)
                    tbl._import_visibility[name] = "public"
            for child, child_table in list(tbl._children.items()):
                merge(child_table, f"{qn}::{child}")

        merge(table, qn_str)

    @classmethod
    def _model_namespace_table(
        cls,
        qn_str: str,
        lib_roots: Optional[Path | Sequence[Path]] = None,
    ) -> "Any | None":
        """Fallback: build the table by loading the defining source (pre-facts)."""
        fp = cls._fingerprint_for(lib_roots)
        first = qn_str.split("::")[0]
        candidates: set[str] = {
            fp_key
            for fp_key in fp.get(first, set())
            if fp_key.endswith((".sysml", ".kerml"))
        }
        table_cls = SymbolTable
        # Issue #34 step 5: build SHALLOW (no library root) — a table that
        # resolved its own imports recursively walked the whole library
        # closure (248 s cold on a two-import model).  Direct members plus
        # short names are what a star-import needs; a facade's re-exported
        # members keep resolving through ``exists_in_loaded_model``, which
        # answers on truth without a table walk.  Re-entrancy guard kept for
        # safety: two library files that import each other cannot loop.
        guard = getattr(cls, "_namespace_table_building", None)
        if guard is None:
            guard = cls._namespace_table_building = set()
        if qn_str in guard:
            return None
        guard.add(qn_str)
        try:
            for fp_key in sorted(candidates):
                if fp_key.endswith(".kerml"):
                    # issue #34 step 7: KerML namespaces come from the
                    # visitor-dict table (no public Model loader exists)
                    table = cls._kerml_table_for_file(fp_key)
                    if table is None:
                        continue
                else:
                    model = cls._model_for_file(fp_key)
                    if model is None:
                        continue
                    table = table_cls()
                    table.build_from_model(model, None)
                cur = table
                found = True
                for seg in qn_str.split("::"):
                    child = cur._children.get(seg)
                    if child is None:
                        found = False
                        break
                    cur = child
                if found and cur is not table:
                    cls._namespace_tables[qn_str] = cur
                    return cur
        finally:
            guard.discard(qn_str)
        cls._namespace_tables[qn_str] = None
        return None

    @classmethod
    def exists_in_loaded_model(
        cls,
        ref_str: str,
        lib_roots: Optional[Path | Sequence[Path]] = None,
    ) -> bool:
        """Does *ref_str* (simple or short name) exist in a real library model?

        The resolving semantics are the loaded model's own (facades,
        star-import visibility, unit members and SHORT names all carry
        their true structure).  Since issue #34 step 7 the ``.kerml`` half of
        the library answers too — its declarations come from the KerML
        visitor dict, which is name-shaped (``declaredName`` /
        ``declaredShortName``) and free of the doc-comment noise the old
        regex scraper carried.  The scraped index remains the callers' last
        fallback.
        """
        if not ref_str:
            return False
        cached_hit = cls._exists_cache.get(ref_str)
        if cached_hit is not None:
            return cached_hit
        # Fast path: the library-wide facts index (issue #34) answers simple and
        # qualified names — short names included — without loading a model.
        try:
            from sysmlpy import library_facts

            if library_facts.get(lib_roots).exists(ref_str):
                cls._exists_cache[ref_str] = True
                return True
        except Exception:
            pass
        result = False
        # issue #34 step 7: a .kerml source declares the name somewhere in its
        # own table (nested members included) — no model load needed.
        for fp_key in sorted(cls._leaf_fp.get(ref_str, ())):
            if fp_key.endswith(".kerml") and cls._kerml_symbol_exists(fp_key, ref_str):
                cls._exists_cache[ref_str] = True
                return True
        models = cls.model_for_name(lib_roots, {ref_str})
        for model in models:
            # walk the candidate model once per (model, batch of names):
            # declared name OR declared SHORT name — `kg` rides SI's
            # ``attribute <kg> kilogram`` identification as `<kg>`
            hit = False
            for el in model.find():
                nm = getattr(el, "name", None)
                if nm == ref_str:
                    hit = True
                    break
                sn = getattr(el, "shortname", None)
                if sn == ref_str:
                    hit = True
                    break
                gsn = getattr(el, "req_shortname", None)
                if gsn == ref_str:
                    hit = True
                    break
                # the grammar's identification carries the short name
                # (`<kg>`) — strip the angle brackets before comparing
                for gsn2 in cls._grammar_short_names(el):
                    if gsn2 == ref_str:
                        hit = True
                        break
                if hit:
                    break
            if hit:
                result = True
                break
        cls._exists_cache[ref_str] = result
        return result

    @classmethod
    def _grammar_short_names(cls, el) -> list[str]:
        """Short names recorded on the element's grammar identification.

        The identification stores the literal `<kg>` spelling (angle
        brackets included); strip them for name comparison.  Declaration
        chains only — no containment descent (bodies belong to children).
        """
        out: list[str] = []
        g = getattr(el, "grammar", None)

        def harvest(node, depth=0):
            if node is None or depth > 6 or len(out) > 8:
                return
            sn = getattr(node, "declaredShortName", None)
            if sn:
                s = str(sn).strip()
                if s.startswith("<") and s.endswith(">"):
                    s = s[1:-1].strip()
                if s and s not in out:
                    out.append(s)
            for key in ("usage", "declaration", "identification", "definition"):
                sub = getattr(node, key, None)
                if isinstance(sub, str) or sub is None:
                    continue
                if hasattr(sub, "__children__"):
                    # containment edge — names below belong to children
                    continue
                harvest(sub, depth + 1)

        harvest(g)
        return out

    @classmethod
    def clear_cache(cls) -> None:
        """Clear the cached symbol index (useful for testing)."""
        cls._cache = None
        cls._simple_names_cache = None
        cls._leaf_fingerprint = None
        cls._leaf_fp = {}
        cls._loaded_models = {}
        cls._namespace_tables = {}
        cls._exists_cache = {}
        cls._kerml_tables = {}
        cls._namespace_table_building = set()
        try:
            from sysmlpy import library_facts

            library_facts._CACHE.clear()
        except Exception:
            pass

    @classmethod
    def _extract_kerml_parsed(cls, filepath: Path, symbols: set[str]) -> None:
        """Harvest qualified symbol names from a .kerml file by parsing
        it with sysmlpy.kerml.parse_to_dict (real AST, not regexes).

        Package elements contribute their names as namespace segments;
        every other named element is registered as
        ``<ns>::...::<name>``. Parse failures fall back silently to the
        line-regex walk (never drops the file's symbols without a
        second chance).
        """
        try:
            content = filepath.read_text(encoding="utf-8")
            from sysmlpy.kerml import parse_to_dict as _kerml_parse_to_dict

            tree = _kerml_parse_to_dict(content)
        except Exception:  # noqa: BLE001 — parse failure: fall back to regex
            cls._extract_regex(content, symbols)
            return

        def walk(el: dict, namespace: list[str]) -> None:
            kind = el.get("name", "")
            nm = el.get("declaredName") or el.get("declaredShortName")
            if kind in ("package", "library package", "standard library package"):
                if nm:
                    namespace.append(nm)
                    symbols.add("::".join(namespace))
                for c in el.get("children", []):
                    walk(c, namespace)
                if nm:
                    namespace.pop()
            elif kind == "doc":
                for c in el.get("children", []):
                    walk(c, namespace)
            else:
                if nm:
                    # operator-named functions carry quoted names
                    # ('all', '=='); strip to the bare form to match the
                    # historical regex-scraped spellings
                    bare = nm.strip("'\"")
                    symbols.add("::".join(namespace + [bare]))
                    # issue #34: fingerprint the leaf → this file
                    cls._leaf_fp.setdefault(bare, set()).add(str(filepath))
                    if namespace:
                        cls._leaf_fp.setdefault(namespace[-1], set()).add(str(filepath))
                for c in el.get("children", []):
                    walk(c, namespace + ([nm.strip("'\"")] if nm else []))

        namespace: list[str] = []
        for el in tree.get("children", []):
            walk(el, namespace)

    @classmethod
    def _extract_regex(cls, content: str, symbols: set[str]) -> None:
        """Line-regex symbol walk (the original scraper; used for .sysml
        files and as a .kerml fallback)."""
        package_stack: list[tuple[str, int]] = []
        brace_depth = 0
        for line in content.splitlines():
            stripped = line.strip()
            if (
                stripped.startswith("doc")
                or stripped.startswith("/*")
                or stripped.startswith("*")
            ):
                continue
            open_braces = stripped.count("{")
            close_braces = stripped.count("}")
            pkg_match = _PACKAGE_RE.search(stripped)
            if pkg_match:
                pkg_name = pkg_match.group(1)
                package_stack.append((pkg_name, brace_depth))
                if len(package_stack) > 1:
                    symbols.add("::".join(name for name, _ in package_stack))
            def_match = _DEFINITION_RE.search(stripped)
            if def_match and package_stack:
                def_name = def_match.group(1).strip("'\"")
                qualified = (
                    "::".join(name for name, _ in package_stack) + "::" + def_name
                )
                symbols.add(qualified)
            brace_depth += open_braces - close_braces
            while package_stack and package_stack[-1][1] >= brace_depth:
                package_stack.pop()

    @classmethod
    def get_simple_names(
        cls,
        library_roots: Optional[Path | Sequence[Path]] = None,
    ) -> frozenset[str]:
        """Return all simple (unqualified) symbol names from the library.

        For example, ``"ScalarValues::Integer"`` yields ``"Integer"``.
        """
        if cls._simple_names_cache is not None:
            return cls._simple_names_cache
        qualified = cls.get_symbols(library_roots)
        cls._simple_names_cache = frozenset(
            name.rsplit("::", 1)[-1] for name in qualified
        )
        return cls._simple_names_cache


# Backwards-compatible constant (populated lazily from library files)
_KNOWN_LIBRARY_SYMBOLS: frozenset[str] = frozenset(
    {
        # Scalar values
        "ScalarValues::Boolean",
        "ScalarValues::Integer",
        "ScalarValues::Natural",
        "ScalarValues::Positive",
        "ScalarValues::Nonnegative",
        "ScalarValues::Rational",
        "ScalarValues::Real",
        "ScalarValues::String",
        "ScalarValues::Complex",
        "ScalarValues::UnlimitedNatural",
        "ScalarValues::Number",
        "ScalarValues::ScalarValue",
        # ISQ base quantities
        "ISQ::Length",
        "ISQ::Mass",
        "ISQ::Time",
        "ISQ::ElectricCurrent",
        "ISQ::ThermodynamicTemperature",
        "ISQ::AmountOfSubstance",
        "ISQ::LuminousIntensity",
        "ISQ::Angle",
        "ISQ::SolidAngle",
        "ISQ::Information",
        # ISQ value types
        "ISQ::LengthValue",
        "ISQ::MassValue",
        "ISQ::TimeValue",
        "ISQ::ElectricCurrentValue",
        "ISQ::ThermodynamicTemperatureValue",
        "ISQ::AmountOfSubstanceValue",
        "ISQ::LuminousIntensityValue",
        "ISQ::AngleValue",
        "ISQ::SolidAngleValue",
        "ISQ::InformationValue",
        # Common derived quantities
        "ISQ::Area",
        "ISQ::Volume",
        "ISQ::Velocity",
        "ISQ::Acceleration",
        "ISQ::Force",
        "ISQ::Pressure",
        "ISQ::Energy",
        "ISQ::Power",
        "ISQ::ElectricCharge",
        "ISQ::Voltage",
        "ISQ::Capacitance",
        "ISQ::Resistance",
        "ISQ::Conductance",
        "ISQ::MagneticFlux",
        "ISQ::MagneticFluxDensity",
        "ISQ::Inductance",
        "ISQ::Frequency",
        "ISQ::AreaValue",
        "ISQ::VolumeValue",
        "ISQ::VelocityValue",
        "ISQ::AccelerationValue",
        "ISQ::ForceValue",
        "ISQ::PressureValue",
        "ISQ::EnergyValue",
        "ISQ::PowerValue",
        "ISQ::ElectricChargeValue",
        "ISQ::VoltageValue",
        "ISQ::CapacitanceValue",
        "ISQ::ResistanceValue",
        "ISQ::ConductanceValue",
        "ISQ::MagneticFluxValue",
        "ISQ::MagneticFluxDensityValue",
        "ISQ::InductanceValue",
        "ISQ::FrequencyValue",
        # Base KerML/SysML types
        "KerML::Element",
        "KerML::Type",
        "KerML::Feature",
        "KerML::Namespace",
        "KerML::Relationship",
        "SysML::Occurrence",
        "SysML::Item",
        "SysML::Part",
        "SysML::Port",
        "SysML::Action",
        "SysML::State",
        "SysML::Requirement",
        "SysML::Connection",
        "SysML::Flow",
        "SysML::Interface",
        "SysML::Calculation",
        "SysML::Constraint",
        "SysML::Enumeration",
        "SysML::Case",
        "SysML::UseCase",
        "SysML::AnalysisCase",
        "SysML::VerificationCase",
        "SysML::View",
        "SysML::Viewpoint",
        "SysML::Concern",
        "SysML::Allocation",
        "SysML::Metadata",
        "SysML::Rendering",
        "SysML::Individual",
    }
)


# ---------------------------------------------------------------------------
# Namespace membership
# ---------------------------------------------------------------------------


def owns_namespace(element: Any) -> bool:
    """True when *element* is a namespace for the members it owns.

    Every typing element is a namespace: in KerML ``Type`` specializes
    ``Namespace``, so the members declared in a *usage's* body belong to
    that usage, not to the package that contains the usage.  Registering
    them in the enclosing package made two usages with a same-named member
    look like siblings — ``part def Composite { attribute description :
    String; }`` next to ``connection def Connector { attribute description
    : String; }`` reported ``DUPLICATE_NAME`` (issue #22), and the same
    pattern inflated the analyzer's library baseline.

    Model roots are excluded (their uuid name is not a real symbol) and so
    is any element that owns no members — a body-less usage has no members
    to scope, and every walker here agrees on that rule so scope paths and
    symbol-table scopes stay in step.  (Issue #273 is the exception: a
    body-less analysis case owns grammar-only CaseBody members until the
    loader surfaces them as children — see the AnalysisCase branch below.)
    """
    if element is None:
        return False
    if type(element).__name__ == "Model":
        return False
    if getattr(element, "is_definition", False) or type(element).__name__ == "Package":
        return True
    # Issue #273: a body-less `analysis Test { subject d ... }` still owns
    # members — its subject, out parameters and expressions live only in
    # the grammar because the loader keeps CaseBody items out of the
    # element tree (issue #253).  If such a case owned no namespace, its
    # grammar declarations were registered in the ENCLOSING package scope
    # on a first-wins basis, so two sibling cases declaring a same-named
    # subject (`subject d : Device` / `subject d : Base`) shared one
    # binding and the second case's expressions resolved against the
    # first case's subject type — order dependent, and the failing order
    # reported UNRESOLVED_EXPRESSION_IDENTIFIER for `d.ready`.  Owning a
    # scope keyed by the case name gives each case its own lexical space,
    # and both walkers (build and _register_grammar_declarations) follow
    # it automatically.
    if type(element).__name__ == "AnalysisCase":
        return True
    return bool(getattr(element, "children", None))


# ---------------------------------------------------------------------------
# Standard-library lineage
# ---------------------------------------------------------------------------
#
# A supertype walk leaves the loaded model as soon as a definition specializes
# a standard-library type (``Items::Item``, ``Connections::Connection``,
# ``Links::Link``).  Library types are not in ``SymbolTable``'s
# ``_definition_features`` table, so a walk that only reads that table stops at
# the library boundary and reports features such as ``subitems``,
# ``participant`` or ``columnView`` as undefined (issues #203, #204, #205).
#
# The helpers below answer "does this library type have this feature?" from the
# two halves of the library that the rest of the module already consults: the
# SysML models ``LibrarySymbolIndex.model_for_name`` can load, and the KerML
# namespace tables / type nodes built by the library visitor.  Results are
# cached per process because the walk runs once per looked-up reference.

_LIBRARY_FEATURE_CACHE: "dict[str, frozenset]" = {}
_LIBRARY_SUPERTYPE_CACHE: "dict[str, tuple]" = {}
#: issue #288: library type -> (own feature name -> declared type name)
_LIBRARY_OWN_FEATURE_TYPE_CACHE: "dict[str, dict]" = {}
#: issue #288: (library type, feature name) -> declared type name
_LIBRARY_FEATURE_TYPE_CACHE: "dict[tuple, str]" = {}
#: issue #288: written library type name -> (type, supertypes...) closure
_LIBRARY_SUPERTYPE_CLOSURE_CACHE: "dict[str, tuple]" = {}

# SysML 2.0 Table 31: the library type each definition kind implicitly
# specializes when it declares no base of its own.  ``metadata def`` is handled
# separately in ``SymbolTable._index_definition`` because its base is
# ``SysML::MetadataItem``, not a definition-kind rule.
_IMPLIED_LIBRARY_BASE = {
    "PartDefinition": "Parts::Part",
    "ItemDefinition": "Items::Item",
    "OccurrenceDefinition": "Occurrences::Occurrence",
    "ConnectionDefinition": "Connections::Connection",
    "ActionDefinition": "Actions::Action",
    "StateDefinition": "States::State",
}


#: Element kinds that do not own an occurrence for `this` to name: a
#: package/model is a namespace, and a constraint or assertion is the
#: expression carrier rather than the feature that holds it (issue #343).
_THIS_CONTEXT_SKIPPED_KINDS = frozenset(
    {
        "Constraint",
        "AssertConstraintUsage",
        "AssertionConstraint",
        "Package",
        "LibraryPackage",
        "Model",
        "Namespace",
    }
)


def _library_element_names(type_name: str) -> list:
    """Loaded library models whose qualified name ends with *type_name*."""
    leaf = type_name.rpartition("::")[2].strip()
    found = []
    if not leaf:
        return found
    try:
        models = list(LibrarySymbolIndex.model_for_name(None, {leaf}))
    except Exception:  # noqa: BLE001 — no library: no lineage
        return found
    qualified_only = "::" in type_name
    for lib_model in models:
        try:
            elements = list(lib_model.find())
        except Exception:  # noqa: BLE001
            continue
        for element in elements:
            if getattr(element, "name", None) != leaf:
                continue
            qualified = _qualified_library_name(element)
            if qualified_only and not qualified.endswith(type_name):
                continue
            found.append(element)
    return found


def _qualified_library_name(element: Any) -> str:
    """Enclosing package path of a library element, ``::``-joined."""
    parts: list = []
    node = element
    for _ in range(32):
        name = getattr(node, "name", None)
        if not name:
            break
        parts.append(str(name))
        node = getattr(node, "parent", None)
        if node is None:
            break
    return "::".join(reversed(parts))


def _library_canonical_name(type_name: str) -> str:
    """Written library name -> the qualified name of its declaration."""
    if not type_name:
        return type_name
    try:
        from sysmlpy import library_facts

        facts = library_facts.get(None)
    except Exception:  # noqa: BLE001
        return type_name
    if "::" in type_name:
        declaring = None
        try:
            declaring = facts.declaring_namespace(type_name)
        except Exception:  # noqa: BLE001
            declaring = None
        leaf = type_name.rpartition("::")[2].strip()
        if declaring:
            return f"{declaring}::{leaf}"
    leaf = type_name.rpartition("::")[2].strip()
    try:
        return facts.sole_declaration(leaf) or type_name
    except Exception:  # noqa: BLE001
        return type_name


def _library_scope_name(type_name: str) -> str:
    """Written type/usage name -> the library name that carries its members.

    A feature scope written in dot form (``Views.asElementTable``) or with an
    unqualified qualifier (``asElementTable``) names the same library element
    as the qualified spelling, so normalize the separators before asking the
    library lineage.  Returns an empty string when the name carries no library
    declaration at all, which keeps misspellings from opening a feature scope
    of their own (issue #204).
    """
    written = str(type_name or "").strip()
    if not written:
        return ""
    if "::" not in written and "." in written:
        written = written.replace(".", "::")
    canonical = _library_canonical_name(written)
    if not canonical or not _library_features(canonical):
        return ""
    return canonical


def _library_own_features(type_name: str) -> set:
    """Feature names a standard library type declares in its own body."""
    members: set = set()
    extractor = SymbolTable()
    for element in _library_element_names(type_name):
        grammar = getattr(element, "grammar", None)
        if grammar is None:
            continue
        try:
            members |= extractor._extract_features(grammar)
        except Exception:  # noqa: BLE001
            continue
    try:
        table = LibrarySymbolIndex.library_namespace_table(type_name)
    except Exception:  # noqa: BLE001
        table = None
    if table is not None:
        members |= set(getattr(table, "_symbols", {}) or {})
    return members


def _library_supertypes(type_name: str) -> tuple:
    """Supertypes a standard library type specializes, qualified names."""
    cached = _LIBRARY_SUPERTYPE_CACHE.get(type_name)
    if cached is not None:
        return cached
    type_name = _library_canonical_name(type_name)
    cached = _LIBRARY_SUPERTYPE_CACHE.get(type_name)
    if cached is not None:
        return cached

    written: list = []
    extractor = SymbolTable()
    for element in _library_element_names(type_name):
        grammar = getattr(element, "grammar", None)
        if grammar is None:
            continue
        try:
            written.extend(extractor._extract_supertypes(grammar))
        except Exception:  # noqa: BLE001
            continue
    try:
        node = LibrarySymbolIndex.library_type_node(type_name)
    except Exception:  # noqa: BLE001
        node = None
    if node is not None:
        written.extend(str(s) for s in (node.get("specializes") or []))

    owner = type_name.rpartition("::")[0]
    result = tuple(
        dict.fromkeys(
            qualified
            for qualified in (
                _library_qualify(owner, str(name)) for name in written if name
            )
            if qualified
        )
    )
    _LIBRARY_SUPERTYPE_CACHE[type_name] = result
    return result


def _library_qualify(owner: str, ref: str) -> str:
    """Resolve a library-relative supertype name against its owner package."""
    ref = str(ref).strip()
    if not ref:
        return ""
    if "::" in ref:
        return _library_canonical_name(ref)
    if owner:
        candidate = f"{owner}::{ref}"
        try:
            from sysmlpy import library_facts

            if library_facts.get(None).exists(candidate):
                return candidate
        except Exception:  # noqa: BLE001
            pass
    return _library_canonical_name(ref)


def _library_features(type_name: str) -> frozenset:
    """Own and inherited feature names of a standard-library type.

    Walks the library supertype chain (``Connections::Connection`` ->
    ``Objects::LinkObject`` -> ``Links::Link`` carries ``participant``), so a
    model definition that specializes a library type answers the inherited
    features through ``find_defining_type_for_feature``.
    """
    if not type_name:
        return frozenset()
    cached = _LIBRARY_FEATURE_CACHE.get(type_name)
    if cached is not None:
        return cached

    name = _library_canonical_name(type_name)
    cached = _LIBRARY_FEATURE_CACHE.get(name)
    if cached is not None:
        _LIBRARY_FEATURE_CACHE[type_name] = cached
        return cached

    members: set = set()
    seen = {type_name, name}
    stack = [name]
    while stack:
        current = stack.pop()
        members |= _library_own_features(current)
        for sup in _library_supertypes(current):
            if sup in seen:
                continue
            seen.add(sup)
            stack.append(sup)

    result = frozenset(members)
    _LIBRARY_FEATURE_CACHE[name] = result
    _LIBRARY_FEATURE_CACHE[type_name] = result
    return result


def inherited_library_features(type_name: str) -> frozenset:
    """Feature names a type inherits from the standard library (issue #290).

    Public form of :func:`_library_features` so the constraint evaluator
    resolves inherited library features (``Items::Item::subparts``)
    through the same supertype walk ``analyze()`` uses, instead of
    growing a second one.
    """
    return _library_features(type_name)


def library_supertype_closure(type_name: str) -> tuple:
    """*type_name* followed by every supertype the library declares.

    KerML 1.0 counts subtypes as instances of a type, so a type test must
    compare against the whole specialization closure rather than the
    declared type alone.  Names are library-canonical (``Comment`` ->
    ``KerML::Root::Comment``); the walk is breadth first, nearest
    supertype first, and bounded so a degenerate cycle stays finite.
    """
    if not type_name:
        return ()
    cached = _LIBRARY_SUPERTYPE_CLOSURE_CACHE.get(type_name)
    if cached is not None:
        return cached
    names: list = []
    pending = [_library_canonical_name(type_name) or type_name]
    seen: set = set()
    while pending and len(seen) < 64:
        current = pending.pop(0)
        if not current or current in seen:
            continue
        seen.add(current)
        names.append(current)
        pending.extend(_library_supertypes(current))
    result = tuple(names)
    _LIBRARY_SUPERTYPE_CLOSURE_CACHE[type_name] = result
    return result


def library_feature_type(type_name: str, feature_name: str):
    """Declared type of a standard-library feature (issue #288).

    A type test on a feature chain (``c.annotatedElement``) needs the
    feature's declared type, and the model may declare neither the
    feature nor the type that carries it: ``Comment`` inherits
    ``annotatedElement : Element[1..*]`` from ``AnnotatingElement``.
    Walk the same library supertype chain :func:`inherited_library_features`
    uses and return the qualified declared type, or None when no library
    declaration carries the feature.
    """
    if not type_name or not feature_name:
        return None
    key = (type_name, feature_name)
    cached = _LIBRARY_FEATURE_TYPE_CACHE.get(key)
    if cached is not None:
        return cached or None
    found = None
    for current in library_supertype_closure(type_name):
        found = _library_own_feature_types(current).get(feature_name)
        if found:
            break
    _LIBRARY_FEATURE_TYPE_CACHE[key] = found or ""
    return found


def _library_own_feature_types(type_name: str) -> dict:
    """Feature name -> declared type name declared by one library type."""
    cached = _LIBRARY_OWN_FEATURE_TYPE_CACHE.get(type_name)
    if cached is not None:
        return cached
    found: dict = {}
    for element in _library_element_names(type_name):
        for child in getattr(element, "children", []) or []:
            name = getattr(child, "name", None)
            typed = getattr(child, "_typed_by_name", None)
            if name and typed:
                found.setdefault(str(name), _library_qualify(type_name, str(typed)))
    node = LibrarySymbolIndex.library_type_node(type_name)
    if isinstance(node, dict):
        for child in node.get("children") or []:
            if not isinstance(child, dict):
                continue
            raw = child.get("declaredName") or child.get("declaredShortName")
            name = raw.strip("'\"") if isinstance(raw, str) else ""
            typed = (child.get("typed_by") or [None])[0]
            if name and typed:
                found.setdefault(name, _library_qualify(type_name, str(typed)))
    _LIBRARY_OWN_FEATURE_TYPE_CACHE[type_name] = found
    return found


def implied_library_base(kind: str):
    """Standard-library type a definition *kind* implicitly specializes.

    ``part def`` is a ``Parts::Part`` even when the source declares no
    ``:>``, so that implicit supertype is what makes library features
    reachable.  Returns None for kinds without such a base.
    """
    return _IMPLIED_LIBRARY_BASE.get(kind or "")


# ---------------------------------------------------------------------------
# Symbol Table
# ---------------------------------------------------------------------------


class SymbolTable:
    """Hierarchical symbol table for a parsed SysML model.

    Each scope maps simple names to model elements.  Parent scopes are
    consulted when a name is not found locally.  Imported symbols are
    merged into the scope based on import rules.
    """

    def __init__(self) -> None:
        self._symbols: dict[str, Any] = {}
        self._children: dict[str, SymbolTable] = {}
        self._parent: Optional[SymbolTable] = None
        self._imports: list[Any] = []  # Import grammar objects
        self._imported_symbols: dict[str, Any] = {}  # Resolved imported symbols
        self._import_visibility: dict[str, str] = (
            {}
        )  # symbol_name -> "private"|"public"|"protected"
        self._definition_features: dict[str, dict[str, Any]] = (
            {}
        )  # definition_name -> {element, features, supertypes}
        #: declared short name -> definition element (issue #104).  Kept apart
        #  from ``_symbols`` because a member usage may carry the same simple
        #  name and would otherwise shadow the alias.
        self._definition_short_names: dict[str, Any] = {}
        #: declared SHORT name of a namespace -> qualified paths it names
        #  (issue #131).  `package <A> Alpha { part def Box; }` makes the
        #  written reference `A::Box` name `Alpha::Box`; without this the
        #  definition index only knew `Alpha::Box` and the qualified lookup
        #  fell back to the bare key `Box`, which points at whichever
        #  `Box` was registered first -- so the reported error depended on
        #  file order.
        self._namespace_short_names: dict[str, list[str]] = {}
        #: simple name of the element that owns this scope (None on the root
        #  table).  Used to build qualified definition keys -- issue #47.
        self.scope_name: Optional[str] = None
        self._duplicate_names: list[tuple[str, Any]] = (
            []
        )  # (name, element) for duplicates
        #: id(element) -> the table that holds that element's members
        #  (kept on the ROOT table; see ``_scope_for_member`` — issue #37)
        self._element_scopes: dict[int, "SymbolTable"] = {}
        #: when this scope was produced by ``_scope_for_typed_element`` for a
        #  library-typed element, the qualified library type name whose members
        #  it stands in for (issue #82 local-shadow fix); None on ordinary
        #  model scopes.
        self._scope_source_type: Optional[str] = None
        #: Issue #218: members of an UNNAMED container (an anonymous
        #: `connection {}`) register in the enclosing namespace just like
        #: before, so every lookup path keeps its meaning; this maps those
        #: members' element ids to the owning container's id so `register`
        #: can tell same-named members of two different anonymous containers
        #: (not a clash per container scope) from a repeated name inside one
        #: container (still a duplicate).
        self._anon_member_containers: dict[int, int] = {}

    def _root(self) -> "SymbolTable":
        """The topmost table of this scope chain."""
        tbl = self
        while tbl._parent is not None:
            tbl = tbl._parent
        return tbl

    def _register_element_scope(self, element: Any, table: "SymbolTable") -> None:
        """Record that *element*'s members live in *table* (issue #37)."""
        self._root()._element_scopes[id(element)] = table

    def _scope_for_member(
        self, name: str, element: Any = None
    ) -> Optional["SymbolTable"]:
        """The child table that holds the members of the namespace *name*.

        ``_find_symbol_owner`` answers "where is this NAME visible" — which
        for an imported namespace is the importing scope, whose
        ``_children`` does not contain the namespace at all (issue #37:
        ``InterfaceType::required`` with ``InterfaceType`` reached through
        ``private import LIB::*``).  The build-time element→table map
        answers "where do this ELEMENT's members live", which is what a
        qualified-name descent needs.
        """
        child = self._children.get(name)
        if child is not None:
            return child
        owner = self._find_symbol_owner(name)
        if owner is not None:
            child = owner._children.get(name)
            if child is not None:
                return child
        if element is not None:
            return self._root()._element_scopes.get(id(element))
        return None

    def __repr__(self) -> str:
        return (
            f"SymbolTable(symbols={len(self._symbols)}, "
            f"children={len(self._children)})"
        )

    # -- public API ----------------------------------------------------------

    @staticmethod
    def _redefines_name(element: Any, name: str) -> bool:
        """True when *element* is a ``:>``/``:>>`` redefinition of *name*.

        A metadata definition may give one inherited feature two types
        (``:> annotatedElement : PartDefinition;`` and ``:> annotatedElement :
        PartUsage;``).  Both members carry the inherited name, but they are
        alternative redefinitions, not a clash in the enclosing scope.
        """
        refs = getattr(element, "_redefined_refs", None) or ()
        if name in refs:
            return True
        if getattr(element, "_redefined_by_name", None) == name:
            return True
        return getattr(element, "redefines", None) == name

    @staticmethod
    def _names_distinguishable(a: Any, b: Any) -> bool:
        """KerML ``Membership::isDistinguishableFrom``: two members may share a
        name when neither metaclass conforms to the other.

        Definitions (``X def``) and usages (``X``) never conform to each
        other, so an ``action def A`` alongside ``perform action A`` is legal
        and must not be recorded as a duplicate (#148).
        """
        ga = getattr(a, "grammar", a)
        gb = getattr(b, "grammar", b)
        ka = getattr(ga, "keyword", None) or type(ga).__name__
        kb = getattr(gb, "keyword", None) or type(gb).__name__
        if not isinstance(ka, str) or not isinstance(kb, str):
            return False
        if ka == kb:
            return False
        return ka.endswith(" def") != kb.endswith(" def")

    def register(self, name: str, element: Any) -> None:
        """Register *element* under *name* in this scope.

        If *name* is already registered, the duplicate is tracked in
        ``_duplicate_names`` but the original symbol is kept.  Two
        redefinitions of the same inherited feature are not a duplicate.
        """
        if name in self._symbols:
            existing = self._symbols[name]
            if not (
                self._redefines_name(existing, name)
                and self._redefines_name(element, name)
            ) and not self._names_distinguishable(existing, element):
                # Issue #148: once a name is taken by a distinguishable
                # member, further members distinguishable from the FIRST
                # occupant may share the name, but two members of the same
                # (indistinguishable) kind still clash (e.g. two
                # `perform action A` usages).  Track every occupant.
                prior = [existing] + [
                    el for n, el in self._duplicate_names if n == name
                ]
                owner = self._anon_member_containers.get(id(element))
                if owner is not None and all(
                    self._anon_member_containers.get(id(other)) != owner
                    for other in prior
                ):
                    # Issue #218: two same-named ends of DIFFERENT anonymous
                    # containers each scope to their own container, so this
                    # is not a duplicate in the enclosing namespace.  A
                    # repeat inside ONE anonymous container (same owner), or
                    # any contact with an unstamped member, stays a clash.
                    pass
                elif any(
                    not self._redefines_name(other, name)
                    and not self._names_distinguishable(other, element)
                    for other in prior
                ):
                    self._duplicate_names.append((name, element))
        else:
            self._symbols[name] = element

    def lookup(self, name: str, from_child: bool = False) -> Optional[Any]:
        """Look up *name*, walking up parent scopes if not found locally.

        Parameters
        ----------
        name : str
            The symbol name to look up.
        from_child : bool
            If True, the lookup is coming from a child scope.  This does NOT
            hide privately-imported members: walking up the parent chain
            means the lookup originates INSIDE the importing namespace, and
            KerML 1.0 (7.2.5.4) says a private import's members are
            "visible to and within all the top-level elements of the root
            namespace ... none of the imported memberships become globally
            visible outside of the root namespace" — i.e. private restricts
            visibility OUTSIDE the namespace, not inside its own body.
            Cross-namespace visibility is governed by
            ``_resolve_single_import`` / ``_propagate_public_imports``
            (only public/protected imports are re-exported), so a sibling
            namespace still cannot see another namespace's private imports.
        """
        if name in self._symbols:
            return self._symbols[name]
        if name in self._imported_symbols:
            return self._imported_symbols[name]
        if self._parent is not None:
            return self._parent.lookup(name, from_child=True)
        return None

    def qualified_prefix(self) -> str:
        """Return the ``Pkg::Sub`` path leading to this scope."""
        parts: list[str] = []
        table: Optional["SymbolTable"] = self
        while table is not None:
            if table.scope_name:
                parts.append(table.scope_name)
            table = table._parent
        return "::".join(reversed(parts))

    def resolve_definition_key(self, name: Any) -> Optional[str]:
        """Map a definition reference (simple or qualified) to its index key.

        Definitions are indexed under both their qualified path
        (``Base::A``) and, when unambiguous, their simple name.  Two packages
        that each declare ``A`` therefore stay distinct instead of the second
        overwriting the first, which used to make ``A :> A`` look like a
        self-inheritance cycle (issue #47).
        """
        if not isinstance(name, str) or not name:
            return None
        if name in self._definition_features:
            return name
        simple = name.split("::")[-1]
        if "::" in name:
            # Issue #109: a QUALIFIED reference names a member of that
            # namespace, so it may only match keys that spell the same path.
            # Matching on the last segment alone let `Std::gv` fall through to
            # the LOCAL short name `gv` of the view that was specializing it,
            # which then read as a self-inheritance cycle.
            matches = [
                key
                for key in self._definition_features
                if key == name or key.endswith("::" + name)
            ]
        else:
            matches = [
                key for key in self._definition_features if key.endswith("::" + simple)
            ]
        if len(matches) == 1:
            return matches[0]
        # issue #131: `A::Box` where `package <A> Alpha` declares the short
        # name.  Retry the qualified key against the namespace the short name
        # stands for before falling through to the simple-name search below.
        if len(matches) == 0 and "::" in name:
            resolved = self._resolve_namespace_alias(name)
            if resolved is not None:
                return resolved
        # issue #85: a definition can be referenced by its declared short name
        # (`view def <bv> BaseView`).  The symbol table registers that alias in
        # the scope that declares it, which is usually a child scope such as a
        # package, while the definition index only carries the declared name.
        # Resolve the alias anywhere in the tree, then retry with the element's
        # own name.
        if len(matches) == 0 and "::" not in name:
            declared_names = set()
            stack, seen = [self], set()
            while stack:
                table = stack.pop()
                if id(table) in seen:
                    continue
                seen.add(id(table))
                aliased = table._definition_short_names.get(simple)
                if aliased is not None:
                    declared = getattr(aliased, "name", None)
                    if isinstance(declared, str) and declared:
                        declared_names.add(declared)
                element = table._symbols.get(simple)
                declared = getattr(element, "name", None)
                if (
                    isinstance(declared, str)
                    and declared
                    and declared != simple
                    and getattr(element, "is_definition", False)
                ):
                    declared_names.add(declared)
                stack.extend(table._children.values())
            if len(declared_names) == 1:
                declared = declared_names.pop()
                if declared in self._definition_features:
                    return declared
                matches = [
                    key
                    for key in self._definition_features
                    if key.endswith("::" + declared)
                ]
                if len(matches) == 1:
                    return matches[0]
        return None

    def _resolve_namespace_alias(self, name: str) -> Optional[str]:
        """Return the index key a namespace-short-name reference names.

        ``package <A> Alpha { part def Box; }`` indexes ``Alpha::Box``; a
        written ``A::Box`` is retried here as ``Alpha::Box`` (issue #131).
        Only an unambiguous alias resolves: if two packages declare the same
        short name the reference stays unresolved rather than picking one.
        """
        prefix, _, rest = name.partition("::")
        if not prefix or not rest:
            return None
        targets: list[str] = []
        stack, seen = [self], set()
        while stack:
            table = stack.pop()
            if id(table) in seen:
                continue
            seen.add(id(table))
            for qualified in table._namespace_short_names.get(prefix, ()):
                if qualified not in targets:
                    targets.append(qualified)
            stack.extend(table._children.values())
        if len(targets) != 1:
            return None
        candidate = targets[0] + "::" + rest
        if candidate in self._definition_features:
            return candidate
        matches = [
            key for key in self._definition_features if key.endswith("::" + candidate)
        ]
        return matches[0] if len(matches) == 1 else None

    def definition_info(self, name: Any) -> Optional[dict[str, Any]]:
        """Return the inheritance-index entry for a definition reference.

        The reference may be a qualified path, a simple name or a declared
        short name (``view def <bv> BaseView`` written as ``:> bv``).
        Resolution goes through :meth:`resolve_definition_key`, so the
        issue-#85 short-name alias works here too.  Issue #104: the
        inheritance walks used to index this dict with the written text
        directly, so every supertype spelled as a short-name alias was
        silently dropped and its members became unreachable.
        """
        if not name:
            return None
        root: SymbolTable = self._root()
        for table in (self, root):
            key = table.resolve_definition_key(str(name))
            if key is not None:
                info = table._definition_features.get(key)
                if info is not None:
                    return info
        return None

    def build_from_model(self, model: Any, lib_roots: list[Path] | None = None) -> None:
        """Walk the model tree and populate the symbol table."""
        self._walk_element(model, self)
        self._resolve_imports(self, lib_roots)
        self._propagate_public_imports(self)

    # -- internals -----------------------------------------------------------

    def _walk_element(self, element: Any, table: SymbolTable) -> None:
        if element is None:
            return

        name = getattr(element, "name", None)
        # Skip Model's UUID name (not a real SysML symbol)
        if name is not None and type(element).__name__ != "Model":
            table.register(name, element)
            # issue #34 step 5: a declared SHORT name is a name too.  The
            # library's unit members are `attribute <kg> kilogram : …`, and a
            # star-import of that namespace has to carry `kg`; the scraped
            # index used to be the only place that knew it.
            for short in LibrarySymbolIndex._grammar_short_names(element):
                if short and short != name:
                    table.register(short, element)
                    if getattr(element, "is_definition", False):
                        # issue #104: keep the alias out of reach of member
                        # usages that share the same simple name
                        table._definition_short_names.setdefault(short, element)

        # Track definitions and their features/supertypes for inheritance resolution
        elem_type = type(element).__name__
        if getattr(element, "is_definition", False) and name is not None:
            self._index_definition(element, name, table)

        # Create a child scope for anything that owns members — packages,
        # definitions, and usages with a body (owns_namespace).  Skip Model
        # (it's just a root container, not a SysML namespace)
        child_table = table
        is_container = owns_namespace(element)
        if is_container and name is not None and elem_type != "Model":
            child_table = table._children.setdefault(name, SymbolTable())
            child_table._parent = table
            if child_table.scope_name is None:
                child_table.scope_name = name
            # issue #37: remember where this element's members live, so a
            # qualified-name descent can follow the ELEMENT into the table
            # that holds it even when the name reached us through an import
            table._register_element_scope(element, child_table)
            # issue #131: remember the namespace a declared short name stands
            # for, so `A::Box` can be retried as `Alpha::Box`.
            if getattr(element, "is_definition", False) or elem_type in (
                "Package",
                "LibraryPackage",
            ):
                qualified = child_table.qualified_prefix()
                for short in LibrarySymbolIndex._grammar_short_names(element):
                    if short and short != name:
                        bucket = table._namespace_short_names.setdefault(short, [])
                        if qualified and qualified not in bucket:
                            bucket.append(qualified)
        # Issue #218: an UNNAMED container (an anonymous `connection {}`)
        # owns members but has no name to key a child scope with, so they
        # keep registering in the enclosing namespace (all lookups see them
        # where they always lived).  Only the DUPLICATE judgment is scoped:
        # each direct member is stamped with its owning container here so
        # `register` can tell two same-named ends of different anonymous
        # containers apart from a repeated name inside one container.
        elif is_container and name is None and elem_type != "Model":
            container_id = id(element)
            containers = table._anon_member_containers
            for child in getattr(element, "children", []):
                containers[id(child)] = container_id

        # Issue #213(a): `subject device : Device` is a feature of the
        # enclosing requirement/use case, but the API keeps it as a
        # (name, type) pair, not a child element, so the walk above never
        # registers it.  Register a typed stand-in in the owner's scope so a
        # nested `satisfy r by device.sensor` can descend into `Device`.
        # Issue #273: an AnalysisCase's `subject` pair lives only in the
        # grammar (the loader never surfaces CaseBody members as elements,
        # issue #253), and a body-less usage `analysis Test` owns no
        # namespace, so the stand-in used to land in the ENCLOSING package
        # scope — where `register`'s first-wins rule kept only the first
        # case's binding.  Two sibling cases that both declare a same-named
        # subject (`subject d`) would then bind every later case's
        # expressions to whichever case the walk visited first.  Key the
        # stand-in to the case's own child scope instead.
        grammar_table = child_table
        if (
            grammar_table is table
            and elem_type == "AnalysisCase"
            and name is not None
            and getattr(element, "subject", None)
        ):
            grammar_table = table._children.setdefault(name, SymbolTable())
            grammar_table._parent = table
            if grammar_table.scope_name is None:
                grammar_table.scope_name = name
            table._register_element_scope(element, grammar_table)
        self._register_subject_members(element, grammar_table)

        # Collect imports from package grammar body
        if elem_type == "Package":
            self._collect_imports(element, child_table)

        # Walk children
        for child in getattr(element, "children", []):
            self._walk_element(child, child_table)

    def _register_subject_members(self, element: Any, table: SymbolTable) -> None:
        """Register ``subject`` declarations as symbols (issue #213(a)).

        The API stores a subject as ``(name, type_name)``; without a symbol
        the requirement's own scope cannot resolve ``device.sensor`` in a
        nested ``satisfy ... by`` clause or in a subject expression.
        """
        subjects = getattr(element, "subject", None)
        if not subjects:
            return
        if (
            isinstance(subjects, tuple)
            and len(subjects) == 2
            and isinstance(subjects[0], str)
        ):
            entries: list[Any] = [subjects]
        elif isinstance(subjects, (list, tuple)):
            entries = list(subjects)
        else:
            return
        for entry in entries:
            if not isinstance(entry, (tuple, list)) or not entry:
                continue
            name = entry[0]
            type_name = entry[1] if len(entry) > 1 else None
            if not isinstance(name, str) or not name:
                continue
            if name in table._symbols:
                continue
            if not isinstance(type_name, str) or not type_name:
                continue
            table.register(name, _SubjectFeature(name, type_name, element))

    def _collect_imports(self, package: Any, table: SymbolTable) -> None:
        """Collect Import objects from a package's grammar body."""
        grammar = getattr(package, "grammar", None)
        if grammar is None:
            return
        body = getattr(grammar, "body", None)
        if body is None:
            return
        for child in getattr(body, "children", []):
            child_type = type(child).__name__
            if child_type == "Import":
                table._imports.append(child)

    def _resolve_imports(
        self, table: SymbolTable, lib_roots: list[Path] | None = None
    ) -> None:
        """Resolve all imports for this scope and its children."""
        for imp in table._imports:
            self._resolve_single_import(imp, table, lib_roots)

        # Recurse into children
        for child_table in table._children.values():
            self._resolve_imports(child_table, lib_roots)

    def _propagate_public_imports(self, table: SymbolTable) -> None:
        """Propagate public and protected imports through the namespace hierarchy.

        - public imports: visible to children AND siblings (re-exported)
        - protected imports: visible to children only
        - private imports: not visible outside the importing namespace
        """
        # Issue #63: a public import re-exports names through the importing
        # namespace.  Sibling scopes reach them only via an explicit import of
        # that namespace, so the copy follows declared import edges instead of
        # broadcasting every public symbol to every sibling.
        self._propagate_reexports(table)

        # Then, propagate public and protected imports from parent to children
        for child_name, child_table in table._children.items():
            for sym_name, element in table._imported_symbols.items():
                visibility = table._import_visibility.get(sym_name, "private")

                if visibility == "public":
                    # Public: visible to children and re-exported
                    if sym_name not in child_table._imported_symbols:
                        child_table._imported_symbols[sym_name] = element
                        child_table._import_visibility[sym_name] = "public"
                elif visibility == "protected":
                    # Protected: visible to children but not re-exported
                    if sym_name not in child_table._imported_symbols:
                        child_table._imported_symbols[sym_name] = element
                        child_table._import_visibility[sym_name] = "protected"

            # Recurse into children
            self._propagate_public_imports(child_table)

    def _propagate_reexports(self, table: SymbolTable) -> None:
        """Copy public re-exports along explicit namespace-import edges.

        Issue #63: a ``public import`` makes the imported names part of the
        importing namespace, so scopes reach them by importing that namespace
        (``private import FacadeX::*;``).  Without an import edge the bare
        name stays unresolved even though a sibling re-exports it.

        Repeated until stable: consumer imports can be resolved before the
        facade's own import, so a single pass would miss the re-export.
        """
        changed = True
        while changed:
            changed = False
            for tbl in self._iter_tables(table):
                for imp in getattr(tbl, "_imports", []):
                    children = getattr(imp, "children", None)
                    if not children:
                        continue
                    import_child = children[0]
                    if type(import_child).__name__ != "NamespaceImport":
                        continue
                    ns = getattr(import_child, "namespace", None)
                    qn = getattr(ns, "namespaces", None) if ns is not None else None
                    names = getattr(qn, "names", None) if qn is not None else None
                    if not names:
                        continue
                    target = self._find_namespace_table("::".join(names), tbl)
                    if target is None or target is tbl:
                        continue
                    visibility = self._extract_import_visibility(imp)
                    for sym_name, element in list(target._imported_symbols.items()):
                        if (
                            target._import_visibility.get(sym_name, "private")
                            != "public"
                        ):
                            continue
                        existing = tbl._imported_symbols.get(sym_name)
                        if existing is element:
                            continue
                        if existing is not None:
                            continue
                        tbl._imported_symbols[sym_name] = element
                        tbl._import_visibility[sym_name] = visibility
                        changed = True

    def _iter_tables(self, table: SymbolTable):
        """Yield *table* and every descendant scope."""
        yield table
        for child in table._children.values():
            yield from self._iter_tables(child)

    def _resolve_single_import(
        self, imp: Any, table: SymbolTable, lib_roots: list[Path] | None = None
    ) -> None:
        """Resolve a single Import object into the symbol table."""
        if not imp.children:
            return

        # Extract visibility from the import prefix
        visibility = self._extract_import_visibility(imp)

        import_child = imp.children[0]
        child_type = type(import_child).__name__

        if child_type == "MembershipImport":
            self._resolve_membership_import(import_child, table, visibility, lib_roots)
        elif child_type == "NamespaceImport":
            self._resolve_namespace_import(import_child, table, visibility, lib_roots)

    def _extract_import_visibility(self, imp: Any) -> str:
        """Extract visibility keyword from an Import object.

        Returns 'private', 'public', 'protected', or 'private' (default).
        """
        if not imp.children:
            return "private"

        # The prefix is on the child (MembershipImport or NamespaceImport)
        import_child = imp.children[0]
        prefix = getattr(import_child, "prefix", None)
        if prefix is None:
            return "private"

        vis = getattr(prefix, "visibility", None)
        if vis is None:
            return "private"

        keyword = getattr(vis, "keyword", "")
        if keyword == "public ":
            return "public"
        elif keyword == "protected ":
            return "protected"
        else:
            return "private"

    def _resolve_membership_import(
        self,
        mem_import: Any,
        table: SymbolTable,
        visibility: str,
        lib_roots: list[Path] | None = None,
    ) -> None:
        """Resolve a MembershipImport (import specific element)."""
        imported_mem = getattr(mem_import, "membership", None)
        if imported_mem is None:
            return

        qn = getattr(imported_mem, "name", None)
        if qn is None:
            return

        names = getattr(qn, "names", [])
        if not names:
            return

        # Issue #214: ``import Lib::**`` is a *recursive membership* import
        # (KerML 7.3.4.3): it imports the named element plus every owned
        # member of that element, recursively.  The visitor records the flag
        # on ImportedMembership, and ignoring it left every member of the
        # import root (``Lib::MainRule``) and of the packages nested in it
        # (``Lib::Inner::NestedRule``) unimported, so both reported
        # UNDEFINED_SYMBOL.  A plain ``import Lib::X`` still imports one
        # membership only.
        is_recursive = bool(getattr(imported_mem, "isRecursive", False))

        ref_str = "::".join(names)
        simple_name = names[-1]
        element = self._resolve_qualified_name(ref_str, table)
        if element is not None:
            # Use the simple name (last part) as the imported name
            table._imported_symbols[simple_name] = element
            table._import_visibility[simple_name] = visibility
            if is_recursive:
                self._import_membership_tree(ref_str, table, visibility)
            return

        if is_recursive:
            # Library namespaces reach here with no model element: take the
            # library table (same source ``_resolve_namespace_import`` uses)
            # and import its members plus every nested namespace's members.
            lib_table = LibrarySymbolIndex.library_namespace_table(ref_str, lib_roots)
            if lib_table is not None:
                table._imported_symbols[simple_name] = ref_str
                table._import_visibility[simple_name] = visibility
                for sym_name, sym_element in lib_table._symbols.items():
                    if sym_name not in table._imported_symbols:
                        table._imported_symbols[sym_name] = sym_element
                        table._import_visibility[sym_name] = visibility
                self._recursive_import(lib_table, table, visibility)
                return

            # Scraped-index fallback: every symbol below the import root, at
            # any depth, keyed by the next name segment (the element that owns
            # it), which is how a bare reference to a nested member resolves.
            prefix = ref_str + "::"
            lib_symbols = LibrarySymbolIndex.get_symbols(lib_roots)
            if ref_str in lib_symbols or any(
                sym.startswith(prefix) for sym in lib_symbols
            ):
                table._imported_symbols[simple_name] = ref_str
                table._import_visibility[simple_name] = visibility
                for sym in lib_symbols:
                    if not sym.startswith(prefix):
                        continue
                    remainder = sym[len(prefix) :]
                    next_name = remainder.split("::")[0]
                    if next_name not in table._imported_symbols:
                        table._imported_symbols[next_name] = sym
                        table._import_visibility[next_name] = visibility
                return

        # Fall back to LibrarySymbolIndex for library symbols
        if ref_str in LibrarySymbolIndex.get_symbols(lib_roots):
            table._imported_symbols[simple_name] = ref_str
            table._import_visibility[simple_name] = visibility

    def _import_membership_tree(
        self, ref_str: str, table: SymbolTable, visibility: str
    ) -> None:
        """Import every owned member below a recursive membership target.

        Issue #214: ``private import Lib::**`` makes the members of ``Lib``
        (``MainRule``) and of the packages nested inside it
        (``Inner::NestedRule``) visible by simple name.  The import root's own
        name is already registered by the caller, so it is skipped here.
        """
        target = self._find_namespace_table(ref_str, table)
        if target is None:
            return
        for sym_name, element in target._symbols.items():
            if sym_name not in table._imported_symbols:
                table._imported_symbols[sym_name] = element
                table._import_visibility[sym_name] = visibility
        # Members the target re-exports publicly are members of the target as
        # seen from outside (KerML 7.3.4.2), so a recursive import carries
        # them too; private imports of the target stay private.
        for sym_name, element in target._imported_symbols.items():
            vis = target._import_visibility.get(sym_name, "private")
            if vis == "public" and sym_name not in table._imported_symbols:
                table._imported_symbols[sym_name] = element
                table._import_visibility[sym_name] = visibility
        self._recursive_import(target, table, visibility)

    def _resolve_namespace_import(
        self,
        ns_import: Any,
        table: SymbolTable,
        visibility: str,
        lib_roots: list[Path] | None = None,
    ) -> None:
        """Resolve a NamespaceImport (import all from namespace)."""
        imported_ns = getattr(ns_import, "namespace", None)
        if imported_ns is None:
            return

        qn = getattr(imported_ns, "namespaces", None)
        if qn is None:
            return

        names = getattr(qn, "names", [])
        if not names:
            return

        is_recursive = getattr(imported_ns, "isRecursive", False)

        # Find the target namespace table
        ref_str = "::".join(names)
        target_table = self._find_namespace_table(ref_str, table)
        if target_table is not None:
            for sym_name, element in target_table._symbols.items():
                table._imported_symbols[sym_name] = element
                table._import_visibility[sym_name] = visibility

            for sym_name, element in target_table._imported_symbols.items():
                vis = target_table._import_visibility.get(sym_name, "private")
                if vis == "public" and sym_name not in table._imported_symbols:
                    table._imported_symbols[sym_name] = element
                    table._import_visibility[sym_name] = visibility

            # If recursive, also import from all child namespaces
            if is_recursive:
                self._recursive_import(target_table, table, visibility)
        else:
            # Issue #34 step 5: resolve the import against the REAL library
            # model when one defines the namespace — the loaded table carries
            # the facade's re-exports, nested members and SHORT names, which
            # the scraped index cannot see.  `.kerml`-only namespaces keep the
            # scraped path (no semantic model loading for KerML yet, step 7).
            lib_table = LibrarySymbolIndex.library_namespace_table(ref_str, lib_roots)
            if lib_table is not None:
                for sym_name, element in lib_table._symbols.items():
                    table._imported_symbols[sym_name] = element
                    table._import_visibility[sym_name] = visibility
                # members the library namespace re-exports publicly
                for sym_name, element in lib_table._imported_symbols.items():
                    vis = lib_table._import_visibility.get(sym_name, "private")
                    if vis == "public" and sym_name not in table._imported_symbols:
                        table._imported_symbols[sym_name] = element
                        table._import_visibility[sym_name] = visibility
                if is_recursive:
                    self._recursive_import(lib_table, table, visibility)
                return

            # Fall back to LibrarySymbolIndex for library namespaces
            prefix = ref_str + "::"
            lib_symbols = LibrarySymbolIndex.get_symbols(lib_roots)
            for sym in lib_symbols:
                if sym.startswith(prefix):
                    simple_name = sym[len(prefix) :]
                    # Only import direct children (no nested :: in the remainder)
                    if "::" not in simple_name:
                        table._imported_symbols[simple_name] = sym
                        table._import_visibility[simple_name] = visibility
                    elif is_recursive:
                        # For recursive imports, also import deeply nested symbols
                        # Use the next-level name as the imported name
                        next_name = simple_name.split("::")[0]
                        if next_name not in table._imported_symbols:
                            table._imported_symbols[next_name] = sym
                            table._import_visibility[next_name] = visibility

    def _recursive_import(
        self, source_table: SymbolTable, dest_table: SymbolTable, visibility: str
    ) -> None:
        """Recursively import symbols from all child namespaces."""
        for child_name, child_table in source_table._children.items():
            for sym_name, element in child_table._symbols.items():
                if sym_name not in dest_table._imported_symbols:
                    dest_table._imported_symbols[sym_name] = element
                    dest_table._import_visibility[sym_name] = visibility
            for sym_name, element in child_table._imported_symbols.items():
                vis = child_table._import_visibility.get(sym_name, "private")
                if vis == "public" and sym_name not in dest_table._imported_symbols:
                    dest_table._imported_symbols[sym_name] = element
                    dest_table._import_visibility[sym_name] = visibility
            self._recursive_import(child_table, dest_table, visibility)

    def _resolve_qualified_name(
        self, ref_str: str, table: SymbolTable
    ) -> Optional[Any]:
        """Resolve a qualified name reference from the given scope."""
        # Direct lookup
        if "::" not in ref_str:
            return table.lookup(ref_str)

        parts = ref_str.split("::")
        lookup_table = table
        last_found = None
        all_found = True
        for i, part in enumerate(parts):
            found = lookup_table.lookup(part)
            if found is None:
                all_found = False
                break
            if part in lookup_table._imported_symbols:
                vis = lookup_table._import_visibility.get(part, "private")
                if vis != "public":
                    all_found = False
                    break
            last_found = found
            child_scope = lookup_table._scope_for_member(part, found)
            if child_scope is not None:
                lookup_table = child_scope
            elif i < len(parts) - 1:
                all_found = False
                break

        if all_found:
            return last_found

        # Fall back to simple name lookup
        return table.lookup(parts[-1])

    def _find_namespace_table(
        self, ref_str: str, from_table: SymbolTable
    ) -> Optional[SymbolTable]:
        """Find the symbol table for a namespace path."""
        if "::" not in ref_str:
            # A simple name can reach this scope as a direct child, as a
            # member of an ancestor, or (issue #50) as a wildcard-imported
            # namespace whose name is only visible here while its members
            # live in the declaring scope's table.  ``_scope_for_member``
            # covers all three; ``_children`` alone missed the third and
            # made ``private import CatalogX::*`` followed by
            # ``private import OptionsX::*`` fail to resolve.
            return from_table._scope_for_member(ref_str, from_table.lookup(ref_str))

        parts = ref_str.split("::")
        lookup_table = from_table
        for part in parts:
            child = lookup_table._scope_for_member(part, lookup_table.lookup(part))
            if child is not None:
                lookup_table = child
            else:
                return None
        return lookup_table

    def _find_symbol_owner(self, name: str) -> Optional[SymbolTable]:
        """Find the symbol table that directly contains *name* as a symbol."""
        if name in self._symbols:
            return self
        if name in self._imported_symbols:
            return self
        if self._parent is not None:
            return self._parent._find_symbol_owner(name)
        return None

    def _index_definition(self, element: Any, name: str, table: SymbolTable) -> None:
        """Index a definition's features and supertypes for inheritance resolution."""
        grammar = getattr(element, "grammar", None)
        if grammar is None:
            return

        # Extract supertype names from grammar
        supertypes = self._extract_supertypes(grammar)

        # Issue #135: a `metadata def` implicitly specializes
        # ``SysML::MetadataItem`` (SysML 2.0, 7.27.2).  Without that link the
        # definition has no lineage to ``KerML::Metaobject``, so the
        # inherited ``annotatedElement : Element[1..*]`` is invisible and
        # ``annotatedElement.owner`` stops after the first access step.
        if self._is_metadata_definition(grammar) and not any(
            str(s).split("::")[-1] == "MetadataItem" for s in supertypes
        ):
            supertypes.append("SysML::MetadataItem")

        # Issue #156: a `part def` with no explicit base implicitly
        # specializes ``Parts::Part`` (SysML 2.0, Table 31).  Without that
        # link inherited members such as ``subparts`` and ``ownedPorts``
        # are invisible to redefinition lookup, and ``:>> subparts``
        # fires a spurious IMPLICIT_LIBRARY_IMPORT.  Same gap as issue
        # #135 closed for metadata definitions.
        #
        # Issues #203 and #205 extend the same Table 31 rule to the other
        # definition kinds whose implied base carries library features the
        # model relies on: ``Items::Item`` (``subitems``), ``Occurrences::
        # Occurrence`` (``suboccurrences``, ``startShot``, ``endShot``) and
        # ``Connections::Connection`` (``participant``).  Every one of those
        # features lives on a library supertype, so the implied base alone is
        # only half the fix: the supertype walk also has to cross library
        # types (``_library_features``).
        kind = type(grammar).__name__
        implied_base = _IMPLIED_LIBRARY_BASE.get(kind)
        if implied_base and not any(
            str(s).split("::")[-1] == implied_base.split("::")[-1] for s in supertypes
        ):
            supertypes.append(implied_base)

        # Extract feature names defined directly in this definition
        features = self._extract_features(grammar)

        info = {
            "element": element,
            "features": features,
            "supertypes": supertypes,
            "scope": table,
        }
        prefix = table.qualified_prefix()
        qualified = f"{prefix}::{name}" if prefix else name
        if qualified != name:
            self._definition_features[qualified] = info
        # A simple name is registered once.  Re-binding it on a duplicate
        # (``Base::A`` vs ``Derived::A``) made the cycle check walk the
        # second definition's supertypes under the first one's name and
        # report a false ``A -> A`` cycle (issue #47).
        self._definition_features.setdefault(name, info)

    def _extract_supertypes(self, grammar: Any) -> list[str]:
        """Extract supertype names from a definition's grammar."""
        supertypes = []

        # Navigate to subclassificationpart.  Most definition kinds carry a
        # ``Definition`` child under ``grammar.definition``; occurrence
        # definitions such as ``ViewDefinition`` keep the declaration on the
        # grammar object itself (issue #53).
        declaration = self._definition_declaration(grammar)
        if declaration is None:
            return supertypes

        scp = getattr(declaration, "subclassificationpart", None)
        if scp is None:
            return supertypes

        for child in getattr(scp, "children", []):
            name_obj = getattr(child, "name", None)
            if name_obj is not None:
                names = getattr(name_obj, "names", [])
                if names:
                    # Keep the full path: two packages may both declare
                    # ``A``, and a simple name cannot tell them apart.
                    supertypes.append("::".join(str(n) for n in names))

        return supertypes

    @staticmethod
    def _is_metadata_definition(grammar: Any) -> bool:
        """True when *grammar* is a ``metadata def`` declaration.

        Issue #135: metadata definitions are the one definition kind whose
        supertype comes from the language, not the model text, so the
        loader needs to recognise the grammar node by its kind name.
        """
        return type(grammar).__name__ == "MetadataDefinition"

    def _definition_declaration(self, grammar: Any) -> Any:
        """Return the declaration node of a definition grammar.

        Most definition kinds nest it as ``grammar.definition.declaration``;
        occurrence definitions such as ``ViewDefinition`` carry
        ``grammar.declaration`` directly, so the definition-level walk missed
        their features and supertypes (issue #53).
        """
        definition = getattr(grammar, "definition", None)
        if definition is not None:
            declaration = getattr(definition, "declaration", None)
            if declaration is not None:
                return declaration
        return getattr(grammar, "declaration", None)

    def _definition_body(self, grammar: Any) -> Any:
        """Return the body node of a definition grammar.

        Mirrors :meth:`_definition_declaration`: ``grammar.definition.body``
        for most definitions, ``grammar.body`` for occurrence definitions
        such as ``ViewDefinition`` (issue #53).
        """
        definition = getattr(grammar, "definition", None)
        if definition is not None:
            body = getattr(definition, "body", None)
            if body is not None:
                return body
        return getattr(grammar, "body", None)

    def _extract_features(self, grammar: Any) -> set[str]:
        """Extract feature names defined directly in a definition's grammar.

        Walks each body member through its wrapper chain
        (DefinitionBodyItem → *Member → *UsageElement → Usage) rather than a
        fixed three-level descent: the level count differs per member kind
        and a member one level deeper than expected was silently invisible
        to the inheritance/context resolvers (``connection connectors :
        Connector;`` never entered ``Composite``'s feature set).
        """
        features = set()

        body = self._definition_body(grammar)
        members = getattr(body, "children", None) if body is not None else None
        if members is None:
            # RequirementBody, CaseBody and InterfaceBody store their members in
            # ``items`` (each item a wrapper carrying the member in ``child``),
            # not ``children``; without this those definitions always looked
            # empty and redefinitions of their members misfired (#146).
            members = getattr(body, "items", None)
        if members is None:
            return features
        if not isinstance(members, (list, tuple)):
            # Some body nodes carry a single part as ``children`` rather than
            # a list of them (``StateDefBody.children`` is one
            # ``StateBodyPart``), so normalize before iterating.
            members = [members]

        for body_item in members:
            features.update(self._member_feature_names(body_item))

        return features

    _FEATURE_UNWRAP_MAX_DEPTH = 6

    def _member_feature_names(self, node: Any, depth: int = 0) -> set[str]:
        """Collect declared feature names under one body member."""
        names: set[str] = set()
        if node is None or depth > self._FEATURE_UNWRAP_MAX_DEPTH:
            return names

        nodes = node if isinstance(node, (list, tuple)) else [node]
        for item in nodes:
            if item is None:
                continue
            if self._is_usage_shaped(item):
                name = self._get_feature_name(item)
                if name:
                    names.add(name)
                # A usage's own body members are features of its type, not of
                # the enclosing definition — never descend into them.
                continue
            children = getattr(item, "children", None)
            if children is not None:
                names.update(self._member_feature_names(children, depth + 1))
            # ReferenceUsage carries its payload as ``child``, not ``children``
            child = getattr(item, "child", None)
            if child is not None:
                names.update(self._member_feature_names(child, depth + 1))
        return names

    @staticmethod
    def _is_usage_shaped(item: Any) -> bool:
        """True when *item* is a usage (has ``usage`` or ``declaration``)."""
        return (
            getattr(item, "usage", None) is not None
            or getattr(item, "declaration", None) is not None
        )

    def _get_feature_name(self, usage: Any) -> Optional[str]:
        """Extract the declared name from a Usage object or wrapper."""
        try:
            # A wrapper may nest its declaration arbitrarily deep (a performed
            # action reaches its FeatureDeclaration through
            # PerformedActionUsageDeclaration → UsageDeclaration, issue #60),
            # so ask the tolerant walker first and keep the shapes below as the
            # fallback for nodes that carry no declared name at all.
            tolerant = _declared_feature_name(usage)
            if tolerant:
                return tolerant

            # Case 1: Direct Usage subclass (e.g. AttributeUsage, PartUsage)
            # These have a 'usage' attribute
            usage_attr = getattr(usage, "usage", None)
            if usage_attr is not None:
                decl = getattr(usage_attr, "declaration", None)
                if decl is None:
                    return getattr(usage, "name", None)
                inner_decl = getattr(decl, "declaration", None)
                if inner_decl is None:
                    return None
                ident = getattr(inner_decl, "identification", None)
                if ident is None:
                    return None
                return getattr(ident, "declaredName", None)

            # Case 2: Usage-shaped element carrying its own declaration
            # (ConnectionUsage, InterfaceUsage, AllocationUsage, …) — no
            # ``usage`` attribute and no ``children``, so the old branches
            # returned None and the member never entered the type's feature
            # set.
            decl = getattr(usage, "declaration", None)
            if decl is not None:
                inner_decl = getattr(decl, "declaration", None)
                if inner_decl is None:
                    return getattr(usage, "name", None)
                ident = getattr(inner_decl, "identification", None)
                if ident is None:
                    return getattr(usage, "name", None)
                return getattr(ident, "declaredName", None)

            # Case 3: Wrapper with children containing Usage
            children = getattr(usage, "children", None)
            if children is not None:
                return self._get_feature_name(children)

            return getattr(usage, "name", None)
        except AttributeError:
            return None

    def resolve_inherited_feature(
        self, feature_name: str, defining_type: str, visited: Optional[set] = None
    ) -> Optional[Any]:
        """Resolve a feature name by walking the supertype chain of *defining_type*.

        Returns the element that defines the feature, or None if not found.
        """
        if visited is None:
            visited = set()

        defining_type = self.resolve_definition_key(defining_type) or defining_type
        if defining_type in visited:
            return None
        visited.add(defining_type)

        if defining_type not in self._definition_features:
            return None

        def_info = self._definition_features[defining_type]

        # Check if feature is directly defined in this type
        if feature_name in def_info["features"]:
            return def_info["element"]

        # Recursively check supertypes
        for supertype in def_info["supertypes"]:
            result = self.resolve_inherited_feature(feature_name, supertype, visited)
            if result is not None:
                return result

        return None

    def find_defining_type_for_feature(
        self, feature_name: str, context_type: str, _visited: Optional[set] = None
    ) -> Optional[str]:
        """Find which type in the inheritance chain defines *feature_name*.

        Returns the type name that defines the feature, or None.

        Specialization is walked with a visited set: a model whose definitions
        specialize each other in a cycle (``part def A :> C; part def C :> A;``, which
        the OMG corpus contains and expects to load) made this recurse until the
        interpreter raised ``RecursionError`` — a crash, where the honest answer is
        that no defining type was found along the cycle.
        """
        visited = set() if _visited is None else _visited
        context_type = self.resolve_definition_key(context_type) or context_type
        if context_type in visited:
            return None
        visited.add(context_type)

        if context_type not in self._definition_features:
            # The supertype chain leaves the loaded model as soon as a
            # definition specializes a standard-library type
            # (``Connections::Connection``, ``Items::Item``, ``Links::Link``).
            # Library types never enter ``_definition_features``, so the walk
            # used to stop at the library boundary and report inherited
            # features (``subitems``, ``participant``, ``startShot``) as
            # undefined (issues #203, #205).  Ask the shared library lineage
            # before giving up.
            if feature_name in _library_features(context_type):
                return context_type
            return None

        def_info = self._definition_features[context_type]

        if feature_name in def_info["features"]:
            return context_type

        for supertype in def_info["supertypes"]:
            result = self.find_defining_type_for_feature(
                feature_name, supertype, visited
            )
            if result is not None:
                return result

        return None


# ---------------------------------------------------------------------------
# Reference Collector
# ---------------------------------------------------------------------------

_GRAMMAR_WRAPPER_SUFFIXES = ("Member", "Element", "Body", "BodyItem")


def _grammar_end_features(node: Any, seen: Optional[set[int]] = None) -> list[Any]:
    """Every ``EndFeatureUsage`` in a parsed body that did not become a child.

    A plain ``end x :>> y;`` stays an ``EndFeatureUsage`` in the grammar — only
    ``end occurrence`` and interface ends load as model children — so the
    collector never saw its declaration (issue #107).  Walk the structural
    wrappers (``DefinitionBody`` → ``DefinitionBodyItem`` →
    ``NonOccurrenceUsageMember`` → ``NonOccurrenceUsageElement``) and stop at
    any node that is a usage/definition in its own right: those load as child
    elements and are collected when the walk reaches them, and descending
    into them here would attribute a nested body's ends to the wrong element.
    """

    ends: list[Any] = []
    if seen is None:
        seen = set()
    if isinstance(node, (list, tuple)):
        for item in node:
            ends.extend(_grammar_end_features(item, seen))
        return ends
    if node is None or isinstance(node, (str, bytes, int, float, bool)):
        return ends

    if id(node) in seen:
        return ends
    seen.add(id(node))

    class_name = type(node).__name__
    if class_name == "EndFeatureUsage":
        ends.append(node)
        return ends
    if not class_name.endswith(_GRAMMAR_WRAPPER_SUFFIXES):
        return ends

    for value in vars(node).values():
        ends.extend(_grammar_end_features(value, seen))
    return ends


class ReferenceCollector:
    """Collect all qualified-name references from a model's grammar tree.

    Returns list of ``(qualified_name_str, element, scope_path, kind)`` tuples
    where ``scope_path`` is the list of scope names from root to the element
    and ``kind`` is the reference relationship: ``"typing"``, ``"subsetting"``,
    ``"redefinition"``, or ``"subclassification"``.  The kind lets the
    feature-chain check (v0.60.0) tell genuine feature chains (subsetting /
    redefinition) apart from *type* references (typings / subclassification),
    which are namespace paths and must not be chain-checked.
    """

    def collect(self, model: Any) -> list[tuple[str, Any, list[str], str]]:
        results: list[tuple[str, Any, list[str], str]] = []
        self._walk(model, results, [])
        return results

    def _walk(
        self,
        element: Any,
        results: list[tuple[str, Any, list[str], str]],
        scope_path: list[str],
    ) -> None:
        if element is None:
            return

        # Compute child scope path
        name = getattr(element, "name", None)
        elem_type = type(element).__name__
        is_container = owns_namespace(element)
        child_scope = scope_path
        if is_container and name is not None and elem_type != "Model":
            child_scope = scope_path + [name]

        grammar = getattr(element, "grammar", None)
        if grammar is not None:
            # The element's own grammar carries its body as well as its
            # declaration, and a body member is a member of THIS element's
            # namespace when it owns one (owns_namespace) — resolve from
            # there.  Parent-visible names still resolve: SymbolTable.lookup
            # walks up the parent chain.
            self._extract_from_grammar(grammar, element, results, child_scope)

        for child in getattr(element, "children", []):
            self._walk(child, results, child_scope)

    def _extract_from_grammar(
        self,
        grammar: Any,
        element: Any,
        results: list[tuple[str, Any, list[str], str]],
        scope_path: list[str],
    ) -> None:
        # Issue #128: the drill below (``usage.declaration.declaration.
        # specialization``) describes an attribute or a part, but not every
        # usage kind.  An ActionUsage nests its typing one wrapper deeper, so
        # `action b : Nope;` contributed no reference at all and an undefined
        # type in a typing position was accepted silently, while the same
        # name in a part or item typing position was reported.  When the
        # fixed drill finds nothing, recover the written type with the same
        # generic walk that recovers these kinds' declared type.
        start = len(results)
        self._extract_from_grammar_decl(grammar, element, results, scope_path)

        # Issue #360: `p references q` states its subsetting through an
        # OwnedReferenceSubsetting, which the fixed drill above never visits
        # (it reads only ``specialization.specializations``), so an unknown
        # target was accepted silently while the `:> q` spelling reported it.
        # The loader records those targets verbatim in ``_referenced_refs``.
        for ref in getattr(element, "_referenced_refs", None) or ():
            if ref and all(ref != prior[0] for prior in results[start:]):
                results.append((ref, element, scope_path, "subsetting"))

        if len(results) != start:
            return
        usage = getattr(grammar, "usage", None)
        if usage is None:
            usage = grammar
        typed = _typing_name_of(usage) or _typing_name_of(
            getattr(grammar, "declaration", None)
        )
        if typed:
            results.append((typed, element, scope_path, "typing"))

    def _extract_from_grammar_decl(
        self,
        grammar: Any,
        element: Any,
        results: list[tuple[str, Any, list[str], str]],
        scope_path: list[str],
    ) -> None:
        # Declarations of body members that never load as children are read
        # straight from the parsed body (issue #107: `end x :>> missingEnd;`
        # was silently accepted because a plain end stays an EndFeatureUsage
        # in the grammar and no element carries its declaration).  Allocation
        # definitions keep their body under `definition`, so they are not
        # reached here and cannot report an end twice alongside their
        # dedicated ALLOCATION_END_TYPE_UNRESOLVED check.
        for end in _grammar_end_features(getattr(grammar, "body", None)):
            end_decl = getattr(end, "declaration", None)
            end_spec = (
                getattr(end_decl, "specialization", None)
                if end_decl is not None
                else None
            )
            if end_spec is not None:
                self._collect_specialization_part(
                    end_spec, element, results, scope_path
                )

        usage = getattr(grammar, "usage", None)
        if usage is None:
            usage = grammar

        if usage is None:
            return

        decl = getattr(usage, "declaration", None)
        if decl is None:
            return

        inner_decl = getattr(decl, "declaration", None)
        if inner_decl is None:
            return

        spec = getattr(inner_decl, "specialization", None)
        if spec is None:
            return

        self._collect_specialization_part(spec, element, results, scope_path)

    def _collect_specialization_part(
        self,
        spec: Any,
        element: Any,
        results: list[tuple[str, Any, list[str], str]],
        scope_path: list[str],
    ) -> None:
        if spec is None:
            return

        for fs in getattr(spec, "specializations", []):
            self._collect_feature_specialization(fs, element, results, scope_path)

        for fs in getattr(spec, "specializations2", []):
            self._collect_feature_specialization(fs, element, results, scope_path)

    def _collect_feature_specialization(
        self,
        fs: Any,
        element: Any,
        results: list[tuple[str, Any, list[str], str]],
        scope_path: list[str],
    ) -> None:
        if fs is None:
            return

        rel = getattr(fs, "relationship", None)
        if rel is None:
            return

        rel_type = type(rel).__name__

        if rel_type == "Typings":
            self._collect_typings(rel, element, results, scope_path, "typing")
        elif rel_type == "Subsettings":
            self._collect_subsettings(rel, element, results, scope_path)
        elif rel_type == "Redefinitions":
            self._collect_redefinitions(rel, element, results, scope_path)
        elif rel_type == "SubclassificationPart":
            self._collect_subclassification(rel, element, results, scope_path)

    def _collect_typings(
        self,
        typings: Any,
        element: Any,
        results: list[tuple[str, Any, list[str], str]],
        scope_path: list[str],
        kind: str = "typing",
    ) -> None:
        tb = getattr(typings, "typing", None)
        if tb is not None:
            for ft in getattr(tb, "relationships", []):
                self._collect_feature_typing(ft, element, results, scope_path, kind)

        for ft in getattr(typings, "relationships", []):
            self._collect_feature_typing(ft, element, results, scope_path, kind)

    def _collect_feature_typing(
        self,
        ft: Any,
        element: Any,
        results: list[tuple[str, Any, list[str], str]],
        scope_path: list[str],
        kind: str = "typing",
    ) -> None:
        if ft is None:
            return

        rel = getattr(ft, "relationship", None)
        if rel is None:
            return

        rel_type = type(rel).__name__

        if rel_type == "OwnedFeatureTyping":
            ftype = getattr(rel, "type", None)
            if ftype is not None:
                qn = getattr(ftype, "type", None)
                if qn is not None:
                    names = getattr(qn, "names", [])
                    if names:
                        results.append(("::".join(names), element, scope_path, kind))

        elif rel_type == "ConjugatedPortTyping":
            qn = getattr(rel, "name", None)
            if qn is not None:
                names = getattr(qn, "names", [])
                if names:
                    # Issue #72: report the reference as written; the
                    # resolver strips the conjugation operator before lookup.
                    results.append(("~" + "::".join(names), element, scope_path, kind))

    def _collect_subsettings(
        self,
        sub: Any,
        element: Any,
        results: list[tuple[str, Any, list[str], str]],
        scope_path: list[str],
    ) -> None:
        for child in getattr(sub, "children", []):
            segments = _chain_segments(child)
            if segments:
                # Namespace qualification joins with '::', feature chains
                # with '.' (e.g. base.x).
                # Namespace qualification stays inside a segment ('A::B');
                # feature-chain segments join with '.'.
                results.append((".".join(segments), element, scope_path, "subsetting"))

    def _collect_redefinitions(
        self,
        red: Any,
        element: Any,
        results: list[tuple[str, Any, list[str], str]],
        scope_path: list[str],
    ) -> None:
        for child in getattr(red, "children", []):
            segments = _chain_segments(child)
            if segments:
                # Namespace qualification stays inside a segment ('A::B');
                # feature-chain segments join with '.'.
                results.append(
                    (".".join(segments), element, scope_path, "redefinition")
                )

    def _collect_subclassification(
        self,
        sc: Any,
        element: Any,
        results: list[tuple[str, Any, list[str], str]],
        scope_path: list[str],
    ) -> None:
        for child in getattr(sc, "children", []):
            for el in getattr(child, "elements", []):
                names = getattr(el, "names", [])
                if names:
                    results.append(
                        ("::".join(names), element, scope_path, "subclassification")
                    )


def _chain_segments(child: Any) -> list[str]:
    """Reference segments of an Owned*Subsetting/Redefinition child, in order.

    Each returned string is one feature-chain segment: a QualifiedName keeps
    its internal ``::`` namespace qualification (``A::B``), while dotted
    chain steps become separate segments (``:> base.x`` -> ``['base','x']``).
    """
    segments: list[str] = []
    qn = (
        getattr(child, "redefinedFeature", None)
        or getattr(child, "referencedFeature", None)
        or getattr(child, "subsettedFeature", None)
    )
    if qn is not None:
        names = getattr(qn, "names", [])
        if names:
            segments.append("::".join(names))
    for el in getattr(child, "elements", []) or []:
        if hasattr(el, "names") and getattr(el, "names", []):
            # Bare QualifiedName element (OwnedSubsetting single form)
            segments.append("::".join(el.names))
        elif hasattr(el, "feature"):
            for seg in getattr(el.feature, "children", []) or []:
                cf = getattr(seg, "chainingFeature", None)
                if cf is not None:
                    names = getattr(cf, "names", [])
                    if names:
                        segments.append("::".join(names))
    return segments


# ---------------------------------------------------------------------------
# Expression Identifier Collection (v0.54.0 — Phase B)
# ---------------------------------------------------------------------------

# Grammar element names that own an expression body but should NOT be
# traversed as expression-identifier sources themselves.  The collector
# walks a model's public-API tree and pulls expressions out of each
# element's *own* grammar (get_definition()), so nested usages inside a
# definition body are reached via the tree walk, not by descending into
# a definition's full grammar dict (which would duplicate identifiers).
_EXPRESSION_OWNER_TYPES = frozenset(
    {
        "AnalysisCase",  # analysis / analysis def bodies (issue #253): the
        # loader never surfaces CaseBody members as child
        # elements, so member expressions are only reachable
        # through the case's own grammar
        "Constraint",  # constraint / assert constraint bodies
        "Calculation",  # calc bodies (result expressions, return members)
        "Action",  # action bodies with value expressions
        "State",  # guard expressions on transitions
        "Attribute",  # default value expressions (`= expr`)
        "Item",  # default value expressions
        "Port",  # default value expressions
        "Reference",  # default value expressions
        "Requirement",  # requirement constraint bodies
    }
)


_RAW_EXPRESSION_KEYWORDS = frozenset(
    {
        "if",
        "else",
        "then",
        "and",
        "or",
        "xor",
        "not",
        "implies",
        "istype",
        "hastype",
        "as",
        "all",
        "meta",
        "new",
        "typeof",
        "true",
        "false",
        "null",
    }
)

#: One reference segment.  KerML 1.0 spells a restricted name with quotes
#  only when it has to be escaped, so ``'my box'`` is the same name as the
#  plain spelling it escapes (issue #303).  Double quotes delimit string
#  literals and are consumed before any reference pattern runs.
_EXPRESSION_SEGMENT = r"(?:'[^']*'|[A-Za-z_]\w*)"
#: A single-quoted token with no ``.``/``::`` around it.  Nothing says such a
#  token names a feature, and a quoted literal handed to a string-valued
#  feature reads exactly like one, so it stays a literal (issue #303).
_LONE_QUOTED_NAME = re.compile(r"'[^']*'")
# A reference the resolver can look up as written: qualified name with an
# optional dotted feature chain (``ScalarValues::Real``, ``wheel1.mass``).
_RESOLVABLE_REFERENCE = re.compile(r"[A-Za-z_]\w*(?:::[A-Za-z_]\w*)*(?:\.\w+)*")
# Identifier tokens inside free-form expression text.  The dotted tail lets a
# chain such as ``MissingX.metadata`` arrive as one token.  A quoted segment
# is a name like any other, so ``'my box'.readingQ7`` and
# ``box.'absentQ7'`` keep their chain instead of losing a segment to the
# string-literal pass (issue #303).
_RAW_EXPRESSION_TOKEN = re.compile(
    _EXPRESSION_SEGMENT
    + r"(?:::"
    + _EXPRESSION_SEGMENT
    + r")*"
    + r"(?:\.(?:"
    + _EXPRESSION_SEGMENT
    + r"|\w+))*"
)
# Only double-quoted text is a string literal; single quotes are names.
_EXPRESSION_STRING_LITERAL = re.compile(r'"[^"]*"')
_EXPRESSION_UNIT_BRACKETS = re.compile(r"\[[^\]]*\]")
#: A complete numeric literal, exponent included: ``1.5``, ``1.2E3``,
#  ``1.5e-6``.  The exponent letter belongs to the literal, so the literal has
#  to be consumed before identifiers are extracted from expression text;
#  otherwise ``1.2E3`` yielded ``E3`` as a reference (issues #281/#282).  The
#  guards keep it from biting into a name that merely contains digits
#  (``wheel1``) or into a standalone name such as ``E3``.
_EXPRESSION_NUMERIC_LITERAL = re.compile(
    r"(?<![A-Za-z_0-9.])"  # not the tail of a name or a chain
    r"[0-9]+(?:\.[0-9]+)?"  # integer or decimal part
    r"(?:[eE][+-]?[0-9]+)?"  # optional exponent, sign included
    r"(?![0-9.A-Za-z_])"  # not the head of a longer name
)
#: A cast type: a qualified name, never dotted.
_CAST_TYPE_RE = re.compile(r"[A-Za-z_]\w*(?:::[A-Za-z_]\w*)*")
#: The navigation that may follow a parenthesized receiver: ``.code``,
#  ``. a . b``.
_CHAIN_TAIL = re.compile(r"(?:\s*\.\s*[A-Za-z_]\w*)+")
#: Separator in a cast-annotated feature chain: ``b.tag|Tag.code`` navigates
#  ``b.tag`` and then continues the navigation against the cast type ``Tag``
#  (issue #103).  A cast type never contains a dot, so the first dotted
#  segment after the separator is unambiguous.
_CAST_SEPARATOR = "|"


_PLAIN_NAME = re.compile(r"[A-Za-z_]\w*")


def _split_quoted_segments(ref_str: str) -> list[str]:
    """Split a reference at dots that are not inside a quoted name."""
    segments: list[str] = []
    current: list[str] = []
    quoted = False
    for char in ref_str:
        if char == "'":
            quoted = not quoted
        if char == "." and not quoted:
            segments.append("".join(current))
            current = []
            continue
        current.append(char)
    segments.append("".join(current))
    return [seg for seg in segments if seg]


def _quote_variant(segment: str, quoted: bool) -> Optional[str]:
    """*segment* respelled with (or without) its single quotes."""
    if quoted:
        if _PLAIN_NAME.fullmatch(segment) and segment not in _RAW_EXPRESSION_KEYWORDS:
            return f"'{segment}'"
        return None
    if len(segment) > 2 and segment[0] == "'" and segment[-1] == "'":
        inner = segment[1:-1]
        if _PLAIN_NAME.fullmatch(inner):
            return inner
    return None


def _quoting_variants(ref_str: str) -> list[str]:
    """Respelt forms of *ref_str* that differ only in single quoting.

    KerML 1.0 makes quoting a spelling choice for an unrestricted name
    (issue #303), but a declaration keeps the spelling it was written
    with, so ``'box'.readingQ7`` must still find a ``box`` declared
    plain.  Only a segment that is a plain identifier can be respelled;
    a name that needs its quotes (spaces, keywords) stays as written.
    """
    if "'" not in ref_str:
        return []
    segments = _split_quoted_segments(ref_str)
    if not segments:
        return []
    variants: list[str] = []
    for wanted in (False, True):
        respelt = [_quote_variant(seg, wanted) or seg for seg in segments]
        candidate = ".".join(respelt)
        if candidate != ref_str and candidate not in variants:
            variants.append(candidate)
    return variants


def _split_cast_chain(ref_str: str) -> tuple[str, list[str], Optional[str], list[str]]:
    """Split a cast-annotated feature chain into its parts (issue #103).

    Returns ``(plain, before, cast_type, after)``: the reference as written
    (for diagnostics), the navigation segments up to the cast, the cast type
    (``None`` when the chain carries no cast), and the segments navigated
    after it.  ``b.tag|Tag.code`` yields ``("b.tag.code", ["b","tag"], "Tag",
    ["code"])``; a plain ``wheel.mass`` yields ``("wheel.mass",
    ["wheel","mass"], None, [])``.

    The earlier annotation (``b.tag.code as Tag``) lost the cast position and
    resolved ``tag`` against ``Tag`` instead of against the receiver's type,
    so casts on a member access were always reported as unresolved.
    """
    before_part, separator, after_part = ref_str.partition(_CAST_SEPARATOR)
    if separator:
        cast_segments = [seg for seg in after_part.split(".") if seg]
        if not cast_segments:
            return ref_str, [seg for seg in before_part.split(".") if seg], None, []
        before = [seg for seg in before_part.split(".") if seg]
        after = cast_segments[1:]
        plain = ".".join(before + after)
        return plain, before, cast_segments[0], after
    if " as " in ref_str:
        # Legacy annotation: the cast fixes the type of the chain's head
        # (``(t as Tag).code`` reached the resolver as ``t.code as Tag``).
        plain, _, cast_name = ref_str.rpartition(" as ")
        cast_name = cast_name.strip()
        if plain and cast_name:
            segments = [seg for seg in plain.split(".") if seg]
            return plain, segments[:1], cast_name, segments[1:]
    return ref_str, [seg for seg in ref_str.split(".") if seg], None, []


def _matching_paren(text: str, start: int) -> int:
    """Index of the ``)`` closing the ``(`` at *start*, or ``-1``."""
    depth = 0
    for index in range(start, len(text)):
        char = text[index]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
            if depth == 0:
                return index
    return -1


def _strip_outer_parens(text: str) -> Optional[str]:
    """Contents of *text* when it is one balanced parenthesized group."""
    value = text.strip()
    if not value.startswith("(") or _matching_paren(value, 0) != len(value) - 1:
        return None
    return value[1:-1]


def _top_level_as_split(text: str) -> tuple[str, Optional[str]]:
    """Split a trailing top-level `` as Cast`` off *text*.

    Only a cast at parenthesis depth zero counts: in ``(t as Tag) as Tag`` the
    inner cast belongs to the inner group (issue #144).
    """
    depth = 0
    position = -1
    index = 0
    while index < len(text):
        char = text[index]
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif depth == 0 and text.startswith(" as ", index):
            position = index
        index += 1
    if position < 0:
        return text, None
    value = text[:position].strip()
    cast = text[position + 4 :].strip()
    if not value or _CAST_TYPE_RE.fullmatch(cast) is None:
        return text, None
    return value, cast


def _cast_receiver(text: str) -> tuple[Optional[str], Optional[str], list[str]]:
    """Resolve a parenthesized / cast receiver to ``(navigation, cast, refs)``.

    ``text`` is the receiver as written, parentheses included.  The result
    names the receiver the way the resolver understands it: ``t`` typed by
    ``Tag`` for ``(t as Tag)`` and for ``((t as Tag) as Tag)``, since a cast on
    an already-cast expression does not change the navigation base.  When the
    receiver is a compound expression there is no single navigation; its
    references come back instead (issue #144).
    """
    value = text.strip()
    inner = _strip_outer_parens(value)
    if inner is not None:
        value = inner.strip()
    without_cast, cast = _top_level_as_split(value)
    if cast is not None:
        value = without_cast
    inner = _strip_outer_parens(value)
    if inner is not None:
        navigation, inner_cast, references = _cast_receiver(inner)
        return navigation, cast or inner_cast, references
    if _RESOLVABLE_REFERENCE.fullmatch(value):
        return value, cast, []
    return None, cast, _expression_reference_names(value)


def _tokenized_references(text: str) -> list[str]:
    """Bare references inside free-form expression text.

    Keywords, string literals, numeric literals and unit brackets are dropped
    and a trailing ``.metadata`` suffix stripped (metadata access is an
    operator, not a name, issue #57).

    Numeric literals are consumed whole, exponent and all, before identifiers
    are matched: ``1.2E3 [m]`` is one quantity, not the literal ``1.2`` plus a
    name ``E3`` (issues #281/#282).  A standalone ``E3`` is untouched, so a
    genuinely undeclared name is still reported.

    Only double-quoted text is dropped as a string literal.  A single-quoted
    segment is a KerML unrestricted name, so quoting either end of a chain is
    a spelling choice and changes nothing: ``'box'.readingQ7`` keeps its owner
    (it used to arrive as a bare ``readingQ7``) and ``box.'absentQ7'`` keeps
    the member that does not exist (issue #303).
    """
    body = _EXPRESSION_STRING_LITERAL.sub(" ", text)
    body = _EXPRESSION_NUMERIC_LITERAL.sub(" ", body)
    body = _EXPRESSION_UNIT_BRACKETS.sub(" ", body)
    references: list[str] = []
    for token in _RAW_EXPRESSION_TOKEN.findall(body):
        if token in _RAW_EXPRESSION_KEYWORDS:
            continue
        if _LONE_QUOTED_NAME.fullmatch(token) and " " in token:
            # Prose only: a quoted literal handed to a string-valued feature
            # reads exactly like this, so it stays a literal.  A quoted token
            # that could not be prose is still a candidate feature name, so a
            # missing one is reported rather than skipped (issue #303).
            continue
        if token.endswith(".metadata"):
            token = token[: -len(".metadata")]
        if token:
            references.append(token)
    return references


def _parenthesized_chain_references(text: str) -> Optional[list[str]]:
    """Reference names inside parenthesized or cast feature chains (#83, #144).

    ``_visit_owned_expression`` keeps the forms the structured emitter cannot
    represent as a single feature-reference name, so ``(t).code``,
    ``(t as Tag).code`` and ``if true ? (t as Tag).code else 0`` all arrive
    here as one string.  Tokenizing that text (issue #58) yielded the bare
    segments, so ``code`` reached the resolver with no receiver type and every
    such access was reported as unresolved.

    Emit the receiver and the whole navigation instead: ``t.code`` resolves
    through ``t``'s declared type, so valid accesses stay clean while
    ``(t).typo`` still reports ``t.typo`` as unresolved.  A cast type is
    returned separately so it is checked like any other type reference.

    The scan is depth-aware and position-independent: earlier versions only
    matched a chain at the very start of the text with a parenthesis-free
    receiver, so a conditional expression (``if true ? (t as Tag).code else
    0``) and a nested cast (``((t as Tag) as Tag).code``) both fell through to
    the tokenizer, which lost the receiver and reported ``code`` on its own
    (issue #144).  Text before and after each chain is still tokenized, so the
    rest of a composite expression is resolved as usual (#110).

    Returns ``None`` when the text holds no such chain, leaving the caller's
    tokenizer in charge.
    """
    references: list[str] = []
    found = False
    cursor = 0
    index = 0
    while index < len(text):
        if text[index] != "(":
            index += 1
            continue
        close = _matching_paren(text, index)
        if close < 0:
            break
        tail = _CHAIN_TAIL.match(text, close + 1)
        if tail is None:
            index += 1
            continue

        found = True
        references.extend(_tokenized_references(text[cursor:index]))
        navigation, cast, compound_refs = _cast_receiver(text[index : close + 1])
        chain = [
            segment.strip() for segment in tail.group(0).split(".") if segment.strip()
        ]
        if navigation is not None:
            if cast:
                # A cast sets the type of the parenthesized expression, so the
                # navigation continues against the cast type from that point
                # on; the annotation keeps the cast position (issue #103).
                references.append(
                    _CAST_SEPARATOR.join([navigation, ".".join([cast] + chain)])
                )
                references.append(cast)
            else:
                references.append(".".join([navigation] + chain))
            references.append(navigation)
        else:
            # The receiver is itself a compound expression: resolve what it
            # contains, but do not report the navigation segments on their
            # own, which is the false positive this function exists to remove.
            references.extend(compound_refs)

        cursor = tail.end()
        index = tail.end()

    if not found:
        return None
    references.extend(_tokenized_references(text[cursor:]))
    return references


#: An inline function body carried inside preserved expression text
#  (``values->ControlFunctions::select { in candidateX; candidateX > 0 }``).
_EXPRESSION_BODY_BLOCK = re.compile(r"\{([^{}]*)\}")
#: A binder parameter declared in such a body: a direction keyword, the
#  parameter name, then the rest of the declaration up to its ``;``.
_EXPRESSION_BINDER_DECL = re.compile(
    r"(?<![\w:])(?:inout|in|out)\b[^\S\n]+([A-Za-z_]\w*)[^;{}]*;"
)


def _expression_body_binders(text: str) -> set[str]:
    """Parameter names an inline function body binds (issue #199).

    ``ControlFunctions::select`` and friends take a function whose body is an
    inline block of local parameter declarations.  The block survives the
    round-trip dump as text, so the expression tokenizer saw ``in candidateX;``
    as two references and reported the binder as unresolved.
    """
    binders: set[str] = set()
    for body in _EXPRESSION_BODY_BLOCK.findall(text):
        binders.update(_EXPRESSION_BINDER_DECL.findall(body))
    return binders


def _without_binder_declarations(text: str) -> str:
    """Drop ``in name;`` declarations, keeping any declared type (issue #199).

    Only the direction keyword and the parameter name stop being references;
    the type and multiplicity after them are ordinary names and must still be
    checked (``in candidateY : Typo;`` has to report ``Typo``).
    """

    def drop(match: "re.Match[str]") -> str:
        declaration = match.group(0)
        colon = declaration.find(":", len(match.group(1)))
        if colon < 0:
            return " "
        return " " + declaration[colon + 1 :]

    return _EXPRESSION_BINDER_DECL.sub(drop, text)


def _reference_head(reference: str) -> str:
    """The first name segment of a reference (``a.b::c.d`` → ``a``).

    A binder-typed name navigates like any other (``candidateX.mass``), so the
    head decides whether the reference is local to an inline body.
    """
    return reference.split(".", 1)[0].split("::", 1)[0]


def _expression_reference_names(name: Any) -> list[str]:
    """References to resolve for one feature-reference name.

    ``_visit_owned_expression`` preserves the text of the expression forms the
    structured emitter cannot represent (ternary conditionals, parenthesized
    sequences, classifications, ...) as a single feature reference so the dump
    round-trips.  The whole expression text then reached the resolver as one
    name, which reported ``if true ? 1 else 0`` or ``(a.metadata, b.metadata)``
    as an unresolved identifier instead of the references it contains
    (issue #58).

    A name that is already resolvable is returned unchanged; anything else is
    split into the qualified/feature-chain references it contains.

    Inline function bodies carried inside that text declare their own local
    parameters (``values->ControlFunctions::select { in candidateX;
    candidateX > 0 }``).  Those names are binders of the body, not references
    to the enclosing scope, so both the declaration and its uses are dropped
    (issue #199).
    """
    text = str(name)
    if not text:
        return []
    if _RESOLVABLE_REFERENCE.fullmatch(text):
        return [text]

    binders = _expression_body_binders(text)
    if binders:
        # Drop the declarations themselves before tokenizing: the direction
        # keyword and the declared name are not references.  A declared type
        # survives, so a bad one is still reported.
        text = _without_binder_declarations(text)

    chain_references = _parenthesized_chain_references(text)
    if chain_references is not None:
        # Issue #83: a parenthesized or cast receiver must be resolved with
        # the navigation that follows it, not as loose segments.
        candidates: list[str] = chain_references
    else:
        candidates = _tokenized_references(text)

    references: list[str] = []
    for reference in candidates:
        if not reference:
            continue
        if binders and _reference_head(reference) in binders:
            continue
        if reference not in references:
            references.append(reference)
    return references


def _walk_expression_identifiers(expr_dict: Any) -> list[str]:
    """Recursively extract identifier reference strings from an expression dict.

    Walks the structured per-precedence expression AST emitted by the
    v0.52.0 visitor (``ConditionalExpression`` → ``NullCoalescingExpression``
    → ``ImpliesExpression`` → ``OrExpression`` → ``XorExpression`` →
    ``AndExpression`` → ``EqualityExpression`` → ``ClassificationExpression``
    → ``RelationalExpression`` → ``RangeExpression`` → ``AdditiveExpression``
    → ``MultiplicativeExpression`` → ``ExponentiationExpression`` →
    ``UnaryExpression`` → ``ExtentExpression`` → ``PrimaryExpression``).

    Identifier sources:
    - ``FeatureReferenceExpression`` members → the target QualifiedName
    - ``PrimaryExpression.ownedRelationship1/2`` chains → ``base.step1.step2``
    - ``InvocationExpression`` → the invoked feature name plus nested
      argument expressions
    - ``FeatureChainMember.ownedRelatedElement`` (OwnedFeatureChain)
      → chained feature path

    Returns fully-qualified reference strings, e.g. ``"wheel1.mass"``,
    ``"ScalarValues::Real"``, ``"size"``.
    """
    names: list[str] = []

    def visit(node: Any, owner_base: Optional[list[str]] = None) -> None:
        if isinstance(node, dict):
            node_name = node.get("name")

            if node_name == "FeatureReferenceMember":
                me = node.get("memberElement")
                if isinstance(me, dict):
                    qn = me.get("names", [])
                    if qn:
                        names.extend(
                            _expression_reference_names("::".join(str(n) for n in qn))
                        )
                return  # memberElement already visited as QualifiedName? no — leaf

            if node_name == "InvocationExpression":
                # The invoked feature is captured in ownedRelationship →
                # OwnedFeatureTyping → FeatureType → QualifiedName
                rel = node.get("ownedRelationship")
                target = None
                if isinstance(rel, dict):
                    ft = rel.get("type")
                    if isinstance(ft, dict):
                        ft_qn = ft.get("type")
                        if isinstance(ft_qn, dict):
                            qn = ft_qn.get("names", [])
                            if qn:
                                target = "::".join(str(n) for n in qn)
                if target:
                    names.append(target)
                # Arguments
                arg_list = node.get("arg_list")
                if isinstance(arg_list, dict):
                    visit(arg_list)
                return

            if node_name == "FeatureChainMember" and owner_base is not None:
                me = node.get("memberElement")
                if isinstance(me, dict):
                    qn = me.get("names", [])
                    if qn:
                        names.extend(
                            _expression_reference_names(
                                ".".join(
                                    ["::".join(str(n) for n in owner_base)]
                                    + [str(x) for x in qn]
                                )
                            )
                        )
                    return
                ore = node.get("ownedRelatedElement")
                if isinstance(ore, dict) and ore.get("name") == "OwnedFeatureChain":
                    steps: list[str] = []
                    feature = ore.get("feature")
                    if isinstance(feature, dict):
                        for seg in feature.get("ownedRelationship", []):
                            if isinstance(seg, dict):
                                cf = seg.get("chainingFeature")
                                if isinstance(cf, dict):
                                    seg_qn = cf.get("names", [])
                                    if seg_qn:
                                        steps.append("::".join(str(n) for n in seg_qn))
                    if steps:
                        names.append(
                            ".".join(["::".join(str(n) for n in owner_base)] + steps)
                        )
                return

            # PrimaryExpression combines a base reference with chain steps
            if node_name == "PrimaryExpression":
                base = node.get("base")
                base_names: list[str] = []
                if isinstance(base, dict):
                    base_rel = base.get("ownedRelationship")
                    if (
                        isinstance(base_rel, dict)
                        and base_rel.get("name") == "FeatureReferenceExpression"
                    ):
                        members = base_rel.get("ownedRelationship", [])
                        if members and isinstance(members[0], dict):
                            me = members[0].get("memberElement")
                            if isinstance(me, dict):
                                base_names = []
                                for raw_name in me.get("names", []):
                                    base_names.extend(
                                        _expression_reference_names(raw_name)
                                    )
                # ownedRelationship1/2 are the chain steps after the base
                for chains in (
                    node.get("ownedRelationship1"),
                    node.get("ownedRelationship2"),
                ):
                    if not isinstance(chains, list):
                        continue
                    for chain in chains:
                        me = (
                            chain.get("memberElement")
                            if isinstance(chain, dict)
                            else None
                        )
                        if owner_base is not None or base_names:
                            head = owner_base if owner_base is not None else base_names
                            if isinstance(me, dict):
                                qn = me.get("names", [])
                                if qn:
                                    names.append(
                                        ".".join(
                                            ["::".join(head)] + [str(x) for x in qn]
                                        )
                                    )
                                    continue
                            ore = (
                                chain.get("ownedRelatedElement")
                                if isinstance(chain, dict)
                                else None
                            )
                            if (
                                isinstance(ore, dict)
                                and ore.get("name") == "OwnedFeatureChain"
                            ):
                                steps = []
                                feature = ore.get("feature")
                                if isinstance(feature, dict):
                                    for seg in feature.get("ownedRelationship", []):
                                        if isinstance(seg, dict):
                                            cf = seg.get("chainingFeature")
                                            if isinstance(cf, dict):
                                                seg_qn = cf.get("names", [])
                                                if seg_qn:
                                                    steps.append(
                                                        "::".join(
                                                            str(n) for n in seg_qn
                                                        )
                                                    )
                                if steps:
                                    names.append(".".join(["::".join(head)] + steps))
                # Recurse into base (handles qualified names + literals)
                if isinstance(base, dict):
                    visit(base)
                # Nested expressions in operand slots (postfix ops etc.)
                for operand in node.get("operand", []) or []:
                    visit(operand)
                for op in node.get("operator", []) or []:
                    visit(op) if isinstance(op, (dict, list)) else None
                return

            # Generic recursion into child dicts/lists, passing chain context
            # into FeatureChainMember nodes that hang off a PrimaryExpression.
            for key, value in node.items():
                if (
                    key in ("ownedRelationship1", "ownedRelationship2")
                    and node_name == "PrimaryExpression"
                ):
                    continue  # handled above
                if isinstance(value, (dict, list)):
                    visit(value, owner_base)

        elif isinstance(node, list):
            for item in node:
                visit(item, owner_base)

    visit(expr_dict)
    return names


class ExpressionIdentifierCollector:
    """Collect identifiers referenced inside expression bodies.

    Walks the public-API model tree; for every element whose grammar owns
    an expression body (constraints, calc results, attribute defaults,
    guards, invocation arguments), extracts identifier references via
    :func:`_walk_expression_identifiers`.

    Returns ``(qualified_ref, element, scope_path)`` tuples matching the
    ReferenceCollector contract.
    """

    def collect(self, model: Any) -> list[tuple[str, Any, list[str]]]:
        results: list[tuple[str, Any, list[str]]] = []
        self._walk(model, results, [])
        return results

    def _walk(self, element: Any, results: list, scope_path: list[str]) -> None:
        if element is None:
            return

        name = getattr(element, "name", None)
        elem_type = type(element).__name__
        is_container = owns_namespace(element)
        child_scope = scope_path
        if is_container and name is not None and elem_type != "Model":
            child_scope = scope_path + [name]

        grammar = getattr(element, "grammar", None)
        if grammar is not None and elem_type in _EXPRESSION_OWNER_TYPES:
            # Issue #273: a body-less AnalysisCase (`analysis Test { subject
            # d …}`) owns no namespace, so its harvested identifiers used to
            # carry the ENCLOSING package scope — which holds whichever
            # sibling's same-named subject registered first.  The case's own
            # scope exists under its name (created in _walk_element), so the
            # harvest resolves from there; with children present the scope
            # name is already in child_scope (and the harvest is skipped,
            # issue #253).
            if elem_type == "AnalysisCase" and name is not None and not is_container:
                harvest_scope = scope_path + [name]
            else:
                harvest_scope = child_scope
            if elem_type == "AnalysisCase" and getattr(element, "children", None):
                return
            try:
                grammar_def = grammar.get_definition()
            except Exception:
                grammar_def = None
            if grammar_def is not None:
                for expr in _find_owned_expressions(
                    grammar_def, _owned_child_names(element)
                ):
                    for ref in _walk_expression_identifiers(expr):
                        # A default value declared in this element's body is
                        # evaluated in this element's namespace (e.g. the SI
                        # library's `attribute ... = temperatureOfWaterAtTriplePointInK`
                        # next to that attribute's declaration).
                        results.append((ref, element, harvest_scope))

        for child in getattr(element, "children", []):
            self._walk(child, results, child_scope)


def _satisfy_by_ref(satisfy_dict: dict):
    """The ``by <part>`` reference of a SatisfyRequirementUsage dict.

    Shape: ``ssm`` = SatisfactionSubjectMember → SatisfactionParameter
    → … → FeatureChainMember.memberElement (QualifiedName) whose last
    segment is the satisfying feature.  ``ors.referencedFeature.names``
    carries the target requirement reference.
    """
    ssm = satisfy_dict.get("ssm")
    if not isinstance(ssm, dict):
        return None
    members = _find_named_dicts(ssm, "FeatureChainMember")
    for m in members:
        me = m.get("memberElement") or {}
        names = me.get("names")
        if isinstance(names, list) and names:
            return "::".join(str(n) for n in names)
    return None


def _find_named_dicts(node: Any, name: str) -> list:
    """Locate every dict with ``dict["name"] == name`` in a tree."""
    out: list = []

    def walk(n: Any) -> None:
        if isinstance(n, dict):
            if n.get("name") == name:
                out.append(n)
            for v in n.values():
                if isinstance(v, (dict, list)):
                    walk(v)
        elif isinstance(n, list):
            for item in n:
                if isinstance(item, (dict, list)):
                    walk(item)

    walk(node)
    return out


def _invocation_target_name(invocation: dict) -> Optional[str]:
    """The ``::``-joined target of an ``InvocationExpression`` node.

    Shape: ``ownedRelationship.type.type.names`` (QualifiedName) — the
    same navigation the evaluator uses, which keeps the full
    qualification so a qualified call never collapses to its last
    segment (issue #255).
    """
    ors = invocation.get("ownedRelationship")
    if not isinstance(ors, dict):
        return None
    type_node = ors.get("type")
    if not isinstance(type_node, dict):
        return None
    names = (type_node.get("type") or {}).get("names")
    if not isinstance(names, list) or not names:
        return None
    return "::".join(str(n) for n in names)


def _invocation_supplied_count(invocation: dict) -> int:
    """Number of positional arguments an invocation passes.

    The grammar's ``arg_list.pos_list.ownedRelationship`` carries one
    entry per argument (empty or absent for a zero-argument call).
    """
    arg_list = invocation.get("arg_list")
    if not isinstance(arg_list, dict):
        return 0
    pos = arg_list.get("pos_list")
    rels = pos.get("ownedRelationship") if isinstance(pos, dict) else None
    if isinstance(rels, list):
        return len(rels)
    if rels:
        return 1
    return 0


def _calc_def_invocation_params(calc: Any) -> Optional[list[tuple[str, str, bool]]]:
    """Bindable parameters of a calculation definition.

    Returns ``(name, direction, has_default)`` triples.  Model-side calc
    parameters load as ``Reference`` children without direction or
    default at element level, and the return parameter does not load at
    all (issue #254 probing), so the parameters are read from the
    definition's grammar body instead:

    * only direction-bearing ``DefaultReferenceUsage`` members are
      parameters — a member with no direction keyword is a local body
      feature, matching the evaluator's ``_calc_parameters`` filter;
    * the return parameter (``ReturnParameterMember`` wrapper) is not a
      caller-side argument;
    * ``valuepart`` is present exactly when a default ``= expr`` was
      written; defaults are evaluated at call time (the same binding
      contract :meth:`SemanticAnalyzer` shares with
      ``Evaluator._bind_calc_args``), so defaulted parameters may be
      omitted from a call.

    Returns ``None`` when the definition's grammar is unavailable, so
    callers stay silent instead of guessing.
    """
    grammar = getattr(calc, "grammar", None)
    if grammar is None:
        return None
    try:
        grammar_def = grammar.get_definition()
    except Exception:
        return None
    if not isinstance(grammar_def, dict):
        return None
    body = grammar_def.get("body")
    if not isinstance(body, dict):
        return None
    return_usages: set[int] = set()
    for member in _find_named_dicts(body, "ReturnParameterMember"):
        for usage in _find_named_dicts(member, "DefaultReferenceUsage"):
            return_usages.add(id(usage))
    params: list[tuple[str, str, bool]] = []
    for member in _find_named_dicts(body, "DefaultReferenceUsage"):
        if id(member) in return_usages:
            continue
        prefix = member.get("prefix") or {}
        direction = prefix.get("direction") or {}
        kind = None
        for flag in ("in", "inout", "out"):
            flag_text = direction.get(flag)
            if isinstance(flag_text, str) and flag_text.strip():
                kind = flag
                break
        if kind is None:
            continue  # local body member, not a parameter
        declaration = (member.get("declaration") or {}).get("declaration") or {}
        identification = declaration.get("identification") or {}
        name = identification.get("declaredName")
        if not name:
            continue
        params.append((name, kind, member.get("valuepart") is not None))
    return params


def _member_declared_name(member: Any) -> Optional[str]:
    """Declared name of a grammar member dict, if it writes one.

    A member's name sits in ``declaration.declaration.identification`` as
    ``declaredName`` (a parameter writes one ``declaration`` layer, a body
    usage two), so both nestings are followed (issue #309 probing).
    """
    if not isinstance(member, dict):
        return None
    declaration = member.get("declaration")
    for _ in range(3):
        if not isinstance(declaration, dict):
            return None
        identification = declaration.get("identification")
        if isinstance(identification, dict):
            name = identification.get("declaredName")
            return name if isinstance(name, str) and name else None
        declaration = declaration.get("declaration")
    return None


def _member_declared_type(member: Any) -> Optional[str]:
    """Type name written in a grammar member's ``: Type`` specialization."""
    if not isinstance(member, dict):
        return None
    for typed_by in _find_named_dicts(member, "TypedBy"):
        for qualified in _find_named_dicts(typed_by, "QualifiedName"):
            names = qualified.get("names")
            if (
                isinstance(names, list)
                and names
                and all(isinstance(segment, str) for segment in names)
            ):
                return "::".join(names)
    return None


def _member_value_expression(member: Any) -> Optional[dict]:
    """Expression dict of a grammar member's ``= expr`` value part."""
    if not isinstance(member, dict):
        return None
    valuepart = member.get("valuepart")
    if not isinstance(valuepart, dict):
        return None
    for owned in _find_named_dicts(valuepart, "OwnedExpression"):
        expression = owned.get("expression")
        if isinstance(expression, dict):
            return expression
    return None


def _declared_member_dicts(node: Any) -> dict[str, dict]:
    """Grammar member dicts keyed by their declared name."""
    found: dict[str, dict] = {}

    def walk(current: Any) -> None:
        if isinstance(current, dict):
            name = _member_declared_name(current)
            if name:
                found.setdefault(name, current)
            for value in current.values():
                walk(value)
        elif isinstance(current, list):
            for value in current:
                walk(value)

    walk(node)
    return found


def _direct_member_dicts(definition: Any) -> dict[str, dict]:
    """Grammar member dicts declared *directly* in a definition's body.

    ``_declared_member_dicts`` walks every descendant, so a member of a
    definition that is merely nested inside the body answers for a name
    written in an enclosing scope.  Lexical lookup must not see those: a
    ``part def Rack { part sample : ...; }`` nested in some package is not
    in scope for an expression in another package, and letting it answer
    shadows what imports make visible (issues #334, #338).  The walk stops
    at every node that declares a name of its own, which also keeps the
    contents of a member's value expression out of the enclosing scope.
    """
    found: dict[str, dict] = {}

    def walk(current: Any, depth: int) -> None:
        if depth > 24:
            return
        if isinstance(current, dict):
            name = _member_declared_name(current)
            if name:
                found.setdefault(name, current)
                return
            for value in current.values():
                walk(value, depth + 1)
        elif isinstance(current, list):
            for value in current:
                walk(value, depth + 1)

    body = definition.get("body") if isinstance(definition, dict) else None
    walk(body, 0)
    return found


def _invocation_positional_arguments(invocation: dict) -> list[dict]:
    """Positional argument expressions of an invocation, in call order.

    Each ``arg_list.pos_list.ownedRelationship`` entry wraps the argument
    in one or two ``ownedRelationship`` hops before the ``expression``
    node (issue #309 probing), so the wrappers are followed rather than
    assumed.  An entry without an expression is skipped.
    """
    arg_list = invocation.get("arg_list")
    if not isinstance(arg_list, dict):
        return []
    pos_list = arg_list.get("pos_list")
    if not isinstance(pos_list, dict):
        return []
    relationships = pos_list.get("ownedRelationship")
    if isinstance(relationships, dict):
        relationships = [relationships]
    if not isinstance(relationships, list):
        return []
    expressions: list[dict] = []
    for relationship in relationships:
        node = (
            relationship.get("ownedRelatedElement")
            if isinstance(relationship, dict)
            else None
        )
        for _ in range(4):
            if not isinstance(node, dict):
                break
            expression = node.get("expression")
            if isinstance(expression, dict):
                expressions.append(expression)
                break
            wrapper = node.get("ownedRelationship")
            node = (
                wrapper.get("ownedRelatedElement")
                if isinstance(wrapper, dict)
                else None
            )
    return expressions


def _written_reference_names(text: str) -> list[str]:
    """Names a written reference text denotes, one per element.

    A value such as ``componentsHere = (device, lm)`` arrives as a single
    qualified name whose text *is* the parenthesised comma list (issue
    #309 probing), so the list is split into its elements here.  A plain
    reference contributes its last ``::`` segment.
    """
    stripped = text.strip()
    if not stripped:
        return []
    if stripped.startswith("(") and stripped.endswith(")"):
        names = []
        for element in stripped[1:-1].split(","):
            element = element.strip()
            if element:
                names.append(element.rsplit("::", 1)[-1])
        return names
    return [stripped.rsplit("::", 1)[-1]]


def _argument_reference_names(expression: Any) -> list[str]:
    """Simple names a (possibly sequence-literal) expression references.

    ``(a, b)`` yields both element names in written order; a qualified or
    dotted reference contributes its last segment only, because that is
    the feature whose type a parameter is matched against.

    Distinct from the older module-level ``_expression_reference_names``,
    which splits the text of a *round-trip-only* feature reference; that
    function is load-bearing for ``UNRESOLVED_EXPRESSION_IDENTIFIER`` and
    must not be shadowed (issue #309 review).
    """
    names: list[str] = []
    for reference in _find_named_dicts(expression, "FeatureReferenceExpression"):
        for qualified in _find_named_dicts(reference, "QualifiedName"):
            segments = qualified.get("names")
            if isinstance(segments, list) and segments:
                text = "::".join(str(segment) for segment in segments)
                for name in _written_reference_names(text):
                    if name not in names:
                        names.append(name)
            break
    return names


def _sequence_element_expressions(sequence: Any) -> list[Any]:
    """Expression nodes a ``SequenceExpression`` binds, in written order.

    ``(lm)`` parses as a ``PrimaryExpression`` whose base relation is a
    ``SequenceExpression`` holding one ``OwnedExpression`` per element, each
    wrapping the element's own operator ladder (issue #309).  The ``operand``
    list form is accepted as well, because the grammar emits elements there
    once the sequence is long enough to be built as an operator-bearing node.
    """
    if not isinstance(sequence, dict):
        return []
    elements: list[Any] = []
    owned = sequence.get("ownedRelationship")
    for item in owned if isinstance(owned, list) else [owned]:
        node = item
        if isinstance(node, dict) and node.get("name") == "OwnedExpression":
            node = node.get("expression")
        if isinstance(node, dict):
            elements.append(node)
        elif isinstance(node, list):
            elements.extend(value for value in node if isinstance(value, dict))
    for extra in sequence.get("operand") or []:
        if isinstance(extra, dict) and extra not in elements:
            elements.append(extra)
    return elements


def _expression_bare_reference_text(expression: Any) -> Optional[str]:
    """Written text of a value that is nothing but a reference, else ``None``.

    A value such as ``y = s.x`` (or ``components = (device, lm)``) *is* the
    referenced feature, so the feature's type is the value's type.  An
    operator expression (``s.x + s.x``) or an invocation (``measure(s)``)
    merely mentions its operands or arguments, and their types say nothing
    about the value's type (issues #335, #337).
    """
    node = expression if isinstance(expression, dict) else None
    for _ in range(64):
        if not isinstance(node, dict):
            return None
        if node.get("name") == "PrimaryExpression":
            base = node.get("base")
            reference = (
                base.get("ownedRelationship") if isinstance(base, dict) else None
            )
            if isinstance(reference, dict) and (
                reference.get("name") == "SequenceExpression"
            ):
                # ``(lm)`` / ``(device, lm)`` binds features rather than
                # operating on them, so the value *is* those features -- but
                # only when every element is itself a bare reference
                # (issues #309, #335).
                texts: list[str] = []
                for element in _sequence_element_expressions(reference):
                    text = _expression_bare_reference_text(element)
                    if text is None:
                        return None
                    texts.append(text)
                return "(" + ", ".join(texts) + ")" if texts else None
            if not (
                isinstance(reference, dict)
                and reference.get("name") == "FeatureReferenceExpression"
            ):
                return None
            return _primary_written_text(node)
        if _expression_operator_tokens(node):
            return None
        following = None
        for key in _EXPRESSION_LADDER_KEYS:
            following = _expression_child(node, key)
            if following is not None:
                break
        if following is None:
            return None
        node = following
    return None


# --- Expression result typing (issues #313, #314) ---------------------------
#
# A grammar argument arrives as the whole operator-precedence ladder: every
# argument is rooted at ``ConditionalExpression`` and bottoms out at
# ``PrimaryExpression``.  The type an argument contributes to a parameter is
# therefore the type of the *expression's result* -- the chain's terminal
# feature (``sensor.ok`` is a Boolean, not a ``Sensor``) or the result of the
# operator that dominates the ladder (``n > 0`` and ``and`` are Booleans) --
# and never the type of some identifier the expression happens to mention.

_EXPRESSION_BOOLEAN_LEVELS: frozenset[str] = frozenset(
    {
        "ImpliesExpression",
        "OrExpression",
        "XorExpression",
        "AndExpression",
        "EqualityExpression",
        "ClassificationExpression",
        "RelationalExpression",
    }
)

_EXPRESSION_LADDER_KEYS: tuple[str, ...] = (
    "operand",
    "implies",
    "or",
    "xor",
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
    "primary",
)

_EXPRESSION_LITERAL_TYPES: dict[str, str] = {
    "LiteralInteger": "Integer",
    "LiteralRational": "Rational",
    "LiteralReal": "Real",
    "LiteralDecimal": "Real",
    "LiteralBoolean": "Boolean",
    "LiteralString": "String",
}


def _expression_child(node: Any, key: str) -> Optional[dict]:
    """Mapping-valued child of an expression node under *key*.

    The grammar carries a single operand in mapping form at most ladder
    levels but in list form at operator-bearing ones, so both shapes are
    accepted.
    """
    if not isinstance(node, dict):
        return None
    value = node.get(key)
    if isinstance(value, dict):
        return value
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict):
                return item
    return None


def _expression_operator_tokens(node: Any) -> list[str]:
    """Operator spellings an expression node writes, in written order."""
    if not isinstance(node, dict):
        return []
    tokens: list[str] = []
    for item in node.get("operator") or []:
        if isinstance(item, str) and item.strip():
            tokens.append(item.strip())
        elif isinstance(item, dict):
            text = item.get("operator") or item.get("text")
            if isinstance(text, str) and text.strip():
                tokens.append(text.strip())
    for item in node.get("operation") or []:
        if isinstance(item, dict):
            text = item.get("operator") or item.get("text")
            if isinstance(text, str) and text.strip():
                tokens.append(text.strip())
    return tokens


def _expression_primary(node: Any) -> Optional[dict]:
    """Deepest ``PrimaryExpression`` reachable through the operator ladder."""
    current = node
    for _ in range(48):
        if not isinstance(current, dict):
            return None
        if current.get("name") == "PrimaryExpression":
            return current
        following = None
        for key in _EXPRESSION_LADDER_KEYS:
            following = _expression_child(current, key)
            if following is not None:
                break
        if following is None:
            return None
        current = following
    return None


def _qualified_name_text(node: Any) -> Optional[str]:
    """``A::b`` text of a ``QualifiedName`` grammar node."""
    if not isinstance(node, dict):
        return None
    names = node.get("names")
    if isinstance(names, list):
        parts = [str(part) for part in names if isinstance(part, (str, int))]
        if parts:
            return "::".join(parts)
    return None


def _feature_reference_head(reference: Any) -> Optional[str]:
    """Written text of a ``FeatureReferenceExpression``'s referenced name."""
    if not isinstance(reference, dict):
        return None
    for member in reference.get("ownedRelationship") or []:
        if not isinstance(member, dict):
            continue
        text = _qualified_name_text(member.get("memberElement"))
        if text:
            return text
    return None


def _chain_text_segments(text: Any) -> list[str]:
    """Segments of a dotted feature-chain text."""
    if not isinstance(text, str):
        return []
    return [part.strip() for part in text.split(".") if part.strip()]


def _chain_segment_texts(primary: Any) -> list[str]:
    """Feature-chain segments a ``PrimaryExpression`` writes after its base.

    A one-hop chain stores the segment in ``FeatureChainMember.memberElement``
    (``sensor.ok``); a longer one nests ``OwnedFeatureChain`` /
    ``FeatureChain`` / ``OwnedFeatureChaining`` (``sensor.sub.ok``).
    """
    if not isinstance(primary, dict):
        return []
    segments: list[str] = []
    for member in primary.get("ownedRelationship1") or []:
        if not isinstance(member, dict):
            continue
        direct = _qualified_name_text(member.get("memberElement"))
        if direct:
            segments.extend(_chain_text_segments(direct))
            continue
        owned = member.get("ownedRelatedElement")
        if owned is None:
            continue
        for chain in _find_named_dicts(owned, "FeatureChain"):
            for chaining in chain.get("ownedRelationship") or []:
                if not isinstance(chaining, dict):
                    continue
                text = _qualified_name_text(chaining.get("chainingFeature"))
                if text:
                    segments.extend(_chain_text_segments(text))
    return segments


def _primary_written_text(primary: Any) -> Optional[str]:
    """Text a ``PrimaryExpression`` writes, for diagnostic naming."""
    if not isinstance(primary, dict):
        return None
    base = primary.get("base")
    reference = base.get("ownedRelationship") if isinstance(base, dict) else None
    if not isinstance(reference, dict):
        return None
    kind = reference.get("name")
    if kind == "FeatureReferenceExpression":
        head = _feature_reference_head(reference)
        if not head:
            return None
        segments = _chain_segment_texts(primary)
        return ".".join([head] + segments) if segments else head
    if kind == "InvocationExpression":
        target = _invocation_target_name(reference)
        return f"{target}(...)" if target else None
    if kind == "SequenceExpression":
        texts = [
            _expression_written_text(element)
            for element in _sequence_element_expressions(reference)
        ]
        return "(" + ", ".join(texts) + ")" if texts else None
    value = reference.get("value")
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _expression_written_text(node: Any) -> str:
    """Diagnostic name for an operator expression's result."""
    text = _primary_written_text(_expression_primary(node))
    return text if text else "expression"


def _member_specialization_names(member: Any) -> list[str]:
    """Names a grammar member specializes (its ``:>`` targets).

    A ``:>`` arm parses as a ``Subsettings`` node whose ``ownedRelationship``
    holds an ``OwnedSubsetting`` per target, each naming its target under
    ``subsettedFeature``.  The plural label is the one the grammar actually
    emits (issue #337 probing); ``Subsetting``/``Subsets`` are kept for the
    spellings used by single-target helpers elsewhere.
    """
    names: list[str] = []
    for label in (
        "Subsettings",
        "Subsetting",
        "Subsets",
        "Redefines",
        "Redefinition",
    ):
        for node in _find_named_dicts(member, label):
            direct = _qualified_name_text(node)
            if direct:
                names.append(direct)
            for qualified in _find_named_dicts(node, "QualifiedName"):
                text = _qualified_name_text(qualified)
                if text:
                    names.append(text)
    return names


def _allocation_definition_ends(allocation: Any) -> list[tuple]:
    """``(end_name, end_type, is_redefinition)`` triples from an allocation
    definition's body.

    The definition's ``end :>> name : Type;`` members parse as
    EndFeatureUsage grammar objects inside the definition body but do not
    load as child elements (only interface ends do, issue #29).  Their
    typings therefore never reach the symbol collection; the checker reads them
    straight from the parsed grammar so `end :>> source : Nope;` is still
    diagnosed.  Typed text is the raw ``: Type`` specialization dump;
    ``is_redefinition`` is True when the end carries a ``:>>`` arm.
    """
    grammar = getattr(allocation, "grammar", None)
    definition = getattr(grammar, "definition", None)
    if definition is None:
        return []
    try:
        d = definition.get_definition()
    except Exception:
        return []
    out: list[tuple] = []

    def _find_end_usages(node: Any) -> None:
        if not isinstance(node, dict):
            return
        name = node.get("name")
        if name == "EndFeatureUsage":
            usage = node.get("usage") or {}
            decl = usage.get("declaration") or {}
            decl_decl = decl.get("declaration") or {}
            ident = decl_decl.get("identification") or {}
            end_name = ident.get("declaredName")
            end_type = None
            spec = decl_decl.get("specialization")
            if isinstance(spec, dict):
                end_type = _end_type_from_spec(spec)
            # The declared name can sit on the prefix chain's identification
            # when the end redefines (`end :>> source : T;` keeps 'source'
            # in the Redefinitions arm, not the identification).
            is_redefinition = False
            if _redefined_name_from_spec(spec):
                is_redefinition = True
                if not end_name:
                    end_name = _redefined_name_from_spec(spec)
            out.append((end_name, end_type, is_redefinition))
            return
        for key, value in node.items():
            if key in ("name", "prefix"):
                continue
            if isinstance(value, dict):
                _find_end_usages(value)
            elif isinstance(value, list):
                for item in value:
                    _find_end_usages(item)

    def _end_type_from_spec(spec: dict) -> Any:
        """The ``: Type`` typing from a FeatureSpecializationPart dict: the
        Typings arm's QualifiedName ``names`` list."""
        for fs in spec.get("specialization") or []:
            rel = fs.get("ownedRelationship") or {}
            typedby = rel.get("typedby") or {}
            for tr in typedby.get("ownedRelationship") or []:
                ort = tr.get("ownedRelationship") or {}
                ftype = ort.get("type") or {}
                inner = ftype.get("type") or {}
                names = inner.get("names")
                if isinstance(names, list) and names:
                    return "::".join(str(n) for n in names)
        return None

    def _redefined_name_from_spec(spec: Any) -> str:
        """The ``:>> name`` redefinition target's first segment.

        The dict shape is ``FeatureSpecialization → ownedRelationship
        (named 'Redefinitions') → ownedRelationship[OwnedRedefinition] →
        redefinedFeature → QualifiedName.names``.
        """
        if not isinstance(spec, dict):
            return None
        for fs in spec.get("specialization") or []:
            red = fs.get("ownedRelationship") or {}
            owned = red.get("ownedRelationship")
            if not isinstance(owned, list):
                continue
            for orr in owned:
                rf = (orr or {}).get("redefinedFeature") or {}
                names = rf.get("names")
                if isinstance(names, list) and names:
                    return str(names[0])
        return None

    _find_end_usages(d)
    return out


def _as_list_dicts(v: Any) -> list:
    """Normalize an optional-dict-or-list relationship field to a list."""
    if isinstance(v, list):
        return [x for x in v if isinstance(x, dict)]
    if isinstance(v, dict):
        return [v]
    return []


def _find_declared_name(d: dict):
    """Bounded search for ``identification.declaredName`` in a usage/
    definition dict (the identification nesting varies by shape)."""
    frontier = [d]
    for _ in range(4):
        nxt = []
        for n in frontier:
            if not isinstance(n, dict):
                continue
            ident = n.get("identification")
            if isinstance(ident, dict):
                name = ident.get("declaredName")
                if name:
                    return name
            for v in n.values():
                if isinstance(v, dict):
                    nxt.append(v)
                elif isinstance(v, list):
                    nxt.extend(x for x in v if isinstance(x, dict))
        frontier = nxt
    return None


def _interface_usage_name(node: dict):
    """Declared name of an ``InterfaceUsage``, or ``None`` when anonymous.

    The name rides ``InterfaceUsage.usage → InterfaceUsageDeclaration.declaration
    → UsageDeclaration.declaration → FeatureDeclaration.identification``, one
    level deeper than a ``ConnectionUsage``, which is why
    ``_find_declared_name``'s bounded walk misses it.  Only the
    ``usage``/``declaration`` spine is followed: a free search would pick up the
    name of an ``end`` nested in an anonymous interface.
    """
    cur = node
    for _ in range(6):
        if not isinstance(cur, dict):
            return None
        if cur.get("declaredName"):
            return cur["declaredName"]
        ident = cur.get("identification")
        if isinstance(ident, dict) and ident.get("declaredName"):
            return ident["declaredName"]
        nxt = cur.get("usage")
        if not isinstance(nxt, dict):
            nxt = cur.get("declaration")
        cur = nxt
        if not isinstance(cur, dict):
            return None
    return None


def _port_direction(port_usage: dict):
    """The explicit direction keyword on a PortUsage dict, if any.

    The prefix chain is
    ``OccurrenceUsagePrefix → BasicUsagePrefix → RefPrefix.direction``
    where ``direction`` is ``{"in": ..., "out": ..., "inout": ...}`` —
    the present keyword is the non-empty string value.
    """
    pre = port_usage.get("prefix")
    while isinstance(pre, dict):
        d = pre.get("direction")
        if isinstance(d, dict):
            for k in ("in", "out", "inout"):
                v = d.get(k)
                if isinstance(v, str) and v.strip():
                    return k
            return None
        pre = pre.get("prefix")
    return None


def _connector_end_chain(end: dict) -> list:
    """Feature-chain segment names of a ConnectorEnd dict."""
    ors = end.get("ownedRelationship") if isinstance(end, dict) else None
    for rel in _as_list_dicts(ors):
        if rel.get("name") != "OwnedReferenceSubsetting":
            continue
        ofc_list = _as_list_dicts(rel.get("ownedRelatedElement"))
        ofc = ofc_list[0] if ofc_list else {}
        if ofc.get("name") != "OwnedFeatureChain":
            continue
        feat = ofc.get("feature") or {}
        names = []
        for chain_rel in _as_list_dicts(feat.get("ownedRelationship")):
            if chain_rel.get("name") != "OwnedFeatureChaining":
                continue
            cf = chain_rel.get("chainingFeature") or {}
            qn = cf.get("names")
            if isinstance(qn, list) and qn:
                names.append(str(qn[-1]))
        return names
    return []


def _feature_chain_tail(chain_rel: dict) -> list:
    """Segment names of one ``OwnedFeatureChaining`` relationship."""
    qn = (chain_rel.get("chainingFeature") or {}).get("names")
    if isinstance(qn, list) and qn:
        return [str(qn[-1])]
    return []


def _interface_end_path(node: dict) -> list:
    """Segment names of an interface end, in either declaration form.

    ``InterfaceEnd`` (the ``interface a.p to b.q`` forms) carries the
    path as an ``OwnedReferenceSubsetting`` on an ``OwnedFeatureChain``,
    exactly like a connector end.  ``DefaultInterfaceEnd`` (the
    ``end p ::> a.p;`` body form) splits the path: the head sits on the
    relationship's ``referencedFeature`` and the tail on the feature
    chain, so the two halves have to be joined.
    """
    if not isinstance(node, dict):
        return []
    if node.get("name") == "InterfaceEnd":
        return _connector_end_chain(node)
    for rel in _find_named_dicts(node, "OwnedReferenceSubsetting"):
        head = []
        rf = rel.get("referencedFeature") or {}
        names = rf.get("names")
        if isinstance(names, list) and names:
            head.append(str(names[-1]))
        tail = []
        for el in _as_list_dicts(rel.get("ownedRelatedElement")):
            if el.get("name") != "OwnedFeatureChain":
                continue
            feat = el.get("feature") or {}
            for chain_rel in _as_list_dicts(feat.get("ownedRelationship")):
                if chain_rel.get("name") == "OwnedFeatureChaining":
                    tail.extend(_feature_chain_tail(chain_rel))
        return head + tail
    return []


def _interface_end_paths(interface: dict) -> list:
    """End paths of one ``InterfaceUsage`` dict, in source order.

    Binary, unary, n-ary and body-declared ends all appear as
    ``InterfaceEnd`` / ``DefaultInterfaceEnd`` nodes somewhere under the
    usage, so the collector walks the subtree and stops at nested
    usages: a nested interface declares its own ends and is checked on
    its own visit.
    """
    paths: list = []

    def walk(node) -> None:
        if isinstance(node, dict):
            nm = node.get("name")
            if nm in ("InterfaceEnd", "DefaultInterfaceEnd"):
                path = _interface_end_path(node)
                if path:
                    paths.append(path)
                return
            if nm in ("InterfaceUsage", "ConnectionUsage") and node is not interface:
                return
            for v in node.values():
                if isinstance(v, (dict, list)):
                    walk(v)
        elif isinstance(node, list):
            for x in node:
                walk(x)

    walk(interface)
    return paths


def _usage_typed_by(usage: dict):
    """The last segment of a usage dict's OwnedFeatureTyping, if any.

    The typing rides the declaration/specialization chain, which
    precedes the body in dict order, so a usage's own typing is found
    before any nested member's typing.
    """
    for rel in _find_named_dicts(usage, "OwnedFeatureTyping"):
        ft = rel.get("type") or {}
        qn = ft.get("type") if isinstance(ft, dict) else None
        if isinstance(qn, dict):
            names = qn.get("names")
            if isinstance(names, list) and names:
                return str(names[-1])
    return None


def _find_payload_parameters(node: Any) -> list:
    """Locate every ``PayloadParameter`` dict in a grammar tree."""
    out: list = []

    def walk(n: Any) -> None:
        if isinstance(n, dict):
            if n.get("name") == "PayloadParameter":
                out.append(n)
            for v in n.values():
                if isinstance(v, (dict, list)):
                    walk(v)
        elif isinstance(n, list):
            for item in n:
                if isinstance(item, (dict, list)):
                    walk(item)

    walk(node)
    return out


def _payload_reference(payload: Any) -> str | None:
    """The name a ``PayloadParameter`` refers to, if any.

    Bare ``accept Sig`` → the OwnedFeatureTyping QualifiedName.
    Guarded ``accept Sig when ...`` → ``identification.declaredName``
    (only when no typing is present — with both, the identification
    is a fresh declaration, not a reference).
    """
    if not isinstance(payload, dict):
        return None
    feature = payload.get("feature") or {}
    rels = feature.get("ownedRelationship")
    rel_list = (
        rels if isinstance(rels, list) else [rels] if isinstance(rels, dict) else []
    )
    for rel in rel_list:
        t = ((rel.get("type") or {}).get("type") or {}) if isinstance(rel, dict) else {}
        names = t.get("names")
        if isinstance(names, list) and names:
            return "::".join(str(n) for n in names)
    if rel_list:
        return None  # typed payload — identification is a declaration
    ident = payload.get("identification")
    if isinstance(ident, dict):
        name = ident.get("declaredName")
        if name:
            return str(name)
    return None


def _payload_bindings(grammar: Any) -> dict[str, str | None]:
    """``name -> declared type`` for every ``accept <name> : <Type>`` payload.

    A transition is not a model element: the loader keeps ``transition …
    accept msg : Signal`` inside the enclosing state's grammar, so the guard
    ``if msg.reading > 0`` is harvested with the state as owner and ``msg``
    never becomes a scope symbol (issue #353).  The payload's declared type
    comes from its ``FeatureTyping`` QualifiedName; an untyped payload maps
    to ``None``.
    """
    if grammar is None:
        return {}
    node = grammar
    if not isinstance(node, dict):
        try:
            node = grammar.get_definition()
        except Exception:
            return {}
    out: dict[str, str | None] = {}
    for payload in _find_payload_parameters(node):
        feature = payload.get("feature") or {}
        ident = feature.get("identification") or {}
        name = ident.get("declaredName") if isinstance(ident, dict) else None
        if not name:
            continue
        type_name: str | None = None
        for rel in _find_named_dicts(payload, "OwnedFeatureTyping"):
            ft = rel.get("type") or {}
            qn = ft.get("type") if isinstance(ft, dict) else None
            if isinstance(qn, dict):
                names = qn.get("names")
                if isinstance(names, list) and names:
                    type_name = "::".join(str(n) for n in names)
                    break
        out[str(name)] = type_name
    return out


def _unresolved_expression_message(plain_ref: str, element: Any) -> str:
    """Diagnostic text for an identifier that resolves nowhere."""
    return (
        f"Unresolved identifier '{plain_ref}' in expression of "
        f"{type(element).__name__} "
        f"'{getattr(element, 'name', None) or '<anonymous>'}'"
    )


def _is_element_ancestor(ancestor: Any, element: Any, limit: int = 200) -> bool:
    """Whether *ancestor* owns *element* in the model tree.

    Used to tell a genuine second finding (two sibling owners reporting the
    same identifier) from one expression seen twice through an ownership
    chain, where the enclosing element harvests the expression its child
    element owns (issue #362).
    """
    if ancestor is None or element is None or ancestor is element:
        return False
    node = getattr(element, "parent", None)
    hops = 0
    while node is not None and hops < limit:
        if node is ancestor:
            return True
        node = getattr(node, "parent", None)
        hops += 1
    return False


def _owned_child_names(element: Any) -> frozenset:
    """Names of the child elements declared in an element's own body."""
    return frozenset(
        child.name
        for child in _as_element_list(getattr(element, "children", None))
        if getattr(child, "name", None)
    )


def _first_declared_name(node: Any, depth: int = 0) -> Optional[str]:
    """First ``declaredName`` inside a grammar subtree, in document order."""
    if depth > 12:
        return None
    if isinstance(node, dict):
        name = node.get("declaredName")
        if isinstance(name, str) and name:
            return name
        for value in node.values():
            if isinstance(value, (dict, list)):
                found = _first_declared_name(value, depth + 1)
                if found:
                    return found
    elif isinstance(node, list):
        for item in node:
            if isinstance(item, (dict, list)):
                found = _first_declared_name(item, depth + 1)
                if found:
                    return found
    return None


def _shallow_declared_name(node: Any, depth: int = 0) -> Optional[str]:
    """``declaredName`` of *node* itself, never of a nested declaration.

    Descends only through the wrapper keys a declaration nests inside
    (``usage``/``definition``/``declaration``), so a member deeper in the
    subtree cannot answer for this node.  Used to decide whether a nested
    member is modeled as a child of the element being walked.
    """
    if depth > 6 or not isinstance(node, dict):
        return None
    ident = node.get("identification")
    if isinstance(ident, dict):
        name = ident.get("declaredName")
        if isinstance(name, str) and name:
            return name
    for key in ("usage", "definition", "declaration"):
        child = node.get(key)
        if isinstance(child, dict):
            found = _shallow_declared_name(child, depth + 1)
            if found:
                return found
    return None


def _find_owned_expressions(
    node: Any, owned_names: frozenset = frozenset()
) -> list[dict]:
    """Locate every ``OwnedExpression`` dict in a grammar definition tree.

    A nested usage that carries its own body *and* declares one of this
    element's children is skipped (issue #60): that child is walked in its own
    namespace, so descending into it here made the enclosing requirement
    re-report every identifier of its contents, one finding per expression and
    a second one per owner.
    """
    out: list[dict] = []

    def walk(n: Any, is_root: bool = False) -> None:
        if isinstance(n, dict):
            if n.get("name") == "OwnedExpression":
                out.append(n)
                return
            # Issue #130: a nested member that is modeled as a child of this
            # element (it now reaches `children` whether or not it declares a
            # body) is walked in its own namespace, so descending into it here
            # made the enclosing element re-report its identifiers.  A
            # body-bearing member is matched on any declared name in its
            # subtree (original #60 rule); a bodyless one must match on its
            # own declaration only, or an unrelated expression deeper in the
            # tree would be dropped.
            if not is_root and owned_names:
                if "body" in n:
                    declared = _first_declared_name(n)
                else:
                    declared = _shallow_declared_name(n)
                if declared is not None and declared in owned_names:
                    return
            for v in n.values():
                if isinstance(v, (dict, list)):
                    walk(v)
        elif isinstance(n, list):
            for item in n:
                if isinstance(item, (dict, list)):
                    walk(item)

    walk(node, True)
    return out


# ---------------------------------------------------------------------------
# Expression type checking & static evaluation (v0.55.0 — Phase C)
# ---------------------------------------------------------------------------

# Dimension-annotated *Value / *Unit definition names extracted from the
# bundled ISQ library docs (``quantity dimension: L^1*M^1*T^-2``).  Built
# once and cached at module level.
_DIMENSION_RE = re.compile(r"quantity\s+dimension:\s*(.+)$", re.MULTILINE)
_DEF_BLOCK_RE = re.compile(r"attribute def (\w+)\s*[^{]*\{")
_ALIAS_RE = re.compile(r"alias\s+(\w+)\s+for\s+(\w+);")

_dimension_index_cache: Optional[dict[str, str]] = None


def _build_dimension_index() -> dict[str, str]:
    """Map library *Value/*Unit definition names → dimension strings.

    Dimension strings look like ``L^1``, ``M^1``, ``1`` (dimensionless),
    or products ``L^1*M^1*T^-2``.
    """
    global _dimension_index_cache
    if _dimension_index_cache is not None:
        return _dimension_index_cache

    index: dict[str, str] = {}
    root = LibrarySymbolIndex._default_library_root()
    if root is None or not root.is_dir():
        _dimension_index_cache = {}
        return index

    for filepath in root.rglob("*.sysml"):
        try:
            src = filepath.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        file_dims: dict[str, str] = {}
        for m in _DEF_BLOCK_RE.finditer(src):
            start = m.end() - 1
            depth, i = 0, start
            while i < len(src) and i - start < 2000:
                if src[i] == "{":
                    depth += 1
                elif src[i] == "}":
                    depth -= 1
                    if depth == 0:
                        break
                i += 1
            block = src[start:i]
            if len(block) > 1500:
                continue
            dm = _DIMENSION_RE.search(block)
            if dm:
                file_dims.setdefault(m.group(1), dm.group(1).strip())
        for name, dim in file_dims.items():
            index.setdefault(name, dim)
        # Aliases inherit the dimension of their target
        for m in _ALIAS_RE.finditer(src):
            target = m.group(2)
            if target in file_dims:
                index.setdefault(m.group(1), file_dims[target])

    _dimension_index_cache = index
    return index


def _parse_dimension(dim: Optional[str]) -> Optional[dict[str, int]]:
    """Parse ``L^1*M^1*T^-2`` → ``{'L': 1, 'M': 1, 'T': -2}``.

    Returns ``{}`` for dimensionless (``1``), None when unparseable.
    """
    if dim is None:
        return None
    dim = dim.strip().rstrip(".")
    if not dim:
        return None
    if dim == "1":
        return {}
    dims: dict[str, int] = {}
    for factor in dim.split("*"):
        factor = factor.strip()
        if not factor:
            continue
        if "^" in factor:
            base, exp = factor.split("^", 1)
            try:
                dims[base.strip()] = int(exp.strip())
            except ValueError:
                return None
        elif re.fullmatch(r"[A-Za-z]+", factor):
            dims[factor] = 1
        else:
            return None
    return dims


def _dims_mul(a: dict[str, int], b: dict[str, int]) -> dict[str, int]:
    """Multiply two dimension dicts (add exponents, drop zeros)."""
    out = dict(a)
    for k, v in b.items():
        out[k] = out.get(k, 0) + v
    return {k: v for k, v in out.items() if v != 0}


def _dims_div(a: dict[str, int], b: dict[str, int]) -> dict[str, int]:
    """Divide two dimension dicts (subtract exponents, drop zeros)."""
    out = dict(a)
    for k, v in b.items():
        out[k] = out.get(k, 0) - v
    return {k: v for k, v in out.items() if v != 0}


def _dimension_to_pint(dims: Optional[dict[str, int]]) -> Optional[Any]:
    """Map a SysML dimension dict to a pint dimensionality.

    Uses pint's base dimensions: L→length, M→mass, T→time,
    I→current, Θ→temperature, J→luminous intensity, N→substance.
    """
    if dims is None:
        return None
    try:
        import pint
    except ImportError:  # pragma: no cover
        return None
    base_map = {
        "L": "[length]",
        "M": "[mass]",
        "T": "[time]",
        "I": "[current]",
        "Θ": "[temperature]",
        "theta": "[temperature]",
        "J": "[luminosity]",
        "N": "[substance]",
    }
    try:
        result = None
        for base, exp in dims.items():
            unit = base_map.get(base)
            if unit is None:
                return None
            term = pint.Unit(unit) ** exp
            result = term if result is None else result * term
        return result if result is not None else pint.Unit("")
    except Exception:
        return None


def _numeric_types() -> frozenset[str]:
    """Simple names of numeric scalar types."""
    return frozenset(
        {
            "Integer",
            "Natural",
            "Positive",
            "Nonnegative",
            "Negative",
            "Nonpositive",
            "Rational",
            "Real",
            "Number",
            "Complex",
            "UnlimitedNatural",
        }
    )


def _string_types() -> frozenset[str]:
    return frozenset({"String"})


def _boolean_types() -> frozenset[str]:
    return frozenset({"Boolean"})


class _Operand:
    """Classification of one operand in a binary/unary expression."""

    __slots__ = ("kind", "type_name", "dimension", "literal_value", "literal_is_int")

    def __init__(
        self,
        kind: str,
        type_name: Optional[str] = None,
        dimension: Optional[dict[str, int]] = None,
        literal_value: Any = None,
        literal_is_int: bool = False,
    ) -> None:
        self.kind = kind  # "literal_int" | "literal_float" | "literal_string" |
        # "literal_bool" | "typed" | "chain" | "invocation" | "unknown"
        self.type_name = type_name
        self.dimension = dimension
        self.literal_value = literal_value
        self.literal_is_int = literal_is_int

    @property
    def is_numeric_literal(self) -> bool:
        return self.kind in ("literal_int", "literal_float")

    @property
    def is_numeric(self) -> bool:
        if self.is_numeric_literal:
            return True
        if self.kind == "typed" and self.type_name in _numeric_types():
            return True
        if self.kind == "typed" and self.dimension is not None:
            # Quantity values are numeric
            return True
        return False

    @property
    def is_string(self) -> bool:
        return self.kind == "literal_string" or (
            self.kind == "typed" and self.type_name in _string_types()
        )

    @property
    def is_boolean(self) -> bool:
        return self.kind == "literal_bool" or (
            self.kind == "typed" and self.type_name in _boolean_types()
        )

    @property
    def is_ordered(self) -> bool:
        return self.is_numeric or self.is_string


class ExpressionTypeChecker:
    """Operand type compatibility and unit-dimension safety for expressions.

    Shares the identifier-extraction layer with Phase B but resolves each
    operand to a *category* (numeric / string / boolean / quantity /
    unknown) and validates operator combinations.
    """

    # operator -> rule key
    _ARITHMETIC = frozenset({"+", "-", "*", "/", "%", "**", "^"})
    _RELATIONAL = frozenset({"<", ">", "<=", ">="})
    _EQUALITY = frozenset({"==", "!=", "===", "!==", ":=", "=?", ":>=", ":>"})
    _LOGICAL = frozenset({"and", "or", "xor", "implies", "&", "|", "&&"})
    _RANGE = frozenset({".."})

    def __init__(
        self,
        analyzer: "SemanticAnalyzer",
        symtab: SymbolTable,
        lib_roots: list[Path] | None = None,
    ) -> None:
        self._analyzer = analyzer
        self._symtab = symtab
        self._lib_roots = lib_roots
        self._dimensions = _build_dimension_index()

    # -- public API ----------------------------------------------------------

    def check(self, model: Any) -> list[SemanticIssue]:
        """Run type-compatibility checks over all expression owners."""
        issues: list[SemanticIssue] = []
        self._walk_owners(model, issues, [], units_only=False)
        return issues

    def check_units(self, model: Any) -> list[SemanticIssue]:
        """Run unit-dimension checks only."""
        issues: list[SemanticIssue] = []
        self._walk_owners(model, issues, [], units_only=True)
        return issues

    # -- internals -----------------------------------------------------------

    def _walk_owners(
        self,
        element: Any,
        issues: list[SemanticIssue],
        scope_path: list[str],
        units_only: bool,
    ) -> None:
        if element is None:
            return
        name = getattr(element, "name", None)
        elem_type = type(element).__name__
        is_container = owns_namespace(element)
        child_scope = scope_path
        if is_container and name is not None and elem_type != "Model":
            child_scope = scope_path + [name]

        if units_only and elem_type not in _UNIT_CHECK_OWNERS:
            pass
        elif (not units_only and elem_type in _EXPRESSION_OWNER_TYPES) or (
            units_only and elem_type in _UNIT_CHECK_OWNERS
        ):
            grammar = getattr(element, "grammar", None)
            if grammar is not None:
                try:
                    grammar_def = grammar.get_definition()
                except Exception:
                    grammar_def = None
                if grammar_def is not None:
                    for expr in _find_owned_expressions(
                        grammar_def, _owned_child_names(element)
                    ):
                        self._check_expression(
                            expr, element, scope_path, issues, units_only
                        )

        for child in getattr(element, "children", []):
            self._walk_owners(child, issues, child_scope, units_only)

    def _check_expression(
        self,
        expr_dict: dict,
        element: Any,
        scope_path: list[str],
        issues: list[SemanticIssue],
        units_only: bool,
    ) -> None:
        """Check one OwnedExpression dict against operator rules."""
        expr = expr_dict.get("expression")
        if not isinstance(expr, dict):
            return
        nce = self._first_operand(expr)
        if nce is None:
            return
        self._check_nce(nce, element, scope_path, issues, units_only)

    # -- layer navigation -----------------------------------------------

    def _first_operand(self, node: Any) -> Optional[dict]:
        """Return the top expression-layer dict (Conditional or NCE)."""
        if not isinstance(node, dict):
            return None
        return node

    def _check_nce(
        self,
        node: dict,
        element: Any,
        scope_path: list[str],
        issues: list[SemanticIssue],
        units_only: bool,
    ) -> None:
        """Walk NullCoalescing → Implies → Or → Xor → And → Equality → …."""
        if not isinstance(node, dict):
            return
        name = node.get("name")
        if name == "ConditionalExpression":
            for operand in node.get("operand", []) or []:
                self._check_nce(operand, element, scope_path, issues, units_only)
            return
        if name == "OwnedExpression":
            inner = node.get("expression")
            if isinstance(inner, dict):
                self._check_nce(inner, element, scope_path, issues, units_only)
            return
        if name == "NullCoalescingExpression":
            pairs = zip(node.get("operator", []), node.get("operand", []))
            for op, rhs in pairs:
                self._binary(
                    op,
                    node.get("implies"),
                    rhs,
                    element,
                    scope_path,
                    issues,
                    units_only,
                )
            implies = node.get("implies")
            if isinstance(implies, dict):
                self._check_level(
                    implies, "implies", element, scope_path, issues, units_only
                )
        elif name == "ImpliesExpression":
            self._check_level(node, "implies", element, scope_path, issues, units_only)
        elif name == "OrExpression":
            self._check_level(node, "or", element, scope_path, issues, units_only)
        elif name == "XorExpression":
            self._check_level(node, "xor", element, scope_path, issues, units_only)
        elif name == "AndExpression":
            self._check_level(node, "and", element, scope_path, issues, units_only)
        elif name == "EqualityExpression":
            self._check_equality(node, element, scope_path, issues, units_only)
        elif name == "ClassificationExpression":
            rel = node.get("relational")
            if isinstance(rel, dict):
                self._check_relational(rel, element, scope_path, issues, units_only)
            # postfix ops (istype/hastype/@@/@) — operand type preserved
        elif name == "RangeExpression":
            self._check_range(node, element, scope_path, issues, units_only)
        elif name == "AdditiveExpression":
            self._check_additive(node, element, scope_path, issues, units_only)
        elif name == "MultiplicativeExpression":
            self._check_multiplicative(node, element, scope_path, issues, units_only)
        elif name == "ExponentiationExpression":
            self._check_exponentiation(node, element, scope_path, issues, units_only)
        elif name == "UnaryExpression":
            self._check_unary(node, element, scope_path, issues, units_only)
        elif name == "ExtentExpression":
            primary = node.get("primary")
            if isinstance(primary, dict):
                self._check_primary_postfix(
                    primary, element, scope_path, issues, units_only
                )
        elif name == "PrimaryExpression":
            self._check_primary_postfix(node, element, scope_path, issues, units_only)

    def _check_level(
        self,
        node: dict,
        op_key: str,
        element: Any,
        scope_path: list[str],
        issues: list[SemanticIssue],
        units_only: bool,
    ) -> None:
        """Shared walker for implies/or/xor/and layers.

        Two shapes occur: keyword-chain layers keep ``operator``/``operand``
        lists (or/xor/implies), and the and layer keeps an ``operation``
        list of ``AndOperand`` dicts.  Both are checked here.
        """
        child_key = {"implies": "or", "or": "xor", "xor": "and", "and": "equality"}[
            op_key
        ]
        child = node.get(child_key)
        if isinstance(child, dict):
            self._check_nce(child, element, scope_path, issues, units_only)
        if units_only:
            return
        # Form 1: operator/operand lists (or/xor/implies; and since v0.55)
        operator = node.get("operator", [])
        operands = node.get("operand", [])
        if operator and operands:
            lhs = child if isinstance(child, dict) else None
            for op, rhs in zip(operator, operands):
                self._check_logical_pair(op, lhs, rhs, element, scope_path, issues)
            for rhs in operands:
                if isinstance(rhs, dict):
                    self._check_nce(rhs, element, scope_path, issues, units_only)
        # Form 2: operation list of *Operand dicts (and: AndOperand; used when
        # the visitor emits the EqualityExpressionReference membership form)
        for op_dict in node.get("operation", []) or []:
            if not isinstance(op_dict, dict):
                continue
            op = op_dict.get("operator")
            rhs = op_dict.get("operand")
            if (
                isinstance(rhs, dict)
                and rhs.get("name") == "EqualityExpressionReference"
            ):
                member = rhs.get("ownedRelationship")
                if isinstance(member, dict):
                    rhs = member.get("ownedRelatedElement")
            self._check_logical_pair(op, child, rhs, element, scope_path, issues)
            if isinstance(rhs, dict):
                self._check_nce(rhs, element, scope_path, issues, units_only)

    def _check_equality(
        self,
        node: dict,
        element: Any,
        scope_path: list[str],
        issues: list[SemanticIssue],
        units_only: bool,
    ) -> None:
        cls = node.get("classification")
        if isinstance(cls, dict):
            rel = cls.get("relational")
            if isinstance(rel, dict):
                self._check_relational(rel, element, scope_path, issues, units_only)
        if units_only:
            return
        operator = node.get("operation", [])
        lhs = cls if isinstance(cls, dict) else None
        for op_dict in operator:
            if not isinstance(op_dict, dict):
                continue
            op = op_dict.get("operator")
            rhs = op_dict.get("operand")
            if op in ("==", "!=", "===", "!=="):
                self._check_equality_pair(op, lhs, rhs, element, scope_path, issues)
            elif isinstance(rhs, dict):
                self._check_nce(rhs, element, scope_path, issues, units_only)

    def _check_relational(
        self,
        node: dict,
        element: Any,
        scope_path: list[str],
        issues: list[SemanticIssue],
        units_only: bool,
    ) -> None:
        rng = node.get("range")
        if isinstance(rng, dict):
            self._check_range(rng, element, scope_path, issues, units_only)
        if units_only:
            return
        for op_dict in node.get("operation", []):
            if not isinstance(op_dict, dict):
                continue
            op = op_dict.get("operator")
            rhs = op_dict.get("operand")
            if op in _RELATIONAL_OPS:
                self._check_relational_pair(op, rng, rhs, element, scope_path, issues)
            else:
                if isinstance(rhs, dict):
                    # classification-expression operator (istype etc.)
                    self._check_nce(rhs, element, scope_path, issues, units_only)

    def _check_range(
        self,
        node: dict,
        element: Any,
        scope_path: list[str],
        issues: list[SemanticIssue],
        units_only: bool,
    ) -> None:
        additive = node.get("additive")
        if isinstance(additive, dict):
            self._check_additive(additive, element, scope_path, issues, units_only)
        operand = node.get("operand")
        if isinstance(operand, dict):
            self._check_additive(operand, element, scope_path, issues, units_only)
        if units_only or node.get("operator") is None:
            return
        # range: both bounds must be ordered/numeric
        lo = self._classify_operand(operand, scope_path)
        hi = (
            self._classify_operand(operand, scope_path)
            if operand is node.get("operand")
            else lo
        )

    def _check_additive(
        self,
        node: dict,
        element: Any,
        scope_path: list[str],
        issues: list[SemanticIssue],
        units_only: bool,
    ) -> None:
        mult = node.get("multiplicitive")
        if isinstance(mult, dict):
            self._check_multiplicative(mult, element, scope_path, issues, units_only)
        for op_dict in node.get("operation", []):
            if not isinstance(op_dict, dict):
                continue
            op = op_dict.get("operator")
            rhs = op_dict.get("operand")
            self._check_arithmetic_pair(
                op, mult, rhs, element, scope_path, issues, units_only
            )

    def _check_multiplicative(
        self,
        node: dict,
        element: Any,
        scope_path: list[str],
        issues: list[SemanticIssue],
        units_only: bool,
    ) -> None:
        exp = node.get("exponential")
        if isinstance(exp, dict):
            self._check_exponentiation(exp, element, scope_path, issues, units_only)
        for op_dict in node.get("operation", []):
            if not isinstance(op_dict, dict):
                continue
            op = op_dict.get("operator")
            rhs = op_dict.get("operand")
            self._check_multiplicative_pair(
                op, exp, rhs, element, scope_path, issues, units_only
            )

    def _check_exponentiation(
        self,
        node: dict,
        element: Any,
        scope_path: list[str],
        issues: list[SemanticIssue],
        units_only: bool,
    ) -> None:
        unary = node.get("unary")
        if isinstance(unary, dict):
            self._check_unary(unary, element, scope_path, issues, units_only)
        for op_dict in node.get("operation", []):
            if not isinstance(op_dict, dict):
                continue
            op = op_dict.get("operator")
            rhs = op_dict.get("operand")
            if op in ("**", "^") and not units_only:
                self._check_power_pair(op, unary, rhs, element, scope_path, issues)
            elif isinstance(rhs, dict):
                # exponent rhs is an ExponentiationExpression dict
                self._check_exponentiation(rhs, element, scope_path, issues, units_only)

    def _check_unary(
        self,
        node: dict,
        element: Any,
        scope_path: list[str],
        issues: list[SemanticIssue],
        units_only: bool,
    ) -> None:
        extent = node.get("extent")
        if isinstance(extent, dict):
            primary = extent.get("primary")
            if isinstance(primary, dict):
                self._check_primary_postfix(
                    primary, element, scope_path, issues, units_only
                )
        op = node.get("operator")
        if op and not units_only:
            operand = self._classify_operand(extent, scope_path)
            if op == "not":
                cat = self._category_from_operand(operand)
                if cat not in ("unknown", "unknown_type", "boolean"):
                    issues.append(
                        SemanticIssue(
                            severity="error",
                            code="OPERAND_TYPE_MISMATCH",
                            message=f"Unary operator 'not' requires a boolean operand; "
                            f"got '{cat}'",
                            element=element,
                            reference="not",
                        )
                    )
            elif op in ("-", "+"):
                cat = self._category_from_operand(operand)
                if cat in ("boolean", "string"):
                    issues.append(
                        SemanticIssue(
                            severity="error",
                            code="OPERAND_TYPE_MISMATCH",
                            message=f"Unary operator '{op}' requires a numeric "
                            f"operand; got '{cat}'",
                            element=element,
                            reference=str(op),
                        )
                    )

    # -- pair checks ------------------------------------------------------

    def _check_logical_pair(self, op, lhs, rhs, element, scope_path, issues) -> None:
        lhs_cat = self._category_of_operand(lhs, scope_path)
        rhs_cat = self._category_of_operand(rhs, scope_path)
        for cat, label in ((lhs_cat, "left"), (rhs_cat, "right")):
            if cat in ("boolean", "unknown"):
                continue
            issues.append(
                SemanticIssue(
                    severity="error",
                    code="OPERAND_TYPE_MISMATCH",
                    message=f"Logical operator '{op}' requires boolean operands; "
                    f"{label} operand has type category '{cat}'",
                    element=element,
                    reference=str(op),
                )
            )

    def _check_equality_pair(self, op, lhs, rhs, element, scope_path, issues) -> None:
        lhs_cat = self._category_of_operand(lhs, scope_path)
        rhs_cat = self._category_of_operand(rhs, scope_path)
        if "unknown" in (lhs_cat, rhs_cat):
            return
        if lhs_cat == rhs_cat:
            return
        # bool vs non-bool is always a bug
        if {lhs_cat, rhs_cat} & {"boolean"} and {lhs_cat, rhs_cat} - {"boolean"}:
            issues.append(
                SemanticIssue(
                    severity="error",
                    code="OPERAND_TYPE_MISMATCH",
                    message=f"Equality operator '{op}' compares boolean with "
                    f"'{rhs_cat if lhs_cat == 'boolean' else lhs_cat}'",
                    element=element,
                    reference=str(op),
                )
            )

    def _check_relational_pair(self, op, lhs, rhs, element, scope_path, issues) -> None:
        lhs_cat = self._category_of_operand(lhs, scope_path)
        rhs_cat = self._category_of_operand(rhs, scope_path)
        for cat in (lhs_cat, rhs_cat):
            if cat == "unknown" or cat == "unknown_type":
                continue
            if cat not in ("numeric", "quantity", "string"):
                issues.append(
                    SemanticIssue(
                        severity="error",
                        code="OPERAND_TYPE_MISMATCH",
                        message=f"Relational operator '{op}' requires ordered "
                        f"(numeric/string/quantity) operands; got '{cat}'",
                        element=element,
                        reference=str(op),
                    )
                )

    def _check_arithmetic_pair(
        self, op, lhs, rhs, element, scope_path, issues, units_only
    ) -> None:
        lhs_cat = self._category_of_operand(lhs, scope_path)
        rhs_cat = self._category_of_operand(rhs, scope_path)
        if op == "+":
            ok = {"numeric", "quantity", "unknown", "unknown_type"}
            string_ok = ok | {"string"}
            valid = string_ok if units_only is False else ok
            if lhs_cat in ("boolean",) or rhs_cat in ("boolean",):
                self._emit_mismatch(op, lhs_cat, rhs_cat, element, issues)
                return
            if lhs_cat == "string" and rhs_cat == "string":
                return
            if lhs_cat not in ok or rhs_cat not in ok:
                if "string" in (lhs_cat, rhs_cat) and "numeric" in (lhs_cat, rhs_cat):
                    self._emit_mismatch(op, lhs_cat, rhs_cat, element, issues)
            self._check_unit_dimensions(op, lhs, rhs, element, scope_path, issues)
            return
        if op in ("-",):
            for cat in (lhs_cat, rhs_cat):
                if cat in ("boolean", "string"):
                    self._emit_mismatch(op, lhs_cat, rhs_cat, element, issues)
            self._check_unit_dimensions(op, lhs, rhs, element, scope_path, issues)
            return

    def _check_multiplicative_pair(
        self, op, lhs, rhs, element, scope_path, issues, units_only
    ) -> None:
        lhs_cat = self._category_of_operand(lhs, scope_path)
        rhs_cat = self._category_of_operand(rhs, scope_path)
        if lhs_cat in ("boolean", "string") or rhs_cat in ("boolean", "string"):
            if op in ("*", "/", "%"):
                self._emit_mismatch(op, lhs_cat, rhs_cat, element, issues)
        self._check_unit_dimensions(op, lhs, rhs, element, scope_path, issues)

    def _check_power_pair(self, op, lhs, rhs, element, scope_path, issues) -> None:
        lhs_cat = self._category_of_operand(lhs, scope_path)
        rhs_cat = self._category_of_operand(rhs, scope_path)
        if lhs_cat in ("boolean", "string") or rhs_cat in ("boolean", "string"):
            self._emit_mismatch(op, lhs_cat, rhs_cat, element, issues)

    # -- unit-dimension derivation (Goal 10) ---------------------------------

    def check_derivations(self, model: Any) -> list[SemanticIssue]:
        """Derive ``*`` / ``/`` dimension algebra and compare with typing.

        For every expression owner whose declared type carries a known
        quantity dimension (library ``*Value`` / ``*Unit`` definitions),
        the initializer's dimension is derived algebraically:

        - ``a * b`` adds exponents, ``a / b`` subtracts them
        - ``a ** n`` (literal integer ``n``) multiplies them
        - ``+`` / ``-`` chains require equal operand dimensions
        - dimensionless literals are the multiplicative identity

        A mismatch between the derived dimension and the declared
        typing is reported as ``UNIT_DIMENSION_DERIVATION_MISMATCH``.
        Conservative skips: any operand with unknown dimension, non-
        literal exponents, ``%``, boolean/string/relational levels,
        and initializers with no quantity-typed operand at all (a bare
        literal like ``= 70`` cannot reveal its intended unit).
        """
        issues: list[SemanticIssue] = []
        self._walk_derivation_owners(model, issues, [])
        return issues

    def _walk_derivation_owners(
        self,
        element: Any,
        issues: list[SemanticIssue],
        scope_path: list[str],
    ) -> None:
        if element is None:
            return
        name = getattr(element, "name", None)
        elem_type = type(element).__name__
        is_container = owns_namespace(element)
        child_scope = scope_path
        if is_container and name is not None and elem_type != "Model":
            child_scope = scope_path + [name]

        if elem_type in _EXPRESSION_OWNER_TYPES:
            grammar = getattr(element, "grammar", None)
            if grammar is not None:
                typed = getattr(element, "typed_by_name", None)
                if typed:
                    declared = self._declared_dimension(str(typed))
                    if declared is not None:
                        try:
                            grammar_def = grammar.get_definition()
                        except Exception:
                            grammar_def = None
                        if grammar_def is not None:
                            for expr in _find_owned_expressions(
                                grammar_def, _owned_child_names(element)
                            ):
                                self._check_derivation(
                                    expr,
                                    element,
                                    str(typed),
                                    declared,
                                    scope_path,
                                    issues,
                                )

        for child in getattr(element, "children", []):
            self._walk_derivation_owners(child, issues, child_scope)

    def _declared_dimension(self, type_name: str) -> Optional[dict[str, int]]:
        """Dimension dict for a declared type name, or None when unknown."""
        dim_str = self._dimensions.get(type_name)
        if not dim_str:
            simple = type_name.rsplit("::", 1)[-1]
            dim_str = self._dimensions.get(simple)
        if not dim_str:
            return None
        return _parse_dimension(dim_str)

    def _check_derivation(
        self,
        expr_dict: dict,
        element: Any,
        type_name: str,
        declared: dict[str, int],
        scope_path: list[str],
        issues: list[SemanticIssue],
    ) -> None:
        node = expr_dict.get("expression")
        if not isinstance(node, dict):
            return
        derived, contributed = self._derive_dimension(node, scope_path)
        if derived is None or not contributed:
            return
        if derived != declared:
            issues.append(
                SemanticIssue(
                    severity="error",
                    code="UNIT_DIMENSION_DERIVATION_MISMATCH",
                    message=(
                        f"Initializer of '{getattr(element, 'name', '?')}' derives "
                        f"dimension '{_format_dimension(derived)}' but declared type "
                        f"'{type_name}' has dimension '{_format_dimension(declared)}'"
                    ),
                    element=element,
                    reference=_format_dimension(declared),
                )
            )

    def _derive_dimension(
        self,
        node: Any,
        scope_path: list[str],
    ) -> tuple:
        """Algebraically derive the dimension of an expression dict.

        Returns ``(dims, contributed)`` where ``dims`` is ``None`` when
        the expression is not statically derivable and ``contributed``
        is True when at least one quantity-typed operand was seen
        (bare-literal initializers stay silent).
        """
        if not isinstance(node, dict):
            return (None, False)
        name = node.get("name")

        if name == "OwnedExpression":
            return self._derive_dimension(node.get("expression"), scope_path)
        if name == "ConditionalExpression":
            operands = node.get("operand", []) or []
            if len(operands) != 1:
                return (None, False)
            return self._derive_dimension(operands[0], scope_path)

        # Operator-less levels are pure wrappers (the visitor always
        # emits the full NullCoalescing → Implies → … chain); with an
        # operator present the level is boolean-valued — not derivable.
        if name == "NullCoalescingExpression":
            if node.get("operator"):
                return (None, False)
            return self._derive_dimension(node.get("implies"), scope_path)
        if name in (
            "ImpliesExpression",
            "OrExpression",
            "XorExpression",
            "AndExpression",
        ):
            if node.get("operator") or node.get("operand") or node.get("operation"):
                return (None, False)
            child_key = {
                "ImpliesExpression": "or",
                "OrExpression": "xor",
                "XorExpression": "and",
                "AndExpression": "equality",
            }[name]
            return self._derive_dimension(node.get(child_key), scope_path)
        if name == "EqualityExpression":
            if node.get("operation"):
                return (None, False)
            return self._derive_dimension(node.get("classification"), scope_path)
        if name == "ClassificationExpression":
            if node.get("operator"):
                return (None, False)
            return self._derive_dimension(node.get("relational"), scope_path)
        if name == "RelationalExpression":
            if node.get("operation"):
                return (None, False)
            return self._derive_dimension(node.get("range"), scope_path)

        if name == "RangeExpression":
            if node.get("operator"):
                return (None, False)  # a .. b — bounds may differ
            return self._derive_dimension(node.get("additive"), scope_path)

        if name == "AdditiveExpression":
            dims, contributed = self._derive_dimension(
                node.get("multiplicitive"), scope_path
            )
            for op_dict in node.get("operation", []) or []:
                if not isinstance(op_dict, dict):
                    continue
                op = op_dict.get("operator")
                rhs, c = self._derive_dimension(op_dict.get("operand"), scope_path)
                if op not in ("+", "-") or dims is None or rhs is None or dims != rhs:
                    return (None, False)
                contributed = contributed or c
            return (dims, contributed)

        if name == "MultiplicativeExpression":
            dims, contributed = self._derive_dimension(
                node.get("exponential"), scope_path
            )
            for op_dict in node.get("operation", []) or []:
                if not isinstance(op_dict, dict):
                    continue
                op = op_dict.get("operator")
                rhs, c = self._derive_dimension(op_dict.get("operand"), scope_path)
                if dims is None or rhs is None:
                    return (None, False)
                contributed = contributed or c
                if op == "*":
                    dims = _dims_mul(dims, rhs)
                elif op == "/":
                    dims = _dims_div(dims, rhs)
                else:  # '%' and anything else — not derivable
                    return (None, False)
            return (dims, contributed)

        if name == "ExponentiationExpression":
            dims, contributed = self._derive_dimension(node.get("unary"), scope_path)
            if dims is None:
                return (None, False)
            # Two shapes: parallel operator/operand lists (visitor form)
            # or operation entries with nested operator/operand dicts.
            operator_list = node.get("operator")
            if isinstance(operator_list, list) and operator_list:
                operand_list = node.get("operand", []) or []
                for op, rhs_node in zip(operator_list, operand_list):
                    if op not in ("**", "^"):
                        return (None, False)
                    exponent = const_fold(rhs_node)
                    if not isinstance(exponent, int) or isinstance(exponent, bool):
                        return (None, False)
                    dims = {k: v * exponent for k, v in dims.items()}
                return (dims, contributed)
            for op_dict in node.get("operation", []) or []:
                if not isinstance(op_dict, dict):
                    continue
                op = op_dict.get("operator")
                rhs_node = op_dict.get("operand")
                if op not in ("**", "^"):
                    return (None, False)
                exponent = const_fold(rhs_node)
                if not isinstance(exponent, int) or isinstance(exponent, bool):
                    return (None, False)
                dims = {k: v * exponent for k, v in dims.items()}
            return (dims, contributed)

        if name == "UnaryExpression":
            op = node.get("operator")
            if op and op not in ("-", "+"):
                return (None, False)  # 'not' etc. — boolean
            return self._derive_leaf(node.get("extent"), scope_path)

        if name in ("ExtentExpression", "PrimaryExpression", "BaseExpression"):
            return self._derive_leaf(node, scope_path)

        # Leaf nodes (FeatureReferenceExpression etc.)
        return self._derive_leaf(node, scope_path)

    def _derive_leaf(self, node: Any, scope_path: list[str]) -> tuple:
        """Dimension of a leaf operand: literal, typed reference or unwrap."""
        if not isinstance(node, dict):
            return (None, False)
        if node.get("name") in ("LiteralInteger", "LiteralReal", "LiteralInfinity"):
            return ({}, False)
        dims = self._dimension_of_operand(node, scope_path)
        if dims is not None:
            return (dims, True)
        # Parenthesized / wrapped operands: descend through wrapper keys
        for key in ("primary", "base", "expression", "ownedRelationship"):
            child = node.get(key)
            if isinstance(child, dict):
                result = self._derive_dimension(child, scope_path)
                if result[0] is not None:
                    return result
        return (None, False)

    # -- unit dimension safety ---------------------------------------------

    def _check_unit_dimensions(self, op, lhs, rhs, element, scope_path, issues) -> None:
        """Verify dimensional compatibility of a binary arithmetic pair.

        Rules:
        - ``+`` / ``-``: dimensions must be EQUAL (or unknown) — adding
          ``[m]`` to ``[kg]`` is an error; ``[m] + 5`` is dimensionless-extended
          and allowed
        - ``*`` / ``/``: any dimension combination is type-sound (produces
          derived dimensions); only zero-dimensional-vs-quantity mixes are OK
        """
        if op not in ("+", "-", "*", "/", "%"):
            return
        lhs_dim = self._dimension_of_operand(lhs, scope_path)
        rhs_dim = self._dimension_of_operand(rhs, scope_path)
        if lhs_dim is None or rhs_dim is None:
            return
        if op in ("+", "-"):
            if lhs_dim != rhs_dim:
                lhs_txt = _format_dimension(lhs_dim)
                rhs_txt = _format_dimension(rhs_dim)
                issues.append(
                    SemanticIssue(
                        severity="error",
                        code="UNIT_DIMENSION_MISMATCH",
                        message=f"Operator '{op}' combines incompatible unit dimensions "
                        f"'{lhs_txt}' and '{rhs_txt}'",
                        element=element,
                        reference=_format_dimension(rhs_dim),
                    )
                )

    def _dimension_of_operand(self, node, scope_path):
        """Retrieve the pint dimensionality of an operand node, if any."""
        if not isinstance(node, dict):
            return None
        cat = self._classify_operand(node, scope_path)
        if cat.kind == "typed":
            type_name = cat.type_name
            if type_name:
                dim_str = self._dimensions.get(type_name)
                if dim_str:
                    return _parse_dimension(dim_str)
                # ISQ::MassValue → MassValue
                simple = type_name.rsplit("::", 1)[-1]
                dim_str = self._dimensions.get(simple)
                if dim_str:
                    return _parse_dimension(dim_str)
        return None

    # -- operand classification --------------------------------------------

    def _classify_operand(self, node, scope_path) -> "_Operand":
        """Map an expression-layer dict to an _Operand classification."""
        if not isinstance(node, dict):
            return _Operand("unknown")
        name = node.get("name")
        # A relational/equality/operator-bearing node is itself a
        # comparison — its result category is boolean regardless of the
        # operand types (n > 3 is a boolean expression).
        if name == "RelationalExpression":
            if node.get("operation"):
                return _Operand("literal_bool")
            return self._classify_operand(node.get("range"), scope_path)
        if name == "EqualityExpression":
            if node.get("operation"):
                return _Operand("literal_bool")
            return self._classify_operand(node.get("classification"), scope_path)
        if name in ("LiteralInteger",):
            try:
                return _Operand(
                    "literal_int",
                    literal_value=int(node.get("value", 0)),
                    literal_is_int=True,
                )
            except (TypeError, ValueError):
                return _Operand("unknown")
        if name == "LiteralReal":
            try:
                return _Operand(
                    "literal_float", literal_value=float(node.get("value", 0))
                )
            except (TypeError, ValueError):
                return _Operand("unknown")
        if name == "LiteralString":
            return _Operand("literal_string")
        if name == "LiteralInfinity":
            return _Operand("literal_float")
        if name in ("BaseExpression", "ExtentExpression"):
            return self._classify_operand(
                node.get("primary") or node.get("ownedRelationship"), scope_path
            )
        if name == "FeatureReferenceExpression":
            members = node.get("ownedRelationship", [])
            if members and isinstance(members[0], dict):
                me = members[0].get("memberElement")
                if isinstance(me, dict):
                    names = me.get("names", [])
                    if names:
                        return self._typed_operand(
                            "::".join(str(n) for n in names), scope_path
                        )
            return _Operand("unknown")
        if name == "PrimaryExpression":
            base = node.get("base")
            return self._classify_operand(base, scope_path)
        if name == "InvocationExpression":
            return _Operand("invocation")
        if name == "FeatureChainExpression":
            return _Operand("chain")
        if name in (
            "NullCoalescingExpression",
            "ImpliesExpression",
            "OrExpression",
            "XorExpression",
            "AndExpression",
        ):
            # first non-empty child layer
            for key in ("implies", "or", "xor", "and", "equality"):
                child = node.get(key)
                if isinstance(child, dict):
                    return self._classify_operand(child, scope_path)
            return _Operand("unknown")
        if name == "ClassificationExpression":
            child = node.get("classification") or node.get("relational")
            return self._classify_operand(child, scope_path)
        if name == "RangeExpression":
            return self._classify_operand(
                node.get("additive") or node.get("operand"), scope_path
            )
        if name == "AdditiveExpression":
            return self._classify_operand(node.get("multiplicitive"), scope_path)
        if name == "MultiplicativeExpression":
            return self._classify_operand(node.get("exponential"), scope_path)
        if name == "ExponentiationExpression":
            return self._classify_operand(node.get("unary"), scope_path)
        if name == "UnaryExpression":
            return self._classify_operand(node.get("extent"), scope_path)
        if name in ("FeatureChainMember", "FeatureReferenceMember"):
            return _Operand("unknown")
        return _Operand("unknown")

    def _typed_operand(self, ref: str, scope_path) -> "_Operand":
        """Classify an identifier reference by resolving its declared type."""
        # Resolve the element to read its type
        current = self._symtab
        for scope_name in scope_path:
            child = current._children.get(scope_name)
            if child is not None:
                current = child
            else:
                break
        element = current.lookup(ref)
        if element is None:
            return _Operand("unknown")
        type_names = self._declared_type_names(element)
        if not type_names:
            return _Operand("unknown")
        return self._operand_from_type_names(type_names)

    def _declared_type_names(self, element: Any) -> list[str]:
        """Extract the declared type QualifiedNames from an element's grammar."""
        grammar = getattr(element, "grammar", None)
        if grammar is None:
            return []
        try:
            grammar_def = grammar.get_definition()
        except Exception:
            return []
        names: list[str] = []

        def walk(n: Any) -> None:
            if isinstance(n, dict):
                if n.get("name") == "QualifiedName" and "names" in n:
                    # only typing locations: OwnedFeatureTyping/FeatureType parents
                    names.append("::".join(str(x) for x in n["names"]))
                for v in n.values():
                    if isinstance(v, (dict, list)):
                        walk(v)
            elif isinstance(n, list):
                for item in n:
                    if isinstance(item, (dict, list)):
                        walk(item)

        walk(grammar_def)
        return names

    def _operand_from_type_names(self, type_names: list[str]) -> "_Operand":
        """Map declared type names to an operand category."""
        for tname in type_names:
            simple = tname.rsplit("::", 1)[-1]
            if simple in _boolean_types():
                return _Operand("typed", type_name=tname)
            if simple in _string_types():
                return _Operand("typed", type_name=tname)
            if simple in _numeric_types():
                return _Operand("typed", type_name=tname)
            dim_str = self._dimensions.get(simple)
            if dim_str is not None:
                return _Operand(
                    "typed", type_name=tname, dimension=_parse_dimension(dim_str)
                )
            if simple.endswith("Value") or simple.endswith("Unit"):
                # Unannotated library quantity: treat as quantity
                return _Operand("typed", type_name=tname)
        return _Operand("typed", type_name=type_names[0] if type_names else None)

    def _category_from_operand(self, operand: "_Operand") -> str:
        """Map an already-classified _Operand to its category string."""
        if operand.kind == "literal_int" or operand.kind == "literal_float":
            return "numeric"
        if operand.kind == "literal_string":
            return "string"
        if operand.kind == "literal_bool":
            return "boolean"
        if operand.kind == "typed":
            if operand.type_name in _boolean_types():
                return "boolean"
            if operand.type_name in _string_types():
                return "string"
            if operand.type_name in _numeric_types():
                return "numeric"
            if operand.dimension is not None:
                return "quantity"
            return "unknown_type"
        return "unknown"

    def _category_of_operand(self, node, scope_path) -> str:
        op = self._classify_operand(node, scope_path)
        return self._category_from_operand(op)

    def _emit_mismatch(self, op, lhs_cat, rhs_cat, element, issues) -> None:
        issues.append(
            SemanticIssue(
                severity="error",
                code="OPERAND_TYPE_MISMATCH",
                message=f"Operator '{op}' received incompatible operand types "
                f"'{lhs_cat}' and '{rhs_cat}'",
                element=element,
                reference=str(op),
            )
        )

    def _check_primary_postfix(
        self, primary, element, scope_path, issues, units_only
    ) -> None:
        if not isinstance(primary, dict):
            return
        base = primary.get("base")
        if isinstance(base, dict):
            br = base.get("ownedRelationship")
            if isinstance(br, dict):
                if br.get("name") == "InvocationExpression":
                    args = br.get("arg_list")
                    # Arguments are themselves expressions: walk them
                    if isinstance(args, dict):
                        pos = args.get("pos_list")
                        if isinstance(pos, dict):
                            for member in pos.get("ownedRelationship", []) or []:
                                if isinstance(member, dict):
                                    am = member.get("ownedRelatedElement")
                                    if isinstance(am, dict):
                                        av = am.get("ownedRelationship")
                                        if isinstance(av, dict):
                                            oe = av.get("ownedRelatedElement")
                                            if isinstance(oe, dict):
                                                self._check_nce(
                                                    oe.get("expression"),
                                                    element,
                                                    scope_path,
                                                    issues,
                                                    units_only,
                                                )
                        named = args.get("named_list")
                        if isinstance(named, dict):
                            for member in named.get("ownedRelationship", []) or []:
                                if isinstance(member, dict):
                                    am = member.get("ownedRelatedElement")
                                    if isinstance(am, dict):
                                        av = am.get("ownedRelationship")
                                        if isinstance(av, dict):
                                            oe = av.get("ownedRelatedElement")
                                            if isinstance(oe, dict):
                                                self._check_nce(
                                                    oe.get("expression"),
                                                    element,
                                                    scope_path,
                                                    issues,
                                                    units_only,
                                                )


def _format_dimension(dims: Optional[dict[str, int]]) -> str:
    if not dims:
        return "dimensionless"
    return "*".join(f"{b}^{e}" for b, e in sorted(dims.items()))


# Operator sets used above (module-level to avoid re-construction per call)
_RELATIONAL_OPS = frozenset({"<", ">", "<=", ">="})
_UNIT_CHECK_OWNERS = _EXPRESSION_OWNER_TYPES


# ---------------------------------------------------------------------------
# Semantic Analyzer
# ---------------------------------------------------------------------------

# Symbols that are always considered defined (standard library types).
_KNOWN_LIBRARY_SYMBOLS = frozenset(
    {
        # Scalar values
        "ScalarValues::Boolean",
        "ScalarValues::Integer",
        "ScalarValues::Natural",
        "ScalarValues::Positive",
        "ScalarValues::Nonnegative",
        "ScalarValues::Rational",
        "ScalarValues::Real",
        "ScalarValues::String",
        "ScalarValues::Complex",
        "ScalarValues::UnlimitedNatural",
        "ScalarValues::Number",
        "ScalarValues::ScalarValue",
        # ISQ base quantities
        "ISQ::Length",
        "ISQ::Mass",
        "ISQ::Time",
        "ISQ::ElectricCurrent",
        "ISQ::ThermodynamicTemperature",
        "ISQ::AmountOfSubstance",
        "ISQ::LuminousIntensity",
        "ISQ::Angle",
        "ISQ::SolidAngle",
        "ISQ::Information",
        # ISQ value types
        "ISQ::LengthValue",
        "ISQ::MassValue",
        "ISQ::TimeValue",
        "ISQ::ElectricCurrentValue",
        "ISQ::ThermodynamicTemperatureValue",
        "ISQ::AmountOfSubstanceValue",
        "ISQ::LuminousIntensityValue",
        "ISQ::AngleValue",
        "ISQ::SolidAngleValue",
        "ISQ::InformationValue",
        # Common derived quantities
        "ISQ::Area",
        "ISQ::Volume",
        "ISQ::Velocity",
        "ISQ::Acceleration",
        "ISQ::Force",
        "ISQ::Pressure",
        "ISQ::Energy",
        "ISQ::Power",
        "ISQ::ElectricCharge",
        "ISQ::Voltage",
        "ISQ::Capacitance",
        "ISQ::Resistance",
        "ISQ::Conductance",
        "ISQ::MagneticFlux",
        "ISQ::MagneticFluxDensity",
        "ISQ::Inductance",
        "ISQ::Frequency",
        "ISQ::AreaValue",
        "ISQ::VolumeValue",
        "ISQ::VelocityValue",
        "ISQ::AccelerationValue",
        "ISQ::ForceValue",
        "ISQ::PressureValue",
        "ISQ::EnergyValue",
        "ISQ::PowerValue",
        "ISQ::ElectricChargeValue",
        "ISQ::VoltageValue",
        "ISQ::CapacitanceValue",
        "ISQ::ResistanceValue",
        "ISQ::ConductanceValue",
        "ISQ::MagneticFluxValue",
        "ISQ::MagneticFluxDensityValue",
        "ISQ::InductanceValue",
        "ISQ::FrequencyValue",
        # Base KerML/SysML types
        "KerML::Element",
        "KerML::Type",
        "KerML::Feature",
        "KerML::Namespace",
        "KerML::Relationship",
        "SysML::Occurrence",
        "SysML::Item",
        "SysML::Part",
        "SysML::Port",
        "SysML::Action",
        "SysML::State",
        "SysML::Requirement",
        "SysML::Connection",
        "SysML::Flow",
        "SysML::Interface",
        "SysML::Calculation",
        "SysML::Constraint",
        "SysML::Enumeration",
        "SysML::Case",
        "SysML::UseCase",
        "SysML::AnalysisCase",
        "SysML::VerificationCase",
        "SysML::View",
        "SysML::Viewpoint",
        "SysML::Concern",
        "SysML::Allocation",
        "SysML::Metadata",
        "SysML::Rendering",
        "SysML::Individual",
    }
)

_KNOWN_LIBRARY_SIMPLE_NAMES: frozenset[str] = frozenset(
    name.rsplit("::", 1)[-1] for name in _KNOWN_LIBRARY_SYMBOLS
)


class _LibraryFeature:
    """Stand-in for a library feature reached through inheritance.

    Issue #135: members inherited from a standard library supertype
    (``KerML::Metaobject::annotatedElement``) are not model elements, so the
    lineage walk has nothing to hand back.  This object carries the two
    facts the rest of resolution needs: the feature's name and its declared
    type, which lets a chained access keep resolving.
    """

    __slots__ = ("name", "typed_by_name", "children")

    def __init__(self, name: str, typed_by_name: Any = None) -> None:
        self.name = name
        self.typed_by_name = typed_by_name
        self.children: list[Any] = []

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<_LibraryFeature {self.name}: {self.typed_by_name}>"


class _SubjectFeature:
    """Stand-in symbol for a ``subject`` declaration (issue #213).

    ``subject device : Device`` declares a feature of the enclosing
    requirement, but the public API stores subjects as a ``(name, type)``
    pair rather than as a child element, so the symbol-table walk never
    registers them.  This lightweight stand-in carries the type through
    ``_typed_by_name``, which is what ``_scope_for_typed_element`` reads, so
    a nested ``satisfy r by device.sensor`` descends into ``Device``.
    """

    __slots__ = ("name", "_typed_by_name", "parent", "children", "is_definition")

    def __init__(
        self, name: str, typed_by_name: Any = None, parent: Any = None
    ) -> None:
        self.name = name
        self._typed_by_name = typed_by_name
        self.parent = parent
        self.children: list[Any] = []
        self.is_definition = False

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"<_SubjectFeature {self.name}: {self._typed_by_name}>"


class SemanticAnalyzer:
    """Analyzes a parsed SysML model for semantic issues."""

    def __repr__(self) -> str:
        return "SemanticAnalyzer()"

    def analyze(
        self,
        model: Any,
        *,
        library: Path | Sequence[Path] | str | Sequence[str] | None = None,
        filename: str | Path | None = None,
        style_checks: bool = True,
        uncovered_scope: Sequence[str] | None = None,
        uncovered_leaf_only: bool = False,
    ) -> list[SemanticIssue]:
        """Run semantic analysis on *model* and return a list of issues.

        ``uncovered_scope`` and ``uncovered_leaf_only`` filter ONLY the
        ``REQUIREMENT_UNCOVERED`` diagnostics (issue #235); every other
        check and the traceability report itself are unaffected.
        """
        self._uncovered_scope = tuple(uncovered_scope) if uncovered_scope else None
        self._uncovered_leaf_only = bool(uncovered_leaf_only)
        issues: list[SemanticIssue] = []

        # Issue #185: when the caller does not pass ``library`` explicitly,
        # fall back to the path(s) the model was loaded with
        # (``loads(src, library='.')`` records them on the Model).  The
        # bundled standard library stays in the roots so imports such as
        # ``ScalarValues::*`` keep resolving.
        if library is None:
            model_lib = getattr(model, "_load_library_paths", None)
            if model_lib:
                roots = [Path(p) for p in model_lib]
                default = LibrarySymbolIndex._default_library_root()
                if default is not None and default not in roots:
                    roots.append(default)
                library = roots

        # Normalize library paths
        lib_roots = self._normalize_library_paths(library)

        # Step 1: Build symbol table
        symtab = SymbolTable()
        symtab.build_from_model(model, lib_roots)
        self._register_grammar_declarations(model, symtab)

        # Step 2: Validate imports (check if import targets exist)
        issues.extend(self._validate_imports(symtab, lib_roots))

        # Step 3: Collect all references with scope paths
        collector = ReferenceCollector()
        references = collector.collect(model)

        # Step 4: Cross-reference using scope-aware lookup
        for ref_str, element, scope_path, _kind in references:
            if self._is_resolved(ref_str, symtab, scope_path, lib_roots, element):
                if self._is_implicit_library_reference(
                    ref_str, symtab, scope_path, lib_roots, element
                ):
                    issues.append(
                        SemanticIssue(
                            severity="warning",
                            code="IMPLICIT_LIBRARY_IMPORT",
                            message=f"Standard library type '{ref_str}' used without "
                            f"explicit import; "
                            f"{self._library_import_suggestion(ref_str, lib_roots)} "
                            f"to suppress this warning",
                            element=element,
                            reference=ref_str,
                        )
                    )
                continue
            # v0.60.0: members of an enclosing usage's declared type are
            # visible features inside the usage's body — resolve chained
            # references (and single members) through the context types
            # before flagging the symbol as undefined.
            if self._resolve_through_context(ref_str, symtab, element):
                continue
            issues.append(
                SemanticIssue(
                    severity="error",
                    code="UNDEFINED_SYMBOL",
                    message=f"Undefined symbol '{ref_str}' referenced in "
                    f"{type(element).__name__} '{getattr(element, 'name', '<anonymous>')}'",
                    element=element,
                    reference=ref_str,
                )
            )

        # Step 4b: Expression identifier resolution (v0.54.0 Phase B) —
        # resolve names used inside constraint/calc/default/guard
        # expression bodies against the symbol table.
        issues.extend(self._check_expression_identifiers(model, symtab, lib_roots))

        # Step 4c: Expression type checking & unit-dimension safety
        # (v0.55.0 Phase C).
        issues.extend(self._check_expression_types(model, symtab, lib_roots))
        issues.extend(self._check_expression_derivations(model, symtab, lib_roots))

        # Step 4d: Calc argument-count checking (v0.111.0, issue #254) —
        # compare each calc invocation's positional argument count with
        # the target definition's bindable parameter count.
        issues.extend(self._check_calc_argument_counts(model, symtab, lib_roots))

        # Step 4e: Calc argument-type checking (issue #309) — every
        # positional argument, collection elements included, must be an
        # instance of the parameter's declared type.
        issues.extend(self._check_calc_argument_types(model, symtab, lib_roots))

        # Step 5: OCL well-formedness constraints
        issues.extend(self._check_duplicate_names(symtab))
        issues.extend(self._check_cyclic_specialization(symtab))
        issues.extend(self._check_subsetting_compatible(symtab))
        issues.extend(self._check_redefinition_conformance(model, symtab))
        issues.extend(self._check_part_definition_compatible(model, symtab))
        issues.extend(self._check_port_definition_compatible(model))
        issues.extend(self._check_feature_chaining_compatible(model, symtab))
        issues.extend(self._check_connector_ends_compatible(model))
        # Seventh external report: redefinition conformance, binding
        # endpoints and case-body subject position (#364-#367).
        issues.extend(self._check_parameter_direction_conformance(model))
        issues.extend(self._check_binding_endpoints(model, symtab, lib_roots))
        issues.extend(self._check_case_subject_position(model))
        issues.extend(self._check_multiplicity_bounds_valid(model))
        issues.extend(self._check_state_machines(model))
        issues.extend(self._check_trigger_payloads(model, symtab, lib_roots))
        issues.extend(
            self._check_requirement_coverage(
                model,
                uncovered_scope=getattr(self, "_uncovered_scope", None),
                uncovered_leaf_only=getattr(self, "_uncovered_leaf_only", False),
            )
        )
        issues.extend(self._check_trace_targets(model, symtab, lib_roots))
        issues.extend(self._check_verify_targets(model, symtab, lib_roots))
        issues.extend(self._check_satisfy_parts(model, symtab, lib_roots))
        allocation_issues = self._check_allocation_ends(model, symtab, lib_roots)
        issues.extend(allocation_issues)
        if allocation_issues:
            self._suppress_duplicate_allocation_end_symbols(issues, allocation_issues)
        issues.extend(self._check_related_elements(model))
        issues.extend(self._check_connector_directions(model))

        # Step 6: Stylistic checks (warnings, not errors)
        if style_checks:
            issues.extend(self._check_naming_conventions(model))
            if filename is not None:
                issues.extend(self._check_file_package_match(model, filename))

        return issues

    @staticmethod
    def _normalize_library_paths(
        library: Path | Sequence[Path] | str | Sequence[str] | None,
    ) -> list[Path]:
        """Normalize library argument to a list of Path objects.

        An empty/None argument resolves to the bundled standard library so
        that library function symbols (e.g. ``size``) are indexed.  Passing
        ``[]`` explicitly would otherwise poison
        ``LibrarySymbolIndex.get_symbols``'s cache with the hardcoded
        fallback set.
        """
        if library is None or (
            isinstance(library, (list, tuple)) and len(library) == 0
        ):
            default = LibrarySymbolIndex._default_library_root()
            return [default] if default is not None else []
        if isinstance(library, (str, Path)):
            return [Path(library)]
        return [Path(p) for p in library]

    def _validate_imports(
        self,
        symtab: SymbolTable,
        lib_roots: list[Path] | None = None,
    ) -> list[SemanticIssue]:
        """Validate that all import targets exist in the model."""
        issues: list[SemanticIssue] = []
        self._check_imports_in_scope(symtab, symtab, issues, lib_roots)
        return issues

    def _check_imports_in_scope(
        self,
        symtab: SymbolTable,
        table: SymbolTable,
        issues: list[SemanticIssue],
        lib_roots: list[Path] | None = None,
    ) -> None:
        """Check imports in this scope and recurse into children."""
        for imp in table._imports:
            self._validate_single_import(symtab, table, imp, issues, lib_roots)

        for child_table in table._children.values():
            self._check_imports_in_scope(symtab, child_table, issues, lib_roots)

    def _validate_single_import(
        self,
        symtab: SymbolTable,
        table: SymbolTable,
        imp: Any,
        issues: list[SemanticIssue],
        lib_roots: list[Path] | None = None,
    ) -> None:
        """Validate a single Import object."""
        if not imp.children:
            return

        import_child = imp.children[0]
        child_type = type(import_child).__name__

        if child_type == "MembershipImport":
            self._validate_membership_import(
                symtab, table, import_child, issues, lib_roots
            )
        elif child_type == "NamespaceImport":
            self._validate_namespace_import(
                symtab, table, import_child, issues, lib_roots
            )

    def _validate_membership_import(
        self,
        symtab: SymbolTable,
        table: SymbolTable,
        mem_import: Any,
        issues: list[SemanticIssue],
        lib_roots: list[Path] | None = None,
    ) -> None:
        """Validate a MembershipImport targets an existing element."""
        imported_mem = getattr(mem_import, "membership", None)
        if imported_mem is None:
            return

        qn = getattr(imported_mem, "name", None)
        if qn is None:
            return

        names = getattr(qn, "names", [])
        if not names:
            return

        ref_str = "::".join(names)

        # Check library symbols first
        if ref_str in LibrarySymbolIndex.get_symbols(lib_roots):
            return
        if ref_str in _KNOWN_LIBRARY_SYMBOLS:
            return
        # issue #34: a real library model decides before the report — the
        # target may be a facade-re-exported member the index lacks
        _leaf = ref_str.split("::")[-1]
        if _leaf and LibrarySymbolIndex.exists_in_loaded_model(_leaf, lib_roots):
            return

        element = symtab._resolve_qualified_name(ref_str, table)
        if element is None:
            issues.append(
                SemanticIssue(
                    severity="error",
                    code="UNRESOLVED_IMPORT",
                    message=f"Import target '{ref_str}' does not exist",
                    element=None,
                    reference=ref_str,
                )
            )

    def _validate_namespace_import(
        self,
        symtab: SymbolTable,
        table: SymbolTable,
        ns_import: Any,
        issues: list[SemanticIssue],
        lib_roots: list[Path] | None = None,
    ) -> None:
        """Validate a NamespaceImport targets an existing namespace."""
        imported_ns = getattr(ns_import, "namespace", None)
        if imported_ns is None:
            return

        qn = getattr(imported_ns, "namespaces", None)
        if qn is None:
            return

        names = getattr(qn, "names", [])
        if not names:
            return

        ref_str = "::".join(names)

        # Check library symbols first
        if ref_str in LibrarySymbolIndex.get_symbols(lib_roots):
            return
        # Also check if any library symbol starts with this namespace
        lib_symbols = LibrarySymbolIndex.get_symbols(lib_roots)
        if any(sym.startswith(ref_str + "::") for sym in lib_symbols):
            return
        # issue #34: a real library model decides before the report — the
        # namespace may be a facade the index scraped incompletely
        if LibrarySymbolIndex.exists_in_loaded_model(
            ref_str.split("::")[-1], lib_roots
        ):
            return

        target_table = symtab._find_namespace_table(ref_str, table)
        if target_table is None:
            issues.append(
                SemanticIssue(
                    severity="error",
                    code="UNRESOLVED_IMPORT",
                    message=f"Import namespace '{ref_str}' does not exist",
                    element=None,
                    reference=ref_str,
                )
            )

    def _scope_for_typed_element(
        self, element: Any, symtab: SymbolTable
    ) -> Optional[SymbolTable]:
        """The scope a typed usage exposes to a qualified-name descent.

        Issue #61: ``modeX::warmX`` qualifies into ``modeX``, an attribute
        typed by the enumeration ``ModeX``.  The attribute owns no scope, so
        the ``::`` descent used to fail even though the value is a visible,
        non-private membership of the attribute's type.
        """
        type_name = getattr(element, "_typed_by_name", None)
        if not type_name:
            typing = getattr(element, "typing", None)
            type_name = getattr(typing, "name", None) if typing is not None else None
        if not isinstance(type_name, str) or not type_name:
            return None
        definition = self._lookup_type_definition(type_name, symtab, element)
        if definition is None:
            # Library-typed element: no model definition exists, so build a
            # stand-in scope keyed on the library facts.  Record the source
            # type on the scope so dotted navigation can tell a real library
            # member from a same-named model member (see _is_resolved, #82).
            if "::" in type_name or self._library_type_members(type_name):
                scope = SymbolTable()
                scope._scope_source_type = type_name
                return scope
            return None
        scope = symtab._scope_for_member(type_name, definition)
        if scope is not None and not ("::" in type_name):
            scope._scope_source_type = type_name
        return scope

    def _include_reference_target(
        self, element: Any, table: SymbolTable
    ) -> Optional[Any]:
        """The element named by an ``include <ref>;`` shorthand (issue #356).

        The shorthand declares a feature whose reference subsetting points at
        the referenced case, so member navigation through the shorthand has to
        continue on the referenced case.  Returns ``None`` for anything that is
        not an include written in reference form.
        """
        if getattr(element, "include_kind", None) != "ref":
            return None
        for ref in getattr(element, "_referenced_refs", None) or ():
            target = table._resolve_qualified_name(str(ref), table)
            if target is not None and target is not element:
                return target
        return None

    def _specialized_member_scope(
        self,
        element: Any,
        seg: str,
        symtab: SymbolTable,
        table: Optional["SymbolTable"] = None,
    ) -> Optional["SymbolTable"]:
        """Child scope of *seg* reached through *element*'s supertypes (#358).

        A use case that specializes another one (``use case testCase :>
        baseCase``) inherits its members, so ``testCase.technician`` names the
        actor declared on ``baseCase``.  The body scope built from the
        specializing case's own children holds only ``specimen``/``observer``
        and carries no declared type, so neither the scope-local lookup nor the
        typed-element rescue can find the inherited actor.

        Issue #361: reference subsetting is inheritance too.  A performed
        action written as ``perform action runJob references collect;`` names
        ``collect`` (an ``action collect : Job``) instead of stating a type,
        so ``runJob.reading`` has to reach ``reading`` through ``collect``'s
        declared type, not only through ``collect``'s own (empty) body.
        """
        base_table = table if table is not None else symtab
        names: list[str] = []
        for attr in ("_specializes_names", "_referenced_refs"):
            for name in getattr(element, attr, None) or ():
                text = str(name)
                if text not in names:
                    names.append(text)
        for name in names:
            # Resolve the supertype relative to the scope that owns *element*:
            # from the root table a package-local supertype name is invisible.
            target = base_table._resolve_qualified_name(name, base_table)
            if target is None or target is element:
                continue
            scopes: list[SymbolTable] = []
            scope = symtab._element_scopes.get(id(target))
            if scope is None:
                owner_name = getattr(target, "name", None)
                if isinstance(owner_name, str) and owner_name:
                    scope = symtab._scope_for_member(owner_name, target)
            if scope is not None:
                scopes.append(scope)
            typed_scope = self._scope_for_typed_element(target, symtab)
            if typed_scope is not None and all(typed_scope is not s for s in scopes):
                scopes.append(typed_scope)
            for scope in scopes:
                found = scope._symbols.get(seg)
                if found is None:
                    continue
                nxt = scope._scope_for_member(seg, found)
                if nxt is None:
                    nxt = self._scope_for_typed_element(found, symtab)
                return nxt if nxt is not None else SymbolTable()
        return None

    def _is_resolved(
        self,
        ref_str: str,
        symtab: SymbolTable,
        scope_path: list[str],
        lib_roots: list[Path] | None = None,
        element: Any = None,
    ) -> bool:
        """Check if a qualified name reference can be resolved from the given scope."""
        # Issue #72: a conjugated port typing names the port definition with a
        # leading `~`; the conjugation does not change what has to exist.
        if ref_str.startswith("~"):
            ref_str = ref_str.lstrip("~").strip()
        # Check known library symbols (loaded from .kerml/.sysml files)
        if ref_str in LibrarySymbolIndex.get_symbols(lib_roots):
            return True

        # Also check the hardcoded fallback for backwards compatibility
        if ref_str in _KNOWN_LIBRARY_SYMBOLS:
            return True

        # Get the symbol table for the scope where the reference is
        current = symtab
        for scope_name in scope_path:
            child = current._children.get(scope_name)
            if child is not None:
                current = child
            else:
                break

        # Direct lookup from current scope (walks up parent chain)
        if current.lookup(ref_str) is not None:
            return True

        # Check inherited features from supertypes
        if self._resolve_inherited(ref_str, symtab, scope_path):
            return True

        # Try as qualified name: resolve path P::A
        lookup_table = current
        # Issue #152: a dotted path `d.sensor` resolves the first segment
        # normally; each following segment must resolve as a feature of
        # the previous segment's type (the typed-element descent), not as
        # a package member.
        if "." in ref_str and "::" not in ref_str:
            segs = [s.strip() for s in ref_str.split(".") if s.strip()]
            if len(segs) > 1:
                base = current.lookup(segs[0])
                if base is not None:
                    # Issue #356: ``include Cases::scan;`` declares a feature
                    # that subsets the referenced case, so ``scan.specimen``
                    # navigates the *referenced* case's members, not the empty
                    # body of the inclusion.
                    include_target = self._include_reference_target(base, current)
                    if include_target is not None and include_target is not base:
                        base = include_target
                        scope = symtab._element_scopes.get(id(base))
                        if scope is None:
                            scope = self._scope_for_typed_element(base, symtab)
                    else:
                        scope = current._scope_for_member(segs[0], base)
                    # Issue #213(c): a usage with its own body
                    # (`part unit : Device { part display; }`) exposes that
                    # body as its scope, which holds `display` but not
                    # `Device`'s `sensor`.  Members of the declared type stay
                    # visible, so record the type on the body scope as a
                    # secondary source for the descent below.
                    if (
                        scope is not None
                        and getattr(scope, "_scope_source_type", None) is None
                    ):
                        body_type = getattr(base, "_typed_by_name", None)
                        if isinstance(body_type, str) and body_type:
                            scope._scope_source_type = body_type
                    if scope is None:
                        scope = self._scope_for_typed_element(base, symtab)
                    # Issue #152: each following segment must resolve as a
                    # feature of the previous segment's type.  Restrict the
                    # lookup to the scope that owns the previous segment
                    # (do not let lookup() walk up to the enclosing package,
                    # which would accept a same-named package member — a
                    # typo like `t.typo` against a package-level `typo`).
                    prev_el = base
                    for seg in segs[1:]:
                        if scope is None:
                            break
                        # Look the segment up in this scope only.  lookup()
                        # would walk up to the enclosing package and accept a
                        # same-named package member, but a dotted navigation
                        # step (``t.typo``) must be a feature of the previous
                        # segment's type — a package member of the same name
                        # (issue #82 local-shadow case) does not qualify.
                        found_seg = scope._symbols.get(seg)
                        source_type = getattr(scope, "_scope_source_type", None)
                        if found_seg is None and source_type is not None:
                            # Issue #213: a navigation step may name a feature
                            # inherited from a supertype of the previous
                            # segment's type (`camera.sensor` where
                            # `Camera :> Device` declares `sensor`).  The
                            # per-segment descent is scope-local, so consult
                            # the inheritance chain of the source type before
                            # concluding the segment does not exist.
                            inherited_def = symtab.resolve_inherited_feature(
                                seg, source_type
                            )
                            if inherited_def is not None:
                                member = self._find_member(inherited_def, seg)
                                nxt = self._scope_for_typed_element(
                                    member if member is not None else inherited_def,
                                    symtab,
                                )
                                scope = nxt if nxt is not None else SymbolTable()
                                continue
                        if found_seg is None and source_type is not None:
                            # The scope came from the typed-element descent:
                            # library-typed features answer from the library
                            # facts; model scopes answer from their own type's
                            # definition scope (whose _scope_source_type records
                            # that definition), so a same-named package member
                            # must not qualify here either.
                            if seg not in self._library_type_members(source_type):
                                break
                            nxt_type = self._library_member_types(source_type).get(seg)
                            nxt = SymbolTable()
                            nxt._scope_source_type = nxt_type
                            scope = nxt
                            continue
                        if found_seg is None:
                            # Issue #358: a use case specializing another one
                            # inherits its members, so ``testCase.technician``
                            # names the actor declared on ``baseCase``.  The
                            # body scope holds only the case's own children and
                            # carries no declared type, so neither rescue above
                            # can reach the inherited member.
                            nxt = self._specialized_member_scope(
                                prev_el, seg, symtab, current
                            )
                            if nxt is not None:
                                scope = nxt
                                prev_el = None
                                continue
                            break
                        nxt = scope._scope_for_member(seg, found_seg)
                        # Issue #236: when the segment is a usage with its
                        # own body, ``_scope_for_member`` returns that body
                        # scope, which holds the body's members but not the
                        # declared type's.  Stamp the declared type on it
                        # (mirroring the #213(c) arm for the first segment)
                        # so the NEXT navigation step keeps the declared-type
                        # fallback instead of dying with ``source_type=None``.
                        if (
                            nxt is not None
                            and getattr(nxt, "_scope_source_type", None) is None
                        ):
                            seg_type = getattr(found_seg, "_typed_by_name", None)
                            if isinstance(seg_type, str) and seg_type:
                                nxt._scope_source_type = seg_type
                        if nxt is None:
                            nxt = self._scope_for_typed_element(found_seg, symtab)
                        scope = nxt
                        prev_el = found_seg
                    else:
                        return True
        if "::" in ref_str:
            parts = ref_str.split("::")
            all_found = True
            for i, part in enumerate(parts):
                # Find the element (may be in parent scope)
                found = lookup_table.lookup(part)
                if found is None:
                    all_found = False
                    break
                # Find the child scope for this part
                child_scope = lookup_table._scope_for_member(part, found)
                if child_scope is None and i < len(parts) - 1:
                    # Issue #61: a leaf usage such as ``attribute modeX :
                    # ModeX`` owns no scope of its own, but it does expose the
                    # members of the type it is typed by, so the descent
                    # continues through that typing.
                    child_scope = self._scope_for_typed_element(found, symtab)
                if child_scope is not None:
                    lookup_table = child_scope
                elif i < len(parts) - 1:
                    # only a NON-final segment needs a namespace to descend
                    # into; the final segment IS the resolved element
                    all_found = False
                    break
            if all_found:
                return True

            # Issue #221: the bare-leaf rescue (issue #153) applies only
            # when the qualified prefix itself fails to resolve.  A
            # declared prefix whose member is missing (``Q::readings``
            # with ``Q`` declared but holding no ``readings``) must not be
            # papered over by a same-named feature at the reference site.
            if current.lookup(parts[0]) is None:
                return current.lookup(parts[-1]) is not None
            return False

        # A name that resolves through the element's context types (a member
        # of an enclosing usage's declared type) is a MODEL symbol: try it
        # before the library simple-name fallback.  Otherwise any user
        # feature whose name also appears somewhere in the bundled library
        # (e.g. VectorFunctions::VectorOf::components) is reported as an
        # implicit standard-library reference instead of resolving to the
        # model's own element.
        if element is not None and self._resolve_through_context(
            ref_str, symtab, element
        ):
            return True

        # Issue #225: the body of a redefinition of a library-inherited
        # feature (`:>> unitConversion` under `attribute u :
        # DimensionOneUnit`) sees the redefined feature's declared-type
        # members (`conversionFactor : UnitConversion`) without an import.
        if element is not None and self._resolve_through_redefinition(
            ref_str, symtab, element
        ):
            return True

        # issue #34: a real library model decides before the scraped
        # index — facades / star-imported members resolve on truth.
        if LibrarySymbolIndex.exists_in_loaded_model(ref_str, lib_roots):
            return True

        if ref_str in LibrarySymbolIndex.get_simple_names(lib_roots):
            return True
        if ref_str in _KNOWN_LIBRARY_SIMPLE_NAMES:
            return True

        return False

    def _library_import_suggestion(
        self,
        ref_str: str,
        lib_roots: list[Path] | None = None,
    ) -> str:
        """Name the real library import that would satisfy *ref_str*.

        The old message always suggested ``ScalarValues::{name}``, which is
        wrong for every non-ScalarValues symbol (``Connection`` lives in
        ``Connections``, ``Part`` in ``Parts``).
        """
        qualified = sorted(
            s
            for s in LibrarySymbolIndex.get_symbols(lib_roots)
            if s.endswith("::" + ref_str)
        )
        if not qualified:
            qualified = sorted(
                s for s in _KNOWN_LIBRARY_SYMBOLS if s.endswith("::" + ref_str)
            )
        if qualified:
            package = qualified[0].rsplit("::", 1)[0]
            return (
                # Issue #226: bare `import` is not conformant SysML
                # (parser rejects it), so the advice must carry the
                # visibility keyword to be usable.
                f"add 'private import {package}::{ref_str};' or "
                f"'private import {package}::*;'"
            )
        return "add an explicit import of that symbol from the standard library"

    def _is_implicit_library_reference(
        self,
        ref_str: str,
        symtab: SymbolTable,
        scope_path: list[str],
        lib_roots: list[Path] | None = None,
        element: Any = None,
    ) -> bool:
        """Check if *ref_str* resolves ONLY via the library simple-name fallback.

        Returns True when the reference is a bare name (no ``::``), is not
        found in the model's own symbol table, but matches a standard library
        simple name.  This indicates the user is relying on an implicit import.
        """
        if "::" in ref_str:
            return False

        current = symtab
        for scope_name in scope_path:
            child = current._children.get(scope_name)
            if child is not None:
                current = child
            else:
                break

        if current.lookup(ref_str) is not None:
            return False
        if self._resolve_inherited(ref_str, symtab, scope_path):
            return False
        # Context-type members are model symbols, never library fallbacks.
        if element is not None and self._resolve_through_context(
            ref_str, symtab, element
        ):
            return False

        # Issue #225: members of a redefined library feature's declared
        # type are visible in the redefinition body without an explicit
        # import, exactly as model-declared redefinitions are.
        if element is not None and self._resolve_through_redefinition(
            ref_str, symtab, element
        ):
            return False

        # issue #34: a real library model decides before the scraped index
        if LibrarySymbolIndex.exists_in_loaded_model(ref_str, lib_roots):
            return True

        if ref_str in LibrarySymbolIndex.get_simple_names(lib_roots):
            return True
        if ref_str in _KNOWN_LIBRARY_SIMPLE_NAMES:
            return True

        return False

    def _resolve_inherited(
        self, ref_str: str, symtab: SymbolTable, scope_path: list[str]
    ) -> bool:
        """Check if *ref_str* is an inherited feature from a supertype in the scope chain."""
        # Walk scope_path to find the nearest definition that has supertypes
        for i in range(len(scope_path) - 1, -1, -1):
            context_type = scope_path[i]
            if context_type in symtab._definition_features:
                result = symtab.find_defining_type_for_feature(ref_str, context_type)
                if result is not None:
                    return True
        return False

    # -- expression identifier resolution (v0.54.0 Phase B) -------------------

    def _check_expression_identifiers(
        self,
        model: Any,
        symtab: SymbolTable,
        lib_roots: list[Path] | None = None,
    ) -> list[SemanticIssue]:
        """Resolve identifiers used inside expression bodies.

        Constraint bodies, calc result expressions, attribute/feature
        default values, and transition guards carry structured expression
        ASTs.  Every identifier inside them must resolve to a symbol
        visible from the enclosing scope: a local feature, an inherited
        feature, an enclosing definition member, an imported symbol, or a
        standard-library type.
        """
        collector = ExpressionIdentifierCollector()
        references = collector.collect(model)
        issues: list[SemanticIssue] = []
        seen: set[tuple[str, int]] = set()  # (ref, id(element)) dedupe
        # Findings already raised for a (identifier, scope) pair.  Deduping on
        # the element id alone is not enough: an unnamed member carries no
        # name for the issue #60/#130 skip in `_find_owned_expressions`, so
        # the enclosing element harvests the very expression its child
        # element owns and the same identifier is reported twice (issue #362).
        reported: dict[tuple[str, tuple], tuple[Any, SemanticIssue]] = {}

        for ref_str, element, scope_path in references:
            key = (ref_str, id(element))
            if key in seen:
                continue
            seen.add(key)
            # Cast annotations are a resolver hint, not part of the source.
            plain_ref = _split_cast_chain(ref_str)[0] or ref_str
            if self._expression_reference_resolves(
                ref_str, plain_ref, symtab, scope_path, lib_roots, element
            ):
                continue
            scope_key = (plain_ref, tuple(scope_path or ()))
            prior = reported.get(scope_key)
            if prior is not None:
                prior_el, prior_issue = prior
                if _is_element_ancestor(element, prior_el):
                    # Already reported against the element that owns the
                    # expression, which this one merely contains.
                    continue
                if _is_element_ancestor(prior_el, element):
                    # Same expression seen through the enclosing element
                    # first: keep one finding, on the element that actually
                    # owns the expression (issue #362).
                    prior_issue.element = element
                    prior_issue.message = _unresolved_expression_message(
                        plain_ref, element
                    )
                    reported[scope_key] = (element, prior_issue)
                    continue
            issue = SemanticIssue(
                severity="error",
                code="UNRESOLVED_EXPRESSION_IDENTIFIER",
                message=_unresolved_expression_message(plain_ref, element),
                element=element,
                reference=plain_ref,
            )
            issues.append(issue)
            reported[scope_key] = (element, issue)
        return issues

    def _expression_reference_resolves(
        self,
        ref_str: str,
        plain_ref: str,
        symtab: SymbolTable,
        scope_path: Any,
        lib_roots: list[Path] | None,
        element: Any,
    ) -> bool:
        """Whether *ref_str* names something, in any permitted spelling.

        Single quoting is a spelling choice for an unrestricted name
        (issue #303), while a declaration keeps the spelling it was
        written with.  A reference is therefore retried with its
        quoted segments respelled; a missing name is still reported
        because no spelling of it resolves anywhere.
        """
        spellings = [(ref_str, plain_ref)]
        for variant in _quoting_variants(ref_str):
            plain = _split_cast_chain(variant)[0] or variant
            spellings.append((variant, plain))
        for spelling, plain in spellings:
            if self._is_resolved(plain, symtab, scope_path, lib_roots):
                return True
            # `this.<name>` names a member of the occurrence that owns the
            # expression, which is neither the enclosing namespace nor a
            # declared type of it (issue #343).
            if self._resolve_this_reference(plain, symtab, scope_path, element):
                return True
            # Dotted feature chains (`wheel1.mass`): resolve the head, then
            # each successive step as a member of the previous step's
            # element.
            if "." in plain and self._resolve_feature_chain(
                spelling, symtab, scope_path, lib_roots, element=element
            ):
                return True
            # Single identifiers (and chains whose head could not be found
            # from the scope) may still be members of an enclosing usage's
            # declared type (v0.60.0).
            if self._resolve_through_context(plain, symtab, element):
                return True
            # Issue #353: a transition guard may name the payload bound by
            # its own `accept msg : Signal` trigger.
            if self._resolve_accept_payload(
                plain, symtab, scope_path, lib_roots, element
            ):
                return True
        return False

    def _resolve_accept_payload(
        self,
        ref_str: str,
        symtab: SymbolTable,
        scope_path: Any,
        lib_roots: list[Path] | None,
        element: Any,
    ) -> bool:
        """Resolve a name bound by an ``accept <name> : <Type>`` trigger.

        The payload parameter is a member of the transition, and transitions
        are not model elements, so it is absent from every symbol table.
        The accepted payload's name is nevertheless in scope for the guard
        expression itself (SysML 2.0 §7.18): ``accept msg : Signal if
        msg.reading > 0`` sees ``msg`` typed ``Signal``.  Bindings are read
        from the owning element's grammar, and a chain continues in the
        scope of the payload's declared type (issue #353).
        """
        if element is None:
            return False
        head, _, rest = ref_str.partition(".")
        bindings = _payload_bindings(getattr(element, "grammar", None))
        if head not in bindings:
            return False
        if not rest:
            return True
        type_name = bindings[head]
        if not type_name:
            return False
        if self._is_resolved(f"{type_name}.{rest}", symtab, scope_path, lib_roots):
            return True
        # The declared type may itself need the enclosing scopes to resolve
        # (`Signal` in the same package as the state definition).
        return self._resolve_feature_chain(
            f"{type_name}.{rest}", symtab, scope_path, lib_roots, element=element
        )

    # -- calc argument-count checking (v0.111.0, issue #254) ----------------

    def _check_calc_argument_counts(
        self,
        model: Any,
        symtab: SymbolTable,
        lib_roots: list[Path] | None = None,
    ) -> list[SemanticIssue]:
        """Check that calc invocations supply a well-formed argument count.

        Every ``InvocationExpression`` inside constraint/calc/default/guard
        expression bodies names a target calculation; the number of
        positional arguments is compared with the target's bindable
        parameters:

        * ``in``/``inout``/``out`` direction-bearing members count toward
          the positional binding exactly as they do in ``bind_calc_args``;
        * parameters written with a default are optional (defaults are
          evaluated at call time);
        * ``return`` members are never caller-side arguments.

        Targets resolve from the referencing scope like the evaluator:
        bare names walk up the enclosing scopes; qualified names must
        match their namespace segments.  Targets that do not resolve are
        left to the expression-identifier check; targets that resolve to
        something other than a calculation definition are ignored here.
        """
        collector = ExpressionIdentifierCollector()
        references = collector.collect(model)
        issues: list[SemanticIssue] = []
        seen_elements: set[int] = set()
        params_cache: dict[int, Optional[list[tuple[str, str, bool]]]] = {}

        for _ref, element, scope_path in references:
            if id(element) in seen_elements:
                continue  # one pass per invocation body
            seen_elements.add(id(element))
            # Grammar dicts are rebuilt by ``get_definition()`` on every call,
            # so their ``id()``s die with the element's body.  Keeping this
            # set beyond one body lets a later body's invitation be mistaken
            # for one already reported (issue #317): scope it to the body
            # whose dicts are still alive.
            seen_invocations: set[int] = set()
            grammar = getattr(element, "grammar", None)
            if grammar is None:
                continue
            try:
                grammar_def = grammar.get_definition()
            except Exception:
                grammar_def = None
            if not isinstance(grammar_def, dict):
                continue
            for expr in _find_owned_expressions(
                grammar_def, _owned_child_names(element)
            ):
                for invocation in _find_named_dicts(expr, "InvocationExpression"):
                    if id(invocation) in seen_invocations:
                        continue
                    seen_invocations.add(id(invocation))
                    target = _invocation_target_name(invocation)
                    if target is None:
                        continue
                    resolved = self._resolve_call_target(target, symtab, scope_path)
                    # Only a calculation definition carries a bindable
                    # parameter contract; everything else is not this
                    # check's business.
                    if resolved is None or type(resolved).__name__ != "Calculation":
                        continue
                    if id(resolved) in params_cache:
                        params = params_cache[id(resolved)]
                    else:
                        params = _calc_def_invocation_params(resolved)
                        params_cache[id(resolved)] = params
                    if params is None:
                        # Grammar unavailable: cannot state the contract,
                        # so do not invent one.
                        continue
                    supplied = _invocation_supplied_count(invocation)
                    bindable = [
                        (name, has_default)
                        for (name, kind, has_default) in params
                        if kind in ("in", "inout")
                    ]
                    max_args = len(bindable)
                    min_args = len(
                        [name for (name, has_default) in bindable if not has_default]
                    )
                    missing = [
                        name
                        for (name, has_default) in bindable[supplied:]
                        if not has_default
                    ]
                    if supplied < min_args:
                        missing_names = (
                            ", ".join(f"'{m}'" for m in missing)
                            or "unknown parameter(s)"
                        )
                        issues.append(
                            SemanticIssue(
                                severity="error",
                                code="CALC_MISSING_ARGUMENTS",
                                message=(
                                    f"Call to calc '{target}' expects at least "
                                    f"{min_args} argument(s), supplied {supplied}; "
                                    f"missing required argument(s): {missing_names}"
                                ),
                                element=element,
                                reference=target,
                            )
                        )
                    elif supplied > max_args:
                        issues.append(
                            SemanticIssue(
                                severity="error",
                                code="CALC_EXCESS_ARGUMENTS",
                                message=(
                                    f"Call to calc '{target}' expects at most "
                                    f"{max_args} argument(s), supplied {supplied}"
                                ),
                                element=element,
                                reference=target,
                            )
                        )
        return issues

    def _check_calc_argument_types(
        self,
        model: Any,
        symtab: SymbolTable,
        lib_roots: list[Path] | None = None,
    ) -> list[SemanticIssue]:
        """Check calc arguments against the declared parameter types.

        Issue #309: a positional argument (including every element of a
        collection literal such as ``(device, lm)``) must be an instance
        of the parameter's declared type, exactly as a binding would
        require.  The type of an argument is taken from the symbol table
        when the referenced feature declares one, and otherwise from the
        enclosing body's own declaration of that name -- the ``: T`` when
        written, or the types of the names its ``= expr`` value mentions,
        which is what a body-local alias such as ``componentsHere``
        contributes.

        Silence is the default: when either side's type cannot be
        determined, or the two closures share a common supertype, no
        issue is produced.  This is a *static* check, so it never
        evaluates an expression and never reports a value-dependent
        problem.
        """
        collector = ExpressionIdentifierCollector()
        references = collector.collect(model)
        issues: list[SemanticIssue] = []
        seen_elements: set[int] = set()
        declared_types: dict[int, dict[str, str]] = {}

        for _ref, element, scope_path in references:
            if id(element) in seen_elements:
                continue  # one pass per invocation body
            seen_elements.add(id(element))
            # Scoped to one body: its grammar dicts stay alive only for as
            # long as this iteration, so their ``id()``s must not be trusted
            # across bodies (issue #317).
            seen_invocations: set[int] = set()
            grammar = getattr(element, "grammar", None)
            if grammar is None:
                continue
            try:
                grammar_def = grammar.get_definition()
            except Exception:
                grammar_def = None
            if not isinstance(grammar_def, dict):
                continue
            members = _declared_member_dicts(grammar_def)
            for expr in _find_owned_expressions(
                grammar_def, _owned_child_names(element)
            ):
                for invocation in _find_named_dicts(expr, "InvocationExpression"):
                    if id(invocation) in seen_invocations:
                        continue
                    seen_invocations.add(id(invocation))
                    target = _invocation_target_name(invocation)
                    if target is None:
                        continue
                    resolved = self._resolve_call_target(target, symtab, scope_path)
                    if resolved is None or type(resolved).__name__ != "Calculation":
                        continue
                    if id(resolved) in declared_types:
                        parameter_types = declared_types[id(resolved)]
                    else:
                        parameter_types = {
                            child.name: self._follow_feature_type(
                                child.typed_by_name, symtab, scope_path
                            )
                            for child in getattr(resolved, "children", None) or []
                            if getattr(child, "name", None)
                            and getattr(child, "typed_by_name", None)
                        }
                        declared_types[id(resolved)] = parameter_types
                    if not parameter_types:
                        # No declared types reached the element tree: the
                        # contract is unknown, not violated.
                        continue
                    params = _calc_def_invocation_params(resolved)
                    if not params:
                        continue
                    bindable = [
                        name
                        for (name, kind, _has_default) in params
                        if kind in ("in", "inout")
                    ]
                    arguments = _invocation_positional_arguments(invocation)
                    for position, argument in enumerate(arguments):
                        if position >= len(bindable):
                            break
                        parameter = bindable[position]
                        expected = parameter_types.get(parameter)
                        if not expected:
                            continue
                        for argument_name, actual in self._argument_types(
                            argument, symtab, element, members, scope_path
                        ):
                            if not self._argument_type_incompatible(
                                actual, expected, symtab, element
                            ):
                                continue
                            issues.append(
                                SemanticIssue(
                                    severity="error",
                                    code="CALC_INCOMPATIBLE_ARGUMENT",
                                    message=(
                                        f"Argument '{argument_name}' of type "
                                        f"'{actual}' is incompatible with "
                                        f"parameter '{parameter}' of calc "
                                        f"'{target}' (expected '{expected}')"
                                    ),
                                    element=element,
                                    reference=target,
                                )
                            )
        return issues

    def _argument_types(
        self,
        expression: Any,
        symtab: SymbolTable,
        element: Any,
        members: dict[str, dict],
        scope_path: list[str],
    ) -> list[tuple[str, str]]:
        """``(written name, result type)`` pairs for one argument.

        The type an argument contributes to a parameter is the type of the
        expression's *result*: ``sensor.ok`` contributes ``ok``'s type, not
        ``sensor``'s (issue #313), and a comparison or a nested calc call
        contributes ``Boolean`` or the callee's result type rather than an
        operand's type (issue #314).
        """
        return self._expression_result_pairs(
            expression, symtab, element, members, scope_path
        )

    def _expression_result_pairs(
        self,
        expression: Any,
        symtab: SymbolTable,
        element: Any,
        members: dict[str, dict],
        scope_path: list[str],
        depth: int = 0,
    ) -> list[tuple[str, str]]:
        """Result type of an argument expression, as ``(name, type)`` pairs.

        Every grammar argument is rooted at ``ConditionalExpression`` and
        descends the operator-precedence ladder.  The first level that
        actually writes an operator decides the result: a boolean operator
        makes the result ``Boolean`` whatever its operands are, and any
        other operator (arithmetic, range, conditional, coalescing) yields
        a result whose type the grammar does not state, so it stays silent
        rather than guessing.
        """
        node = expression if isinstance(expression, dict) else None
        for _ in range(64):
            if not isinstance(node, dict):
                return []
            kind = node.get("name")
            if kind == "PrimaryExpression":
                return self._primary_result_pairs(
                    node, symtab, element, members, scope_path, depth
                )
            if _expression_operator_tokens(node):
                if kind in _EXPRESSION_BOOLEAN_LEVELS:
                    return [(_expression_written_text(node), "Boolean")]
                if kind == "UnaryExpression" and any(
                    token.lower().startswith("not")
                    for token in _expression_operator_tokens(node)
                ):
                    return [(_expression_written_text(node), "Boolean")]
                return []
            following = None
            for key in _EXPRESSION_LADDER_KEYS:
                following = _expression_child(node, key)
                if following is not None:
                    break
            if following is None:
                return []
            node = following
        return []

    def _primary_result_pairs(
        self,
        primary: dict,
        symtab: SymbolTable,
        element: Any,
        members: dict[str, dict],
        scope_path: list[str],
        depth: int = 0,
    ) -> list[tuple[str, str]]:
        """Result type of a ``PrimaryExpression`` (invocation, chain, literal)."""
        base = primary.get("base")
        reference = base.get("ownedRelationship") if isinstance(base, dict) else None
        if not isinstance(reference, dict):
            return []
        kind = reference.get("name")
        if kind == "InvocationExpression":
            target = _invocation_target_name(reference)
            if not target:
                return []
            declared = self._calc_return_type_name(target, symtab, scope_path, depth)
            return [(f"{target}(...)", declared)] if declared else []
        if kind == "FeatureReferenceExpression":
            head = _feature_reference_head(reference)
            if not head:
                return []
            return self._chain_result_pairs(
                head,
                _chain_segment_texts(primary),
                symtab,
                element,
                members,
                scope_path,
                depth,
            )
        literal = _EXPRESSION_LITERAL_TYPES.get(kind or "")
        if literal:
            return [(_primary_written_text(primary) or literal, literal)]
        return []

    def _chain_result_pairs(
        self,
        head: str,
        segments: list[str],
        symtab: SymbolTable,
        element: Any,
        members: dict[str, dict],
        scope_path: list[str],
        depth: int = 0,
    ) -> list[tuple[str, str]]:
        """Type of the feature a primary reference and its chain name.

        ``sensor.ok`` names the ``ok`` feature reached through ``sensor``, so
        its type is ``ok``'s and not ``sensor``'s (issue #313).  A
        parenthesised comma list (``(device, lm)``) binds several references,
        so each element is typed on its own (issue #309).
        """
        if head.startswith("(") and head.endswith(")"):
            pairs: list[tuple[str, str]] = []
            for name in _written_reference_names(head):
                for pair in self._reference_types(
                    name, symtab, element, members, scope_path, depth
                ):
                    if pair not in pairs:
                        pairs.append(pair)
            return pairs
        written = head
        current = self._reference_type_name(
            head, symtab, element, members, scope_path, depth
        )
        if current is None:
            if not segments:
                # A bare reference without a declared type can still bind
                # several references: ``componentsHere = (device, lm)``
                # contributes each element's type (issue #309).
                return self._reference_types(
                    head, symtab, element, members, scope_path, depth
                )
            # With a chain to follow, the head names the type whose features
            # the segments navigate.
            current = head
        for segment in segments:
            resolved = self._resolve_segment_through_type(
                segment, current, symtab, scope_path
            )
            if resolved is None:
                return []
            current = resolved[1]
            written = f"{written}.{segment}"
            if not isinstance(current, str) or not current:
                return []
        return [(written, current)]

    def _reference_type_name(
        self,
        name: str,
        symtab: SymbolTable,
        element: Any,
        members: dict[str, dict],
        scope_path: list[str],
        depth: int = 0,
    ) -> Optional[str]:
        """The single declared type the reference *name* denotes, if any."""
        pairs = self._reference_types(name, symtab, element, members, scope_path, depth)
        return pairs[0][1] if len(pairs) == 1 else None

    def _reference_types(
        self,
        name: str,
        symtab: SymbolTable,
        element: Any,
        members: dict[str, dict],
        scope_path: list[str],
        depth: int = 0,
    ) -> list[tuple[str, str]]:
        """Types the names a written reference stands for denote.

        A declaration in the enclosing analysis body wins over anything the
        symbol table offers under that name, because a body member shadows an
        imported declaration of the same name (issue #315).  Within the body,
        a written ``: T`` answers first; failing that, a specialization
        (``in obj :> mass``) inherits the type of what it specializes
        (issue #316); failing that, a plain alias
        (``componentsHere = (device, lm)``) answers with *every* typed name
        its value mentions -- an alias binds a collection, so each element is
        matched against the parameter separately (issue #309).  ``depth``
        bounds the alias and specialization chains.
        """
        member = self._local_member_dict(element, members, name)
        if member is not None and depth < 3:
            written = _member_declared_type(member)
            if written:
                return [(name, self._follow_feature_type(written, symtab, scope_path))]
            for target in _member_specialization_names(member):
                inherited = self._reference_type_name(
                    target, symtab, element, members, scope_path, depth + 1
                )
                if inherited:
                    return [(name, inherited)]
            value = _member_value_expression(member)
            if value is None:
                return []
            # An alias whose value is itself an expression contributes that
            # expression's result type: ``ok = readFlag(device)`` holds a
            # Boolean, not a ``Sensor`` (issue #314).
            result = self._expression_result_pairs(
                value, symtab, element, members, scope_path, depth + 1
            )
            if len(result) == 1:
                return [(name, result[0][1])]
            # Only a bare reference -- or a parenthesised list of references,
            # which is how a value binds several features at once (issue #309)
            # -- says that *name*'s value *is* the referenced feature, so only
            # then may the referenced feature's type stand for the value's.
            # In ``y = s.x + s.x`` the names are operands of an addition whose
            # result type the grammar does not state: reporting the operand's
            # ``Sensor`` as ``y``'s type is a false positive (issue #335).
            # A *chained* reference is likewise not its head: ``y = s.x`` was
            # already typed by walking the chain, and when the tail has no
            # type the value has none either (issue #336 control).
            bare_reference = _expression_bare_reference_text(value)
            if bare_reference is None or "." in bare_reference:
                return []
            pairs: list[tuple[str, str]] = []
            for inner in _argument_reference_names(value):
                if inner == name:
                    continue
                for pair in self._reference_types(
                    inner, symtab, element, members, scope_path, depth + 1
                ):
                    if pair not in pairs:
                        pairs.append(pair)
            return pairs
        resolved = self._resolve_call_target(name, symtab, scope_path)
        declared = (
            getattr(resolved, "typed_by_name", None) if resolved is not None else None
        )
        if isinstance(declared, str) and declared:
            return [(name, self._follow_feature_type(declared, symtab, scope_path))]
        return []

    def _local_member_dict(
        self,
        element: Any,
        members: dict[str, dict],
        name: str,
    ) -> Optional[dict]:
        """Body-local declaration of *name* visible from *element*.

        The enclosing body's members come first; when the name is not there,
        the bodies of the namespaces that lexically enclose *element* are
        consulted outward, so a member of an enclosing analysis body is still
        found for a nested expression.

        Only a namespace's *direct* members answer (issues #334, #338): a
        member of some definition that merely happens to be nested inside an
        enclosing body is not in the lexical scope of *element*, and letting
        it answer shadows both a sibling declaration and a visible import --
        and made the answer depend on whether the enclosing grammar had been
        materialised yet, so a second ``analyze()`` call disagreed with the
        first.  A miss returns ``None`` so the symbol table decides.
        """
        member = members.get(name)
        if member is not None:
            return member
        node = element
        for _ in range(12):
            node = getattr(node, "parent", None)
            if node is None:
                return None
            grammar = getattr(node, "grammar", None)
            if grammar is None:
                continue
            try:
                grammar_def = grammar.get_definition()
            except Exception:
                continue
            if not isinstance(grammar_def, dict):
                continue
            found = _direct_member_dicts(grammar_def).get(name)
            if found is not None:
                return found
        return None

    def _follow_feature_type(
        self,
        type_name: Any,
        symtab: SymbolTable,
        scope_path: list[str],
    ) -> Any:
        """The type a declared type or feature name really denotes.

        A declaration may name something that is itself a typed feature
        (``in obj :> mass``, where ``attribute mass : MassValue``), and the
        parameter's contract is stated by the *type*, so follow the declared
        type chain to a name that is not itself typed (issue #316).  A name
        that does not resolve, or that resolves without a declaration, is
        returned unchanged.
        """
        if not isinstance(type_name, str) or not type_name:
            return type_name
        current = type_name
        seen = {current}
        for _ in range(8):
            resolved = self._resolve_call_target(current, symtab, scope_path)
            if resolved is None:
                return current
            declared = getattr(resolved, "typed_by_name", None)
            if not isinstance(declared, str) or not declared or declared in seen:
                return current
            seen.add(declared)
            current = declared
        return current

    def _calc_return_type_name(
        self,
        target: str,
        symtab: SymbolTable,
        scope_path: list[str],
        depth: int = 0,
    ) -> Optional[str]:
        """Declared result type of calc *target*, when the grammar states it.

        An argument that is itself a calc invocation contributes the callee's
        result type, not the type of an operand it mentions (issue #314).
        """
        if depth >= 2:
            return None
        # The cache belongs to one symbol table: it is dropped as soon as a
        # different table arrives, which is what makes the identity check
        # below safe (a stale ``id()`` can never be matched, issue #317).
        cache = getattr(self, "_calc_return_type_cache", None)
        if getattr(self, "_calc_return_type_cache_owner", None) is not symtab:
            cache = {}
            self._calc_return_type_cache = cache
            self._calc_return_type_cache_owner = symtab
        key = (target, tuple(scope_path))
        if key in cache:
            return cache[key]
        result: Optional[str] = None
        resolved = self._resolve_call_target(target, symtab, scope_path)
        if resolved is not None and type(resolved).__name__ == "Calculation":
            grammar = getattr(resolved, "grammar", None)
            body = None
            if grammar is not None:
                try:
                    body = grammar.get_definition()
                except Exception:
                    body = None
            if isinstance(body, dict):
                body_members = _declared_member_dicts(body)
                for member in _find_named_dicts(body, "ReturnParameterMember"):
                    written = _member_declared_type(member)
                    if written:
                        result = self._follow_feature_type(written, symtab, scope_path)
                        break
                    # ``return :> values = s.x`` writes no type either: the
                    # return takes the type of the feature it subsets, and
                    # only then falls back to its value's result (issue #337).
                    for target_name in _member_specialization_names(member):
                        resolved_target = self._resolve_call_target(
                            target_name, symtab, scope_path
                        )
                        inherited = (
                            getattr(resolved_target, "typed_by_name", None)
                            if resolved_target is not None
                            else None
                        )
                        if isinstance(inherited, str) and inherited:
                            result = self._follow_feature_type(
                                inherited, symtab, scope_path
                            )
                            break
                    if result:
                        break
                    value = _member_value_expression(member)
                    if value is None:
                        continue
                    pairs = self._expression_result_pairs(
                        value, symtab, resolved, body_members, scope_path, depth + 1
                    )
                    if len(pairs) == 1:
                        result = pairs[0][1]
                        break
        cache[key] = result
        return result

    def _argument_type_incompatible(
        self,
        actual: str,
        expected: str,
        symtab: SymbolTable,
        element: Any,
    ) -> bool:
        """True only when both types are known and unrelated.

        KerML 1.0 makes a subtype an instance of every supertype, so either
        side may specialize the other.  A type that cannot be resolved on
        either side is never reported (issue #309: no diagnostic from a
        guess).
        """
        if not self._type_is_known(actual, symtab):
            return False
        if not self._type_is_known(expected, symtab):
            return False
        return not (
            self._type_specializes(actual, expected, symtab)
            or self._type_specializes(expected, actual, symtab)
        )

    def _resolve_call_target(
        self,
        target: str,
        symtab: SymbolTable,
        scope_path: list[str],
    ) -> Optional[Any]:
        """Resolve an invocation target to its defined element.

        Walks to the referencing scope's symbol table (as
        :meth:`_resolve_feature_chain` does), descends through qualified
        namespace segments, and looks the target up in the resulting
        scope.  Bare names consult enclosing scopes (the symbol table
        walks parents); the descent for qualified names walks parents too
        so a target declared in an outer package resolves from an inner
        scope.
        """
        segments = target.split("::")
        current_table = symtab
        for scope_name in scope_path:
            child = current_table._children.get(scope_name)
            if child is not None:
                current_table = child
            else:
                break
        for segment in segments[:-1]:
            next_table = None
            table = current_table
            while table is not None and next_table is None:
                next_table = table._children.get(segment)
                if next_table is None:
                    table = getattr(table, "_parent", None)
            if next_table is None:
                return None
            current_table = next_table
        return current_table.lookup(segments[-1])

    def _resolve_feature_chain(
        self,
        ref_str: str,
        symtab: SymbolTable,
        scope_path: list[str],
        lib_roots: list[Path] | None = None,
        element: Any = None,
    ) -> bool:
        """Resolve a dotted feature chain like ``wheel1.hub.mass``.

        The head segment must resolve as a symbol from the referencing
        scope; each subsequent segment must exist as a named child of the
        previous segment's element (feature navigation through part
        structure).

        Since v0.60.0, when a segment is not found among the current
        element's structural children, navigation continues through the
        element's *declared type* (``Usage.typed_by_name``): the segment is
        looked up as a member of the type definition, following subsetting
        inheritance.  This resolves chains like ``wheels.hub.mass`` where
        ``hub`` is a feature of ``Wheel`` (the type of ``wheels``) rather
        than a structural child of the ``wheels`` usage.

        When the head itself does not resolve from the symbol-table scope
        (e.g. a chain inside a usage body: ``part myCar : Car { attribute
        w = engine.power; }`` — ``engine`` is a member of ``Car``, the
        declared type of ``myCar``), *element*'s context types are tried
        via :meth:`_resolve_through_context`.
        """
        plain_ref, before, cast_type, after = _split_cast_chain(ref_str)
        segments = before + after
        head = segments[0] if segments else ""
        if not head:
            return False
        if not self._is_resolved(head, symtab, scope_path, lib_roots):
            return self._resolve_through_context(plain_ref, symtab, element)

        # Locate the head element by walking to its scope
        current_table = symtab
        for scope_name in scope_path:
            child = current_table._children.get(scope_name)
            if child is not None:
                current_table = child
            else:
                break
        current_element = current_table.lookup(head)
        if current_element is None:
            current_element = current_table.lookup("::".join(segments[:1]))
        if current_element is None:
            return False

        # Type of the current navigation position (name of its definition).
        current_type = self._get_element_type(current_element)

        if cast_type is not None:
            # A cast fixes the type of the parenthesized receiver, so the
            # segments inside the parentheses still navigate from the head
            # (``b.tag`` on ``b``'s type) and the segments after them navigate
            # from the cast type (``code`` on ``Tag`` — issue #103).
            if len(before) > 1 and not self._walk_chain_segments(
                before[1:], current_element, current_type, symtab, scope_path
            ):
                return False
            start = self._type_definition_element(cast_type, symtab)
            return self._walk_chain_segments(
                after,
                start if start is not None else current_element,
                cast_type,
                symtab,
                scope_path,
            )

        return self._walk_chain_segments(
            segments[1:], current_element, current_type, symtab, scope_path
        )

    def _type_definition_element(
        self, type_name: str, symtab: SymbolTable
    ) -> Optional[Any]:
        """Definition element named *type_name*, or ``None`` when unindexed.

        Used as the navigation origin after a cast: the cast type, not the
        receiver's own declaration, owns the features that follow it.
        """
        for key in (type_name, str(type_name).split("::")[-1]):
            info = symtab._definition_features.get(key)
            if info and info.get("element") is not None:
                return info["element"]
        return None

    def _walk_chain_segments(
        self,
        segments: list[str],
        current_element: Any,
        current_type: Optional[str],
        symtab: SymbolTable,
        scope_path: Sequence[str] = (),
    ) -> bool:
        """Walk the remaining *segments* of a feature chain.

        Each segment is located first among the current element's
        structural children, then — as a fallback — as a feature of the
        current element's declared type (see
        :meth:`_resolve_segment_through_type`).
        """
        for segment in segments:
            # 1) Structural navigation: find `segment` among the current
            #    element's descendants, stopping at that element's own
            #    subtree boundary.
            next_element = self._find_member(current_element, segment)
            if next_element is not None:
                current_element = next_element
                next_type = self._get_element_type(next_element)
                if next_type is not None:
                    current_type = next_type
                continue

            # 2) Type-definition navigation (v0.60.0): look `segment` up as
            #    a feature of the current element's declared type.
            types = (
                [current_type]
                if current_type is not None
                else self._feature_scope_types(current_element, symtab, set())
            )
            # Issue #361: a usage without a declaration of its own
            # (`perform action runJob references collect;`) inherits the
            # members of its subsetting target's type, so the navigation
            # type is whichever of those feature scopes declares *segment*.
            resolved = None
            for type_name in types:
                resolved = self._resolve_segment_through_type(
                    segment, type_name, symtab, scope_path
                )
                if resolved is not None:
                    break
            if resolved is None:
                return False
            current_element, current_type = resolved
        return True

    def _context_types_for_resolution(
        self, element: Any, symtab: Optional[SymbolTable] = None
    ) -> list[str]:
        """Declared type names visible to *element* as feature scopes.

        Walks the element's parent chain and collects the declared type of
        each enclosing *usage* (innermost first) — a usage inherits the
        members of its type, so ``part myCar : Car`` makes ``engine`` (a
        member of ``Car``) visible inside myCar's body.  Stops at the first
        enclosing definition: definition members are already visible via
        the symbol table's scope walk.

        A usage without its own declaration inherits from whatever it
        subsets or redefines: in

        ``part aisleX :> shelvesX { part cartonX : CargoX :> parcelsX; }``

        ``aisleX`` is untyped but subsets ``shelvesX``, whose type ``ShelfX``
        declares ``parcelsX``, so the subsetting target supplies the feature
        scope (issue #55).  Resolution follows the chain transitively and
        stops at cycles.
        """
        types: list[str] = []
        seen: set[str] = set()
        visited: set[int] = set()
        node = element
        while node is not None and type(node).__name__ != "Model":
            if getattr(node, "is_definition", False):
                # Issue #135: the definition's own members are reachable
                # through the symbol table's scope walk, but the features it
                # inherits from a standard library supertype are not.  Adding
                # the definition itself as a feature scope lets the library
                # lineage of ``metadata def M`` (``SysML::MetadataItem`` ->
                # ``KerML::Metaobject``) supply ``annotatedElement``.
                enclosing = getattr(node, "name", None)
                if enclosing and str(enclosing) not in seen:
                    seen.add(str(enclosing))
                    types.append(str(enclosing))
                break
            for declared in self._feature_scope_types(node, symtab, visited):
                if declared not in seen:
                    seen.add(declared)
                    types.append(declared)
            node = getattr(node, "parent", None)
        return types

    def _feature_scope_types(
        self,
        usage: Any,
        symtab: Optional[SymbolTable],
        visited: set[int],
        depth: int = 0,
    ) -> list[str]:
        """Type names a usage contributes as a feature scope.

        Uses the usage's own declaration when it has one, otherwise follows
        its subsetting and redefinition targets so an untyped
        ``part x :> y`` inherits y's type (issue #55).
        """
        if usage is None or depth > 20 or id(usage) in visited:
            return []
        visited.add(id(usage))
        declared = self._get_element_types(usage)
        if declared:
            return declared
        if symtab is None:
            return []
        targets: list[str] = []
        # Issue #360: reference subsetting is inheritance as well, so a
        # performed action written `references collect` inherits the features
        # of collect's type exactly as `:> collect` would.
        for attr in ("_specializes_names", "_redefined_refs", "_referenced_refs"):
            for name in getattr(usage, attr, None) or []:
                resolved: list[str] = []
                target = None
                if attr == "_redefined_refs":
                    # Issue #216: a redefinition denotes the inherited feature
                    # it redefines, so a same-named import must not decide the
                    # body's feature scope.  In
                    #     part :>> board { part :>> socket; }
                    # the scope comes from ``Board`` (the type of the inherited
                    # ``board``), never from an imported ``board : Other``.
                    target = self._redefined_declaration(usage, str(name), symtab)
                    if target is None:
                        target = self._redefined_declaration_in_enclosing_types(
                            usage, str(name), symtab, visited, depth
                        )
                if target is None:
                    target = self._resolve_feature_by_name(usage, str(name), symtab)
                if target is not None:
                    resolved = self._feature_scope_types(
                        target, symtab, visited, depth + 1
                    )
                if not resolved:
                    # The target may be a redefinition written without a type
                    # of its own (`part :>> shelves;`), which then contributes
                    # nothing. The declaration it redefines, in a supertype,
                    # still supplies the feature scope (issue #84).
                    resolved = self._declared_scope_types_for_target(
                        usage, str(name), symtab, visited, depth
                    )
                if not resolved:
                    # Issue #204: the target can be a standard-library usage
                    # (`rendering r :> Views::asElementTable`).  Library
                    # declarations never enter the model's symbol table, so
                    # neither walk above can land on it; its members live in
                    # the library index, and the lineage of the qualified name
                    # supplies the feature scope instead.
                    library_scope = _library_scope_name(str(name))
                    if library_scope:
                        resolved = [library_scope]
                targets.extend(resolved)
        return targets

    def _declared_scope_types_for_target(
        self,
        usage: Any,
        name: str,
        symtab: Optional[SymbolTable],
        visited: set[int],
        depth: int = 0,
    ) -> list[str]:
        """Types of the supertype declaration a typeless target stands for.

        ``part :>> shelves;`` redefines a feature without restating its type,
        so following the reference lands back on the redefinition itself. The
        original declaration lives in a supertype and carries the type that
        the nested body needs (issue #84).
        """
        if symtab is None or not name:
            return []
        simple = str(name).split("::")[-1]
        node = getattr(usage, "parent", None)
        hops = 0
        while node is not None and hops < 100:
            if getattr(node, "is_definition", False):
                found = self._find_literal_member_in_lineage(node, simple, symtab)
                if found is not None and found is not usage:
                    resolved = self._feature_scope_types(
                        found, symtab, visited, depth + 1
                    )
                    if resolved:
                        return resolved
            node = getattr(node, "parent", None)
            hops += 1
        # Issue #215: a redefinition nested in usages redefines a member of an
        # enclosing usage's *type*, not of a lexical definition.  In
        #     part rack : Rack { part :>> slot { part :>> board { part :>> pin; } } }
        # ``:>> board`` redefines ``Rack::slot::board : Board``, so ``Board``
        # is the feature scope its body needs (``pin``); no definition
        # ancestor of the redefinition declares ``board``.
        found = self._redefined_declaration_in_enclosing_types(
            usage, simple, symtab, visited, depth
        )
        if found is not None and found is not usage:
            resolved = self._feature_scope_types(found, symtab, visited, depth + 1)
            if resolved:
                return resolved
        # Issue #225: a redefinition whose declaration lives only in the
        # library lineage still narrows the feature scope its body needs.
        #     attribute u : DimensionOneUnit { attribute :>> unitConversion
        #         { attribute :>> conversionFactor = 2; } }
        # MeasurementUnit declares ``unitConversion : UnitConversion``, so
        # the body of ``:>> unitConversion`` must see UnitConversion's
        # members even though no model element holds the declaration.
        if symtab is not None and depth <= 4:
            found_types = self._library_scope_types_for_redefinition(
                usage, simple, symtab
            )
            if found_types:
                return found_types
        return []

    def _library_canonical_supertypes(
        self,
        type_name: str,
        symtab: Optional[SymbolTable],
    ) -> list[str]:
        """Library-canonical names reachable via a local type's supertypes (#238).

        ``attribute def LocalUnit :> MeasurementReferences::DimensionOneUnit``
        is a model-local subtype: ``_library_canonical_name`` answers nothing
        for ``LocalUnit`` itself, but its recorded supertype chain reaches the
        library.  Follow the supertypes the symbol table recorded for the
        definition, breadth-first, and return every library-canonical name
        found (duplicates removed), bounded to keep degenerate cyclic inputs
        finite.
        """
        if symtab is None or not type_name:
            return []
        pending = [type_name]
        seen = {type_name}
        found: list[str] = []
        while pending:
            name = pending.pop(0)
            info = symtab._definition_features.get(name)
            supertypes = (info or {}).get("supertypes") or []
            for sup in supertypes:
                sup = str(sup)
                if not sup or sup in seen:
                    continue
                seen.add(sup)
                canonical = _library_canonical_name(sup)
                if canonical and "::" in canonical:
                    if canonical not in found:
                        found.append(canonical)
                else:
                    pending.append(sup)
            if len(seen) >= 60:
                break
        return found

    def _library_scope_types_for_redefinition(
        self,
        usage: Any,
        name: str,
        symtab: Optional[SymbolTable],
    ) -> list[str]:
        """Declared types of a feature redefined from a library lineage (#225).

        The model walks above end at the model boundary when nothing in the
        loaded model declares the redefined feature.  Walk the enclosing
        declaration's library supertype chain instead and answer the
        feature's declared type from the library element that carries it.
        A scope type that is a model-local subtype of a library type
        (``attribute def LocalUnit :> ... DimensionOneUnit``, issue #238)
        canonicalizes to nothing by itself; its recorded supertypes are
        chased until a library-canonical name appears before the library
        chain walk starts.
        """
        if symtab is None or not name:
            return []
        simple = name.rpartition("::")[2].strip() or name
        node = getattr(usage, "parent", None)
        hops = 0
        while node is not None and type(node).__name__ != "Model" and hops < 100:
            scopes: list[str] = []
            for type_name in self._get_element_types(node):
                canonical = _library_canonical_name(str(type_name))
                if canonical and "::" in canonical:
                    scopes.append(canonical)
                    continue
                for chased in self._library_canonical_supertypes(
                    str(type_name), symtab
                ):
                    if chased not in scopes:
                        scopes.append(chased)
            for canonical in scopes:
                # The declaration can sit anywhere up the library supertype
                # chain: unitConversion is declared by MeasurementUnit, not
                # by DimensionOneUnit itself.
                pending = [canonical]
                seen_types = {canonical}
                while pending:
                    entry = pending.pop(0)
                    if simple not in _library_features(entry):
                        continue
                    for element in _library_element_names(entry):
                        feature = self._find_member(element, simple)
                        if feature is None:
                            continue
                        types = [str(t) for t in self._get_element_types(feature) if t]
                        if types:
                            return types
                    for sup in self._library_type_supertypes(entry):
                        if sup and sup not in seen_types and len(seen_types) < 40:
                            seen_types.add(sup)
                            pending.append(sup)
                    if len(seen_types) >= 40:
                        break
            node = getattr(node, "parent", None)
            hops += 1
        return []

    def _resolve_through_redefinition(
        self,
        ref_str: str,
        symtab: SymbolTable,
        element: Any,
    ) -> bool:
        """Resolve *ref_str* through a redefining ancestor's declared type (#225).

        Inside ``attribute :>> unitConversion { attribute :>> conversionFactor
        = 2; }`` the body is scoped by the redefined feature's declared type
        (``MeasurementUnit::unitConversion : UnitConversion``), so
        ``conversionFactor`` is a plain feature reference there -- not an
        implicit standard-library import.
        """
        if symtab is None or element is None:
            return False
        ref = ref_str.split("::")[0]
        node = getattr(element, "parent", None)
        hops = 0
        while node is not None and type(node).__name__ != "Model" and hops < 100:
            visited: set[int] = set()
            for scope_type in self._feature_scope_types(node, symtab, visited):
                canonical = _library_canonical_name(str(scope_type))
                if canonical and ref in self._library_type_members(canonical):
                    return True
            node = getattr(node, "parent", None)
            hops += 1
        return False

    def _redefined_declaration_in_enclosing_types(
        self,
        usage: Any,
        name: str,
        symtab: Optional[SymbolTable],
        visited: set[int],
        depth: int = 0,
    ) -> Optional[Any]:
        """Declaration a nested redefinition stands for, found in a type scope.

        A redefinition body sees the members of the usage it redefines, and
        that usage may be declared in the type of an enclosing usage instead of
        a lexical definition (issue #215)::

            part rack : Rack { part :>> slot { part :>> board { part :>> pin; } } }

        ``:>> board`` redefines ``Rack::slot::board : Board``; the enclosing
        ``rack : Rack`` supplies ``Rack``, whose ``slot`` body declares
        ``board``.  Walking the enclosing usage types innermost-first finds the
        declaration without inventing a definition ancestor.

        Returning the inherited declaration also keeps a same-named import from
        shadowing it, so ``Lib::board : Other`` cannot lend ``Other``'s
        ``socket`` to the redefinition body (issue #216).
        """
        if symtab is None or not name or depth > 20:
            return None
        simple = str(name).split("::")[-1]
        original = self._redefined_declaration(usage, simple, symtab)
        if original is not None:
            return original

        parent = getattr(usage, "parent", None)
        if parent is None or getattr(parent, "is_definition", False):
            return None
        if type(parent).__name__ == "Model":
            return None

        # Feature scope of the enclosing usage: the declaration an enclosing
        # redefinition stands for, or the types of a plainly typed usage.  A
        # plainly typed enclosing usage contributes one scope per declared
        # type (``part rack : Left, Right``), matching issue #70.
        scopes: list[Any] = []
        parent_redef = getattr(parent, "_redefined_refs", None) or []
        if parent_redef:
            enclosing = self._redefined_declaration_in_enclosing_types(
                parent, str(parent_redef[0]), symtab, visited, depth + 1
            )
            if enclosing is not None:
                scopes.append(enclosing)
        else:
            # Types of a plainly typed enclosing usage contribute one scope
            # per declared type (``part rack : Left, Right``, issue #70).
            # For an enclosing usage with NO declared type, subsetting still
            # supplies the scope (``snapshot now :> rack`` inherits Rack):
            # consult the same helper the body-resolution walk uses, not
            # just the declared types (issue #237).
            for type_name in self._feature_scope_types(
                parent, symtab, set(visited), depth + 1
            ):
                info = symtab._definition_features.get(str(type_name))
                if info is None or info.get("element") is None:
                    aliased = symtab.resolve_definition_key(str(type_name))
                    if aliased is not None:
                        info = symtab._definition_features.get(aliased)
                if info is not None and info.get("element") is not None:
                    scopes.append(info["element"])

        for scope in scopes:
            found = self._find_member(scope, simple)
            if found is not None and found is not usage:
                return found
        return None

    def _find_literal_member_in_lineage(
        self,
        definition: Any,
        name: str,
        symtab: Optional[SymbolTable],
        depth: int = 0,
        seen: Optional[set[int]] = None,
        exclude: Optional[Any] = None,
    ) -> Optional[Any]:
        """Literal (not effective-name) member lookup along a supertype chain.

        Unlike :meth:`_find_effective_member` this ignores anonymous
        redefinitions, so the original declaration is reachable even when a
        subtype redefines it.  *exclude* skips one member (the redefinition
        itself) while still descending into the supertypes, so a member that
        redefines a sibling in its own body does not shadow the original
        (issue #99).
        """
        if definition is None or depth > 12:
            return None
        if seen is None:
            seen = set()
        if id(definition) in seen:
            return None
        seen.add(id(definition))
        for child in getattr(definition, "children", None) or []:
            if child is exclude:
                continue
            if getattr(child, "name", None) == name:
                return child
        for super_name in self._definition_supertypes(definition, symtab):
            info = symtab.definition_info(super_name) if symtab is not None else None
            if not info or info.get("element") is None:
                continue
            found = self._find_literal_member_in_lineage(
                info["element"], name, symtab, depth + 1, seen
            )
            if found is not None:
                return found
        return None

    def _resolve_feature_by_name(
        self, element: Any, name: str, symtab: SymbolTable
    ) -> Optional[Any]:
        """Resolve *name* from the scope enclosing *element*.

        Used to follow ``:>`` and ``:>>`` targets back to the usage that
        declares their type.  Returns any named element, not just a
        definition, because the target of a subsetting is itself a usage.
        """
        table = symtab._element_scopes.get(id(element))
        node = getattr(element, "parent", None)
        hops = 0
        while table is None and node is not None and hops < 100:
            table = symtab._element_scopes.get(id(node))
            node = getattr(node, "parent", None)
            hops += 1
        if table is None:
            table = symtab
        resolved = self._resolve_dotted_reference(name, table, symtab)
        if resolved is None:
            # Inherited features are not in any symbol table: ``DepotX :>
            # StoreX`` makes StoreX's ``shelvesX`` visible inside DepotX, but
            # lookup only walks enclosing scopes (issue #73).  A nested body
            # also inherits the feature scope of the usage it is written in,
            # which no symbol table records at all (issues #84 and #86).
            resolved = self._resolve_inherited_feature(
                element, str(name).split("::")[-1], symtab
            )
        if resolved is None:
            resolved = self._resolve_in_usage_type_scope(
                element, str(name).split("::")[-1], symtab
            )
        if resolved is None:
            resolved = self._resolve_in_redefined_body(
                element, str(name).split("::")[-1], symtab
            )
        return resolved

    def _resolve_dotted_reference(
        self, name: str, table: Optional[SymbolTable], symtab: SymbolTable
    ) -> Optional[Any]:
        """Resolve a dotted feature chain such as ``scan.technician``.

        ``_resolve_qualified_name`` only walks ``::`` namespace parts, so a
        subsetting target written as a feature chain (``part worker :>
        scan.technician``) never resolved to the usage it names and the
        members of that usage's body stayed invisible to the subsetting part
        (issue #359).  Every segment resolves in the scope opened by the
        previous one: the element's registered element scope when it has one,
        else the member scope of the parent table.
        """
        if table is None:
            return None
        segments = [seg for seg in str(name or "").split(".") if seg]
        if len(segments) < 2:
            return symtab._resolve_qualified_name(str(name), table)
        current = table
        found = None
        for index, seg in enumerate(segments):
            found = symtab._resolve_qualified_name(seg, current)
            if found is None:
                return None
            scope = symtab._element_scopes.get(id(found))
            if scope is None:
                scope = current._scope_for_member(seg, found)
            if scope is None:
                return found if index == len(segments) - 1 else None
            current = scope
        return found

    def _resolve_in_redefined_body(
        self, element: Any, name: str, symtab: Optional[SymbolTable]
    ) -> Optional[Any]:
        """Resolve *name* in the body of a member an enclosing usage redefines.

        ``render rendering grid :>> grid { view cell :> column; }`` redefines a
        rendering of the supertype. The members its nested body sees are the
        ones declared in that original rendering's body, which belongs to no
        scope the lookup walks (issue #99).  A reference form
        (``render gridX``) is followed to the rendering it names.
        """
        if symtab is None or not name:
            return None
        node = getattr(element, "parent", None)
        hops = 0
        while node is not None and hops < 100:
            targets = list(getattr(node, "_redefined_refs", None) or [])
            for target in targets:
                simple = str(target).split("::")[-1]
                owner = getattr(node, "parent", None)
                while owner is not None:
                    if getattr(owner, "is_definition", False):
                        found = self._find_literal_member_in_lineage(
                            owner, simple, symtab, exclude=node
                        )
                        if found is not None:
                            hit = self._find_member_deep(found, name, symtab)
                            if hit is not None:
                                return hit
                    owner = getattr(owner, "parent", None)
            node = getattr(node, "parent", None)
            hops += 1
        return None

    def _find_member_deep(
        self,
        member: Any,
        name: str,
        symtab: Optional[SymbolTable],
        depth: int = 0,
        seen: Optional[set[int]] = None,
    ) -> Optional[Any]:
        """Find *name* among *member*'s body members, following references."""
        if member is None or depth > 6:
            return None
        if seen is None:
            seen = set()
        if id(member) in seen:
            return None
        seen.add(id(member))
        for child in getattr(member, "children", None) or []:
            if getattr(child, "name", None) == name:
                return child
        for child in getattr(member, "children", None) or []:
            hit = self._find_member_deep(child, name, symtab, depth + 1, seen)
            if hit is not None:
                return hit
        for ref in getattr(member, "_referenced_refs", None) or []:
            pointed = self._resolve_feature_by_name(member, str(ref), symtab)
            if pointed is not None and pointed is not member:
                hit = self._find_member_deep(pointed, name, symtab, depth + 1, seen)
                if hit is not None:
                    return hit
        return None

    def _resolve_in_usage_type_scope(
        self, element: Any, name: str, symtab: Optional[SymbolTable]
    ) -> Optional[Any]:
        """Resolve *name* against the types of enclosing usages.

        A body written inside a usage sees that usage's type's features, not
        just the features of the enclosing definition: ``part rack :> shelves
        { part bin :> bins; }`` reaches ``bins`` through ``shelves``'s type
        ``Shelf`` (issue #84), and ``part box : Box { part :>> lid { attribute
        :>> color; } }`` reaches ``color`` through ``Box`` -> ``lid`` ->
        ``Lid`` (issue #86).
        """
        if symtab is None or not name:
            return None

        node = getattr(element, "parent", None)
        hops = 0
        visited: set[int] = set()
        while node is not None and type(node).__name__ != "Model" and hops < 100:
            if not getattr(node, "is_definition", False):
                for type_name in self._feature_scope_types(node, symtab, visited):
                    found = self._resolve_member_of_type_name(type_name, name, symtab)
                    if found is not None:
                        return found
            node = getattr(node, "parent", None)
            hops += 1
        return None

    def _resolve_member_of_type_name(
        self, type_name: Any, name: str, symtab: Optional[SymbolTable]
    ) -> Optional[Any]:
        """Search the definition named *type_name* and its supertypes."""
        if symtab is None or not type_name:
            return None
        info = symtab.definition_info(type_name)
        if not info or info.get("element") is None:
            return None
        return self._resolve_member_in_lineage(info["element"], name, symtab)

    def _resolve_inherited_feature(
        self, element: Any, name: str, symtab: Optional[SymbolTable]
    ) -> Optional[Any]:
        """Resolve *name* in the lineage of an enclosing definition.

        Members of a supertype are visible inside the subtype's body even
        though no scope owns them, so ``:>`` chains are walked explicitly
        (issue #73).
        """
        if symtab is None or not name:
            return None
        node = getattr(element, "parent", None)
        hops = 0
        while node is not None and hops < 100:
            if getattr(node, "is_definition", False):
                found = self._resolve_member_in_lineage(node, name, symtab)
                if found is not None:
                    return found
                # Issue #135: the lineage above stops at the model boundary.
                # A ``metadata def`` inherits ``annotatedElement`` from
                # ``SysML::MetadataItem`` -> ``KerML::Metaobject``, and
                # library types never enter ``_definition_features``.
                found = self._resolve_library_inherited_feature(node, name, symtab)
                if found is not None:
                    return found
            node = getattr(node, "parent", None)
            hops += 1
        return None

    def _resolve_library_inherited_feature(
        self, definition: Any, name: str, symtab: Optional[SymbolTable]
    ) -> Optional[Any]:
        """Feature *name* inherited from a standard library supertype.

        Issue #135: ``metadata def M`` implicitly specializes
        ``SysML::MetadataItem`` (see :meth:`_index_definition`), which
        reaches ``KerML::Metaobject``'s ``annotatedElement : Element[1..*]``.
        Library declarations have no ``_definition_features`` entry, so the
        model-side lineage walk in :meth:`_resolve_member_in_lineage` never
        enters them and every inherited library feature looked unbound.
        """
        if not name or symtab is None:
            return None
        for super_name in self._definition_supertypes(definition, symtab):
            queue = [str(super_name)]
            seen: set[str] = set()
            while queue and len(seen) < 128:
                current = queue.pop(0)
                if current in seen:
                    continue
                seen.add(current)
                typed = self._library_member_types(current).get(name)
                if typed is not None:
                    return _LibraryFeature(name, typed)
                queue.extend(self._library_type_supertypes(current))
        return None

    def _resolve_member_in_lineage(
        self,
        definition: Any,
        name: str,
        symtab: Optional[SymbolTable],
        depth: int = 0,
        seen: Optional[set[int]] = None,
    ) -> Optional[Any]:
        """Most specific declaration of *name* in *definition*'s supertypes.

        The definition's own members win, then each supertype is searched
        depth first, so a redefinition in the nearest subtype shadows the
        original (issue #73).
        """
        if definition is None or depth > 12:
            return None
        if seen is None:
            seen = set()
        if id(definition) in seen:
            return None
        seen.add(id(definition))
        found = self._find_effective_member(definition, name)
        if found is not None:
            return found
        for super_name in self._definition_supertypes(definition, symtab):
            info = symtab.definition_info(super_name) if symtab is not None else None
            if not info or info.get("element") is None:
                continue
            found = self._resolve_member_in_lineage(
                info["element"], name, symtab, depth + 1, seen
            )
            if found is not None:
                return found
        return None

    def _definition_supertypes(
        self, element: Any, symtab: Optional[SymbolTable]
    ) -> list[str]:
        """Ordered supertype names of a definition element (issue #73)."""
        name = getattr(element, "name", None)
        if name and symtab is not None:
            info = symtab._definition_features.get(name)
            if info and info.get("supertypes"):
                return list(info["supertypes"])
        grammar = getattr(element, "grammar", None)
        if grammar is not None and symtab is not None:
            try:
                return list(symtab._extract_supertypes(grammar))
            except Exception:
                return []
        return []

    def _find_effective_member(self, container: Any, name: str) -> Optional[Any]:
        """Direct member of *container* whose effective name is *name*.

        An anonymous redefinition (``part : ColdShelfX :>> shelvesX``) has
        no name of its own, so the redefined feature's simple name is used
        (issue #73).
        """
        if not name:
            return None
        for child in getattr(container, "children", None) or []:
            if getattr(child, "name", None) == name:
                return child
            for ref in getattr(child, "_redefined_refs", None) or []:
                if str(ref).split("::")[-1] == name:
                    return child
        return None

    def _context_feature_members(
        self, element: Any, symtab: Optional[SymbolTable]
    ) -> list[Any]:
        """Elements whose *body* members are visible inside *element*.

        A redefinition that adds members widens the feature scope of the
        usages that subset it: in

        ``part def ExtendedX :> StoreX { part :>> shelvesX { part extraBinsX; } }``

        ``extraBinsX`` is a member of the redefining part, not of ``ShelfX``
        (issue #73).
        """
        members: list[Any] = []
        seen: set[int] = set()
        visited: set[int] = set()
        node = element
        while node is not None and type(node).__name__ != "Model":
            if getattr(node, "is_definition", False):
                break
            for found in self._feature_scope_members(node, symtab, visited):
                if id(found) not in seen:
                    seen.add(id(found))
                    members.append(found)
            node = getattr(node, "parent", None)
        return members

    def _feature_scope_members(
        self,
        usage: Any,
        symtab: Optional[SymbolTable],
        visited: set[int],
        depth: int = 0,
    ) -> list[Any]:
        """Subsetting and redefinition targets of *usage*, transitively."""
        if usage is None or symtab is None or depth > 20 or id(usage) in visited:
            return []
        visited.add(id(usage))
        targets: list[Any] = []
        # Issue #360: the member-level twin of `_feature_scope_types`, so
        # reference subsetting passes the same inherited members through.
        for attr in ("_specializes_names", "_redefined_refs", "_referenced_refs"):
            for name in getattr(usage, attr, None) or []:
                target = self._resolve_feature_by_name(usage, str(name), symtab)
                if attr == "_redefined_refs":
                    # A redefinition names a declaration of a supertype, and
                    # plain name lookup can instead hit a same-named
                    # importable definition in an enclosing package (e.g.
                    # `flow :>> f` inside `connection def B :> A` when
                    # package P also declares `flow f`). The redefined
                    # declaration is the member whose body is visible here,
                    # so prefer it over the scope hit (issue #139).
                    original = self._redefined_declaration(usage, str(name), symtab)
                    if original is not None:
                        target = original
                if target is None or target is usage:
                    # A member that redefines a declaration of its supertype
                    # resolves to itself in the enclosing scope, which hides the
                    # original: the scope belongs to the original (issue #99).
                    original = self._redefined_declaration(usage, str(name), symtab)
                    if original is not None:
                        target = original
                if target is not None and target is not usage:
                    targets.append(target)
                    targets.extend(
                        self._feature_scope_members(target, symtab, visited, depth + 1)
                    )
                    # `render gridX` names another rendering; its body is the
                    # body this member exposes (issue #99).
                    for ref in getattr(target, "_referenced_refs", None) or []:
                        pointed = self._resolve_reference_target(
                            target, str(ref), symtab
                        )
                        if pointed is not None and pointed is not target:
                            if id(pointed) not in visited:
                                targets.append(pointed)
                                targets.extend(
                                    self._feature_scope_members(
                                        pointed, symtab, visited, depth + 1
                                    )
                                )
        return targets

    def _resolve_reference_target(
        self, member: Any, ref: str, symtab: Optional[SymbolTable]
    ) -> Optional[Any]:
        """Resolve a ``render X`` reference from outside the member's own scope.

        The member itself holds the name (``render grid;`` is a rendering named
        ``grid`` that refers to another rendering of the same name), so lookup
        starts one scope up and skips the member (issue #99).
        """
        if symtab is None or not ref:
            return None
        node = getattr(member, "parent", None)
        hops = 0
        while node is not None and hops < 100:
            table = symtab._element_scopes.get(id(node))
            if table is not None:
                found = symtab._resolve_qualified_name(str(ref), table)
                if found is not None and found is not member:
                    return found
            node = getattr(node, "parent", None)
            hops += 1
        return None

    def _redefined_declaration(
        self, usage: Any, name: str, symtab: Optional[SymbolTable]
    ) -> Optional[Any]:
        """The supertype declaration a member's redefinition stands for.

        Redefinition lookup starts in the owning type's direct supertypes
        (KerML 7.3.4.5), so the redefinition in a subtype must not shadow the
        declaration it redefines when the body of that declaration is what
        the nested members see (issues #84, #99).
        """
        if symtab is None or not name:
            return None
        simple = str(name).split("::")[-1]
        node = getattr(usage, "parent", None)
        hops = 0
        while node is not None and hops < 100:
            if getattr(node, "is_definition", False):
                found = self._find_literal_member_in_lineage(
                    node, simple, symtab, exclude=usage
                )
                if found is not None and found is not usage:
                    return found
            node = getattr(node, "parent", None)
            hops += 1
        return None

    def _resolve_through_context(
        self,
        ref_str: str,
        symtab: SymbolTable,
        element: Any,
    ) -> bool:
        """Resolve a chained reference through the element's context types.

        Members of an enclosing usage's declared type are visible features
        inside the usage's body: in

        ``part myCar : Car { attribute carPower :\u003e engine::power; }``

        the head ``engine`` is a member of ``Car`` (myCar's type) and
        ``power`` a member of ``Engine`` (engine's type).  Namespace
        qualifiers (``::``) and feature-chain dots (``.``) are treated
        uniformly as segment separators.  Strictly existence-based: every
        segment must resolve, so typos still produce errors (v0.60.0).
        """
        if element is None:
            return False
        if ref_str.startswith("~"):
            ref_str = ref_str.lstrip("~").strip()
        segments = [
            seg for part in ref_str.split(".") for seg in part.split("::") if seg
        ]
        if not segments:
            return False
        head = segments[0]
        for context_type in self._context_types_for_resolution(element, symtab):
            resolved = self._resolve_segment_through_type(head, context_type, symtab)
            if resolved is None:
                continue
            current_element, current_type = resolved
            if len(segments) == 1:
                # Issue #365: a positional parameter redefinition replaces
                # the inherited parameter, so the type's parameter name is no
                # longer a feature of the usage.
                if self._parameter_redefined_by_position(
                    element, head, context_type, symtab
                ):
                    continue
                return True
            if self._walk_chain_segments(
                segments[1:], current_element, current_type, symtab
            ):
                return True
        # Members declared in the body of a redefinition are visible through
        # the usage that subsets it (issue #73).
        for context_member in self._context_feature_members(element, symtab):
            member = self._find_effective_member(context_member, head)
            if member is None:
                continue
            if len(segments) == 1:
                return True
            member_type = self._get_element_type(member)
            if self._walk_chain_segments(segments[1:], member, member_type, symtab):
                return True
        return False

    def _resolve_this_reference(
        self,
        plain: str,
        symtab: SymbolTable,
        scope_path: Sequence[str] = (),
        element: Any = None,
    ) -> bool:
        """Whether ``this.<name>`` names a member of the owning occurrence.

        Inside a feature body ``this`` is the occurrence that owns the
        expression: the innermost enclosing usage, or the enclosing
        definition when the constraint sits directly in a definition body.
        That is the rule ``_Evaluator._context_namespace`` applies, and it
        is why ``SequenceFunctions::size(this.subactions)`` evaluates while
        this check reported the very same spelling as unresolved
        (issue #343).

        The remaining segments are resolved against that occurrence only —
        declared in its body, inherited from a model supertype, or supplied
        by the standard-library lineage of its kind
        (``Actions::Action::subactions``).  Nothing else is consulted, so a
        misspelled member, a ``this`` with no owning occurrence (package
        level), and an occurrence whose kind carries no such feature all
        stay unresolved and are still reported.
        """
        head, _, tail = plain.partition(".")
        if head != "this" or not tail:
            return False
        context = self._this_context_element(element)
        if context is None:
            return False
        current_type = self._get_element_type(context)
        if current_type is None:
            # A usage written without a type still carries the library
            # lineage of its kind: `action other;` is an Actions::Action.
            kind = type(context).__name__
            current_type = implied_library_base(
                f"{kind}Definition"
            ) or implied_library_base(kind)
        segments = [segment.strip() for segment in tail.split(".") if segment.strip()]
        return self._walk_chain_segments(
            segments, context, current_type, symtab, scope_path
        )

    def _this_context_element(self, element: Any) -> Optional[Any]:
        """Element ``this`` names inside *element*, or None when there is none.

        The owning occurrence is the innermost enclosing usage or
        definition.  A constraint (or assertion) wrapper is the expression
        carrier, not the occurrence, and a package or model is a namespace,
        so both are skipped the way the evaluator skips them; a ``this``
        that only ever sees those has no occurrence to name.
        """
        node = element
        while node is not None:
            kind = type(node).__name__
            if kind == "Model":
                return None
            if kind not in _THIS_CONTEXT_SKIPPED_KINDS:
                return node
            node = getattr(node, "parent", None)
        return None

    def _qualify_type_name(
        self,
        type_name: Optional[str],
        symtab: SymbolTable,
        scope_path: Sequence[str] = (),
    ) -> Optional[str]:
        """Qualified name of *type_name* as seen from *scope_path* (issue #102).

        A type usage records the type name as written, so ``in e : Element;``
        keeps the leaf name even when ``Element`` reaches the scope through
        ``private import KerML::Root::Element``.  Member lookup then searched
        a definition called ``Element``, found none, and reported the
        navigation as unresolved.  Resolve the written name against the
        scope's own definitions and imports first, so the library members of
        the imported type are consulted.

        Names already qualified, and names that the model itself declares,
        are returned unchanged: a local definition shadows an import.
        """
        if not type_name or "::" in type_name:
            return type_name

        table: Optional[SymbolTable] = symtab
        for scope_name in scope_path:
            if table is None:
                break
            table = table._children.get(scope_name, table)

        while table is not None:
            if type_name in table._definition_features:
                return type_name
            imported = table._imported_symbols.get(type_name)
            if isinstance(imported, str):
                return imported
            if imported is not None:
                qualified = self._library_symbol_qualified_name(type_name)
                if qualified:
                    return qualified
            table = getattr(table, "_parent", None)
        # issue #141: a bare library name reached through a star import
        # (`private import KerML::*` re-exports `Element` via
        # `KerML::Kernel`/`Core`/`Root`) is not recorded in the model
        # table, so qualify it through the library facts' sole declarer —
        # the same canonicalisation `_resolve_library_reference` applies.
        qualified = self._library_symbol_qualified_name(type_name)
        if qualified:
            return qualified
        return type_name

    def _library_symbol_qualified_name(self, name: str) -> Optional[str]:
        """Qualified name of the library element called *name*, if unique.

        Wildcard imports record the symbol object, which carries no qualified
        name, so the library facts are asked which namespace declares it.
        """
        try:
            from sysmlpy import library_facts

            facts = library_facts.get(None)
        except Exception:  # pragma: no cover - library index unavailable
            return None
        namespace = facts.resolve(name)
        if not namespace:
            return None
        qualified = f"{namespace}::{name}"
        return qualified if facts.exists(qualified) else None

    def _inherited_feature_type(
        self,
        element: Any,
        symtab: SymbolTable,
        scope_path: Sequence[str] = (),
    ) -> Optional[str]:
        """Type a feature inherits by subtyping (``:>`` / ``:>>``).

        A feature that writes no ``: Type`` takes the type of the feature it
        specializes, so ``attribute x :> values`` (with ``values : Real``) is
        a ``Real`` and not an instance of its owner (issue #336).  Returns
        ``None`` when the subsetted feature names no type, so callers keep
        looking instead of guessing.
        """
        path = list(scope_path)
        for target in getattr(element, "_specializes_names", ()) or ():
            if not isinstance(target, str) or not target:
                continue
            resolved = self._resolve_call_target(target, symtab, path)
            declared = (
                getattr(resolved, "typed_by_name", None)
                if resolved is not None
                else None
            )
            if isinstance(declared, str) and declared:
                followed = self._follow_feature_type(declared, symtab, path)
                if isinstance(followed, str) and followed:
                    return followed
        return None

    def _resolve_segment_through_type(
        self,
        segment: str,
        current_type: Optional[str],
        symtab: SymbolTable,
        scope_path: Sequence[str] = (),
    ) -> Optional[tuple[Any, Optional[str]]]:
        """Resolve *segment* as a feature of the definition named *current_type*.

        Returns ``(member_element, feature_type_name)`` on success so the
        chain walk can continue from the resolved feature, or ``None`` when
        the feature does not exist on the type (directly or inherited).
        """
        if current_type is None:
            return None

        # A type named through an import is recorded as written (``Element``
        # after ``private import KerML::Root::Element``); qualify it against
        # the referencing scope so its library members are consulted
        # (issue #102).
        qualified_type = self._qualify_type_name(current_type, symtab, scope_path)
        if qualified_type is not None:
            current_type = qualified_type

        # Accept qualified type names ('ScalarValues::Real') by trying the
        # full name first, then the simple name.  The simple-name fallback is
        # suppressed for a qualified standard library type (issue #82): an
        # unrelated local definition that happens to share the leaf name must
        # not lend the library type features it does not declare, or a typo
        # such as ``n.typo`` against ``KerML::Root::Namespace`` would only be
        # reported when no local ``Namespace`` existed.
        def_names = [current_type]
        if "::" in current_type and current_type not in symtab._definition_features:
            # issue #131: `A::Box` names the definition indexed as
            # `Alpha::Box` when the package declares `A` as a short name.
            # Rewrite it before the leaf-name fallback runs, or the fallback
            # picks whichever same-named definition was registered first and
            # the diagnostics depend on file order.
            aliased = symtab.resolve_definition_key(current_type)
            if aliased is not None:
                def_names = [aliased]
            else:
                library_members = self._library_type_members(current_type)
                if not library_members:
                    def_names.append(current_type.split("::")[-1])

        for def_name in def_names:
            def_info = symtab._definition_features.get(def_name)
            if def_info is None:
                continue

            if segment in def_info["features"]:
                defining_type = def_name
            else:
                # Inherited feature: walk the supertype chain.
                defining_type = symtab.find_defining_type_for_feature(segment, def_name)
                if defining_type is None:
                    continue
                if defining_type not in symtab._definition_features:
                    # Issue #135: the walk answers from the library lineage,
                    # but a library type carries no member element in the model
                    # index, so returning here would hand back ``(None, None)``
                    # and stop a chained navigation (``annotatedElement.owner``)
                    # that the inherited-element route below resolves.  Defer
                    # to that route instead: it returns the inherited element
                    # plus its declared type, and the chain hop has a member to
                    # walk.
                    continue

            feature_type = self._get_feature_type(segment, defining_type, symtab)

            # Locate the member element for further structural navigation.
            defining_info = symtab._definition_features.get(defining_type)
            member_element = None
            if defining_info is not None:
                member_element = self._find_member(defining_info["element"], segment)

            if feature_type is None and member_element is not None:
                # ``attribute x :> values`` writes no type of its own: its
                # contract is the type of what it subsets, so the chain must
                # not fall back to the owner type (issue #336).
                feature_type = self._inherited_feature_type(
                    member_element, symtab, scope_path
                )

            return member_element, feature_type

        # Issue #135: a model definition can inherit a feature from a
        # standard library supertype (``metadata def M`` specializes
        # ``SysML::MetadataItem``, which reaches ``KerML::Metaobject``'s
        # ``annotatedElement : Element[1..*]``).  Library declarations never
        # enter ``_definition_features``, so the loop above cannot see them.
        for def_name in def_names:
            def_info = symtab._definition_features.get(def_name)
            if not def_info or def_info.get("element") is None:
                continue
            inherited = self._resolve_library_inherited_feature(
                def_info["element"], segment, symtab
            )
            if inherited is not None:
                return inherited, getattr(inherited, "typed_by_name", None)

        # Issue #82: a feature typed by a standard library definition never
        # enters ``_definition_features``, which indexes only the model under
        # analysis, so every member access on such a type was reported as an
        # unresolved identifier.  Consult the library by the qualified name
        # only: a bare ``Namespace`` must keep resolving through the model's
        # own index so a local definition still shadows the library one.
        if "::" in current_type and segment in self._library_type_members(current_type):
            # Issue #134: hand back the member's own type when the library
            # states one, so a chained access (``n.ownedMember.owner``) keeps
            # resolving instead of stopping after the first step.
            return None, self._library_member_types(current_type).get(segment)

        # Issue #204: the context type can name a standard-library *usage*
        # (`rendering r :> Views::asElementTable`), which the index above may
        # not carry.  Ask the library lineage the same question the model
        # index answers for a model definition: does the type declare this
        # feature, directly or through its supertypes?  Existence-based, so a
        # misspelled segment still returns None and stays UNDEFINED_SYMBOL.
        # Bare names are excluded (issue #82): a local definition with the
        # same leaf name must keep shadowing the library one.
        if "." in current_type or "::" in current_type:
            library_name = _library_scope_name(current_type)
            if library_name and segment in _library_features(library_name):
                return None, self._library_member_types(library_name).get(segment)

        return None

    _LIBRARY_TYPE_MEMBERS: dict[str, frozenset[str]] = {}
    _LIBRARY_MEMBER_TYPES: dict[str, dict[str, str]] = {}
    _LIBRARY_TYPE_SUPERTYPES: dict[str, tuple[str, ...]] = {}

    def _library_name_in_facts(self, name: str) -> bool:
        """True when *name* names a standard-library element (any spelling).

        Issue #82 local-shadow: ``KerML::Root::Namespace`` is a library type,
        so a user definition that merely shares the leaf name ``Namespace``
        must not answer the qualified reference.  The facts index knows both
        declarations and re-exports, so it answers reliably for any qualified
        library name.
        """
        if "::" not in name:
            return False
        try:
            from sysmlpy import library_facts

            return library_facts.get(None).exists(name)
        except Exception:  # noqa: BLE001
            return False

    def _canonical_library_name(self, type_name: str) -> str:
        """Written library name -> the qualified name of its declaration.

        A model writes ``SysML::ActionDefinition``, but the standard library
        declares it in ``SysML::Systems`` and re-exports it.  Member and
        supertype reads are keyed on declaring packages, so the re-exported
        spelling found no declaration at all and ``annotatedElement.owner``
        (issue #135) stopped after the first access step.
        """
        if "::" not in type_name:
            return type_name
        try:
            from sysmlpy import library_facts

            facts = library_facts.get(None)
            declaring = facts.declaring_namespace(type_name)
        except Exception:  # noqa: BLE001 — no facts index: keep the written name
            return type_name
        if not declaring:
            # No re-export answers for the written qualifier: the table may
            # key the declaration under a package the umbrella name cannot
            # name (``SysML::MetadataItem`` vs ``Metadata::MetadataItem``),
            # so fall back to the single declarer of the leaf (issue #135).
            try:
                return (
                    facts.sole_declaration(type_name.rpartition("::")[2].strip())
                    or type_name
                )
            except Exception:  # noqa: BLE001
                return type_name
        leaf = type_name.rpartition("::")[2].strip()
        candidate = f"{declaring}::{leaf}"
        # ``declaring_namespace`` answers for the *re-exporting* package, so
        # ``SysML::MetadataItem`` came back as itself: the tables key
        # declarations (``Metadata::MetadataItem``), not the umbrella package
        # a model is allowed to write.  A name the tables do not key as a
        # declaration cannot answer member or supertype reads, so fall back
        # to the single declarer of the leaf name (issue #135).
        try:
            keyed = candidate in facts.facts
        except Exception:  # noqa: BLE001
            keyed = False
        if keyed:
            return candidate
        try:
            sole = facts.sole_declaration(leaf)
        except Exception:  # noqa: BLE001
            sole = None
        return sole or candidate

    def _resolve_library_reference(self, type_name: str) -> str:
        """Canonical declaring name for a library type, qualified or written bare.

        Library sources name imported types relatively, so a supertype table
        holds ``Classifier`` (declared in ``KerML::Core``) and
        ``SysML::Systems::Behavior`` for a ``Behavior`` that ``Systems`` imports
        from ``KerML::Kernel``.  A table read keyed on either spelling finds no
        declaration and the supertype walk stops one step in, which is why
        ``annotatedElement.owner`` never reached ``Element::owner`` (#135).
        """
        canonical = self._canonical_library_name(type_name)
        if canonical != type_name:
            return canonical
        leaf = type_name.rpartition("::")[2].strip()
        if not leaf:
            return type_name
        try:
            from sysmlpy import library_facts

            sole = library_facts.get(None).sole_declaration(leaf)
        except Exception:  # noqa: BLE001
            return type_name
        return sole or type_name

    def _library_own_members(self, type_name: str) -> frozenset[str]:
        """Member names a standard library definition declares itself.

        Only qualified library names are answered here.  Two halves of the
        library are consulted: the SysML models that ``sysmlpy`` can load (a
        ``metadata def`` such as ``MetadataUsage`` contributes the features of
        its extracted definition body) and the KerML namespace tables built by
        the library visitor (those carry ``Namespace`` and its kin, which no
        model loader materialises).
        """
        members: set[str] = set()
        type_name = self._canonical_library_name(type_name)
        leaf = type_name.split("::")[-1]
        index = SymbolTable()
        for lib_model in LibrarySymbolIndex.model_for_name(None, {leaf}):
            for element in lib_model.find():
                if getattr(element, "name", None) != leaf:
                    continue
                # ``model_for_name`` matches on the leaf, so confirm the
                # enclosing package path actually ends with the qualified
                # name before trusting the element's features.
                if not self._element_name_suffix(element).endswith(type_name):
                    continue
                grammar = getattr(element, "grammar", None)
                if grammar is None:
                    continue
                members |= index._extract_features(grammar)

        table = LibrarySymbolIndex.library_namespace_table(type_name)
        if table is not None:
            members |= set(getattr(table, "_symbols", {}) or {})
            # Issue #219: a KerML namespace also answers the symbols of the
            # namespaces it imports (ISQ::length is a re-exported ISQBase
            # symbol); membership must consult the import table too.
            members |= set(getattr(table, "_imported_symbols", {}) or {})

        return frozenset(members)

    def _qualify_library_reference(self, owner: str, ref: str) -> str:
        """Resolve a library-relative type name against its owning package.

        A KerML body writes ``specializes Element`` and ``typed_by Element``
        with bare names; the resolver needs ``KerML::Root::Element`` so the
        next access step keeps answering from the library.
        """
        ref = (ref or "").strip().strip("'\"")
        if not ref or "::" in ref:
            return ref
        try:
            from sysmlpy import library_facts

            facts = library_facts.get(None)
        except Exception:  # noqa: BLE001 — no facts index: leave the name bare
            return ref
        pkg = owner.rsplit("::", 1)[0] if "::" in owner else ""
        while pkg:
            candidate = f"{pkg}::{ref}"
            try:
                if facts.exists(candidate):
                    return candidate
            except Exception:  # noqa: BLE001
                break
            pkg = pkg.rsplit("::", 1)[0] if "::" in pkg else ""
        return ref

    def _library_type_supertypes(self, type_name: str) -> tuple[str, ...]:
        """Supertypes a standard library definition specializes (issue #137)."""
        cached = self._LIBRARY_TYPE_SUPERTYPES.get(type_name)
        if cached is not None:
            return cached
        type_name = self._canonical_library_name(type_name)
        cached = self._LIBRARY_TYPE_SUPERTYPES.get(type_name)
        if cached is not None:
            return cached
        found: list[str] = []
        leaf = type_name.split("::")[-1]
        index = SymbolTable()
        for lib_model in LibrarySymbolIndex.model_for_name(None, {leaf}):
            for element in lib_model.find():
                if getattr(element, "name", None) != leaf:
                    continue
                if not self._element_name_suffix(element).endswith(type_name):
                    continue
                grammar = getattr(element, "grammar", None)
                if grammar is None:
                    continue
                found.extend(index._extract_supertypes(grammar))
        node = LibrarySymbolIndex.library_type_node(type_name)
        if node is not None:
            found.extend(str(s) for s in (node.get("specializes") or []))
        result = tuple(
            dict.fromkeys(
                q
                for q in (
                    self._resolve_library_reference(
                        self._qualify_library_reference(type_name, s)
                    )
                    for s in found
                )
                if q
            )
        )
        self._LIBRARY_TYPE_SUPERTYPES[type_name] = result
        return result

    def _model_member(
        self, qualified_namespace: str, member_name: str, symtab: SymbolTable
    ) -> Any:
        """Resolve ``qualified_namespace::member_name`` as a model member (#153).

        ``Q::sizeX`` where ``package Q { attribute sizeX; }`` names a package
        member, not a definition feature; walk the namespace path through the
        symbol table's child scopes and look the leaf up in the last one.
        """
        if not qualified_namespace:
            return None
        current = symtab
        for part in qualified_namespace.split("::"):
            part = part.strip()
            if not part:
                return None
            found = current.lookup(part)
            if found is None:
                return None
            nxt = current._scope_for_member(part, found)
            if nxt is None:
                nxt = current._children.get(part)
            if nxt is None:
                return None
            current = nxt
        return current.lookup(member_name)

    def _model_prefix_resolves(
        self, qualified_namespace: str, symtab: SymbolTable
    ) -> bool:
        """True when every ``::`` segment of *qualified_namespace* resolves (#221).

        Unlike :meth:`_model_member` this asks only whether the prefix names
        an existing model element, not whether it holds a member; it gates
        the bare-leaf rescue so a declared prefix with a missing member is
        reported instead of being papered over by a same-named feature.
        """
        if not qualified_namespace:
            return False
        current = symtab
        for part in qualified_namespace.split("::"):
            part = part.strip()
            if not part:
                return False
            found = current.lookup(part)
            if found is None:
                return False
            nxt = current._scope_for_member(part, found)
            if nxt is None:
                nxt = current._children.get(part)
            if nxt is not None:
                current = nxt
        return True

    def _library_type_members(self, type_name: str) -> frozenset[str]:
        """Every member a standard library type answers, inherited included.

        Issue #137: a namespace inherits most of what it answers from
        ``Element`` (``owner``, ``ownedRelationship``, ``name``), so reading
        only the declared body made ``n.owner`` an unresolved identifier while
        ``n.ownedMember`` resolved.
        """
        cached = self._LIBRARY_TYPE_MEMBERS.get(type_name)
        if cached is not None:
            return cached

        members = set(self._library_own_members(type_name))
        seen = {type_name}
        stack = list(self._library_type_supertypes(type_name))
        while stack:
            sup = stack.pop()
            if not sup or sup in seen:
                continue
            seen.add(sup)
            members |= self._library_own_members(sup)
            stack.extend(self._library_type_supertypes(sup))

        result = frozenset(members)
        self._LIBRARY_TYPE_MEMBERS[type_name] = result
        return result

    def _library_member_types(self, type_name: str) -> dict[str, str]:
        """Member name -> qualified type name for a library type (issue #134).

        ``n.ownedMember.owner`` needs to know that ``ownedMember`` is typed by
        ``Element``; without a type the resolver stopped after the first step
        and the chained access lost its type.
        """
        cached = self._LIBRARY_MEMBER_TYPES.get(type_name)
        if cached is not None:
            return cached

        type_name = self._canonical_library_name(type_name)
        cached = self._LIBRARY_MEMBER_TYPES.get(type_name)
        if cached is not None:
            return cached

        result: dict[str, str] = {}
        leaf = type_name.split("::")[-1]
        for lib_model in LibrarySymbolIndex.model_for_name(None, {leaf}):
            for element in lib_model.find():
                if getattr(element, "name", None) != leaf:
                    continue
                if not self._element_name_suffix(element).endswith(type_name):
                    continue
                for child in getattr(element, "children", []) or []:
                    name = getattr(child, "name", None)
                    typed = getattr(child, "_typed_by_name", None)
                    if name and typed:
                        result.setdefault(
                            str(name),
                            self._resolve_library_reference(
                                self._qualify_library_reference(type_name, str(typed))
                            ),
                        )
        node = LibrarySymbolIndex.library_type_node(type_name)
        if node is not None:
            for child in node.get("children", []) or []:
                if not isinstance(child, dict):
                    continue
                raw = child.get("declaredName") or child.get("declaredShortName")
                name = raw.strip("'\"") if isinstance(raw, str) else ""
                typed = (child.get("typed_by") or [None])[0]
                if name and typed:
                    result.setdefault(
                        name,
                        self._resolve_library_reference(
                            self._qualify_library_reference(type_name, str(typed))
                        ),
                    )

        seen = {type_name}
        stack = list(self._library_type_supertypes(type_name))
        while stack:
            sup = stack.pop()
            if not sup or sup in seen:
                continue
            seen.add(sup)
            for name, typed in self._library_member_types(sup).items():
                result.setdefault(name, typed)

        self._LIBRARY_MEMBER_TYPES[type_name] = result
        return result

    @staticmethod
    def _element_name_suffix(element: Any) -> str:
        """Dotted-free qualified name of *element*, root package included."""
        parts: list[str] = []
        node = element
        for _ in range(32):
            name = getattr(node, "name", None)
            if not name:
                break
            parts.append(str(name))
            node = getattr(node, "parent", None)
            if node is None:
                break
        return "::".join(reversed(parts))

    @staticmethod
    def _find_member(element: Any, name: str) -> Optional[Any]:
        """Find a member named *name* within *element*'s subtree (1 level + nesting)."""
        # Direct children first
        for child in getattr(element, "children", []):
            if getattr(child, "name", None) == name:
                return child
        # Nested usage children (usage parts contain structure)
        for child in getattr(element, "children", []):
            for grand in getattr(child, "children", []):
                if getattr(grand, "name", None) == name:
                    return grand
        return None

    # -- expression type checking & static evaluation (v0.55.0 Phase C) -------

    def _check_expression_types(
        self,
        model: Any,
        symtab: SymbolTable,
        lib_roots: list[Path] | None = None,
    ) -> list[SemanticIssue]:
        """Operator operand type compatibility + unit-dimension safety.

        Walks expression bodies (same sources as
        :meth:`_check_expression_identifiers`) and, for every operator
        node, classifies the operand categories and validates the
        combination:

        - arithmetic (``+ - * / %``): numeric operands (or string for
          ``+``); ``-`` requires both operands (no ``1 - 2 - 3``
          misinterpretation: left-associative)
        - relational (``< > <= >=``): ordered (numeric or string) types
        - equality (``== !=``): compatible categories
        - logical (``and or xor implies not``) and ``..`` range: boolean /
          integral rules respectively
        - unit-dimension compatibility (pint) when both sides carry SI
          quantity types
        """
        checker = ExpressionTypeChecker(self, symtab, lib_roots)
        return checker.check(model)

    def _check_unit_compatibility(
        self,
        model: Any,
        symtab: SymbolTable,
        lib_roots: list[Path] | None = None,
    ) -> list[SemanticIssue]:
        """Unit-dimension compatibility inside expressions (pint-backed)."""
        checker = ExpressionTypeChecker(self, symtab, lib_roots)
        return checker.check_units(model)

    def _check_expression_derivations(
        self,
        model: Any,
        symtab: SymbolTable,
        lib_roots: list[Path] | None = None,
    ) -> list[SemanticIssue]:
        """Derive ``*``/``/`` dimension algebra vs declared typing."""
        checker = ExpressionTypeChecker(self, symtab, lib_roots)
        return checker.check_derivations(model)

    # -- OCL well-formedness constraints ------------------------------------

    def _grammar_dict_for_checks(
        self,
        model: Any,
        issues: list[SemanticIssue],
        check_name: str,
    ) -> dict | None:
        """Return the model's grammar dict for a semantic check.

        The checks used to do ``load_grammar(model.dump())`` inside a bare
        ``try/except`` that returned an empty findings list, so any defect
        in serialization (see #45/#46) silently disabled the whole check
        and the analysis reported a clean model (issue #47).  Prefer the
        already-parsed grammar tree (``model.grammar.get_definition()``),
        which needs no round trip at all, and only fall back to the text
        route for models built without one.  If neither works, record the
        skipped check as an error finding instead of hiding it.
        """
        grammar = getattr(model, "grammar", None)
        if grammar is not None:
            getter = getattr(grammar, "get_definition", None)
            if getter is not None:
                try:
                    data = getter()
                except Exception:  # noqa: BLE001 - fall through to text route
                    data = None
                if isinstance(data, dict) and data.get("ownedRelationship"):
                    return data
        try:
            import sysmlpy

            data = sysmlpy.load_grammar(model.dump())
            if isinstance(data, dict) and data.get("ownedRelationship"):
                return data
        except Exception as exc:  # noqa: BLE001 - reported below
            issues.append(
                SemanticIssue(
                    severity="error",
                    code="SEMANTIC_CHECK_SKIPPED",
                    message=(
                        f"Semantic check '{check_name}' could not run: the "
                        f"model's grammar tree could not be serialized or "
                        f"reparsed ({type(exc).__name__}: {exc}). Findings "
                        f"from this check are missing from the report"
                    ),
                    element=model,
                )
            )
            return None
        return None

    def _check_trigger_payloads(
        self,
        model: Any,
        symtab: "SymbolTable",
        lib_roots: list,
    ) -> list[SemanticIssue]:
        """Resolve ``accept <Sig>`` trigger payload references (Goal 9).

        The shorthand ``accept <Sig> [when <expr>]`` binds a transition
        trigger to a payload/signal definition.  A typo there is
        silent today: the transition simply never fires, and nothing
        in analyze() looks at payload names.  Two parse shapes exist
        (both verified against the visitor output):

        - bare ``accept Sig`` — PayloadParameter carries an
          OwnedFeatureTyping → QualifiedName reference;
        - guarded ``accept Sig when expr`` — the visitor parks the
          name in ``identification.declaredName`` with no typing.

        In both the name is meant as a reference to a declared
        definition, so each payload name is resolved against the
        symbol table in the transition's scope.  Unresolved payloads
        produce UNRESOLVED_TRIGGER_PAYLOAD errors.  When both an
        identification and a typing are present (``accept e : T``),
        only the typing is a reference — the identification is a
        fresh declaration.
        """
        issues: list[SemanticIssue] = []
        visit = self._grammar_dict_for_checks(model, issues, "_check_trigger_payloads")
        if visit is None:
            return issues

        for element, scope_path in self._walk_usages(model):
            # Transitions live inside State definitions' grammar trees
            # (no TransitionUsage object of their own) — extracting at
            # the State level attributes each payload to exactly one
            # element and keeps the scope path correct.
            if type(element).__name__ != "State":
                continue
            grammar_def = None
            grammar = getattr(element, "grammar", None)
            if grammar is None:
                continue
            try:
                grammar_def = grammar.get_definition()
            except Exception:
                continue
            if not isinstance(grammar_def, dict):
                continue
            for payload in _find_payload_parameters(grammar_def):
                ref = _payload_reference(payload)
                if not ref:
                    continue
                if self._is_resolved(ref, symtab, scope_path, lib_roots):
                    continue
                issues.append(
                    SemanticIssue(
                        severity="error",
                        code="UNRESOLVED_TRIGGER_PAYLOAD",
                        message=(
                            f"Accept trigger payload '{ref}' in "
                            f"{type(element).__name__} "
                            f"'{getattr(element, 'name', '<anonymous>')}' "
                            "does not resolve to a defined symbol; the "
                            "transition can never fire"
                        ),
                        element=element,
                        reference=ref,
                    )
                )
        return issues

    @staticmethod
    def _suppress_duplicate_allocation_end_symbols(
        issues: list["SemanticIssue"],
        allocation_issues: list["SemanticIssue"],
    ) -> None:
        """Drop the generic ``UNDEFINED_SYMBOL`` an allocation end repeats.

        Issue #202: a redefinition end (``end firstX : T :>> source;``) loads
        as a child element *and* carries its declared type in the allocation
        definition, so one missing type was reported twice: the specific
        ``ALLOCATION_END_TYPE_UNRESOLVED`` (which names the end it belongs to)
        from ``_allocation_issues`` and the generic ``UNDEFINED_SYMBOL`` from
        the reference walk.  Keep the specific one and drop the generic
        duplicate for the same reference, but only when it sits inside the very
        allocation element that reported it — an unrelated undefined symbol
        that happens to share the name keeps its diagnostic, and a missing end
        with no allocation guard (a plain ``end y : Missing;`` typed in a
        usage) still reports ``UNDEFINED_SYMBOL`` as before.
        """
        guarded = {
            (issue.reference, id(issue.element))
            for issue in allocation_issues
            if issue.code == "ALLOCATION_END_TYPE_UNRESOLVED"
        }
        if not guarded:
            return
        references = {reference for reference, _ in guarded}
        element_ids = {element_id for _, element_id in guarded}

        kept: list["SemanticIssue"] = []
        for issue in issues:
            if issue.code == "UNDEFINED_SYMBOL" and issue.reference in references:
                node = issue.element
                hops = 0
                while node is not None and hops < 64:
                    if id(node) in element_ids:
                        break
                    node = getattr(node, "parent", None)
                    hops += 1
                if node is not None:
                    continue
            kept.append(issue)
        issues[:] = kept

    def _walk_usages(self, model: Any):
        """Yield ``(element, scope_path)`` for every usage-like element."""

        def walk(element, scope_path):
            name = getattr(element, "name", None)
            elem_type = type(element).__name__
            is_container = owns_namespace(element)
            child_scope = scope_path
            if is_container and name is not None and elem_type != "Model":
                child_scope = scope_path + [name]
            yield element, scope_path
            for child in getattr(element, "children", []):
                yield from walk(child, child_scope)

        yield from walk(model, [])

    def _check_requirement_coverage(
        self,
        model: Any,
        uncovered_scope: Sequence[str] | None = None,
        uncovered_leaf_only: bool = False,
    ) -> list[SemanticIssue]:
        """Cross-check requirement traceability coverage (Goal 9).

        Reuses the Goal 2 traceability extractor: every requirement
        *usage* with no ``satisfy`` *and* no ``verify`` relationship
        yields a REQUIREMENT_UNCOVERED warning.  ``requirement def``
        declarations are categories/templates, not traceable
        instances, and are never flagged.  Partially covered
        requirements (satisfied but unverified or vice versa) are not
        flagged — that is a project-progress signal, not a
        well-formedness problem.

        Issue #235 scoping (applies ONLY to the flagged warnings, not
        to the traceability report): ``uncovered_scope`` restricts
        warnings to requirements whose qualified name equals or is
        nested under one of the given qualified-name prefixes (matched
        at ``::`` boundaries); ``uncovered_leaf_only`` restricts
        warnings to leaf requirements (no nested requirement usage
        beneath them).  Default (``None``/``False``) preserves the
        unfiltered behavior.
        """
        issues: list[SemanticIssue] = []
        try:
            from sysmlpy.traceability import extract_traceability

            report = extract_traceability(model)
        except Exception:
            return issues
        # Leaf/non-leaf is computed over ALL requirement traces (covered
        # ones included): a nested covered requirement still makes its
        # parent a container, not a leaf.
        leaf_qns: set[str] | None = None
        if uncovered_leaf_only:
            all_qns = [
                t.qualified_name
                for t in getattr(report, "requirements", [])
                if getattr(t, "qualified_name", "")
            ]
            leaf_qns = {
                qn
                for qn in all_qns
                if not any(
                    other != qn and other.startswith(qn + "::") for other in all_qns
                )
            }
        prefixes = tuple(uncovered_scope) if uncovered_scope else None
        for trace in report.uncovered():
            if getattr(trace, "is_definition", False):
                continue
            qn = trace.qualified_name or ""
            if prefixes is not None and not any(
                qn == p or qn.startswith(p + "::") for p in prefixes
            ):
                continue
            if leaf_qns is not None and qn not in leaf_qns:
                continue
            # Issue #158: distinguish like-named requirements by their
            # qualified path, keep the source element on the issue, and
            # never render ``None`` as a declared name.
            display = (
                trace.qualified_name
                if getattr(trace, "name", None) is not None
                else f"anonymous requirement in {trace.qualified_name}"
            )
            issues.append(
                SemanticIssue(
                    severity="warning",
                    code="REQUIREMENT_UNCOVERED",
                    message=(
                        f"Requirement '{display}' has no satisfy and "
                        "no verify relationships"
                    ),
                    element=getattr(trace, "element", None),
                    reference=trace.qualified_name or (trace.name or ""),
                )
            )
        return issues

    def _check_trace_targets(
        self,
        model: Any,
        symtab: "SymbolTable",
        lib_roots: list,
    ) -> list[SemanticIssue]:
        """Resolve ``satisfy <req> by <part>`` targets (Goal 9).

        A typo'd satisfy target is silent today — worse, the Goal 2
        traceability extractor materializes the dangling edge as a
        *phantom requirement* in coverage reports, so the real
        requirement reads uncovered while a fake one appears traced.
        Each satisfy target reference is resolved against the symbol
        table in the satisfying part's scope; unresolved targets
        produce UNRESOLVED_TRACE_TARGET errors.
        """
        issues: list[SemanticIssue] = []
        from sysmlpy.traceability import _satisfies_in_body

        for element, scope_path in self._walk_usages(model):
            grammar = getattr(element, "grammar", None)
            if grammar is None:
                continue
            if grammar.__class__.__name__ == "SatisfyRequirementUsage":
                self._check_trace_target(
                    element,
                    grammar,
                    scope_path,
                    symtab,
                    lib_roots,
                    issues,
                )
                continue
            if grammar.__class__.__name__ not in (
                "RequirementDefinition",
                "RequirementUsage",
            ):
                continue
            # Issue #223: a satisfy statement nested in a requirement
            # body is not yielded as a SatisfyRequirementUsage wrapper,
            # so its target was never checked here while the same
            # statement at package scope produced both diagnostics.
            # Scan the requirement's own body (nested requirement
            # bodies are skipped — they are visited at their own
            # scope); refs inside the body resolve in the
            # requirement's own namespace.
            name = getattr(element, "name", None)
            body_scope = (
                scope_path + [name]
                if owns_namespace(element) and name is not None
                else scope_path
            )
            try:
                grammar_def = grammar.get_definition()
            except Exception:
                continue
            if not isinstance(grammar_def, dict):
                continue
            for satisfy_dict in _satisfies_in_body(grammar_def):
                ors = satisfy_dict.get("ors")
                if not isinstance(ors, dict):
                    continue
                rf = ors.get("referencedFeature") or {}
                names = rf.get("names") if isinstance(rf, dict) else None
                if not names:
                    continue
                ref = "::".join(str(n) for n in names)
                self._check_trace_target_ref(
                    ref, element, body_scope, symtab, lib_roots, issues
                )
        return issues

    def _check_trace_target(
        self,
        element: Any,
        grammar: Any,
        scope_path: list[str],
        symtab: "SymbolTable",
        lib_roots: list,
        issues: list[SemanticIssue],
    ) -> None:
        """Check one package-scope ``satisfy`` wrapper element (Goal 9)."""
        ors = getattr(grammar, "ors", None)
        if ors is None:
            return
        try:
            ref = ors.dump().strip().rstrip(";").strip()
        except Exception:
            return
        if not ref:
            return
        self._check_trace_target_ref(
            ref, element, scope_path, symtab, lib_roots, issues
        )

    def _check_trace_target_ref(
        self,
        ref: str,
        element: Any,
        scope_path: list[str],
        symtab: "SymbolTable",
        lib_roots: list,
        issues: list[SemanticIssue],
    ) -> None:
        """Resolve one satisfy target *ref* and record the diagnostics."""
        if self._is_resolved(ref, symtab, scope_path, lib_roots):
            # Kind check: the target must be a requirement.
            # (Library-resolved targets yield no element here and
            # are left alone — conservative by design.)
            found = self._resolve_element(ref, symtab, scope_path)
            if found is not None and type(found).__name__ != "Requirement":
                issues.append(
                    SemanticIssue(
                        severity="warning",
                        code="TRACE_TARGET_NOT_REQUIREMENT",
                        message=(
                            f"satisfy target '{ref}' resolves to a "
                            f"{type(found).__name__}, not a "
                            "requirement"
                        ),
                        element=element,
                        reference=ref,
                    )
                )
            return
        issues.append(
            SemanticIssue(
                severity="error",
                code="UNRESOLVED_TRACE_TARGET",
                message=(
                    f"satisfy target '{ref}' in "
                    f"{type(element).__name__} "
                    f"'{getattr(element, 'name', '<anonymous>')}' does "
                    "not resolve to a defined requirement"
                ),
                element=element,
                reference=ref,
            )
        )

    @staticmethod
    def _resolve_element(
        ref_str: str,
        symtab: "SymbolTable",
        scope_path: list[str],
    ):
        """The model element *ref_str* resolves to, if any.

        Mirrors the symbol-table walk of :meth:`_is_resolved` (without
        the library-index shortcuts, which resolve to no model
        element).
        """
        current = symtab
        for scope_name in scope_path:
            child = current._children.get(scope_name)
            if child is not None:
                current = child
            else:
                break
        found = current.lookup(ref_str)
        if found is not None:
            return found
        if "::" in ref_str:
            parts = ref_str.split("::")
            table = current
            for part in parts[:-1]:
                found = table.lookup(part)
                if found is None:
                    return None
                table = table._children.get(part, table)
            return table.lookup(parts[-1])
        return None

    def _resolve_in_enclosing_scopes(
        self,
        ref: str,
        symtab: "SymbolTable",
        element: Any,
        lib_roots: list | None = None,
    ) -> bool:
        """Retry a ``satisfy ... by`` reference from each enclosing scope.

        Issue #213(a): a satisfy nested in a requirement body may name a
        feature of the requirement's subject (``satisfy r by
        device.sensor`` with ``subject device : Device``).  The element is
        walked with its enclosing *package* scope path, from which a subject
        is not visible, so the package scope reports the chain as
        unresolved.  Walk the element's parent chain and retry from every
        ancestor scope path before flagging.
        """
        node = element
        depth = 0
        while node is not None and depth < 20:
            name = getattr(node, "name", None)
            if isinstance(name, str) and name:
                path: list[str] = []
                walker = node
                guard = 0
                while walker is not None and guard < 20:
                    step_name = getattr(walker, "name", None)
                    if isinstance(step_name, str) and step_name:
                        path.append(step_name)
                    walker = getattr(walker, "parent", None)
                    guard += 1
                path.reverse()
                # The walk starts at the model root, whose name is a
                # generated UUID rather than a table key, so scope paths are
                # only meaningful as a suffix of the ancestor chain.  Try the
                # longest suffix first and fall back to shorter ones.
                for start in range(len(path)):
                    candidate = path[start:]
                    if candidate and self._is_resolved(
                        ref, symtab, candidate, lib_roots
                    ):
                        return True
            node = getattr(node, "parent", None)
            depth += 1
        return False

    def _check_satisfy_parts(
        self,
        model: Any,
        symtab: "SymbolTable",
        lib_roots: list,
    ) -> list[SemanticIssue]:
        """Resolve ``satisfy <req> by <part>`` subjects (Goal 9).

        The ``by`` reference names the satisfying part; both
        package-level satisfies (grammar ``SatisfyRequirementUsage``
        wrappers yielded by ``_walk_usages``) and satisfies nested
        inside requirement bodies (extracted from the requirement's
        grammar dict — the visitor surfaces nested verify members but
        not satisfy members) are checked.  An unresolved by-part is a
        UNRESOLVED_SATISFY_PART error.
        """
        issues: list[SemanticIssue] = []

        def issue(obj, ref):
            issues.append(
                SemanticIssue(
                    severity="error",
                    code="UNRESOLVED_SATISFY_PART",
                    message=(
                        f"satisfy 'by {ref}' does not resolve to a " "defined part"
                    ),
                    element=obj,
                    reference=ref,
                )
            )

        # superclassifier map for subject-type compatibility: walk
        # part/item definitions and collect ``:>`` targets
        supertypes: dict = {}
        for element, scope_path in self._walk_usages(model):
            if type(element).__name__ not in ("Part", "Item"):
                continue
            if not getattr(element, "is_definition", False):
                continue
            grammar = getattr(element, "grammar", None)
            if grammar is None:
                continue
            try:
                d = grammar.get_definition()
            except Exception:
                continue
            if not isinstance(d, dict):
                continue
            defn = d.get("definition") or {}
            decl = defn.get("declaration") or {}
            scp = decl.get("subclassificationpart") or {}
            sups = set()
            for rel in _as_list_dicts(scp.get("ownedRelationship")):
                if rel.get("name") != "OwnedSubclassification":
                    continue
                sc = rel.get("superclassifier") or {}
                names = sc.get("names")
                if isinstance(names, list) and names:
                    sups.add("::".join(str(n) for n in names))
            if sups and element.name:
                supertypes.setdefault(element.name, set()).update(sups)

        def _is_subtype(sub: str, sup: str, seen=None) -> bool:
            if sub == sup:
                return True
            if seen is None:
                seen = set()
            if sub in seen:
                return False
            seen.add(sub)
            for st in supertypes.get(sub, ()):
                if _is_subtype(st, sup, seen):
                    return True
            return False

        def subject_issue(req_name, subj_type, part_name, part_type):
            issues.append(
                SemanticIssue(
                    severity="warning",
                    code="SATISFY_SUBJECT_TYPE_MISMATCH",
                    message=(
                        f"satisfy 'by {part_name}' ({part_type}) is not "
                        f"related to requirement '{req_name}' subject "
                        f"type '{subj_type}'"
                    ),
                    reference=req_name,
                )
            )

        for element, scope_path in self._walk_usages(model):
            gname = (
                element.grammar.__class__.__name__
                if getattr(element, "grammar", None) is not None
                else ""
            )
            if gname == "SatisfyRequirementUsage":
                # package-level wrapper; .ssm dump is the by reference,
                # .ors dump the target requirement
                g = element.grammar
                ssm = getattr(g, "ssm", None)
                if ssm is None:
                    continue
                ref = ssm.dump().strip().rstrip(";").strip()
                if not ref:
                    continue
                if not self._is_resolved(ref, symtab, scope_path, lib_roots):
                    if not self._resolve_in_enclosing_scopes(
                        ref, symtab, element, lib_roots
                    ):
                        issue(element, ref)
                ors = getattr(g, "ors", None)
                target = (
                    ors.dump().strip().rstrip(";").strip() if ors is not None else None
                )
                if target:
                    self._check_subject_type(
                        element,
                        target,
                        ref,
                        symtab,
                        scope_path,
                        lib_roots,
                        supertypes,
                        _is_subtype,
                        subject_issue,
                    )
                continue
            if gname not in ("RequirementDefinition", "RequirementUsage"):
                continue
            # nested satisfy members: scan the requirement's grammar dict
            grammar = element.grammar
            if grammar is None:
                continue
            try:
                grammar_def = grammar.get_definition()
            except Exception:
                continue
            if not isinstance(grammar_def, dict):
                continue
            for sat in _find_named_dicts(grammar_def, "SatisfyRequirementUsage"):
                by_ref = _satisfy_by_ref(sat)
                if not by_ref:
                    continue
                if not self._is_resolved(by_ref, symtab, scope_path, lib_roots):
                    if not self._resolve_in_enclosing_scopes(
                        by_ref, symtab, element, lib_roots
                    ):
                        issue(element, by_ref)
                ors = sat.get("ors") or {}
                rf = ors.get("referencedFeature") or {}
                names = rf.get("names") if isinstance(rf, dict) else None
                if names:
                    target = "::".join(str(n) for n in names)
                    self._check_subject_type(
                        element,
                        target,
                        by_ref,
                        symtab,
                        scope_path,
                        lib_roots,
                        supertypes,
                        _is_subtype,
                        subject_issue,
                    )
        return issues

    def _check_subject_type(
        self,
        satisfy_obj: Any,
        target_ref: str,
        by_ref: str,
        symtab: "SymbolTable",
        scope_path: list[str],
        lib_roots: list,
        supertypes: dict,
        is_subtype,
        issue_fn,
    ) -> None:
        """SATISFY_SUBJECT_TYPE_MISMATCH (warning, conservative).

        ``satisfy <req> by <part>`` binds *part* as the satisfying
        element of *req*'s subject.  When both the subject's type and
        the by-part's type are known model definitions and neither is
        a (transitive) specialization of the other, flag a warning.
        Anything unresolvable — library types, untyped parts,
        requirements without a typed subject — is skipped.
        """
        target = self._resolve_element(target_ref, symtab, scope_path)
        if target is None:
            return
        subject = getattr(target, "subject", None)
        if not subject:
            return
        subj_type = subject[1]
        if (
            not subj_type
            or subj_type not in supertypes
            and (subj_type not in getattr(symtab, "_definition_features", {}))
        ):
            return
        by_el = self._resolve_element(by_ref, symtab, scope_path)
        if by_el is None:
            return
        part_type = self._get_element_type(by_el)
        if not part_type:
            return
        # both sides must be model-known (skip library typings)
        if part_type not in supertypes and (
            part_type not in getattr(symtab, "_definition_features", {})
        ):
            return
        if is_subtype(part_type, subj_type) or is_subtype(subj_type, part_type):
            return
        issue_fn(target_ref, subj_type, by_ref, part_type)

    def _check_verify_targets(
        self,
        model: Any,
        symtab: "SymbolTable",
        lib_roots: list,
    ) -> list[SemanticIssue]:
        """Resolve ``verify <vc>`` members inside requirements (Goal 9).

        ``verify v1 : VC;`` in a requirement body parses as a
        VerifyRequirementUsage whose ``ors`` holds the referenced
        verification-case name.  Notably the visitor drops the
        ``: VC`` typing specialization entirely (``fsp`` is empty), so
        a typo'd verification-case *type* is invisible — but the
        member name reference is checkable: resolve it against the
        symbol table in the requirement's scope.  Unresolved targets
        produce UNRESOLVED_VERIFY_TARGET errors (same contract as
        UNRESOLVED_TRACE_TARGET for satisfy).
        """
        issues: list[SemanticIssue] = []
        for element, scope_path in self._walk_usages(model):
            # verify members live inside requirement *and* verification case
            # grammar trees (no VerifyRequirementUsage object of their own).
            # Issue #123: the case body was never scanned, so a typo'd target
            # inside an objective vanished without a diagnostic.
            kind = type(element).__name__
            if kind not in (
                "Requirement",
                "VerificationCase",
                "VerificationDefinition",
            ):
                continue
            grammar = getattr(element, "grammar", None)
            if grammar is None:
                continue
            try:
                grammar_def = grammar.get_definition()
            except Exception:
                continue
            if not isinstance(grammar_def, dict):
                continue
            owner = "requirement" if kind == "Requirement" else "verification case"
            for vr in _find_named_dicts(grammar_def, "VerifyRequirementUsage"):
                for ref in self._verify_ref_names(vr):
                    if self._is_resolved(ref, symtab, scope_path, lib_roots):
                        target = self._resolve_element(
                            ref, symtab, scope_path, lib_roots
                        )
                        g = (
                            getattr(target, "grammar", None)
                            if target is not None
                            else None
                        )
                        gname = type(g).__name__ if g is not None else None
                        # Issue #151: a verify target must be a requirement.
                        # Resolving to anything else (a part, an action, ...)
                        # is not a verification and must be flagged.
                        if gname not in ("RequirementDefinition", "RequirementUsage"):
                            issues.append(
                                SemanticIssue(
                                    severity="error",
                                    code="INVALID_VERIFY_TARGET",
                                    message=(
                                        f"verify target '{ref}' in {owner} "
                                        f"'{getattr(element, 'name', '<anonymous>')}' "
                                        "resolves to a non-requirement element "
                                        f"({gname or 'unknown'})"
                                    ),
                                    element=element,
                                    reference=ref,
                                )
                            )
                        continue
                    issues.append(
                        SemanticIssue(
                            severity="error",
                            code="UNRESOLVED_VERIFY_TARGET",
                            message=(
                                f"verify target '{ref}' in {owner} "
                                f"'{getattr(element, 'name', '<anonymous>')}' "
                                "does not resolve to a defined element"
                            ),
                            element=element,
                            reference=ref,
                        )
                    )
        return issues

    def _resolve_element(
        self,
        ref_str: str,
        symtab: "SymbolTable",
        scope_path: list[str],
        lib_roots: list | None = None,
    ):
        """Return the element ``ref_str`` resolves to, or None (#151)."""
        current = symtab
        for part in scope_path:
            child = current._children.get(part)
            if child is not None:
                current = child
        if "::" in ref_str:
            table = current
            for i, part in enumerate(ref_str.split("::")):
                found = table.lookup(part)
                if found is None:
                    return None
                if i < len(ref_str.split("::")) - 1:
                    nxt = table._scope_for_member(part, found)
                    if nxt is None:
                        nxt = self._scope_for_typed_element(found, symtab)
                    if nxt is None:
                        return None
                    table = nxt
                else:
                    return found
            return None
        if "." in ref_str:
            segs = [s.strip() for s in ref_str.split(".") if s.strip()]
            base = current.lookup(segs[0]) if segs else None
            if base is None:
                return None
            scope = current._scope_for_member(segs[0], base)
            if scope is None:
                scope = self._scope_for_typed_element(base, symtab)
            for seg in segs[1:]:
                if scope is None:
                    return None
                found_seg = scope.lookup(seg)
                if found_seg is None:
                    return None
                return found_seg if seg == segs[-1] else found_seg
            return base
        return current.lookup(ref_str)

    @staticmethod
    def _verify_ref_names(vr: dict) -> list[str]:
        """Requirement reference(s) carried by a VerifyRequirementUsage dict.

        Two spellings reach here: ``verify <ref>;`` (an ``ors`` holding a
        referencedFeature) and ``verify requirement <ref>;`` (a nested
        declaration chain ending in an Identification).  Issue #123: the
        second spelling produced no diagnostic because only ``ors`` was read.
        """
        ors = vr.get("ors")
        if isinstance(ors, dict):
            rf = ors.get("referencedFeature") or {}
            names = rf.get("names") if isinstance(rf, dict) else None
            if names:
                return ["::".join(str(n) for n in names)]
            return []
        decl = vr.get("declaration")
        depth = 0
        while isinstance(decl, dict) and depth < 5:
            ident = decl.get("identification")
            if isinstance(ident, dict) and ident.get("declaredName"):
                return [str(ident["declaredName"])]
            decl = decl.get("declaration")
            depth += 1
        return []

    def _check_allocation_ends(
        self,
        model: Any,
        symtab: "SymbolTable",
        lib_roots: list,
    ) -> list[SemanticIssue]:
        """Resolve ``allocate <end> to <end>;`` endpoints (issue #43).

        Allocation endpoints never entered semantic analysis: the endpoints
        live as dump text on the Allocation's grammar connectorPart
        (``Allocation.source``/``.target``, issue #23) and no other pass
        collected them, so ``allocate Nope to T;`` analyzed clean.  Each
        endpoint name is resolved from the enclosing package's scope with the
        same machinery ordinary typings use (``_is_resolved``); an endpoint
        that does not resolve is an ALLOCATION_ENDPOINT_UNRESOLVED error.
        """
        issues: list[SemanticIssue] = []

        for element, scope_path in self._walk_usages(model):
            if type(element).__name__ != "Allocation":
                continue
            # Skip the standard-library roots of a library-backed analysis:
            # library models are truth, not subjects (the model-under-test's
            # scope paths do not start with a library root).
            if self._is_library_element(element, lib_roots):
                continue
            issues.extend(
                self._allocation_issues(element, scope_path, symtab, lib_roots)
            )
        return issues

    def _allocation_issues(
        self,
        element: Any,
        scope_path: list[str],
        symtab: "SymbolTable",
        lib_roots: list,
    ) -> list[SemanticIssue]:
        issues: list[SemanticIssue] = []
        ends = list(element.source) + list(element.target)

        # An endpoint of the form ``endName.feature`` is a feature of this allocation's
        # own end, and that end is not in the enclosing scope: ``end :>> source :
        # Vehicle;`` declared inside the allocation def. Resolving such an endpoint with
        # the package's scope alone reported *every* correct allocation as unresolved,
        # which is why ALLOCATION_ENDPOINT_UNRESOLVED could not block by default.
        # The ``allocate`` statement loads as a *usage* nested in the definition that
        # declares the ends, so the ends are collected from this element and every
        # enclosing allocation definition.
        end_types: dict[str, str] = {}
        scope_el: Any = element
        while scope_el is not None:
            if getattr(scope_el, "is_definition", False):
                for end_name, end_type, _is_redefinition in _allocation_definition_ends(
                    scope_el
                ):
                    if end_name and end_type:
                        end_types.setdefault(end_name, end_type)
            scope_el = getattr(scope_el, "parent", None)

        for end in ends:
            if not end:
                continue
            if "." in end and end.split(".", 1)[0] in end_types:
                verdict = self._feature_chain_ok(
                    end.split(".", 1)[1], end_types[end.split(".", 1)[0]], symtab
                )
                if verdict is None:  # cannot follow the chain: do not accuse it
                    continue
                if verdict:
                    continue
            if self._is_resolved(end, symtab, scope_path, lib_roots, element):
                continue
            issues.append(
                SemanticIssue(
                    severity="error",
                    code="ALLOCATION_ENDPOINT_UNRESOLVED",
                    message=(
                        f"Allocation endpoint '{end}' does not resolve "
                        f"in allocation "
                        f"'{getattr(element, 'name', '') or '<anonymous>'}'"
                    ),
                    element=element,
                    reference=end,
                )
            )

        # Definition-form ends (`end :>> name : Type;`) do not load as child
        # elements today (only interface ends do, issue #29), so their
        # typings never reach the symbol collection — resolve the declared
        # type right from the grammar body.  The nested allocate statements
        # of a definition DO load as child Allocations and were handled
        # above; this covers the end declarations themselves.
        if getattr(element, "is_definition", False):
            seen: set[str] = set()
            # Issue #155: resolve the type written on an end from the
            # declaring allocation definition's namespace (`P::A`), not the
            # enclosing package scope — a nested `item def Local;` used on
            # `end y : Local;` must resolve unqualified.
            end_scope = scope_path
            element_name = getattr(element, "name", "") or ""
            if element_name:
                end_scope = list(scope_path) + [element_name]
            # Issue #154: plain ends (`end y : Type;`) load as child
            # elements (issue #107), so the general reference check already
            # reports UNDEFINED_SYMBOL for the same source reference; skip
            # those ends here or one declaration produces two errors.
            # Redefinition ends (`end firstX : T :>> source;`) keep this
            # check even when they load as children: their allocation-role
            # typing must be diagnosed at the definition (issue #62/#63).
            child_names = {
                getattr(child, "name", None)
                for child in getattr(element, "children", [])
            }
            for end_name, end_type, is_redefinition in _allocation_definition_ends(
                element
            ):
                key = (end_name or "", end_type or "")
                if key in seen or not end_type:
                    continue
                seen.add(key)
                if end_name and end_name in child_names and not is_redefinition:
                    continue
                if self._is_resolved(end_type, symtab, end_scope, lib_roots, element):
                    continue
                issues.append(
                    SemanticIssue(
                        severity="error",
                        code="ALLOCATION_END_TYPE_UNRESOLVED",
                        message=(
                            f"Allocation end '{end_name or '<anonymous>'}' is "
                            f"typed by '{end_type}' which does not resolve"
                        ),
                        element=element,
                        reference=end_type,
                    )
                )
        return issues

    def _feature_chain_ok(
        self, chain: str, type_name: str, symtab: "SymbolTable"
    ) -> bool | None:
        """Does *chain* name features of *type_name*?

        ``True`` when every segment is a feature of the type it is applied to,
        ``False`` when a segment demonstrably is not, and ``None`` when the chain is
        longer than this helper can follow (it stops guessing rather than
        inventing an error).
        """
        current = type_name
        segments = chain.split(".")
        for index, part in enumerate(segments):
            if current not in symtab._definition_features:
                return None
            info = symtab._definition_features[current]
            if part not in info["features"]:
                defining = symtab.find_defining_type_for_feature(part, current)
                if defining is None:
                    return False
                current = defining
            if index < len(segments) - 1:
                next_type = self._get_feature_type(part, current, symtab)
                if next_type is None:
                    return None
                current = next_type
        return True

    def _is_library_element(self, element: Any, lib_roots: list) -> bool:
        """True when *element* (or an ancestor) was loaded from a library root.

        Library-backed analyses load the standard libraries as models; their
        elements must not be diagnosed as subjects.  Detection is structural:
        a library file's root package carries the loaded file's identity via
        ``_source_file`` when set by the loader; without that marker fall back
        to membership in the library root names.
        """
        el = element
        while el is not None:
            src = getattr(el, "_source_file", None)
            if src is not None and lib_roots:
                sp = str(src)
                for root in lib_roots:
                    if sp.startswith(str(root)):
                        return True
            el = getattr(el, "parent", None)
        return False

    def _check_related_elements(self, model: Any) -> list[SemanticIssue]:
        """Concrete interfaces need at least two related elements (#44).

        Mirrors OpenSysML ``internal/core/passes/w10b_related_elements.go``
        (KerML 1.1 §8.3.3.5 / §8.3.4.7) with the reference's exemptions: an
        abstract or variation definition supplies its ends through
        specialization, so only concrete definitions and usages with fewer
        than two ends are flagged.  An end is any child end feature of the
        interface (issue #29's InterfaceEnd children) or, for grammar-only
        shapes, the end/member names readable from the parsed body.  Ends
        supplied through subsetting/redefinition of what the interface
        specializes count — a subclass of a two-end interface is fine.

        Message text is OpenSysML's verbatim so cross-tool runs diff
        cleanly.  Model-only scope: the analyzed model's interfaces, not the
        bundled library's.
        """
        issues: list[SemanticIssue] = []
        for element, _scope_path in self._walk_usages(model):
            kind = type(element).__name__
            if kind != "Interface":
                continue
            if self._is_library_element(element, []):
                continue
            # The shared load tail sets is_abstract/is_variation from the
            # grammar prefix, but Interface.load_from_grammar returns early
            # on the v0.96.1 ends path — read the prefix here as well.
            if self._interface_is_abstract_or_variation(element):
                continue
            if element.ends and len(element.ends) >= 2:
                continue
            # ends may also arrive through the interface's supertypes — walk
            # the subclassification chain the way the analyzer resolves types.
            end_count = self._inherited_interface_end_count(element)
            if end_count and end_count >= 2:
                continue
            issues.append(
                SemanticIssue(
                    severity="error",
                    code="RELATED_ELEMENTS",
                    message="Must have at least two related elements",
                    element=element,
                    reference=getattr(element, "name", "") or "",
                )
            )
        return issues

    def _inherited_interface_end_count(self, iface: Any, _seen=None) -> int:
        """Ends an interface gains through specialization of another
        interface.  Conservative: only direct ``:>`` targets that are
        themselves Interfaces contribute their own (possibly inherited)
        ends."""
        if _seen is None:
            _seen = set()
        if id(iface) in _seen:
            return 0
        _seen.add(id(iface))
        total = 0
        grammar = getattr(iface, "grammar", None)
        if grammar is None:
            return 0
        try:
            d = grammar.get_definition() if hasattr(grammar, "get_definition") else None
        except Exception:
            d = None
        if not isinstance(d, dict):
            return 0
        # find SubclassificationPart dicts, harvest target names
        stack = [d]
        while stack:
            cur = stack.pop()
            if isinstance(cur, dict):
                name = cur.get("name", "")
                if "Subclassification" in name and name not in (
                    "SubclassificationTargets"
                ):
                    for fs in self._subclassification_targets(cur):
                        if fs:
                            total += self._interface_end_count_by_name(fs, iface, _seen)
                            continue
                    continue
                stack.extend(v for v in cur.values() if isinstance(v, (dict, list)))
            elif isinstance(cur, list):
                stack.extend(cur)
        return total

    @staticmethod
    def _subclassification_targets(subcls: dict) -> list:
        """Superinterface names from a Subclassification dict.

        Shapes: ``SubclassificationPart → ownedRelationship
        [OwnedSubclassification → superclassifier → QualifiedName.names]``;
        the older ``Subclassification`` dict with the same inner shape.
        """
        if subcls.get("name") == "SubclassificationPart":
            owned = subcls.get("ownedRelationship") or []
            for orr in owned:
                super_cls = (orr or {}).get("superclassifier") or {}
                names = super_cls.get("names")
                if isinstance(names, list) and names:
                    return ["::".join(str(n) for n in names)]
            return []
        for orr in subcls.get("ownedRelationship") or []:
            target = (orr or {}).get("subclassifier") or {}
            names = (
                (target.get("type") or {}).get("names")
                if isinstance(target, dict)
                else None
            )
            if isinstance(names, list) and names:
                return ["::".join(str(n) for n in names)]
            qn = target.get("names") if isinstance(target, dict) else None
            if isinstance(qn, list) and qn:
                return ["::".join(str(n) for n in qn)]
        return []

    def _interface_end_count_by_name(
        self, super_name: str, iface: Any, seen: set
    ) -> int:
        """Resolve the super-interface *by name in iface's ancestors* and
        count its ends (recursively, so supers of supers count)."""
        root = iface
        while getattr(root, "parent", None) is not None:
            root = root.parent
        candidates = [
            el
            for el in self._tree_elements(root)
            if type(el).__name__ == "Interface" and getattr(el, "name", None)
        ]
        last = super_name.split("::")[-1].split(".")[-1]
        matches = [el for el in candidates if getattr(el, "name", None) == last]
        if len(matches) != 1:
            return 0
        sup = matches[0]
        own = len(sup.ends or [])
        return own or self._inherited_interface_end_count(sup, seen)

    @staticmethod
    def _interface_is_abstract_or_variation(iface: Any) -> bool:
        """Abstract/variation marker for an Interface, from the shared flags
        or (their loader's early return notwithstanding) the grammar prefix
        chain: ``prefix → BasicDefinitionPrefix.isAbstract/isVariation``."""
        if getattr(iface, "is_abstract", False) or getattr(
            iface, "is_variation", False
        ):
            return True
        prefix = getattr(iface, "grammar", None)
        prefix = getattr(prefix, "prefix", None)
        bp = getattr(prefix, "prefix", None)
        for holder in (getattr(prefix, "prefix", None), bp):
            if holder is not None and (
                getattr(holder, "isAbstract", None) in ("abstract", True)
                or getattr(holder, "isVariation", None) in ("variation", True)
            ):
                return True
        return False

    @staticmethod
    def _tree_elements(el):
        yield el
        for c in getattr(el, "children", None) or []:
            yield from SemanticAnalyzer._tree_elements(c)

    def _check_connector_directions(self, model: Any) -> list[SemanticIssue]:
        """Check connection ends: directions (Goal 9) + types (Goal 10).

        ``connection c connect a.p1 to b.p2;`` — when both end ports
        carry explicit directions and neither is ``inout``, wiring
        ``out`` to ``out`` or ``in`` to ``in`` flags
        CONNECTOR_DIRECTION_MISMATCH (warning — conjugated ports and
        exotic flow conventions exist, so this is advisory, not an
        error).  Ends without a direction keyword, ``inout`` ends,
        chains deeper than two segments and unresolvable parts are
        skipped.

        Goal 10 (connector-end compatibility depth): when both ends
        resolve to typings that are local ``port def`` names and
        neither is a (transitive) specialization of the other, the
        connection flags CONNECTOR_END_TYPE_MISMATCH (warning) —
        conjugation only makes ports of the *same* (or related) port
        definition compatible.  Ends typed by library/external port
        definitions are skipped (no local subclass data).
        """
        issues: list[SemanticIssue] = []
        visit = self._grammar_dict_for_checks(
            model, issues, "_check_connector_directions"
        )
        if visit is None:
            return issues

        scope_ports: dict = {}  # def/usage name -> {port: direction|None}
        part_typing: dict = {}  # part usage name -> typed-by name
        member_typing: dict = {}  # (container name, member) -> typed-by
        supertypes: dict = {}  # def name -> {superclassifier names}
        port_defs: set = set()  # local port def names (Goal 10)
        connections: list = []  # (name, scope_stack, [chain, ...])
        interfaces: list = []  # (name, scope_stack, [chain, ...])

        def _record_member(frame, member, typed):
            """Record a member's typed-by name under both its frame keys.

            Issue #354: the path-unique key keeps two same-named containers
            in different packages apart; the plain container name is still
            written because type-name descent (``member_typing[(cur, seg)]``)
            looks members up by type name, not by lexical frame.
            """
            member_typing[(frame[0], member)] = typed
            member_typing[(frame[1], member)] = typed

        def walk2(node, scope_stack):
            if isinstance(node, dict):
                nm = node.get("name")
                declared = _find_declared_name(node)
                new_stack = scope_stack
                if nm == "InterfaceUsage":
                    # an anonymous interface has no declared name, so this
                    # cannot live under the ``if declared`` gate below
                    ends = _interface_end_paths(node)
                    if ends:
                        interfaces.append(
                            (_interface_usage_name(node), scope_stack, ends)
                        )
                if (
                    declared
                    and isinstance(nm, str)
                    and (
                        nm.endswith("Usage")
                        or nm.endswith("Definition")
                        or nm == "Package"
                    )
                ):
                    if nm != "PortUsage":
                        # Issue #354: each frame carries a path-unique key
                        # beside the plain name.  Two packages may both
                        # declare a part named ``assembly``; keyed by the bare
                        # name their members collided in ``member_typing``, so
                        # which ``device`` an interface end saw depended on
                        # the order the packages appeared in the model.
                        parent_key = scope_stack[-1][0] if scope_stack else ()
                        new_stack = scope_stack + [(parent_key + (declared,), declared)]
                    if nm == "Package":
                        # Issue #67: a connection declared at package level
                        # looks its ends up in the package scope, so the
                        # package has to be on the stack.  Previously the
                        # stack held only the connection itself and every
                        # package-level end fell through as unresolved.
                        pass
                    if nm.endswith("Definition"):
                        # superclassifiers (``part def A :> B``) ride the
                        # definition dict's declaration.subclassificationpart
                        sups = set()
                        defn = node.get("definition") or {}
                        decl = defn.get("declaration") or {}
                        scp = decl.get("subclassificationpart") or {}
                        for rel in _as_list_dicts(scp.get("ownedRelationship")):
                            if rel.get("name") != "OwnedSubclassification":
                                continue
                            sc = rel.get("superclassifier") or {}
                            names = sc.get("names")
                            if isinstance(names, list) and names:
                                sups.add("::".join(str(n) for n in names))
                        if sups:
                            supertypes.setdefault(declared, set()).update(sups)
                        if nm == "PortDefinition":
                            port_defs.add(declared)
                    if nm == "PortUsage":
                        d = _port_direction(node)
                        if scope_stack:
                            # record even undirected ports: existence
                            # drives end resolution, None direction
                            # just skips the direction check
                            scope_ports.setdefault(scope_stack[-1][1], {})[declared] = d
                        t = _usage_typed_by(node)
                        if t:
                            part_typing[declared] = t
                            if scope_stack:
                                _record_member(scope_stack[-1], declared, t)
                    elif nm == "ConnectionUsage":
                        chains = []
                        part = node.get("part") or {}
                        bp = part.get("part") or {}
                        for rel in _as_list_dicts(bp.get("ownedRelationship")):
                            if rel.get("name") != "ConnectorEndMember":
                                continue
                            ends = _as_list_dicts(rel.get("ownedRelatedElement"))
                            if not ends:
                                continue
                            chain = _connector_end_chain(ends[0])
                            if chain:
                                chains.append(chain)
                        if len(chains) == 2:
                            connections.append((declared, new_stack, chains))
                    elif nm == "InterfaceUsage":
                        pass  # ends are collected before this gate
                    elif nm.endswith("Usage"):
                        t = _usage_typed_by(node)
                        if t:
                            part_typing[declared] = t
                            if scope_stack:
                                _record_member(scope_stack[-1], declared, t)
                for k, v in node.items():
                    if isinstance(v, (dict, list)):
                        walk2(v, new_stack)
            elif isinstance(node, list):
                for x in node:
                    walk2(x, scope_stack)

        walk2(visit, [])

        def end_resolve(chain, scope_stack):
            """(direction|None, fully_resolved) for an end chain.

            ``fully_resolved`` is False only when a segment provably
            does not exist in a *known, non-specializing* container —
            containers typed by library defs, unknown names and
            subclasses (inherited members) resolve as "present but
            direction-unknown" to stay conservative.
            """
            if not chain:
                return None, True
            if len(chain) == 1:
                port_name = chain[0]
                for scope in reversed(scope_stack):
                    ports = scope_ports.get(scope[1])
                    if ports is not None and port_name in ports:
                        return ports[port_name], True
                    # Issue #67: a binary connection may name any feature
                    # declared in the connection's lexical scope, not only a
                    # port of that scope.  Look the name up in the scope that
                    # declares it (member_typing); the flat part_typing map is
                    # name-keyed across the whole model, so it would resolve
                    # features that are out of scope (a sibling part's member).
                    if (scope[0], port_name) in member_typing:
                        return ports.get(port_name) if ports else None, True
                    t = part_typing.get(scope[1])
                    if t:
                        ports = scope_ports.get(t)
                        if ports is not None and port_name in ports:
                            return ports[port_name], True
                        if t not in supertypes and t not in scope_ports:
                            # known library/external type: cannot
                            # verify members
                            return None, True
                return None, False
            first = chain[0]
            cur = part_typing.get(first)
            if cur is None:
                for scope in reversed(scope_stack):
                    t = member_typing.get((scope[0], first))
                    if t:
                        cur = t
                        break
            if cur is None:
                return None, False
            for seg in chain[1:-1]:
                t = member_typing.get((cur, seg))
                if t is None:
                    # members declared on the seg0 *usage* itself
                    t = member_typing.get((first, seg))
                if t is None:
                    return None, cur in supertypes or (
                        cur not in scope_ports and cur not in part_typing
                    )
                cur = t
            ports = scope_ports.get(cur)
            if ports is not None and chain[-1] in ports:
                return ports[chain[-1]], True
            if cur in supertypes:
                return None, True  # inherited port possible
            if cur in scope_ports:
                return None, False  # known container, no such port
            return None, True  # external/library type: skip

        def end_typing(chain, scope_stack):
            """Typed-by name of an end chain's final segment, or None."""
            if not chain:
                return None
            if len(chain) == 1:
                name = chain[0]
                for scope in reversed(scope_stack):
                    t = member_typing.get((scope[0], name))
                    if t:
                        return t
                return part_typing.get(name)
            first = chain[0]
            cur = part_typing.get(first)
            if cur is None:
                for scope in reversed(scope_stack):
                    t = member_typing.get((scope[0], first))
                    if t:
                        cur = t
                        break
            if cur is None:
                return None
            for seg in chain[1:-1]:
                t = member_typing.get((cur, seg))
                if t is None:
                    t = member_typing.get((first, seg))
                if t is None:
                    return None
                cur = t
            t = member_typing.get((cur, chain[-1]))
            if t is None:
                t = member_typing.get((first, chain[-1]))
            return t

        def _sub(a, b):
            """True when a is b or a (transitively) specializes b."""
            if a == b:
                return True
            seen = set()
            stack = [a]
            while stack:
                cur = stack.pop()
                if cur == b:
                    return True
                if cur in seen:
                    continue
                seen.add(cur)
                stack.extend(supertypes.get(cur, ()))
            return False

        for cname, cstack, chains in connections:
            d1, r1 = end_resolve(chains[0], cstack)
            d2, r2 = end_resolve(chains[1], cstack)
            if not r1:
                issues.append(
                    SemanticIssue(
                        severity="error",
                        code="UNRESOLVED_CONNECTOR_END",
                        message=(
                            f"Connection '{cname}' end "
                            f"'{'.'.join(chains[0])}' does not resolve"
                        ),
                        reference=cname,
                    )
                )
            if not r2:
                issues.append(
                    SemanticIssue(
                        severity="error",
                        code="UNRESOLVED_CONNECTOR_END",
                        message=(
                            f"Connection '{cname}' end "
                            f"'{'.'.join(chains[1])}' does not resolve"
                        ),
                        reference=cname,
                    )
                )
            # Goal 10: end-type compatibility (port defs, local only)
            t1 = end_typing(chains[0], cstack)
            t2 = end_typing(chains[1], cstack)
            if (
                t1
                and t2
                and t1 in port_defs
                and t2 in port_defs
                and not _sub(t1, t2)
                and not _sub(t2, t1)
            ):
                issues.append(
                    SemanticIssue(
                        severity="warning",
                        code="CONNECTOR_END_TYPE_MISMATCH",
                        message=(
                            f"Connection '{cname}' binds "
                            f"'{'.'.join(chains[0])}' (typed '{t1}') to "
                            f"'{'.'.join(chains[1])}' (typed '{t2}'); "
                            "connected port definitions are unrelated"
                        ),
                        reference=cname,
                    )
                )
            if not d1 or not d2:
                continue
            if d1 == "inout" or d2 == "inout":
                continue
            if d1 == d2:
                issues.append(
                    SemanticIssue(
                        severity="warning",
                        code="CONNECTOR_DIRECTION_MISMATCH",
                        message=(
                            f"Connection '{cname}' binds two '{d1}' ports "
                            f"({chains[0][-1]} -> {chains[1][-1]}); a "
                            "connection normally pairs 'out' with 'in'"
                        ),
                        reference=cname,
                    )
                )

        def iface_end_problem(chain, scope_stack):
            """Describe why an interface end path does not resolve.

            Returns ``(kind, segment, container, owner)`` or ``None``
            when the path resolves or cannot be verified.  ``kind`` is
            ``missing-part`` (head not declared in the enclosing scope),
            ``missing-member`` (segment absent from the head's type) or
            ``wrong-owner`` (segment exists, but on another part's type).
            Same conservatism as ``end_resolve``: containers typed by
            library defs, unknown names and subclasses skip the check.
            """
            if not chain:
                return None
            head = chain[0]
            cur = None
            found = False
            for scope in reversed(scope_stack):
                ports = scope_ports.get(scope[1])
                if ports is not None and head in ports:
                    found = True
                    break
                t = member_typing.get((scope[0], head))
                if t:
                    cur, found = t, True
                    break
            if not found:
                if head in part_typing or head in scope_ports:
                    cur = part_typing.get(head)
                    found = True
            if not found:
                return ("missing-part", head, None, None)
            if len(chain) == 1:
                return None
            member_scopes = {s for (s, _m) in member_typing if isinstance(s, str)}
            prev = chain[0]
            for idx in range(1, len(chain)):
                seg = chain[idx]
                typed = None
                matched = False
                # Members can be declared on the head's type (the usual
                # case) or on the head usage itself, as in
                # ``part rearAxle : RearAxle { part leftHalfAxle ... }``
                # (OMG 02-Parts Interconnection 2a).  Try the type first,
                # then the usage name, before deciding anything.
                for scope_name in (cur, prev):
                    if not scope_name:
                        continue
                    ports = scope_ports.get(scope_name) or {}
                    if seg in ports:
                        matched = True
                        typed = part_typing.get(seg)
                    mt = member_typing.get((scope_name, seg))
                    if mt is not None:
                        matched, typed = True, mt
                    if matched:
                        break
                if matched:
                    if idx == len(chain) - 1:
                        return None
                    if typed is None:
                        # member present, its type is unknown: cannot
                        # follow the rest of the chain
                        return None
                    prev = seg
                    cur = typed
                    continue
                if cur in supertypes:
                    # inherited members are not in the local tables
                    return None
                # Report only against the head's own type: a member
                # declared in the usage body is a subset of the type's
                # members, so the usage name is never a safe container
                # to accuse.
                container = None
                if cur and (cur in scope_ports or cur in member_scopes):
                    container = cur
                if container is None:
                    # external/library container: cannot verify members
                    return None
                owner = None
                for other, other_ports in scope_ports.items():
                    if other != container and seg in other_ports:
                        owner = other
                        break
                return (
                    "missing-member" if owner is None else "wrong-owner",
                    seg,
                    container,
                    owner,
                )
            return None

        for iname, istack, chains in interfaces:
            label = f"Interface '{iname}'" if iname else "Interface"
            for chain in chains:
                problem = iface_end_problem(chain, istack)
                if problem is None:
                    continue
                kind, seg, container, owner = problem
                path = ".".join(chain)
                if kind == "missing-part":
                    message = (
                        f"{label} end '{path}': "
                        f"'{seg}' is not declared in the "
                        "enclosing scope"
                    )
                elif kind == "wrong-owner":
                    message = (
                        f"{label} end '{path}': "
                        f"'{seg}' is not accessible through "
                        f"'{chain[0]}'; it is a feature of "
                        f"'{owner}'"
                    )
                else:
                    message = (
                        f"{label} end '{path}': "
                        f"'{seg}' is not a feature of "
                        f"'{container}'"
                    )
                issues.append(
                    SemanticIssue(
                        severity="error",
                        code="UNRESOLVED_INTERFACE_END",
                        message=message,
                        reference=iname or path,
                    )
                )
        return issues

    def _check_state_machines(self, model: Any) -> list[SemanticIssue]:
        """OCL well-formedness for ``state def`` machines (Goal 9).

        - UNRESOLVED_TRANSITION_ENDPOINT (error): a transition endpoint
          that names no state in its machine.
        - NO_INITIAL_STATE (warning): a machine with more than one
          state and no ``entry; then X;`` — the entry point is
          undefined, so simulation and execution semantics fall back
          to the first declared state.
        - UNREACHABLE_STATE (warning): a state no transition can reach
          from the initial state (only checked when an initial state
          exists).
        """
        issues: list[SemanticIssue] = []
        try:
            # Lazy import: sim pulls the boxes-view collector and the
            # evaluator; no import cycle at module level.  The sim
            # extra is optional — skip these checks without it.
            from sysmlpy.sim import SimulationError, build_state_machine
        except ImportError:
            return issues
        try:
            machines = self._collect_machines(model)
        except SimulationError:
            return issues
        except Exception:
            # A model that cannot be re-parsed (programmatic models
            # without dump support) — skip state-machine checks.
            return issues

        for sm in machines:
            name = sm.get("name")
            top_states = sm.get("states", [])
            n_states = len(top_states)

            # NO_INITIAL_STATE: undefined entry point
            if sm.get("initial") is None and n_states > 1:
                issues.append(
                    SemanticIssue(
                        severity="warning",
                        code="NO_INITIAL_STATE",
                        message=(
                            f"State machine '{name}' declares "
                            f"{n_states} states but no initial state "
                            "(missing 'entry; then <state>;'); the first "
                            "declared state is assumed on execution"
                        ),
                        reference=name,
                    )
                )

            # Endpoint resolution + reachability run against the sim's
            # expanded descriptor (composite retargeting, qualified
            # substates, fall-through order — one source of truth).
            try:
                md = build_state_machine(model, focus=name)
            except SimulationError:
                continue
            for t in md.skipped:
                issues.append(
                    SemanticIssue(
                        severity="error",
                        code="UNRESOLVED_TRANSITION_ENDPOINT",
                        message=(
                            f"Transition '{t.name or '<unnamed>'}' in "
                            f"state machine '{name}' references an "
                            f"endpoint that is not a state "
                            f"(source={t.source!r}, target={t.target!r})"
                        ),
                        reference=t.name,
                    )
                )

            if sm.get("initial") is None:
                continue  # reachability is ill-defined without an entry
            reachable = {md.initial}
            changed = True
            while changed:
                changed = False
                for t in md.transitions:
                    if t.source in reachable and t.target not in reachable:
                        reachable.add(t.target)
                        changed = True
            for st in md.states:
                if st not in reachable:
                    issues.append(
                        SemanticIssue(
                            severity="warning",
                            code="UNREACHABLE_STATE",
                            message=(
                                f"State '{st}' in state machine '{name}' "
                                "is not reachable from the initial state"
                            ),
                            reference=st,
                        )
                    )
        return issues

    @staticmethod
    def _collect_machines(model: Any) -> list:
        """Collect state-machine descriptors (boxes-view collector)."""
        from sysmlpy.sim import load_model_grammar
        from sysmlpy.boxes_view import _collect_state_machine

        return _collect_state_machine(load_model_grammar(model))

    def _check_duplicate_names(self, symtab: SymbolTable) -> list[SemanticIssue]:
        """Namespace.duplicate_names: No two members may have the same name in a scope."""
        issues: list[SemanticIssue] = []
        self._check_duplicates_in_table(symtab, issues, ())
        return issues

    def _check_duplicates_in_table(
        self,
        table: SymbolTable,
        issues: list[SemanticIssue],
        path: tuple[str, ...] = (),
    ) -> None:
        """Check for duplicate names in a single symbol table scope.

        *path* is the namespace chain (package / definition / usage names)
        so a finding names the scope that actually holds the clash instead
        of saying only "in namespace".
        """
        where = "::".join(path) if path else "<root>"
        for name, element in table._duplicate_names:
            issues.append(
                SemanticIssue(
                    severity="error",
                    code="DUPLICATE_NAME",
                    message=f"Duplicate name '{name}' in namespace '{where}'",
                    element=element,
                    reference=name,
                )
            )

        for child_name, child_table in table._children.items():
            self._check_duplicates_in_table(child_table, issues, path + (child_name,))

        # Issue #218: unnamed containers leave their members registered in
        # the enclosing table (checked above with it); `register` scopes
        # the judgment per anonymous container instead.

    def _check_cyclic_specialization(self, symtab: SymbolTable) -> list[SemanticIssue]:
        """Type.no_cyclic_specialization: A type cannot specialize itself cyclically."""
        issues: list[SemanticIssue] = []

        for def_name, def_info in symtab._definition_features.items():
            visited: set[str] = set()
            chain: list[str] = []
            if self._has_cycle(def_name, symtab, visited, chain):
                cycle_str = " -> ".join(chain)
                issues.append(
                    SemanticIssue(
                        severity="error",
                        code="CYCLIC_SPECIALIZATION",
                        message=f"Cyclic specialization: {cycle_str}",
                        element=def_info["element"],
                        reference=def_name,
                    )
                )

        return issues

    def _has_cycle(
        self, def_name: str, symtab: SymbolTable, visited: set[str], chain: list[str]
    ) -> bool:
        """Detect if there's a cycle starting from *def_name*."""
        if def_name in visited:
            if def_name in chain:
                # Found a cycle - build the cycle path
                cycle_start = chain.index(def_name)
                chain.append(def_name)
                return True
            return False

        if def_name not in symtab._definition_features:
            return False

        visited.add(def_name)
        chain.append(def_name)

        supertypes = symtab._definition_features[def_name]["supertypes"]
        for supertype in supertypes:
            key = symtab.resolve_definition_key(supertype) or supertype
            if self._has_cycle(key, symtab, visited, chain):
                return True

        chain.pop()
        return False

    def _check_subsetting_compatible(self, symtab: SymbolTable) -> list[SemanticIssue]:
        """Feature.subsetting_compatible: Subsetting feature must be compatible with subsetted feature."""
        issues: list[SemanticIssue] = []
        self._walk_model_for_subsetting(symtab, issues)
        return issues

    def _walk_model_for_subsetting(
        self, symtab: SymbolTable, issues: list[SemanticIssue]
    ) -> None:
        """Walk model to find subsetting relationships and validate compatibility."""
        seen_elements: set[int] = set()
        for def_name, def_info in symtab._definition_features.items():
            element = def_info["element"]
            # Issue #153: a definition lands in ``_definition_features`` under
            # both its qualified and its simple name; check each body once.
            if id(element) in seen_elements:
                continue
            seen_elements.add(id(element))
            grammar = getattr(element, "grammar", None)
            if grammar is None:
                continue
            self._check_features_for_subsetting(grammar, def_name, symtab, issues)

    def _check_features_for_subsetting(
        self,
        grammar: Any,
        def_name: str,
        symtab: SymbolTable,
        issues: list[SemanticIssue],
    ) -> None:
        """Check features in a definition for valid subsetting.

        Issue #153: the same grammar subtree was walked once per spelling of
        the enclosing definition's key (qualified ``P::R`` and simple ``R`` both
        land in ``_definition_features``), so one qualified subsetting
        reference produced the diagnostic twice.  The caller dedupes on the
        definition element so each body is checked exactly once.
        """
        definition = getattr(grammar, "definition", None)
        if definition is None:
            return

        body = getattr(definition, "body", None)
        if body is None:
            return

        for body_item in getattr(body, "children", []):
            for member in getattr(body_item, "children", []):
                for usage_elem in getattr(member, "children", []):
                    struct_elem = getattr(usage_elem, "children", None)
                    if struct_elem is None:
                        continue
                    self._check_usage_subsetting(struct_elem, def_name, symtab, issues)

    def _check_usage_subsetting(
        self,
        usage: Any,
        def_name: str,
        symtab: SymbolTable,
        issues: list[SemanticIssue],
    ) -> None:
        """Check a single usage for valid subsetting relationships."""
        # Get the feature name
        feat_name = symtab._get_feature_name(usage)
        if feat_name is None:
            return

        # Get the typed-by type
        usage_attr = getattr(usage, "usage", None)
        if usage_attr is None:
            return

        decl = getattr(usage_attr, "declaration", None)
        if decl is None:
            return

        inner_decl = getattr(decl, "declaration", None)
        if inner_decl is None:
            return

        # Check for specialization (subsetting/typing)
        spec = getattr(inner_decl, "specialization", None)
        if spec is not None:
            for fs in getattr(spec, "specializations", []):
                self._check_feature_specialization(
                    fs, feat_name, def_name, symtab, issues
                )
            for fs in getattr(spec, "specializations2", []):
                self._check_feature_specialization(
                    fs, feat_name, def_name, symtab, issues
                )

    def _feature_through_namespace_imports(
        self, leaf_name: str, def_name: str, symtab: SymbolTable
    ) -> bool:
        """Issue #220: is *leaf_name* visible from the enclosing namespace?

        ``find_defining_type_for_feature`` only walks the enclosing
        definition and its supertypes, but a subsetting target may be made
        visible by the imports of the namespace holding the subsetting
        definition (``private import Measures::*`` in the package that
        contains ``P::Sensor``).  Ordinary scope lookup from the
        definition's namespace answers that visibility question.
        """
        if symtab is None:
            return False
        scope = symtab._root()
        for part in str(def_name or "").split("::"):
            if not part:
                continue
            child = scope._children.get(part)
            if child is None:
                break
            scope = child
        while scope is not None:
            if leaf_name in scope._symbols or leaf_name in scope._imported_symbols:
                return True
            scope = scope._parent
        return False

    def _check_feature_specialization(
        self,
        fs: Any,
        feat_name: str,
        def_name: str,
        symtab: SymbolTable,
        issues: list[SemanticIssue],
    ) -> None:
        """Check a single feature specialization for compatibility."""
        rel = getattr(fs, "relationship", None)
        if rel is None:
            return

        rel_type = type(rel).__name__
        if rel_type == "Subsettings":
            for child in getattr(rel, "children", []):
                for el in getattr(child, "elements", []):
                    names = getattr(el, "names", [])
                    if names:
                        subsetted_name = "::".join(str(n) for n in names)
                        # Issue #153: a qualified subsetted reference
                        # (`Q::sizeX`) must be resolved by its full
                        # qualification first, then by its leaf name, so a
                        # package-qualified attribute in another package in
                        # the same input resolves instead of being reported
                        # as undefined (and reported twice, once per spelling
                        # of the enclosing definition's name).
                        if "::" in subsetted_name:
                            parts_q = [
                                p.strip()
                                for p in subsetted_name.split("::")
                                if p.strip()
                            ]
                            resolved_q = False
                            # Issue #153: `Q::sizeX` / `D::sizeX` name a
                            # member of a namespace or definition, not a
                            # feature of the enclosing definition.  Try every
                            # split point: the prefix may be a package
                            # (resolved through model scopes) or a definition
                            # (resolved through the definition index), and the
                            # leaf is the member/feature name.  The definition
                            # index only holds `def` elements, so packages
                            # never appear there.
                            for i in range(len(parts_q) - 1, 0, -1):
                                prefix = "::".join(parts_q[:i])
                                leaf = "::".join(parts_q[i:])
                                if self._model_member(prefix, leaf, symtab) is not None:
                                    resolved_q = True
                                    break
                                qtarget = symtab.resolve_definition_key(prefix)
                                if (
                                    qtarget is not None
                                    and symtab.find_defining_type_for_feature(
                                        leaf, qtarget
                                    )
                                    is not None
                                ):
                                    resolved_q = True
                                    break
                                # Library-defined qualified features resolve
                                # through the library member tables as well.
                                if leaf in self._library_type_members(prefix):
                                    resolved_q = True
                                    break
                            if resolved_q:
                                continue
                            if (
                                symtab.find_defining_type_for_feature(
                                    subsetted_name, def_name
                                )
                                is not None
                            ):
                                continue
                            # Issue #221: the bare-leaf rescue (issue #153)
                            # below applies only when the qualified prefix
                            # itself fails to resolve.  A declared prefix
                            # whose member is missing (``Q::readings`` with
                            # ``Q`` declared) must not be papered over by a
                            # same-named feature of the subsetting
                            # definition.
                            if any(
                                self._model_prefix_resolves(
                                    "::".join(parts_q[:i]), symtab
                                )
                                for i in range(1, len(parts_q))
                            ):
                                issues.append(
                                    SemanticIssue(
                                        severity="error",
                                        code="INCOMPATIBLE_SUBSETTING",
                                        message=f"Feature '{feat_name}' subsets undefined feature '{subsetted_name}' in '{def_name}'",
                                        element=None,
                                        reference=subsetted_name,
                                    )
                                )
                                continue
                        leaf_name = subsetted_name.split("::")[-1]
                        # Issue #220: a bare target made visible only by the
                        # enclosing namespace's imports (`private import
                        # Measures::*` making `readings` resolvable) is not
                        # an inherited feature of the subsetting definition,
                        # but it is a legal target.
                        if symtab.find_defining_type_for_feature(
                            leaf_name, def_name
                        ) is None and not self._feature_through_namespace_imports(
                            leaf_name, def_name, symtab
                        ):
                            issues.append(
                                SemanticIssue(
                                    severity="error",
                                    code="INCOMPATIBLE_SUBSETTING",
                                    message=f"Feature '{feat_name}' subsets undefined feature '{subsetted_name}' in '{def_name}'",
                                    element=None,
                                    reference=subsetted_name,
                                )
                            )
        elif rel_type == "Redefinitions":
            for child in getattr(rel, "children", []):
                # OwnedRedefinition stores the redefined feature in redefinedFeature
                redefined = getattr(child, "redefinedFeature", None)
                if redefined is not None:
                    names = getattr(redefined, "names", [])
                    if names:
                        redefined_name = names[-1]
                        if (
                            symtab.find_defining_type_for_feature(
                                redefined_name, def_name
                            )
                            is None
                        ):
                            issues.append(
                                SemanticIssue(
                                    severity="error",
                                    code="INCOMPATIBLE_REDEFINITION",
                                    message=f"Feature '{feat_name}' redefines undefined feature '{redefined_name}' in '{def_name}'",
                                    element=None,
                                    reference=redefined_name,
                                )
                            )
        elif rel_type == "Typings":
            # Typings are handled separately (e.g., part definition compatibility)
            pass

    # ------------------------------------------------------------------
    # Redefinition conformance (Feature.redefinition_compatible, gap 10)
    # ------------------------------------------------------------------

    #: Hop bound for a supertype walk.  The standard library bottoms out six
    #: steps from ``Integer`` (``Integer`` -> ... -> ``Anything``); the bound
    #: exists only so a model with a cyclic specialization graph terminates.
    _REDEFINITION_CONFORMANCE_DEPTH = 32

    def _check_redefinition_conformance(
        self, model: Any, symtab: Optional[SymbolTable] = None
    ) -> list[SemanticIssue]:
        """Flag redefinitions whose type does not conform to the original's.

        KerML 7.3.4.5 requires the redefining feature's type to specialize
        (be, or be a proper subtype of) the redefined feature's type; the
        pilot's ``KerMLValidator``/``SysMLValidator`` enforce the same rule.
        Only *decidable* cases are reported: a name that does not resolve to
        a declaration is an ``UNDEFINED_SYMBOL`` problem, and an untyped
        original gives nothing to conform to, so both stay silent.  The rule
        ranges over typing only — multiplicity narrowing and direction
        variance are checked elsewhere.
        """
        issues: list[SemanticIssue] = []
        if symtab is None:
            return issues

        for element, _scope in self._walk_usages(model):
            if getattr(element, "is_definition", False):
                continue
            refs = list(getattr(element, "_redefined_refs", None) or ())
            if not refs:
                continue
            new_types = self._declared_type_names(element)
            if not new_types:
                continue
            feat_name = getattr(element, "name", None) or "<anonymous>"
            reported: set[tuple[str, str]] = set()
            for ref in refs:
                ref_str = str(ref)
                original = self._redefined_declaration(element, ref_str, symtab)
                if original is None or original is element:
                    # Undefined target: the grammar pass emits
                    # INCOMPATIBLE_REDEFINITION for it (semantic_test).
                    continue
                old_types = self._declared_type_names(original)
                if not old_types:
                    continue
                verdict, offender = self._redefinition_typing_conforms(
                    new_types, old_types, symtab
                )
                if verdict is not False or offender is None:
                    continue
                new_type, old_type = offender
                key = (new_type, old_type)
                if key in reported:
                    continue
                reported.add(key)
                issues.append(
                    SemanticIssue(
                        severity="error",
                        code="INCOMPATIBLE_REDEFINITION",
                        message=(
                            f"Feature '{feat_name}' redefines '{ref_str}' as "
                            f"'{new_type}', which does not conform to the "
                            f"redefined type '{old_type}'"
                        ),
                        element=element,
                        reference=ref_str,
                    )
                )
        return issues

    @staticmethod
    def _declared_type_names(element: Any) -> tuple[str, ...]:
        """The type names a usage declares, in declaration order."""
        names: list[str] = []
        for candidate in (
            list(getattr(element, "_typed_by_names", None) or ()),
            [getattr(element, "_typed_by_name", None)],
        ):
            for name in candidate:
                if not isinstance(name, str):
                    continue
                name = name.strip().strip("'\"")
                if name and name not in names:
                    names.append(name)
        return tuple(names)

    def _redefinition_typing_conforms(
        self,
        new_types: Sequence[str],
        old_types: Sequence[str],
        symtab: SymbolTable,
    ) -> tuple[Optional[bool], Optional[tuple[str, str]]]:
        """Does a redefinition's typing conform to the redefined typing?

        Returns ``(verdict, offender)``.  ``verdict`` is ``True`` when the
        redefinition keeps the redefined typing, ``False`` when a declared
        type provably loses it (``offender`` then names that pair), and
        ``None`` when nothing could be decided.  A redefinition may declare
        several types, and conformance only requires the redefined set be
        covered — one conforming type keeps the redefinition legal.

        Issue #293: redefinition is a form of subsetting (KerML 7.3.4.5), so
        the redefining feature also inherits the typing of the feature it
        redefines — ``deriveFeatureType`` (KerML 1.0, p. 197) combines the
        explicit typings with those contributed by subsetted features.  A
        declared type that merely fails to specialize the redefined type is
        therefore no conflict: the inherited type still applies and the
        effective typing is the intersection of the two, which is exactly
        what ``A, B`` spells out.  Only a *provable* conflict is reported,
        namely a declared type that is a proper supertype of the redefined
        type: that declaration drops the inherited typing instead of
        conjoining with it.  Unrelated types are left to the model — an
        intersection of unrelated types may still be non-empty (``Both :>
        A, B`` below), so nothing is decided about them.
        """
        decided = False
        offender: Optional[tuple[str, str]] = None
        for new_type in new_types:
            if not self._type_is_known(new_type, symtab):
                continue
            for old_type in old_types:
                if not self._type_is_known(old_type, symtab):
                    continue
                if self._type_specializes(new_type, old_type, symtab):
                    return True, None
                # Issue #293: a type that neither specializes nor is
                # specialized by the redefined type still conjoins with the
                # inherited typing; only a widening is a demonstrated loss.
                if not self._type_specializes(old_type, new_type, symtab):
                    continue
                decided = True
                offender = (new_type, old_type)
        if not decided:
            return None, None
        return False, offender

    def _type_is_known(self, name: str, symtab: SymbolTable) -> bool:
        """True when *name* resolves to a model definition or library type."""
        return self._canonical_type_name(name, symtab) is not None

    def _type_specializes(
        self, sub_name: str, super_name: str, symtab: SymbolTable
    ) -> bool:
        """True when *sub_name* is *super_name* or a transitive subtype of it."""
        sub = self._canonical_type_name(sub_name, symtab)
        sup = self._canonical_type_name(super_name, symtab)
        if sub is None or sup is None:
            return False
        if self._type_name_matches(sub, sup):
            return True
        seen = {sub}
        frontier = [sub]
        for _ in range(self._REDEFINITION_CONFORMANCE_DEPTH):
            nxt: list[str] = []
            for name in frontier:
                for parent in self._type_supertypes(name, symtab):
                    canonical = self._canonical_type_name(parent, symtab) or parent
                    if canonical in seen:
                        continue
                    if self._type_name_matches(canonical, sup):
                        return True
                    seen.add(canonical)
                    nxt.append(canonical)
            if not nxt:
                break
            frontier = nxt
        return False

    def _type_supertypes(
        self, qualified_name: str, symtab: SymbolTable
    ) -> tuple[str, ...]:
        """The direct supertypes a type declares, model or library."""
        key = symtab.resolve_definition_key(qualified_name)
        if key is not None:
            info = symtab._definition_features.get(key) or {}
            return tuple(info.get("supertypes") or ())
        return self._library_type_supertypes(qualified_name)

    def _canonical_type_name(self, name: str, symtab: SymbolTable) -> Optional[str]:
        """The declaration key a written type name stands for, if any.

        Model definitions win over library types: a package that declares
        its own ``Real`` must not be answered from ``ScalarValues``.
        """
        if not isinstance(name, str):
            return None
        name = name.strip().strip("'\"")
        if not name:
            return None
        key = symtab.resolve_definition_key(name)
        if key is not None:
            return key
        resolved = self._resolve_library_reference(name)
        for candidate in (resolved, name):
            if candidate and self._library_type_is_declared(candidate):
                return candidate
        return None

    def _library_type_is_declared(self, qualified_name: str) -> bool:
        """True when the shipped library declares *qualified_name*."""
        try:
            from sysmlpy import library_facts

            return bool(library_facts.get(None).exists(qualified_name))
        except Exception:  # noqa: BLE001 — no facts index: undecidable
            return False

    @staticmethod
    def _type_name_matches(first: str, second: str) -> bool:
        """Two type names denote the same declaration.

        A package-qualified name and a bare name agree on the leaf when the
        bare name cannot be disambiguated; two qualified names must agree on
        the path, allowing for re-exported spellings of one declaration.
        """
        if not first or not second:
            return False
        if first == second:
            return True
        leaf_first = first.rsplit("::", 1)[-1]
        leaf_second = second.rsplit("::", 1)[-1]
        if leaf_first != leaf_second:
            return False
        if "::" in first and "::" in second:
            return first.endswith("::" + second) or second.endswith("::" + first)
        return True

    def _check_part_definition_compatible(
        self, model: Any, symtab: Optional[SymbolTable] = None
    ) -> list[SemanticIssue]:
        """Part.definition_compatible: A part usage's definition must be a PartDefinition."""
        issues: list[SemanticIssue] = []
        self._walk_for_part_compatibility(model, issues, symtab)
        return issues

    def _walk_for_part_compatibility(
        self,
        element: Any,
        issues: list[SemanticIssue],
        symtab: Optional[SymbolTable] = None,
    ) -> None:
        """Walk model to check part usage definitions."""
        if element is None:
            return

        elem_type = type(element).__name__
        if elem_type == "Part":
            grammar = getattr(element, "grammar", None)
            if grammar is not None:
                self._check_part_grammar(grammar, element, issues, symtab)

        for child in getattr(element, "children", []):
            self._walk_for_part_compatibility(child, issues, symtab)

    def _check_part_grammar(
        self,
        grammar: Any,
        element: Any,
        issues: list[SemanticIssue],
        symtab: Optional[SymbolTable] = None,
    ) -> None:
        """Check part usage grammar for definition compatibility."""
        usage = getattr(grammar, "usage", None)
        if usage is None:
            return

        decl = getattr(usage, "declaration", None)
        if decl is None:
            return

        inner_decl = getattr(decl, "declaration", None)
        if inner_decl is None:
            return

        spec = getattr(inner_decl, "specialization", None)
        if spec is None:
            return

        for fs in getattr(spec, "specializations", []):
            rel = getattr(fs, "relationship", None)
            if rel is not None and type(rel).__name__ == "Typings":
                # Navigate through Typings -> typing -> relationships -> relationship -> type -> type -> names
                typing = getattr(rel, "typing", None)
                if typing is None:
                    continue
                for ft in getattr(typing, "relationships", []):
                    relationship = getattr(ft, "relationship", None)
                    if relationship is None:
                        continue
                    type_ref = getattr(relationship, "type", None)
                    if type_ref is None:
                        continue
                    qn = getattr(type_ref, "type", None)
                    if qn is None:
                        continue
                    names = getattr(qn, "names", [])
                    if names:
                        type_name = names[-1]
                        # Resolve the reference from the usage's own scope,
                        # honoring imports and qualification (issue #54).
                        # The old global simple-name search returned the first
                        # definition with that name anywhere in the model, so
                        # the verdict depended on package order.
                        def_element = self._resolve_part_type(element, names, symtab)
                        if def_element is not None:
                            def_grammar = getattr(def_element, "grammar", None)
                            if def_grammar is not None:
                                def_type = type(def_grammar).__name__
                                if def_type not in self._PART_COMPATIBLE_DEFINITIONS:
                                    issues.append(
                                        SemanticIssue(
                                            severity="error",
                                            code="INCOMPATIBLE_PART_DEFINITION",
                                            message=f"Part '{element.name}' is typed by '{type_name}' which is a {def_type}, not PartDefinition",
                                            element=element,
                                            reference=type_name,
                                        )
                                    )

    #: Definition kinds a part usage may be typed by (SysML v2.0 7.11.2).
    #: ``ItemDefinition`` is allowed because Item specializes Part, and
    #: ``ViewDefinition`` because View specializes Part (8.4.22.1, 8.4.17.1).
    _PART_COMPATIBLE_DEFINITIONS = frozenset(
        {
            "PartDefinition",
            "ItemDefinition",
            "ViewDefinition",
        }
    )

    def _resolve_part_type(
        self, element: Any, names: Any, symtab: Optional[SymbolTable] = None
    ) -> Optional[Any]:
        """Resolve a part usage's type reference from the usage's scope.

        Returns the resolved definition, or ``None`` when the reference does
        not name a definition or cannot be resolved.  Resolution starts at
        the scope holding the usage, so ``TokenX`` inside package B selects
        B's own definition and ``A::TokenX`` selects A's (issue #54).
        """
        if symtab is None:
            return None

        ref_str = "::".join(str(n) for n in names)
        # Start at the scope that encloses the usage.  Only namespaces get an
        # entry in ``_element_scopes``, so climb to the nearest enclosing
        # namespace (package or definition body) before resolving; starting
        # at the root would lose every unqualified name.
        table = symtab._element_scopes.get(id(element))
        node = getattr(element, "parent", None)
        hops = 0
        while table is None and node is not None and hops < 100:
            table = symtab._element_scopes.get(id(node))
            node = getattr(node, "parent", None)
            hops += 1
        if table is None:
            table = symtab
        resolved = symtab._resolve_qualified_name(ref_str, table)
        if resolved is None or not getattr(resolved, "is_definition", False):
            return None
        return resolved

    def _find_definition_by_name(self, element: Any, name: str) -> Optional[Any]:
        """Find a definition by name in the model hierarchy."""
        # Walk up to find the root model
        root = element
        while getattr(root, "parent", None) is not None:
            root = root.parent

        # Walk down to find the definition
        return self._search_for_definition(root, name)

    def _search_for_definition(self, element: Any, name: str) -> Optional[Any]:
        """Search for a definition by name in the model."""
        if element is None:
            return None

        elem_name = getattr(element, "name", None)
        if elem_name == name and getattr(element, "is_definition", False):
            return element

        for child in getattr(element, "children", []):
            result = self._search_for_definition(child, name)
            if result is not None:
                return result

        return None

    def _check_port_definition_compatible(self, model: Any) -> list[SemanticIssue]:
        """Port.definition_compatible: A port usage's definition must be a PortDefinition."""
        issues: list[SemanticIssue] = []
        self._walk_for_port_compatibility(model, issues)
        return issues

    def _walk_for_port_compatibility(
        self, element: Any, issues: list[SemanticIssue]
    ) -> None:
        """Walk model to check port usage definitions."""
        if element is None:
            return

        elem_type = type(element).__name__
        if elem_type == "Port":
            grammar = getattr(element, "grammar", None)
            if grammar is not None:
                self._check_port_grammar(grammar, element, issues)

        for child in getattr(element, "children", []):
            self._walk_for_port_compatibility(child, issues)

    def _check_port_grammar(
        self, grammar: Any, element: Any, issues: list[SemanticIssue]
    ) -> None:
        """Check port usage grammar for definition compatibility."""
        usage = getattr(grammar, "usage", None)
        if usage is None:
            return

        decl = getattr(usage, "declaration", None)
        if decl is None:
            return

        inner_decl = getattr(decl, "declaration", None)
        if inner_decl is None:
            return

        spec = getattr(inner_decl, "specialization", None)
        if spec is None:
            return

        for fs in getattr(spec, "specializations", []):
            rel = getattr(fs, "relationship", None)
            if rel is not None and type(rel).__name__ == "Typings":
                typing = getattr(rel, "typing", None)
                if typing is None:
                    continue
                for ft in getattr(typing, "relationships", []):
                    relationship = getattr(ft, "relationship", None)
                    if relationship is None:
                        continue
                    type_ref = getattr(relationship, "type", None)
                    if type_ref is None:
                        continue
                    qn = getattr(type_ref, "type", None)
                    if qn is None:
                        continue
                    names = getattr(qn, "names", [])
                    if names:
                        type_name = names[-1]
                        def_element = self._find_definition_by_name(element, type_name)
                        if def_element is not None:
                            def_grammar = getattr(def_element, "grammar", None)
                            if def_grammar is not None:
                                def_type = type(def_grammar).__name__
                                if def_type != "PortDefinition":
                                    issues.append(
                                        SemanticIssue(
                                            severity="error",
                                            code="INCOMPATIBLE_PORT_DEFINITION",
                                            message=f"Port '{element.name}' is typed by '{type_name}' which is a {def_type}, not PortDefinition",
                                            element=element,
                                            reference=type_name,
                                        )
                                    )

    # ------------------------------------------------------------------
    # Seventh external report: parameter redefinitions, binding endpoints
    # and case-body subject position (#364, #365, #366, #367).
    # ------------------------------------------------------------------

    def _iter_children(self, node: Any) -> list[Any]:
        """Grammar children of *node* from either traversal attribute."""
        children: list[Any] = []
        for attribute in ("children", "elements"):
            value = getattr(node, attribute, None)
            if isinstance(value, (list, tuple)):
                children.extend(value)
            elif value is not None:
                children.append(value)
        return children

    def _enclosing_scope_path(self, element: Any) -> list[str]:
        """Names of the namespaces enclosing *element*, outermost first."""
        path: list[str] = []
        node = getattr(element, "parent", None)
        while node is not None:
            name = getattr(node, "name", None)
            if name is not None and type(node).__name__ != "Model":
                path.append(name)
            node = getattr(node, "parent", None)
        path.reverse()
        return path

    def _action_parameter_table(self, model: Any) -> dict[str, list[Any]]:
        """Map each action-definition name to its declared parameters."""
        table: dict[str, list[Any]] = {}
        for element, _scope in self._walk_usages(model):
            if not getattr(element, "is_definition", False):
                continue
            name = getattr(element, "name", None)
            if not name:
                continue
            parameters = list(getattr(element, "action_parameters", None) or [])
            if parameters:
                table.setdefault(name, parameters)
        return table

    def _check_parameter_direction_conformance(self, model: Any) -> list[SemanticIssue]:
        """A positional parameter redefinition may not change its direction.

        SysML v2 redefines action parameters implicitly by position: the
        ``k``-th parameter of an action usage redefines the ``k``-th parameter
        of the action's type.  ``validateRedefinitionDirectionConformance``
        requires the redefinition to keep the direction, so
        ``action work : Job { in item msg; out item reply; }`` against
        ``action def Job { in item request; in item reply; }`` is an error
        (issue #364).
        """
        issues: list[SemanticIssue] = []
        definitions = self._action_parameter_table(model)
        if not definitions:
            return issues
        for element, _scope in self._walk_usages(model):
            if getattr(element, "is_definition", False):
                continue
            own = list(getattr(element, "action_parameters", None) or [])
            if not own:
                continue
            inherited: list[Any] = []
            for type_name in getattr(element, "_typed_by_names", None) or []:
                inherited = definitions.get(str(type_name).split("::")[-1], [])
                if inherited:
                    break
            if not inherited:
                continue
            for position, parameter in enumerate(own[: len(inherited)]):
                base = inherited[position]
                direction = getattr(parameter, "direction", None)
                base_direction = getattr(base, "direction", None)
                if not direction or not base_direction:
                    continue
                if direction == base_direction:
                    continue
                issues.append(
                    SemanticIssue(
                        severity="error",
                        code="REDEFINITION_DIRECTION_CONFLICT",
                        message=(
                            f"Parameter '{parameter.name}' redefines "
                            f"'{base.name}' of '{element.name}' by position "
                            f"with direction '{direction}', but a positional "
                            f"redefinition may not change the direction "
                            f"('{base_direction}') "
                            f"(validateRedefinitionDirectionConformance)."
                        ),
                        element=element,
                        reference=str(getattr(parameter, "name", "")),
                    )
                )
        return issues

    def _parameter_redefined_by_position(
        self,
        element: Any,
        name: str,
        context_type: Any,
        symtab: Optional[SymbolTable] = None,
    ) -> bool:
        """Does the enclosing action redefine *name* by position?

        The inherited parameter name stops being a feature of the usage: the
        usage's own parameter at the same position redefines it, so a
        reference to the old name is unresolved (issue #365).

        *context_type* is the feature-scope name the reference resolved
        through (a string, not an element), so the definition it names is
        looked up in the symbol table before its parameter list is read.
        """
        if element is None or context_type is None:
            return False
        # The redefinition target itself names the inherited parameter; only
        # references made inside the body lose that name (issue #365).
        own_targets = {
            str(target).split("::")[-1]
            for target in (getattr(element, "_redefined_refs", None) or [])
        }
        if name in own_targets:
            return False
        type_element = self._definition_element_for(context_type, symtab)
        type_parameters = list(getattr(type_element, "action_parameters", None) or [])
        if not type_parameters:
            return False
        position = next(
            (
                index
                for index, parameter in enumerate(type_parameters)
                if getattr(parameter, "name", None) == name
            ),
            None,
        )
        if position is None:
            return False
        # Only the usage typed by that very type redefines its parameters by
        # position; an unrelated nested action that happens to declare its
        # own parameters does not.
        wanted = str(context_type).split("::")[-1]
        node = getattr(element, "parent", None)
        while node is not None and type(node).__name__ != "Model":
            declared = {
                str(typed).split("::")[-1]
                for typed in (getattr(node, "_typed_by_names", None) or [])
            }
            if wanted in declared:
                own = list(getattr(node, "action_parameters", None) or [])
                return len(own) > position
            node = getattr(node, "parent", None)
        return False

    def _definition_element_for(self, name: Any, symtab: Optional[SymbolTable]) -> Any:
        """The definition element *name* denotes, or ``None``.

        Mirrors the lookup ``_resolve_segment_through_type`` performs: the
        name as written, its alias-resolved key, then the leaf name.
        """
        if not name or symtab is None:
            return None
        simple = str(name).split("::")[-1]
        candidates = [str(name), simple]
        aliased = symtab.resolve_definition_key(str(name))
        if aliased:
            candidates.append(aliased)
        for candidate in candidates:
            info = symtab._definition_features.get(candidate)
            if info is not None:
                return info.get("element")
        return None

    def _binding_endpoint_names(self, conn_end: Any) -> list[str]:
        """The feature names spelled by one end of a binding."""
        names: list[str] = []

        def harvest(node: Any, depth: int = 0) -> None:
            if node is None or depth > 10:
                return
            for attribute in ("referencedFeature", "chainingFeature"):
                qualified = getattr(node, attribute, None)
                if qualified is None:
                    continue
                names.extend(
                    str(segment)
                    for segment in (getattr(qualified, "names", None) or [])
                )
            # A multi-segment endpoint (`sub.msg`) is an OwnedFeatureChain
            # whose segments sit under `feature`, not under `children`
            # (issue #366).
            harvest(getattr(node, "feature", None), depth + 1)
            for child in self._iter_children(node):
                harvest(child, depth + 1)

        harvest(conn_end)
        return names

    def _check_binding_endpoints(
        self,
        model: Any,
        symtab: SymbolTable,
        lib_roots: list[Path] | None = None,
    ) -> list[SemanticIssue]:
        """Every end of a ``bind`` must name a resolvable feature.

        ``validateBindingConnectorEnds``: ``bind src = sub.msg;`` is legal only
        when both ``src`` and ``sub.msg`` resolve from the binding's scope, so
        a typo or a missing source must produce an unresolved-feature report
        (issue #366).
        """
        issues: list[SemanticIssue] = []
        for element, _scope in self._walk_usages(model):
            for child in getattr(element, "children", None) or []:
                if type(child).__name__ != "Binding":
                    continue
                grammar = getattr(child, "grammar", None)
                ends = list(getattr(grammar, "children", None) or [])
                if len(ends) != 2:
                    continue
                scope_path = self._enclosing_scope_path(child)
                for end in ends:
                    names = self._binding_endpoint_names(end)
                    if not names:
                        continue
                    reference = ".".join(names)
                    resolved = self._is_resolved(
                        reference, symtab, scope_path, lib_roots, child
                    )
                    # A multi-segment endpoint (`sub.missing`) must resolve
                    # segment by segment; the expression fallbacks accept a
                    # chain whose head only resembles a feature, which is not
                    # enough for a binding end (issue #366).
                    if not resolved and len(names) == 1:
                        resolved = self._expression_reference_resolves(
                            reference,
                            names[0],
                            symtab,
                            scope_path,
                            lib_roots,
                            child,
                        )
                    if resolved:
                        continue
                    issues.append(
                        SemanticIssue(
                            severity="error",
                            code="UNRESOLVED_CONNECTOR_END",
                            message=(
                                f"Binding endpoint '{reference}' does not "
                                f"resolve to a feature in scope "
                                f"(validateBindingConnectorEnds)."
                            ),
                            element=child,
                            reference=reference,
                        )
                    )
        return issues

    def _case_body_direction(self, node: Any) -> str | None:
        """The ``in``/``out``/``inout`` direction a case-body item declares."""
        found: list[str] = []

        def scan(current: Any, depth: int = 0) -> None:
            if current is None or depth > 12 or found:
                return
            direction = getattr(current, "direction", None)
            if direction is not None:
                for attribute, label in (
                    ("isInOut", "inout"),
                    ("isIn", "in"),
                    ("isOut", "out"),
                ):
                    if getattr(direction, attribute, False):
                        found.append(label)
                        return
            # A usage's direction is a feature of its prefix chain
            # (`AttributeUsage -> UsagePrefix -> BasicUsagePrefix ->
            # RefPrefix.direction`), which is not part of the child tree
            # (issue #367).
            scan(getattr(current, "prefix", None), depth + 1)
            scan(getattr(current, "child", None), depth + 1)
            for child in self._iter_children(current):
                scan(child, depth + 1)

        scan(node)
        return found[0] if found else None

    def _check_case_subject_position(self, model: Any) -> list[SemanticIssue]:
        """The subject of a case must be its first input parameter.

        ``validateCaseUsageSubjectPosition``: the subject comes first in a case
        body, so ``analysis Trial { subject target; in attribute count; }`` is
        legal while a parameter declared before (or instead of) the subject is
        not (issue #367).
        """
        issues: list[SemanticIssue] = []
        for element, _scope in self._walk_usages(model):
            body = getattr(getattr(element, "grammar", None), "body", None)
            if type(body).__name__ != "CaseBody":
                continue
            items = list(getattr(body, "items", None) or [])
            if not items:
                continue

            def child_of(index: int) -> Any:
                return getattr(items[index], "child", None)

            subject_index = next(
                (
                    index
                    for index in range(len(items))
                    if "Subject" in type(child_of(index)).__name__
                ),
                None,
            )
            input_index = next(
                (
                    index
                    for index in range(len(items))
                    if self._case_body_direction(child_of(index)) == "in"
                ),
                None,
            )
            if input_index is None:
                continue
            if subject_index is not None and subject_index < input_index:
                continue
            if subject_index is None:
                detail = "declares input parameters but no subject"
            else:
                detail = "declares a parameter before its subject"
            issues.append(
                SemanticIssue(
                    severity="error",
                    code="CASE_SUBJECT_PARAMETER_POSITION",
                    message=(
                        f"Case '{element.name}' {detail}; the subject must be "
                        f"its first input parameter "
                        f"(validateCaseUsageSubjectPosition)."
                    ),
                    element=element,
                    reference="subject",
                )
            )
        return issues

    def _check_connector_ends_compatible(self, model: Any) -> list[SemanticIssue]:
        """Connector.ends_compatible: Connected ends must have compatible types."""
        # This requires checking connector end types for compatibility.
        # For now, we flag connectors where ends reference undefined types.
        issues: list[SemanticIssue] = []
        self._walk_for_connector_compatibility(model, issues)
        return issues

    def _walk_for_connector_compatibility(
        self, element: Any, issues: list[SemanticIssue]
    ) -> None:
        """Walk model to check connector end compatibility."""
        if element is None:
            return

        elem_type = type(element).__name__
        if elem_type == "Connection":
            # Check that connector ends have valid types
            grammar = getattr(element, "grammar", None)
            if grammar is not None:
                self._check_connector_grammar(grammar, element, issues)

        for child in getattr(element, "children", []):
            self._walk_for_connector_compatibility(child, issues)

    def _check_connector_grammar(
        self, grammar: Any, element: Any, issues: list[SemanticIssue]
    ) -> None:
        """Check connector grammar for end compatibility."""
        definition = getattr(grammar, "definition", None)
        if definition is None:
            return

        body = getattr(definition, "body", None)
        if body is None:
            return

        # Check for connect statements
        for body_item in getattr(body, "children", []):
            for member in getattr(body_item, "children", []):
                conn_elem = getattr(member, "children", None)
                if conn_elem is not None:
                    conn_type = type(conn_elem).__name__
                    if conn_type == "ConnectorEndMember":
                        self._check_connector_end(conn_elem, element, issues)

    def _check_connector_end(
        self, conn_end: Any, element: Any, issues: list[SemanticIssue]
    ) -> None:
        """Check a single connector end for valid type reference."""
        ref = getattr(conn_end, "reference", None)
        if ref is None:
            return

        names = getattr(ref, "names", [])
        if names:
            # The connector end reference should resolve to a valid feature
            # This is a basic check - full type compatibility requires more analysis
            pass

    def _qualified_name_targets_library_namespace(self, qualified: str) -> bool:
        """True when every ``::`` prefix of *qualified* is a library namespace.

        Library namespaces (e.g. ``ISQBase``) are not model symbols, so
         ``symtab.lookup`` cannot find them and the chaining check must not
         treat the first segment as a feature of the enclosing type (#147).
        """
        try:
            from sysmlpy import library_facts

            facts = library_facts.get(None)
        except Exception:  # pragma: no cover - library index unavailable
            return False
        for prefix in qualified.split("::")[:-1]:
            entry = facts.namespace(prefix)
            # A library namespace entry carries ``members`` (packages like
            # ISQBase) or ``children``/``reexports`` (KerML); a leaf member
            # such as ``length`` has no entry of its own, which is exactly
            # the discriminator needed here (#147).
            if entry is not None and (
                entry.get("members") or entry.get("children") or entry.get("reexports")
            ):
                return True
        return False

    def _check_feature_chaining_compatible(
        self, model: Any, symtab: SymbolTable
    ) -> list[SemanticIssue]:
        """Feature.chaining_compatible: Chained features must have compatible types.

        Validates that in a feature chain like 'a.b.c', the type of 'a' has
        feature 'b', and the type of 'b' has feature 'c'.

        Only subsetting / redefinition references are chain-checked: their
        targets are genuinely feature chains (``a::b`` / ``a.b``).  Typing and
        subclassification references carry *type* names (``ScalarValues::Real``
        is a namespace-qualified type, not a chain of features) and are
        validated as plain symbols by the cross-reference pass; chain-checking
        them produced false ``INCOMPATIBLE_FEATURE_CHAIN`` errors on every
        qualified type name (fixed in v0.60.0).
        """
        issues: list[SemanticIssue] = []
        collector = ReferenceCollector()
        references = collector.collect(model)

        for ref_str, element, scope_path, kind in references:
            if kind not in ("subsetting", "redefinition"):
                continue
            if "::" not in ref_str:
                continue

            parts = ref_str.split("::")
            if len(parts) < 2:
                continue

            # Get the context type from the scope path or element
            context_type = self._get_context_type(element, scope_path, symtab)
            if context_type is None:
                continue

            # A chain whose first segment names a definition is an *absolute*
            # qualified reference, not a chain relative to the context:
            # ``redefines FuelTankAssembly::fuelTankPort`` written inside a
            # part typed by FuelTankAssembly names the port on the definition.
            # Walking it against the context made the first segment look like a
            # missing feature of its own type (false INCOMPATIBLE_FEATURE_CHAIN).
            if parts and parts[0] == context_type:
                parts = parts[1:]
            elif parts and parts[0] in symtab._definition_features:
                context_type = parts[0]
                parts = parts[1:]
            elif parts and symtab.lookup(parts[0]) is not None:
                # A package-qualified name (``Pkg::Def::feat``): the prefix is a
                # namespace, so the segments are not features of the context and
                # the cross-reference pass owns the check.
                continue
            elif parts and self._qualified_name_targets_library_namespace(ref_str):
                # A standard-library qualified name (``ISQBase::length``): the
                # package prefix is not a model symbol either, so the same
                # exemption applies (#147).
                continue

            # Check each part in the chain starting from the context type
            current_type = context_type
            for part in parts:
                if current_type not in symtab._definition_features:
                    issues.append(
                        SemanticIssue(
                            severity="error",
                            code="INCOMPATIBLE_FEATURE_CHAIN",
                            message=f"Cannot chain feature '{part}' - '{current_type}' is not a definition",
                            element=element,
                            reference=ref_str,
                        )
                    )
                    break

                features = symtab._definition_features[current_type]["features"]
                if part not in features:
                    # Check inherited features
                    defining = symtab.find_defining_type_for_feature(part, current_type)
                    if defining is None:
                        issues.append(
                            SemanticIssue(
                                severity="error",
                                code="INCOMPATIBLE_FEATURE_CHAIN",
                                message=f"Feature '{part}' not found in type '{current_type}' (chain: {ref_str})",
                                element=element,
                                reference=ref_str,
                            )
                        )
                        break
                    # Advance to the inherited feature's *declared type* so
                    # the next segment is validated against the feature's
                    # type, not against the supertype that declares it
                    # (v0.60.0 — 'engine' declared on Vehicle but typed by
                    # 'Engine' means the next segment must be a member of
                    # Engine, not of Vehicle).
                    next_type = self._get_feature_type(part, defining, symtab)
                    if next_type is None:
                        # Undeclared feature type: remaining chain cannot
                        # be validated.
                        break
                    current_type = next_type
                else:
                    # Feature found - get its type for next iteration
                    next_type = self._get_feature_type(part, current_type, symtab)
                    if next_type is not None:
                        current_type = next_type
                    else:
                        # Can't determine type, stop chaining
                        break

        return issues

    def _get_context_type(
        self, element: Any, scope_path: list[str], symtab: SymbolTable
    ) -> Optional[str]:
        """Get the context type for a reference (the type of the containing element)."""
        # Try to get the type from the element itself
        elem_type = self._get_element_type(element)
        if elem_type is not None:
            return elem_type

        # Try to find the context from the scope path
        for scope_name in reversed(scope_path):
            if scope_name in symtab._definition_features:
                return scope_name

        # Try to find the context from the element's parent chain
        parent = getattr(element, "parent", None)
        while parent is not None:
            parent_name = getattr(parent, "name", None)
            if parent_name is not None:
                # Check if parent is a definition
                if getattr(parent, "is_definition", False):
                    return parent_name
                # Check if parent has a type
                parent_type = self._get_element_type(parent)
                if parent_type is not None:
                    return parent_type
            parent = getattr(parent, "parent", None)

        return None

    def _get_feature_type(
        self, feature_name: str, def_name: str, symtab: SymbolTable
    ) -> Optional[str]:
        """Get the type of a feature within a definition.

        Issue #60: this used to hard-code three nesting levels of the
        definition grammar, so a performed action (whose typing sits one level
        deeper, inside a PerformedActionUsageDeclaration) reported no type and
        the chain ``unitX.sampleX.amountX`` stopped at ``sampleX``. Ask the
        member element first and fall back to the body scan that issue #59
        introduced.
        """
        if def_name not in symtab._definition_features:
            return None

        def_info = symtab._definition_features[def_name]
        element = def_info["element"]
        member = self._find_member(element, feature_name)
        if member is not None:
            declared = self._get_element_type(member)
            if declared:
                return declared
        for name, typed_by in _grammar_scoped_declarations(element):
            if name == feature_name:
                return typed_by

        grammar = getattr(element, "grammar", None)
        if grammar is None:
            return None

        # Search for the feature in the grammar and get its type
        definition = getattr(grammar, "definition", None)
        if definition is None:
            return None

        body = getattr(definition, "body", None)
        if body is None:
            return None

        for body_item in getattr(body, "children", []):
            for member in getattr(body_item, "children", []):
                for usage_elem in getattr(member, "children", []):
                    struct_elem = getattr(usage_elem, "children", None)
                    if struct_elem is None:
                        continue

                    # Handle StructureUsageElement wrapper
                    struct_type = type(struct_elem).__name__
                    if struct_type == "StructureUsageElement":
                        inner_usage = getattr(struct_elem, "children", None)
                        if inner_usage is not None:
                            feat_name = symtab._get_feature_name(inner_usage)
                            if feat_name == feature_name:
                                return self._get_element_type_from_grammar(inner_usage)
                    else:
                        feat_name = symtab._get_feature_name(struct_elem)
                        if feat_name == feature_name:
                            return self._get_element_type_from_grammar(struct_elem)

        return None

    def _usage_declaration(self, grammar: Any) -> Any:
        """Return the ``UsageDeclaration`` node of a usage grammar.

        Most usage kinds nest it as ``grammar.usage.declaration``;
        ``ViewUsage`` (and the other occurrence usages that spell out their
        own body) carry ``grammar.declaration`` directly, so the fixed
        two-level descent returned None and the declared type of a ``view``
        usage was invisible to feature-chain resolution (issue #53).
        """
        usage_attr = getattr(grammar, "usage", None)
        if usage_attr is not None:
            decl = getattr(usage_attr, "declaration", None)
            if decl is not None:
                return decl
        return getattr(grammar, "declaration", None)

    def _get_element_type_from_grammar(self, usage: Any) -> Optional[str]:
        """Get the type of an element from its grammar structure."""
        decl = self._usage_declaration(usage)
        if decl is None:
            return None

        inner_decl = getattr(decl, "declaration", None)
        if inner_decl is None:
            return None

        spec = getattr(inner_decl, "specialization", None)
        if spec is None:
            return None

        for fs in getattr(spec, "specializations", []):
            rel = getattr(fs, "relationship", None)
            if rel is not None and type(rel).__name__ == "Typings":
                typing = getattr(rel, "typing", None)
                if typing is None:
                    continue
                for ft in getattr(typing, "relationships", []):
                    relationship = getattr(ft, "relationship", None)
                    if relationship is None:
                        continue
                    type_ref = getattr(relationship, "type", None)
                    if type_ref is None:
                        continue
                    qn = getattr(type_ref, "type", None)
                    if qn is None:
                        continue
                    names = getattr(qn, "names", [])
                    if names:
                        return names[-1]

        return None

    def _register_grammar_declarations(self, model: Any, symtab: SymbolTable) -> None:
        """Register declarations that exist only in the grammar (issue #59).

        Requirement attributes and calculation inputs never become child
        elements, so their lexical scope stayed empty and every reference to
        them came back as UNRESOLVED_EXPRESSION_IDENTIFIER. Parameters a
        redefining usage inherits from the usage it redefines are registered
        alongside, which is what makes ``calc :>> checkX { tokenX }`` resolve.
        """
        stack: list[tuple[Any, SymbolTable]] = [(model, symtab)]
        seen: set[int] = set()
        while stack:
            element, inherited_table = stack.pop()
            if id(element) in seen:
                continue
            seen.add(id(element))
            table = symtab._element_scopes.get(id(element), inherited_table)
            # Members of a nested namespace that owns a scope are registered
            # through that namespace's own pass.  Descending into them here
            # would additionally register them in this element's table, which
            # made siblings see each other's declarations (issue #59
            # regression: P::B could resolve P::A::PartA).
            stop = set()
            for child in _as_element_list(getattr(element, "children", None)):
                if symtab._element_scopes.get(id(child)) is None:
                    continue
                child_name = getattr(child, "name", None) or getattr(
                    getattr(child, "identification", None), "declaredName", None
                )
                if child_name:
                    stop.add(str(child_name))
            declared = _grammar_scoped_declarations(element, stop)
            if declared:
                for name, typed_by in declared:
                    if table.lookup(name) is None:
                        table.register(name, _GrammarFeature(name, typed_by, element))
            for extra in self._inherited_grammar_declarations(element, symtab):
                name, typed_by = extra
                if table.lookup(name) is None:
                    table.register(name, _GrammarFeature(name, typed_by, element))
            for child in _as_element_list(getattr(element, "children", None)):
                stack.append((child, table))

    def _lookup_type_definition(
        self, name: str, symtab: SymbolTable, from_element: Any
    ) -> Any:
        """Resolve a type name from the enclosing scopes, then from any scope.

        A bare ``symtab.lookup`` only searches the root table, which holds
        package names, so a definition declared inside a package was invisible
        to the inheritance pass.
        """
        short = name.rsplit("::", 1)[-1]
        # issue #131: honour a qualified reference before falling back to its
        # last segment.  Reducing `A::Box` to `Box` and then searching every
        # scope returned whichever `Box` happened to be registered first, so
        # the same model produced different diagnostics depending on the order
        # the files were loaded in.
        if "::" in name:
            # A qualified STANDARD-LIBRARY reference (issue #82 local-shadow):
            # a library type named `KerML::Root::Namespace` must not be
            # answered by a local definition that merely shares its leaf
            # name.  Only accept the qualified model key when the model
            # actually declares that exact path.
            if self._library_name_in_facts(name):
                return None
            info = symtab.definition_info(name)
            element = info.get("element") if info else None
            if element is not None:
                return element
        node = from_element
        hops = 0
        while node is not None and hops < 100:
            table = symtab._element_scopes.get(id(node))
            if table is not None:
                found = table.lookup(short)
                if found is not None:
                    return found
            node = getattr(node, "parent", None)
            hops += 1
        for table in symtab._element_scopes.values():
            found = table.lookup(short)
            if found is not None and getattr(found, "is_definition", False):
                return found
        return None

    def _inherited_grammar_declarations(
        self, element: Any, symtab: SymbolTable
    ) -> list[tuple[str, Optional[str]]]:
        """Parameters a redefining usage takes from the usage it redefines."""
        refs: list[str] = []
        for attr in ("_specializes_names", "_redefined_refs"):
            value = getattr(element, attr, None)
            if isinstance(value, (list, tuple)):
                refs.extend(str(v) for v in value if v)
        if not refs:
            return []

        found: list[tuple[str, Optional[str]]] = []
        node = getattr(element, "parent", None)
        hops = 0
        visited: set[int] = set()
        while node is not None and hops < 100 and id(node) not in visited:
            visited.add(id(node))
            for type_name in self._context_types_for_resolution(node, symtab) or []:
                definition = self._lookup_type_definition(type_name, symtab, node)
                table = (
                    symtab._element_scopes.get(id(definition))
                    if definition is not None
                    else None
                )
                if table is None:
                    continue
                for ref in refs:
                    target = table.lookup(ref)
                    if target is None and "::" in ref:
                        target = table.lookup(ref.rsplit("::", 1)[-1])
                    if target is None or target is element:
                        continue
                    found.extend(_grammar_scoped_declarations(target))
            if found:
                break
            node = getattr(node, "parent", None)
        return found

    def _get_element_type(self, element: Any) -> Optional[str]:
        """Get the type name of an element (for feature chaining).

        Issue #60: ``perform action sampleX : ReadingX`` nests its typing one
        level deeper than a plain usage (PerformActionUsageDeclaration ->
        UsageDeclaration -> FeatureDeclaration), so the fixed two-step drill
        fell through and the action lost its type. Search the declaration tree
        instead. Features that exist only in the grammar (issue #59) answer
        from the type recorded when they were registered.
        """
        if getattr(element, "is_definition", False):
            return getattr(element, "name", None)

        recorded = getattr(element, "_typed_by_name", None)
        if recorded:
            return recorded

        grammar = getattr(element, "grammar", None)
        if grammar is None:
            return None

        decl = self._usage_declaration(grammar)
        inner_decl = getattr(decl, "declaration", None) if decl is not None else None
        spec = (
            getattr(inner_decl, "specialization", None)
            if inner_decl is not None
            else None
        )
        for fs in getattr(spec, "specializations", []) if spec is not None else []:
            rel = getattr(fs, "relationship", None)
            if rel is not None and type(rel).__name__ == "Typings":
                typing = getattr(rel, "typing", None)
                if typing is None:
                    continue
                for ft in getattr(typing, "relationships", []):
                    relationship = getattr(ft, "relationship", None)
                    if relationship is None:
                        continue
                    type_ref = getattr(relationship, "type", None)
                    if type_ref is None:
                        continue
                    qn = getattr(type_ref, "type", None)
                    if qn is None:
                        continue
                    names = getattr(qn, "names", [])
                    if names:
                        # Issue #82: keep the written qualified name.  A
                        # library type such as ``KerML::Root::Namespace`` can
                        # only be resolved against the library by its full
                        # name, so the short name must not be substituted for
                        # it here.
                        return "::".join(str(n) for n in names)

        # Fall back to the generic walk (issue #60): some usages keep their
        # typing on ``grammar.usage`` / ``grammar.declaration`` directly rather
        # than under a ``declaration.specialization`` specializations list.
        for node in (
            getattr(grammar, "usage", None),
            getattr(grammar, "declaration", None),
        ):
            if node is None:
                continue
            name = _typing_name_of(node)
            if name:
                return name

        return None

    def _get_element_types(self, element: Any) -> list[str]:
        """All type names of *element*, in declaration order (issue #70).

        A usage may be typed by several definitions at once
        (``view testX : LeftX, RightX``), and every one of them contributes
        members to the usage's feature scope.
        """
        names = [str(n) for n in (getattr(element, "_typed_by_names", None) or []) if n]
        if names:
            return names
        single = self._get_element_type(element)
        return [single] if single else []

    def _check_multiplicity_bounds_valid(self, model: Any) -> list[SemanticIssue]:
        """Multiplicity.bounds_valid: Lower bound must be <= upper bound.

        Validates that multiplicity ranges like [5..2] are invalid because
        the lower bound (5) is greater than the upper bound (2).
        """
        issues: list[SemanticIssue] = []
        self._walk_for_multiplicity_bounds(model, issues)
        return issues

    def _walk_for_multiplicity_bounds(
        self, element: Any, issues: list[SemanticIssue]
    ) -> None:
        """Walk model to check multiplicity bounds."""
        if element is None:
            return

        elem_type = type(element).__name__
        if elem_type in (
            "Part",
            "Item",
            "Port",
            "Attribute",
            "Action",
            "Reference",
            "Constraint",
            "Requirement",
        ):
            grammar = getattr(element, "grammar", None)
            if grammar is not None:
                self._check_grammar_multiplicity(grammar, element, issues)

        for child in getattr(element, "children", []):
            self._walk_for_multiplicity_bounds(child, issues)

    def _check_grammar_multiplicity(
        self, grammar: Any, element: Any, issues: list[SemanticIssue]
    ) -> None:
        """Check grammar for multiplicity bounds validity."""
        usage = getattr(grammar, "usage", None)
        if usage is None:
            return

        decl = getattr(usage, "declaration", None)
        if decl is None:
            return

        inner_decl = getattr(decl, "declaration", None)
        if inner_decl is None:
            return

        spec = getattr(inner_decl, "specialization", None)
        if spec is None:
            return

        mult = getattr(spec, "multiplicity", None)
        if mult is None:
            return

        self._check_multiplicity_part(mult, element, issues)

    def _check_multiplicity_part(
        self, mult: Any, element: Any, issues: list[SemanticIssue]
    ) -> None:
        """Check a MultiplicityPart for valid bounds."""
        # MultiplicityPart -> children (OwnedMultiplicity) -> children (MultiplicityRange) -> children (MultiplicityExpressionMember)
        for owned_mult in getattr(mult, "children", []):
            for mult_range in getattr(owned_mult, "children", []):
                bounds = getattr(mult_range, "children", [])
                if len(bounds) == 2:
                    # Range: [lower..upper]
                    lower = self._extract_bound_value_from_member(bounds[0])
                    upper = self._extract_bound_value_from_member(bounds[1])
                    if lower is not None and upper is not None:
                        if lower > upper:
                            name = getattr(element, "name", "<anonymous>")
                            issues.append(
                                SemanticIssue(
                                    severity="error",
                                    code="INVALID_MULTIPLICITY_BOUNDS",
                                    message=f"Invalid multiplicity [{lower}..{upper}] on '{name}': lower bound exceeds upper bound",
                                    element=element,
                                    reference=f"[{lower}..{upper}]",
                                )
                            )

    def _extract_bound_value_from_member(self, member: Any) -> Optional[int]:
        """Extract the numeric value from a MultiplicityExpressionMember.

        Returns None for '*' (infinity) or variable references.
        """
        for elem in getattr(member, "children", []):
            # elem is MultiplicityRelatedElement, which stores the value in .element
            inner = getattr(elem, "element", None)
            if inner is None:
                continue
            inner_type = type(inner).__name__
            if inner_type == "LiteralInteger":
                return getattr(inner, "element", None)
            elif inner_type == "LiteralInfinity":
                return None  # Infinity - can't compare
            # FeatureReferenceExpression (variable) - can't compare
        return None

    # -----------------------------------------------------------------------
    # Stylistic Checks (warnings, not errors)
    # -----------------------------------------------------------------------

    def _check_naming_conventions(self, model: Any) -> list[SemanticIssue]:
        """Check naming conventions across the model.

        Conventions:
        - Definitions (defs) should be CamelCase/PascalCase
        - Usages should be camelCase
        - Packages should be PascalCase
        - Attributes should be camelCase
        - Ports should be camelCase
        """
        issues: list[SemanticIssue] = []
        self._traverse_for_naming(model, [], issues)
        return issues

    def _traverse_for_naming(
        self, element: Any, path: list[str], issues: list[SemanticIssue]
    ) -> None:
        """Recursively traverse and check naming conventions."""
        name = getattr(element, "name", None)
        if name is None or len(name) > 30:  # Skip UUIDs
            children = getattr(element, "children", [])
            for child in children:
                self._traverse_for_naming(child, path, issues)
            return

        is_def = getattr(element, "is_definition", False)
        sysml_type = getattr(element, "sysml_type", "")

        if isinstance(element, Package):
            # Packages should be PascalCase
            if not self._is_pascal_case(name):
                issues.append(
                    SemanticIssue(
                        severity="warning",
                        code="NAMING_CONVENTION",
                        message=f"Package '{name}' should be PascalCase (e.g., '{self._to_pascal_case(name)}')",
                        element=element,
                        reference=name,
                    )
                )
        elif is_def:
            # Definitions should be PascalCase
            if not self._is_pascal_case(name):
                issues.append(
                    SemanticIssue(
                        severity="warning",
                        code="NAMING_CONVENTION",
                        message=f"Definition '{name}' should be PascalCase (e.g., '{self._to_pascal_case(name)}')",
                        element=element,
                        reference=name,
                    )
                )
        elif sysml_type == "attribute":
            # Attributes should be camelCase
            if not self._is_camel_case(name):
                issues.append(
                    SemanticIssue(
                        severity="warning",
                        code="NAMING_CONVENTION",
                        message=f"Attribute '{name}' should be camelCase (e.g., '{self._to_camel_case(name)}')",
                        element=element,
                        reference=name,
                    )
                )
        elif sysml_type == "port":
            # Ports should be camelCase
            if not self._is_camel_case(name):
                issues.append(
                    SemanticIssue(
                        severity="warning",
                        code="NAMING_CONVENTION",
                        message=f"Port '{name}' should be camelCase (e.g., '{self._to_camel_case(name)}')",
                        element=element,
                        reference=name,
                    )
                )
        else:
            # Other usages should be camelCase
            if not self._is_camel_case(name):
                issues.append(
                    SemanticIssue(
                        severity="warning",
                        code="NAMING_CONVENTION",
                        message=f"Usage '{name}' should be camelCase (e.g., '{self._to_camel_case(name)}')",
                        element=element,
                        reference=name,
                    )
                )

        children = getattr(element, "children", [])
        for child in children:
            self._traverse_for_naming(child, path + [name], issues)

    @staticmethod
    def _is_pascal_case(name: str) -> bool:
        """Check if a name is PascalCase (starts with uppercase, no leading underscore)."""
        if not name:
            return False
        return name[0].isupper() and not name.startswith("_")

    @staticmethod
    def _is_camel_case(name: str) -> bool:
        """Check if a name is camelCase (starts with lowercase, no leading underscore)."""
        if not name:
            return False
        return name[0].islower() and not name.startswith("_")

    @staticmethod
    def _to_pascal_case(name: str) -> str:
        """Convert a name to PascalCase suggestion."""
        # Simple conversion: capitalize first letter
        if not name:
            return name
        return name[0].upper() + name[1:]

    @staticmethod
    def _to_camel_case(name: str) -> str:
        """Convert a name to camelCase suggestion."""
        # Simple conversion: lowercase first letter
        if not name:
            return name
        return name[0].lower() + name[1:]

    def _check_file_package_match(
        self, model: Any, filename: str | Path
    ) -> list[SemanticIssue]:
        """Check that the top-level package name matches the filename.

        Per SysML v2 convention, a file named ``MyPackage.sysml`` should
        contain a top-level package named ``MyPackage``.
        """
        issues: list[SemanticIssue] = []
        filename = Path(filename)
        expected_name = filename.stem  # e.g., "MyPackage" from "MyPackage.sysml"

        # Find top-level packages
        for child in getattr(model, "children", []):
            if isinstance(child, Package):
                pkg_name = getattr(child, "name", None)
                if pkg_name is not None and pkg_name != expected_name:
                    issues.append(
                        SemanticIssue(
                            severity="warning",
                            code="FILE_PACKAGE_MISMATCH",
                            message=f"Top-level package '{pkg_name}' does not match filename '{filename.name}'. "
                            f"Expected package name '{expected_name}'.",
                            element=child,
                            reference=pkg_name,
                        )
                    )

        return issues

    def _find_child_scope(
        self, root: SymbolTable, path: list[str]
    ) -> Optional[SymbolTable]:
        """Find the symbol table scope for a qualified path from the root."""
        current = root
        for part in path:
            child = current._children.get(part)
            if child is None:
                return None
            current = child
        return current


# ---------------------------------------------------------------------------
# Convenience function
# ---------------------------------------------------------------------------


def analyze(
    model: Any,
    *,
    library: Path | Sequence[Path] | str | Sequence[str] | None = None,
    filename: str | Path | None = None,
    style_checks: bool = True,
    strict: bool = False,
    uncovered_scope: Sequence[str] | None = None,
    uncovered_leaf_only: bool = False,
) -> AnalysisResult:
    """Run semantic analysis on *model* and return issues.

    Parameters
    ----------
    model : Model
        A parsed SysML model.
    library : Path, str, sequence, or None, optional
        Path(s) to library directories for resolving standard library symbols.
        Defaults to the bundled library shipped with sysmlpy.
    filename : str or Path, optional
        Source filename for file-package name matching checks.
    style_checks : bool
        If True (default), run stylistic checks (naming conventions,
        file-package matching). Set to False to skip warnings.
    strict : bool
        If True, raises ValueError when any error-severity issues are found.
        Default False.
    uncovered_scope : sequence of str, optional
        Issue #235: restrict REQUIREMENT_UNCOVERED warnings to
        requirements whose qualified name equals or is nested under one of
        these qualified-name prefixes. None (default) reports all.
    uncovered_leaf_only : bool
        Issue #235: when True, report REQUIREMENT_UNCOVERED warnings for
        leaf requirements only (requirements with no nested requirement
        usage beneath them, covered or not). Default False.

    Returns
    -------
    AnalysisResult
        List of semantic issues found, wrapped in AnalysisResult for
        convenient access to ``.errors`` and ``.warnings`` properties.
    """
    issues = SemanticAnalyzer().analyze(
        model,
        library=library,
        filename=filename,
        style_checks=style_checks,
        uncovered_scope=uncovered_scope,
        uncovered_leaf_only=uncovered_leaf_only,
    )
    result = AnalysisResult(issues)
    if strict:
        result.raise_on_errors()
    return result


# ---------------------------------------------------------------------------
# Constant folding / static expression reduction (v0.55.0 — Phase C)
# ---------------------------------------------------------------------------


def const_fold(expr_dict: Any) -> Optional[Any]:
    """Statically evaluate a deterministic literal expression.

    Walks the structured per-precedence expression dict and reduces any
    sub-expression whose operands are all numeric literals and whose
    operators are the arithmetic set (``+ - * % **``; ``/`` only when the
    result is exact — an int result of int division is accepted, a float
    result of int/int is widened to float).

    A parenthesized operand may appear as a single glued
    FeatureReferenceMember whose text is pure integer arithmetic
    (``-(2-5)`` → ``"-(2-5)"``); such text is evaluated with a small
    safe arithmetic evaluator (digit literals, ``+ - * / % **`` and
    parentheses only — no names, no function calls).

    Returns the folded Python value (``int`` or ``float``), or ``None``
    when the expression (or a sub-expression) is not statically
    evaluable.  The input dict is NOT modified.
    """
    if not isinstance(expr_dict, dict):
        return None

    # Locate the top ConditionalExpression if given an OwnedExpression
    node = (
        expr_dict.get("expression")
        if expr_dict.get("name") == "OwnedExpression"
        else expr_dict
    )
    if node.get("name") == "OwnedExpression":
        node = node.get("expression")
    value = _fold_node(node)
    return value


_SAFE_ARITH_RE = re.compile(r"^[0-9+\-*/%().\s]+$")


def _fold_text(text: str) -> Optional[Any]:
    """Evaluate pure integer/real arithmetic text (-(2-5) style)."""
    if not isinstance(text, str):
        return None
    t = text.strip()
    if not t or not _SAFE_ARITH_RE.match(t):
        return None
    # Reject leading zeros ambiguity not needed; eval-guarded:
    if not re.fullmatch(r"[0-9+\-*/%().\s*]+", t):
        return None
    # Guard: only digits/ops — anything else already excluded
    try:
        node = ast.parse(t, mode="eval")
    except (SyntaxError, ValueError):
        return None
    return _eval_arith_ast(node.body)


def _eval_arith_ast(node: Any) -> Optional[Any]:
    """Evaluate a restricted arithmetic AST (numbers, + - * / % **, unary +-, parens)."""
    import ast as _ast

    if isinstance(node, _ast.Constant):
        if isinstance(node.value, (int, float)) and not isinstance(node.value, bool):
            return node.value
        return None
    if isinstance(node, _ast.BinOp):
        left = _eval_arith_ast(node.left)
        right = _eval_arith_ast(node.right)
        if left is None or right is None:
            return None
        try:
            if isinstance(node.op, _ast.Add):
                return left + right
            if isinstance(node.op, _ast.Sub):
                return left - right
            if isinstance(node.op, _ast.Mult):
                return left * right
            if isinstance(node.op, _ast.Div):
                result = left / right
                if isinstance(result, float) and result.is_integer():
                    return int(result)
                return result
            if isinstance(node.op, _ast.Mod):
                return left % right
            if isinstance(node.op, _ast.Pow):
                return left**right
        except (TypeError, ZeroDivisionError, OverflowError):
            return None
        return None
    if isinstance(node, _ast.UnaryOp):
        val = _eval_arith_ast(node.operand)
        if val is None:
            return None
        if isinstance(node.op, _ast.USub):
            return -val
        if isinstance(node.op, _ast.UAdd):
            return +val
        return None
    return None


def _fold_node(node: Any) -> Optional[Any]:
    """Recursive fold: return a numeric value or None if not deterministic."""
    if not isinstance(node, dict):
        return None
    name = node.get("name")

    if name == "OwnedExpression":
        # Nested OwnedExpression dicts appear inside a parenthesized group's
        # SequenceExpression relationship (issue #33); const_fold only
        # unwrapped the outermost one.
        return _fold_node(node.get("expression"))

    if name == "ConditionalExpression":
        operands = node.get("operand", [])
        if len(operands) != 1:
            return None
        return _fold_node(operands[0])

    if name in ("NullCoalescingExpression",):
        if node.get("operator"):
            return None
        return _fold_node(node.get("implies"))

    if name in ("ImpliesExpression", "OrExpression", "XorExpression", "AndExpression"):
        if node.get("operator") or node.get("operand") or node.get("operation"):
            return None
        child_key = {
            "ImpliesExpression": "or",
            "OrExpression": "xor",
            "XorExpression": "and",
            "AndExpression": "equality",
        }[name]
        return _fold_node(node.get(child_key))

    if name == "EqualityExpression":
        ops = node.get("operation", [])
        if ops:
            return None  # comparisons on literals fold to bool; out of scope
        return _fold_node(node.get("classification"))

    if name == "ClassificationExpression":
        if node.get("operator"):
            return None
        return _fold_node(node.get("relational"))

    if name == "RelationalExpression":
        if node.get("operation"):
            return None
        return _fold_node(node.get("range"))

    if name == "RangeExpression":
        if node.get("operator"):
            return None
        return _fold_node(node.get("additive"))

    if name == "AdditiveExpression":
        left = _fold_node(node.get("multiplicitive"))
        if left is None:
            return None
        result = left
        for op_dict in node.get("operation", []):
            op = op_dict.get("operator")
            rhs = _fold_node(op_dict.get("operand"))
            if rhs is None:
                return None
            try:
                if op == "+":
                    result = result + rhs
                elif op == "-":
                    result = result - rhs
                else:
                    return None
            except (TypeError, ZeroDivisionError):
                return None
        return result

    if name == "MultiplicativeExpression":
        left = _fold_node(node.get("exponential"))
        if left is None:
            return None
        result = left
        for op_dict in node.get("operation", []):
            op = op_dict.get("operator")
            rhs = _fold_node(op_dict.get("operand"))
            if rhs is None:
                return None
            try:
                if op == "*":
                    result = result * rhs
                elif op == "/":
                    result = result / rhs
                    if isinstance(result, float) and result.is_integer():
                        result = int(result)
                elif op == "%":
                    result = result % rhs
                else:
                    return None
            except (TypeError, ZeroDivisionError):
                return None
        return result

    if name == "ExponentiationExpression":
        # unary ( ** | ^ ) ExponentiationExpression operands
        base = _fold_node(node.get("unary"))
        if base is None:
            return None
        ops = node.get("operation", []) or node.get("operator", [])
        if node.get("operator") and isinstance(node.get("operator"), list):
            # operator list / operand pair form
            operand_list = node.get("operand", [])
            result = base
            for op, rhs_dict in zip(node["operator"], operand_list):
                rhs = _fold_node(rhs_dict)
                if rhs is None or not isinstance(rhs, (int, float)):
                    return None
                try:
                    result = result**rhs
                except (TypeError, OverflowError, ZeroDivisionError):
                    return None
            return result
        for op_dict in node.get("operation", []) or []:
            op = op_dict.get("operator")
            rhs = _fold_node(op_dict.get("operand"))
            if rhs is None:
                return None
            try:
                result = result if False else base  # placeholder replaced below
            except Exception:
                return None
        return base if not (node.get("operation")) else None

    if name == "UnaryExpression":
        op = node.get("operator")
        extent = node.get("extent")
        if isinstance(extent, dict) and isinstance(
            extent.get("ownedRelationship"), dict
        ):
            # parenthesized chain: fold the nested expression
            val = _fold_node(extent.get("ownedRelationship"))
        else:
            val = _fold_node(extent)
        if val is None:
            return None
        if op is None or op == "":
            return val
        if op == "-":
            return -val
        if op == "+":
            return +val
        return None

    if name in ("ExtentExpression",):
        return _fold_node(node.get("primary"))
    if name == "PrimaryExpression":
        # only literals fold
        base = node.get("base")
        if isinstance(base, dict):
            rel = base.get("ownedRelationship")
            if isinstance(rel, dict):
                if rel.get("name") == "LiteralInteger":
                    try:
                        return int(rel.get("value", 0))
                    except (TypeError, ValueError):
                        return None
                if rel.get("name") == "LiteralReal":
                    try:
                        v = float(rel.get("value", 0))
                        return int(v) if float(v).is_integer() else v
                    except (TypeError, ValueError):
                        return None
                if rel.get("name") == "FeatureReferenceExpression":
                    # glued parenthesized arithmetic text, e.g. "-(2-5)"
                    members = rel.get("ownedRelationship", [])
                    if isinstance(members, list) and members:
                        me = members[0].get("memberElement")
                        if isinstance(me, dict):
                            text = "".join(str(n) for n in me.get("names", []))
                            if text:
                                return _fold_text(text)
                if rel.get("name") == "SequenceExpression":
                    # parenthesized group: BaseExpression dumps a
                    # SequenceExpression relationship in parens, so the group
                    # folds to its inner expression (issue #33).
                    return _fold_node(rel.get("ownedRelationship"))
        return None
    return None


def _extent_primary(node: Any) -> Any:
    """Reach the primary/base node inside an extent (or the operand)."""
    if isinstance(node, dict):
        if isinstance(node.get("primary"), dict):
            return node["primary"]
    return node


def _fold_exponent(base_node, rhs_node):
    base = _fold_node(base_node)
    rhs = _fold_node(rhs_node)
    if base is None or rhs is None:
        return None
    try:
        return base**rhs
    except (TypeError, OverflowError, ZeroDivisionError):
        return None


# -- grammar-only declarations (issue #59) -----------------------------------

_GRAMMAR_SKIP_KEYS = frozenset({"parent", "_parent", "grammar"})


class _GrammarFeature:
    """A feature declared in a grammar body that never becomes an element.

    Requirement attributes and calculation parameters are parsed into body
    items but no element is materialised for them, so the symbol table had
    nothing to register. An instance of this class carries the name and the
    declared type so references resolve; it intentionally keeps no children.
    """

    is_definition = False

    def __init__(
        self, name: str, typed_by: Optional[str] = None, owner: Any = None
    ) -> None:
        self.name = name
        self._typed_by_name = typed_by
        self.parent = owner
        self.children: list[Any] = []
        self.grammar = None


def _as_element_list(value: Any) -> list[Any]:
    """Normalise a children attribute that may hold one node instead of a list."""
    if value is None:
        return []
    if isinstance(value, (list, tuple)):
        return [item for item in value if item is not None]
    return [value]


def _grammar_children(node: Any) -> list[Any]:
    """Object-valued children of a grammar node, in declaration order."""
    if node is None or not hasattr(node, "__dict__"):
        return []
    out: list[Any] = []
    for key, value in vars(node).items():
        if key.startswith("_") or key in _GRAMMAR_SKIP_KEYS:
            continue
        for item in (value if isinstance(value, (list, tuple)) else [value]):
            if item is not node and hasattr(item, "__dict__"):
                out.append(item)
    return out


def _first_specialization(node: Any) -> Any:
    """Nearest FeatureSpecializationPart reachable from *node*."""
    budget = 200
    stack = [(node, 0)]
    while stack and budget > 0:
        current, depth = stack.pop(0)
        budget -= 1
        if current is None or depth > 5:
            continue
        spec = getattr(current, "specialization", None)
        if spec is not None and getattr(spec, "specializations", None):
            return spec
        for child in _grammar_children(current):
            stack.append((child, depth + 1))
    return None


def _typing_name_of(node: Any) -> Optional[str]:
    """Name of the type written in the first Typings relationship of *node*."""
    spec = _first_specialization(node)
    if spec is None:
        return None
    for fs in getattr(spec, "specializations", []) or []:
        rel = getattr(fs, "relationship", None)
        if rel is None or type(rel).__name__ != "Typings":
            continue
        typing = getattr(rel, "typing", None)
        if typing is None:
            continue
        for ft in getattr(typing, "relationships", []) or []:
            relationship = getattr(ft, "relationship", None)
            type_ref = (
                getattr(relationship, "type", None)
                if relationship is not None
                else None
            )
            qn = getattr(type_ref, "type", None) if type_ref is not None else None
            names = getattr(qn, "names", []) if qn is not None else None
            if names:
                # Issue #82: the written qualified name, not its last segment.
                return "::".join(str(n) for n in names)
    return None


def _declared_feature_name(node: Any) -> Optional[str]:
    """Declared name of a usage node, however deeply its declaration nests.

    A grammar usage reaches its ``identification`` through a different number
    of wrappers per member kind: an attribute hangs off ``usage.declaration``,
    a performed action off ``declaration.children[0]`` (issue #60), so both
    spellings are followed instead of a fixed descent.
    """
    if node is None:
        return None
    decl = getattr(node, "usage", None)
    if decl is None:
        decl = getattr(node, "declaration", None)
    hops = 0
    while decl is not None and hops < 8:
        hops += 1
        ident = getattr(decl, "identification", None)
        name = getattr(ident, "declaredName", None) if ident is not None else None
        if isinstance(name, str) and name:
            return name
        inner = getattr(decl, "declaration", None)
        if inner is None:
            kids = getattr(decl, "children", None)
            if isinstance(kids, (list, tuple)):
                inner = kids[0] if len(kids) == 1 else None
            elif kids is not None and hasattr(kids, "__dict__"):
                inner = kids
        if inner is None or inner is decl:
            break
        decl = inner
    return None


def _is_body_declaration(node: Any) -> bool:
    """True for a body item that declares a feature of its own."""
    if not type(node).__name__.endswith(("Usage", "Definition")):
        return False
    return (
        getattr(node, "declaration", None) is not None
        or _declared_feature_name(node) is not None
    )


def _grammar_declared_name(node: Any, depth: int = 0) -> Optional[str]:
    """The declared name of a grammar declaration node, wrapper included."""
    if node is None or depth > 3:
        return None
    ident = getattr(node, "identification", None)
    name = getattr(ident, "declaredName", None)
    if name:
        return str(name)
    for child in _grammar_children(node):
        found = _grammar_declared_name(child, depth + 1)
        if found:
            return found
    return None


def _grammar_scoped_declarations(
    element: Any, stop_names: Iterable[str] = ()
) -> list[tuple[str, Optional[str]]]:
    """Features declared directly in *element*'s body (issue #59).

    Descent stops at any node named in *stop_names*, which are the child
    namespaces whose members are registered by their own scope.
    """
    body = getattr(getattr(element, "grammar", None), "body", None)
    if body is None:
        return []

    stop = frozenset(stop_names)
    found: list[tuple[str, Optional[str]]] = []
    budget = [400]
    stack: list[tuple[Any, int]] = [
        (child, 0) for child in reversed(_grammar_children(body))
    ]
    while stack and budget[0] > 0:
        node, depth = stack.pop()
        budget[0] -= 1
        if node is None or depth > 8:
            continue
        if _is_body_declaration(node):
            name = _declared_feature_name(node)
            if name:
                found.append((name, _typing_name_of(node)))
            continue
        if stop:
            declared_here = _grammar_declared_name(node)
            if declared_here and declared_here in stop:
                continue
        for child in reversed(_grammar_children(node)):
            stack.append((child, depth + 1))
    return found
