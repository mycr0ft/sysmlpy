#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Requirement traceability and verification coverage for sysmlpy.

Implements Adoption Roadmap Goal 2 (v0.62.0): traverse the satisfy and
verify relationships in a loaded model and produce coverage reports and
traceability matrices.

The public surface:

- :func:`extract_traceability` — build a :class:`TraceabilityReport` from
  a loaded model (the result of ``loads()`` / ``load_files()``).
- :class:`TraceabilityReport` — per-requirement traces plus coverage
  queries (``uncovered()``, ``unsatisfied()``, ``unverified()``,
  ``coverage()``) and output helpers (``to_markdown()``, ``to_json()``).
- :func:`as_traceability_matrix_view` — a requirements × coverage matrix
  in PlantUML, Markdown or HTML.

Exit-code semantics for CI use are provided by the ``sysmlpy trace``
CLI command (see ``sysmlpy.__main__``).
"""

from __future__ import annotations

from dataclasses import dataclass, field

__all__ = [
    "RequirementTrace",
    "TraceabilityReport",
    "extract_traceability",
    "as_traceability_matrix_view",
]


@dataclass
class RequirementTrace:
    """Traceability record for a single requirement.

    Attributes
    ----------
    name : str
        Declared requirement name (may be a generated UUID sentinel for
        anonymous requirements).
    qualified_name : str
        ``Package::...::name`` path of the requirement.
    text : str or None
        Requirement documentation (``doc /* ... */``) text, if any.
    subject : tuple or None
        ``(name, type)`` of the requirement's subject member, if declared.
    satisfied_by : list of str
        Names of the subjects (parts/usages) with ``satisfy <this> by ...``
        relationships.
    verified_by : list of str
        Names referenced by ``verify ...`` members inside the requirement.
    is_definition : bool
        True when the requirement is a ``requirement def``.
    element : object or None
        The source ``Requirement`` model element, when the trace was
        built from one (issue #158: diagnostics stay attributable to
        their declaration even when the name is absent or ambiguous).
    """

    name: str
    qualified_name: str = ""
    text: str = None
    subject: tuple = None
    satisfied_by: list = field(default_factory=list)
    verified_by: list = field(default_factory=list)
    is_definition: bool = False
    element: object = None

    @property
    def status(self) -> str:
        """Coverage status: covered / partial / uncovered.

        - **covered** — satisfied *and* verified
        - **partial** — satisfied or verified, but not both
        - **uncovered** — neither
        """
        sat = bool(self.satisfied_by)
        ver = bool(self.verified_by)
        if sat and ver:
            return "covered"
        if sat or ver:
            return "partial"
        return "uncovered"


@dataclass
class TraceabilityReport:
    """Requirement traceability report for a whole model."""

    requirements: list = field(default_factory=list)

    # ------------------------------------------------------------------
    # queries
    # ------------------------------------------------------------------

    def by_name(self, name: str):
        """Return the trace for *name*, or None."""
        for trace in self.requirements:
            if trace.name == name:
                return trace
        return None

    def coverage(self) -> dict:
        """Coverage summary counts.

        Returns a dict with ``total``, ``covered``, ``partial``,
        ``uncovered`` and ``coverage_ratio`` (0.0–1.0, covered/total).
        """
        total = len(self.requirements)
        counts = {"covered": 0, "partial": 0, "uncovered": 0}
        for trace in self.requirements:
            counts[trace.status] += 1
        return {
            "total": total,
            **counts,
            "coverage_ratio": (counts["covered"] / total) if total else 0.0,
        }

    def uncovered(self) -> list:
        """Requirements with no satisfy *and* no verify relationships."""
        return [t for t in self.requirements if t.status == "uncovered"]

    def unsatisfied(self) -> list:
        """Requirements not satisfied by any subject."""
        return [t for t in self.requirements if not t.satisfied_by]

    def unverified(self) -> list:
        """Requirements not verified by any verification case."""
        return [t for t in self.requirements if not t.verified_by]

    # ------------------------------------------------------------------
    # output
    # ------------------------------------------------------------------

    def to_json(self) -> dict:
        """Machine-readable report (for ``sysmlpy trace --format json``)."""
        return {
            "summary": self.coverage(),
            "requirements": [
                {
                    "name": t.name,
                    "qualified_name": t.qualified_name,
                    "text": t.text,
                    "subject": list(t.subject) if t.subject else None,
                    "satisfied_by": list(t.satisfied_by),
                    "verified_by": list(t.verified_by),
                    "status": t.status,
                    "is_definition": t.is_definition,
                }
                for t in self.requirements
            ],
        }

    def to_markdown(self) -> str:
        """Requirements × coverage table (GitHub-flavored Markdown)."""
        lines = [
            "| Requirement | Status | Satisfied by | Verified by | Subject |",
            "|-------------|--------|--------------|-------------|---------|",
        ]
        for t in self.requirements:
            sat = ", ".join(t.satisfied_by) if t.satisfied_by else "—"
            ver = ", ".join(t.verified_by) if t.verified_by else "—"
            subj = t.subject[0] if t.subject else "—"
            name = t.qualified_name or t.name
            lines.append(f"| {name} | {t.status} | {sat} | {ver} | {subj} |")
        cov = self.coverage()
        lines.append("")
        lines.append(
            f"**Coverage:** {cov['covered']}/{cov['total']} covered, "
            f"{cov['partial']} partial, {cov['uncovered']} uncovered "
            f"({cov['coverage_ratio']:.0%})"
        )
        from sysmlpy.mdtables import pretty_markdown_tables

        return pretty_markdown_tables("\n".join(lines))

    def to_text(self) -> str:
        """Plain-text report (default ``sysmlpy trace`` output)."""
        lines = []
        cov = self.coverage()
        lines.append(
            f"Requirement traceability: {cov['total']} requirements, "
            f"{cov['covered']} covered, {cov['partial']} partial, "
            f"{cov['uncovered']} uncovered"
        )
        if not self.requirements:
            lines.append("  (no requirements found)")
        for t in self.requirements:
            lines.append(f"- {t.qualified_name or t.name} [{t.status}]")
            if t.text:
                text = t.text if len(t.text) <= 72 else t.text[:69] + "..."
                lines.append(f"    text: {text}")
            if t.subject:
                name, typed = t.subject
                shown = f"{name}" + (f" : {typed}" if typed and typed != name else "")
                lines.append(f"    subject: {shown}")
            lines.append(
                f"    satisfied by: "
                f"{', '.join(t.satisfied_by) if t.satisfied_by else '(none)'}"
            )
            lines.append(
                f"    verified by: "
                f"{', '.join(t.verified_by) if t.verified_by else '(none)'}"
            )
        return "\n".join(lines)


# ---------------------------------------------------------------------------
# extraction
# ---------------------------------------------------------------------------


def _qualified_name(obj) -> str:
    """Build ``Package::...::name`` from the object's parent chain."""
    segments = []
    node = obj
    while node is not None:
        name = getattr(node, "name", None)
        cls = node.__class__.__name__
        if cls == "Model":
            break
        if name:
            segments.append(name)
        node = getattr(node, "parent", None)
    return "::".join(reversed(segments))


def _is_connection_end(obj) -> bool:
    """True when a requirement usage is an ``end`` of a connection.

    ``connection def Pair { end requirement origin : R; }`` declares its
    ends as requirement-typed features.  The ``end`` keyword sits on the
    ``RefPrefix`` three wrappers below the usage grammar
    (``OccurrenceUsagePrefix`` → ``BasicUsagePrefix`` → ``RefPrefix``),
    where ``isEnd`` holds the string ``end`` rather than ``True``.  Such
    an end names a connection role; it is not a traceable requirement
    instance (issue #211).
    """
    grammar = getattr(obj, "grammar", None)
    if grammar is None or type(grammar).__name__ != "RequirementUsage":
        return False
    node = grammar
    for _ in range(3):
        node = getattr(node, "prefix", None)
        if node is None:
            return False
    return bool(getattr(node, "isEnd", None))


def _find_named_dicts_local(node, name: str) -> list:
    """Locate every dict with ``dict["name"] == name`` in a tree.

    Local copy of the semantic-module helper (semantic imports this
    module, so a shared util would be circular).
    """
    out: list = []

    def walk(n):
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


def _nested_satisfy_ref(satisfy_dict: dict):
    """``(target, by_part)`` of a SatisfyRequirementUsage dict.

    ``ors.referencedFeature.names`` carries the target requirement;
    ``ssm`` (SatisfactionSubjectMember) nests
    FeatureChainMember.memberElement (QualifiedName) whose last
    segment is the satisfying feature.
    """
    ors = satisfy_dict.get("ors")
    if not isinstance(ors, dict):
        return None
    rf = ors.get("referencedFeature") or {}
    names = rf.get("names") if isinstance(rf, dict) else None
    if not names:
        return None
    target = "::".join(str(n) for n in names)

    ssm = satisfy_dict.get("ssm")
    by_ref = None
    if isinstance(ssm, dict):
        for m in _find_named_dicts_local(ssm, "FeatureChainMember"):
            me = m.get("memberElement") or {}
            mnames = me.get("names")
            if isinstance(mnames, list) and mnames:
                by_ref = "::".join(str(n) for n in mnames)
                break
    return target, by_ref


def _last_segment(ref: str) -> str:
    """Last segment of a dotted/qualified reference (``Pkg::r1`` → ``r1``)."""
    for sep in ("::", "."):
        if sep in ref:
            ref = ref.rsplit(sep, 1)[-1]
    return ref


def _split_ref(ref: str) -> list:
    """Reference segments, tolerant of ``A::r`` / ``A.r`` spellings."""
    parts = []
    for segment in ref.replace(".", "::").split("::"):
        segment = segment.strip()
        if segment:
            parts.append(segment)
    return parts


def _resolve_in_scope(ref: str, element):
    """The model element *ref* resolves to from *element*'s lexical scope.

    The first segment is looked up in the innermost enclosing namespace
    first, then the walk climbs the tree; the remaining segments descend
    inside the match.  This mirrors how the analyzer resolves member
    references, so ``satisfy A::r`` written inside ``requirement B::r``
    resolves to ``A::r`` and not to the enclosing ``B::r`` (issue #222).
    """
    parts = _split_ref(ref)
    if not parts:
        return None
    node = element
    while node is not None:
        resolved = node
        for part in parts:
            resolved = next(
                (
                    child
                    for child in getattr(resolved, "children", None) or []
                    if getattr(child, "name", None) == part
                ),
                None,
            )
            if resolved is None:
                break
        if resolved is not None:
            return resolved
        node = getattr(node, "parent", None)
    return None


def _is_requirement_kind(obj) -> bool:
    """True when *obj* is a requirement definition or usage element."""
    if obj is None or type(obj).__name__ != "Requirement":
        return False
    grammar = getattr(obj, "grammar", None)
    if grammar is None:
        return False
    return type(grammar).__name__ in ("RequirementDefinition", "RequirementUsage")


def _satisfies_in_body(grammar_def: dict) -> list:
    """SatisfyRequirementUsage dicts owned by a requirement body.

    Walks the requirement-body items only: nested requirement members
    are skipped because each declares its own body that the model walk
    reaches separately — without the skip, a satisfy inside
    ``requirement B::r::child`` would be scanned again at the wrong
    enclosing scope while processing ``B::r`` (issues #222/#223).
    """
    out: list = []
    body = grammar_def.get("body") if isinstance(grammar_def, dict) else None
    items = body.get("item") if isinstance(body, dict) else None
    if not isinstance(items, list):
        return out

    def walk(node, in_requirement: bool = False):
        if isinstance(node, dict):
            cls = node.get("name")
            if cls in ("RequirementDefinition", "RequirementUsage"):
                if in_requirement:
                    return
                in_requirement = True
            elif cls == "SatisfyRequirementUsage":
                out.append(node)
            for value in node.values():
                walk(value, in_requirement)
        elif isinstance(node, list):
            for item in node:
                walk(item, in_requirement)

    walk(grammar_def)
    return out


def _walk(obj):
    """Yield every object in the model tree (depth-first)."""
    yield obj
    for child in getattr(obj, "children", None) or []:
        yield from _walk(child)


def _unique_qualified_names(model) -> dict:
    """Map simple name -> qualified name for unambiguous names only.

    ``satisfied_by`` used to carry the reference exactly as written (usually a
    short name), so two elements with the same short name in different packages
    collided in a downstream identity map while ``qualified_name`` was
    qualified.  A name that resolves to exactly one qualified name is recorded
    here; ambiguous names are left out and stay as written.
    """
    seen: dict = {}
    for obj in _walk(model):
        name = getattr(obj, "name", None)
        if not name:
            continue
        qn = _qualified_name(obj)
        if qn:
            seen.setdefault(name, set()).add(qn)
    return {name: next(iter(qns)) for name, qns in seen.items() if len(qns) == 1}


def _lookup_trace(ref: str, traces_by_name: dict, declared_qnames: set):
    """Resolve a satisfy/verify reference to its owning requirement trace.

    A qualified reference (``A::r``) whose full qualification matches a
    declared requirement selects that one first; otherwise fall back to the
    last segment, then to the full reference string (#149).
    """
    trace = None
    if "::" in ref and ref in declared_qnames:
        trace = traces_by_name.get(ref)
    if trace is None:
        trace = traces_by_name.get(_last_segment(ref))
    if trace is None:
        trace = traces_by_name.get(ref)
    return trace


def _extract_satisfy_edges(
    obj, traces_by_name, report_reqs, qnames=None, declared_qnames=None
):
    """Attach satisfy edges (grammar SatisfyRequirementUsage) to traces."""
    grammar = getattr(obj, "grammar", None)
    if grammar is None or grammar.__class__.__name__ != "SatisfyRequirementUsage":
        return
    ors = getattr(grammar, "ors", None)
    ssm = getattr(grammar, "ssm", None)
    req_ref = ors.dump().strip().rstrip(";").strip() if ors is not None else None
    subject = ssm.dump().strip().rstrip(";").strip() if ssm is not None else None
    if not req_ref:
        return
    # Issue #222/#224: resolve the target in scope first — the same
    # lookup rules the analyzer's checks use — instead of by last
    # segment, so ``satisfy A::r`` written inside ``requirement B::r``
    # selects A::r.  A reference that resolves to a non-requirement
    # records no edge at all: the legacy path materialised a phantom
    # RequirementTrace that made a part read ``partial`` (analyze()
    # reports TRACE_TARGET_NOT_REQUIREMENT).  A reference that resolves
    # nowhere keeps the legacy lookup/phantom path below — the target
    # may live outside this model; analyze() reports unresolved refs.
    resolved = _resolve_in_scope(req_ref, obj)
    if resolved is not None and not _is_requirement_kind(resolved):
        return
    trace = (
        traces_by_name.get(_qualified_name(resolved)) if resolved is not None else None
    )
    if trace is None:
        # The requirement lives outside this model (or is forward-declared);
        # still record the edge so the report is complete.
        trace = _lookup_trace(req_ref, traces_by_name, declared_qnames or set())
    if trace is None:
        target_name = _last_segment(req_ref)
        trace = RequirementTrace(name=target_name, qualified_name=req_ref)
        traces_by_name[target_name] = trace
        report_reqs.append(trace)
    if subject:
        # Prefer the qualified name when the reference is unambiguous, so
        # `satisfied_by` and `qualified_name` speak the same language.
        if qnames and "." not in subject and "::" not in subject:
            subject = qnames.get(subject, subject)
        if subject not in trace.satisfied_by:
            trace.satisfied_by.append(subject)


def extract_traceability(model) -> TraceabilityReport:
    """Build a :class:`TraceabilityReport` from a loaded model.

    Parameters
    ----------
    model : Model
        A loaded model (``sysmlpy.loads(...)`` / ``load_files(...)``).

    Returns
    -------
    TraceabilityReport
    """
    traces = []
    traces_by_name: dict[str, object] = {}
    # All declared (qualified) requirement names, for disambiguation: when a
    # reference is itself qualified (`A::r`), it must select the requirement
    # with exactly that qualification, never the first one sharing the
    # short name (#149).
    declared_qnames = {
        _qualified_name(obj)
        for obj in _walk(model)
        if obj.__class__.__name__ == "Requirement"
        and (getattr(obj, "grammar", None) is not None)
        and type(obj.grammar).__name__ in ("RequirementDefinition", "RequirementUsage")
    }

    # Issue #158: anonymous requirements (e.g. ``connection def`` ends)
    # have no name, so ``_qualified_name`` reduces them all to the same
    # owner path.  Tag each one with its ordinal position among the
    # unnamed requirements under that owner so traces, messages and
    # references stay attributable to the right declaration.
    anon_ordinals: dict[str, int] = {}
    # Nested satisfy edges collected in pass 1 (issue #222) and resolved
    # in-scope once every trace exists.
    nested_edges: list = []

    # Pass 1: collect requirements (Requirement objects whose grammar is a
    # RequirementDefinition / RequirementUsage — satisfy/verify wrappers are
    # also Requirement-typed but carry different grammar classes).
    for obj in _walk(model):
        if obj.__class__.__name__ != "Requirement":
            continue
        grammar = getattr(obj, "grammar", None)
        gclass = grammar.__class__.__name__ if grammar is not None else ""
        if gclass not in ("RequirementDefinition", "RequirementUsage"):
            continue
        # A connection end is a role name, not a traceable requirement
        # instance — it can never be satisfied or verified (issue #211).
        if _is_connection_end(obj):
            continue
        qualified = _qualified_name(obj)
        name = obj.name
        if name is None:
            ordinal = anon_ordinals.get(qualified, 0) + 1
            anon_ordinals[qualified] = ordinal
            qualified = (
                f"{qualified}(anonymous-{ordinal})"
                if qualified
                else f"anonymous-{ordinal}"
            )
        trace = RequirementTrace(
            name=name,
            qualified_name=qualified,
            text=getattr(obj, "doc", None),
            subject=getattr(obj, "subject", None),
            verified_by=list(getattr(obj, "verified_by", None) or []),
            is_definition=(gclass == "RequirementDefinition"),
            element=obj,
        )
        traces.append(trace)
        # Issue #222: nested satisfy members (``requirement top { satisfy
        # top by v; }``) parse as SatisfyRequirementUsage dicts inside
        # the requirement's grammar — the visitor handles nested *verify*
        # members but not satisfy, so they are invisible to pass 2 and
        # the requirement would read as uncovered.  The legacy
        # last-segment match attributed ``satisfy A::r`` written inside
        # ``requirement B::r`` to the enclosing ``B::r`` and dropped the
        # in-body child's link, so the edges are collected here and
        # resolved in-scope below.  Only the requirement's own body is
        # scanned — nested requirement bodies are visited separately.
        if grammar is not None:
            try:
                grammar_def = grammar.get_definition()
            except Exception:
                grammar_def = None
            if isinstance(grammar_def, dict):
                for sat in _satisfies_in_body(grammar_def):
                    ref = _nested_satisfy_ref(sat)
                    if ref is not None:
                        nested_edges.append((obj, *ref))
        # Index by both the bare name and every suffix of the qualified
        # name so `Pkg::req` / `req` / `Sub::req` references all resolve.
        traces_by_name.setdefault(name, trace)
        if qualified:
            traces_by_name.setdefault(qualified, trace)
            parts = qualified.split("::")
            for i in range(1, len(parts)):
                traces_by_name.setdefault("::".join(parts[i:]), trace)

    # Issue #222: attribute each nested satisfy edge to the requirement
    # the target resolves to in the writing scope.  A reference that
    # resolves to a non-requirement (or nowhere) records no edge —
    # analyze() reports the diagnostic (issues #223/#224).
    for owner, target, by_part in nested_edges:
        if not by_part:
            continue
        resolved = _resolve_in_scope(target, owner)
        if not _is_requirement_kind(resolved):
            continue
        target_trace = traces_by_name.get(_qualified_name(resolved))
        if target_trace is None or by_part in target_trace.satisfied_by:
            continue
        target_trace.satisfied_by.append(by_part)

    # Pass 2: satisfy relationships (SatisfyRequirementUsage grammar
    # wrappers live inside parts/definitions).
    qnames = _unique_qualified_names(model)
    for obj in _walk(model):
        _extract_satisfy_edges(obj, traces_by_name, traces, qnames, declared_qnames)

    # Pass 3: verification edges — `verification def V { objective {
    # verify R; } }` verifies the referenced requirement, so R reads
    # verified_by=['P::V'] (issue #23; previously always empty, #27).
    for obj in _walk(model):
        if obj.__class__.__name__ != "VerificationCase":
            continue
        case_qn = _qualified_name(obj)
        for ref in getattr(obj, "verified_requirements", None) or []:
            target_name = _last_segment(ref)
            trace = _lookup_trace(ref, traces_by_name, declared_qnames)
            if trace is None:
                # Issue #151: never invent a requirement trace for a
                # verify target that is not a declared requirement (a part,
                # or an unresolved name) — the analyzer reports those as
                # INVALID_VERIFY_TARGET / UNRESOLVED_VERIFY_TARGET.
                continue
            if case_qn and case_qn not in trace.verified_by:
                trace.verified_by.append(case_qn)

    return TraceabilityReport(requirements=traces)


# ---------------------------------------------------------------------------
# matrix view
# ---------------------------------------------------------------------------


def as_traceability_matrix_view(
    model,
    focus=None,
    elements=None,
    style="bw",
    direction="TB",
    custom_style=None,
    output_format="markdown",
    show_text=False,
):
    """Requirements × traceability-coverage matrix.

    Parameters mirror the other view functions: ``focus`` narrows the
    requirement set (a name or list of names), ``elements`` keeps only
    requirements satisfied by one of the given subjects, ``output_format``
    is one of ``"markdown"`` (default), ``"plantuml"`` or ``"html"``, and
    ``show_text`` includes the requirement documentation column.

    Returns the rendered table as a string.
    """
    report = extract_traceability(model)
    reqs = report.requirements
    if focus is not None:
        focus_names = [focus] if isinstance(focus, str) else list(focus)
        reqs = [
            t for t in reqs if t.name in focus_names or t.qualified_name in focus_names
        ]
    if elements:
        element_names = {
            e if isinstance(e, str) else getattr(e, "name", str(e)) for e in elements
        }

        def _matches(subject: str) -> bool:
            # `satisfied_by` carries qualified names; callers still filter by
            # the short name they see in the model.
            return subject in element_names or _last_segment(subject) in element_names

        reqs = [t for t in reqs if any(_matches(s) for s in t.satisfied_by)]

    def _sat(t):
        return ", ".join(t.satisfied_by) or "—"

    def _ver(t):
        return ", ".join(t.verified_by) or "—"

    if output_format == "markdown":
        header = "| Requirement | Status | Satisfied by | Verified by |"
        if show_text:
            header = "| Requirement | Status | Satisfied by | Verified by | Text |"
        sep = "|" + "---|" * (5 if show_text else 4)
        lines = [header, sep]
        for t in reqs:
            name = t.qualified_name or t.name
            cells = [name, t.status, _sat(t), _ver(t)]
            if show_text:
                text = (t.text or "—").replace("|", "\\|")
                cells.append(text)
            lines.append("| " + " | ".join(cells) + " |")
        from sysmlpy.mdtables import pretty_markdown_tables

        return pretty_markdown_tables("\n".join(lines))

    if output_format == "html":
        rows = []
        for t in reqs:
            text = (t.text or "&mdash;") if show_text else None
            name = t.qualified_name or t.name
            row = (
                f"<tr><td>{name}</td><td>{t.status}</td>"
                f"<td>{_sat(t)}</td><td>{_ver(t)}</td>"
            )
            if show_text:
                row += f"<td>{text}</td>"
            rows.append(row + "</tr>")
        head = (
            "<tr><th>Requirement</th><th>Status</th>"
            "<th>Satisfied by</th><th>Verified by</th>"
        )
        if show_text:
            head += "<th>Text</th>"
        return (
            '<table border="1">\n' + head + "</tr>\n" + "\n".join(rows) + "\n</table>"
        )

    if output_format == "plantuml":
        lines = ["@startuml", "left to right direction"]
        if style == "color":
            colors = {
                "covered": "#dfffdf",
                "partial": "#fff7df",
                "uncovered": "#ffdfdf",
            }
        else:
            colors = {}
        for t in reqs:
            name = (t.qualified_name or t.name).replace("::", ".")
            rid = f"req_{abs(hash(name)) % 10**8}"
            color = colors.get(t.status, "")
            label = name + (f"\\n{t.text}" if show_text and t.text else "")
            suffix = f" {color}" if color else ""
            lines.append(f'object "{label}" as {rid}{suffix}')
            for s in t.satisfied_by:
                sid = f"sat_{abs(hash(s)) % 10**8}"
                if f'object "{s}" as {sid}' not in lines:
                    lines.append(f'object "{s}" as {sid}')
                lines.append(f"{sid} ..> {rid} : satisfy")
            for v in t.verified_by:
                vid = f"ver_{abs(hash(v)) % 10**8}"
                if f'object "{v}" as {vid}' not in lines:
                    lines.append(f'object "{v}" as {vid}')
                lines.append(f"{vid} ..> {rid} : verify")
        lines.append("@enduml")
        return "\n".join(lines)

    raise ValueError(
        f"Unsupported output_format: {output_format!r} "
        "(expected 'markdown', 'html' or 'plantuml')"
    )
