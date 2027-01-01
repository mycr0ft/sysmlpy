#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Expression evaluator binding pint attribute values (v0.64.0 — Goal 4).

Turns ``analyze()`` from "is this well-formed" into "does this model
evaluate": attribute defaults, ``calc`` result expressions and
``constraint`` bodies are evaluated with names resolved against the
model's own attribute values (pint ``Quantity``-aware), enabling
what-if evaluation and trade studies from Python.

Architecture: the evaluator works on the *raw parser dictionary* of the
model, which is complete and faithful (the public-API object tree drops
some body content, e.g. ``calc def`` bodies inside ``part def``).  Since
v0.114.0 that dictionary is rebuilt from the parse tree the model already
holds (``model.grammar.get_definition()``); ``load_grammar(model.dump())``
remains the fallback for programmatic models and for models whose public
tree was mutated after parsing (issue #250).  A collector pass builds a
namespace tree
(package → part → … → attribute values); an evaluator pass evaluates
expressions lazily with memoization and cycle detection.

Supported expression subset (SysML v2 textual):

- literals: integers, reals, strings, ``true``/``false``, ``null``, ``*``
  (infinity)
- units: ``1200 [kg]`` (value × pint unit)
- arithmetic: ``+ - * / % **`` (pint dimensionality enforced on
  Quantities)
- comparison: ``== != < <= > >=``
- boolean logic: ``and or not`` (short-circuit)
- references: feature names resolved through the ownership chain;
  dotted feature chains (``wheels.mass``) with type fallback
  (``part w : W`` resolves through ``W``'s values)
- instance materialization (gap 4): every typed usage becomes an
  instance node in the collected namespace graph, so chains such as
  ``vehicle::a.m0`` or ``vehicle.a.m0`` resolve through the definition
  graph.  Instance nodes inherit their features from their declared
  type (searching supertypes declared with ``:>``), own values win over
  inherited defaults, ``feature :>> x = <expr>`` redefines the inherited
  default, and ``part a : T = s1`` re-binds the instance to ``s1``.
  Values of a nested instance are evaluated in that instance's scope.
  A feature whose multiplicity admits exactly one value selects the
  single instance; any other finite upper bound is an error, as is a
  zero upper bound or an inherited feature that two supertypes both
  define.
- conditionals: ``if <cond> ? <then> else <else>`` (the vendored
  grammar's conditional spelling); condition must be boolean
- calc invocation: user-defined ``calc def`` bodies collected by the
  collector are invocable as ``name(arg, ...)``; positional ``in``
  parameters bind argument values, declared defaults fill gaps, and
  recursion is supported up to a fixed depth

Not supported (raise :class:`UnsupportedExpressionError` with a clear
message): the ``cond ? a : b`` conditional spelling (not accepted by
the vendored grammar at parse time), sequences/collections, metadata
access, casts, string concatenation, named invocation arguments,
``out`` parameter binding.

Public surface:

- :func:`collect_values` — evaluate every attribute default in the model
- :func:`evaluate_expression` — evaluate a standalone expression against
  a model scope (optional ``bindings`` overrides for what-if runs)
- :func:`evaluate_calculation` — evaluate a named ``calc def`` result
- :func:`check_constraints` — evaluate every constraint body
- :class:`ConstraintReport` / :class:`ConstraintResult` — results

CLI: ``sysmlpy eval FILE [--expr EXPR] [--set NAME=VALUE ...]
[--constraints]`` (see ``cmd_eval`` in ``__main__.py``).
"""

from __future__ import annotations

import ast
import math
import re
from dataclasses import dataclass, field

from sysmlpy import _revision
from sysmlpy.usage import ureg

# Issue #290: inherited library features (``Items::Item::subparts``) are
# resolved through the walk ``analyze()`` already uses, so the evaluator
# does not grow a second supertype walk of its own.
from sysmlpy.semantic import (
    implied_library_base,
    inherited_library_features,
    library_feature_type,
    library_supertype_closure,
)

# Issues #287/#295: occurrence start/end times and clock readings live in
# a Timeline the caller binds per run; the evaluator only reads it.
from sysmlpy.temporal import (
    MissingTemporalContext,
    TemporalError,
    Timeline,
    _qualified_name as _temporal_name,
)

__all__ = [
    "EvaluationError",
    "UnknownNameError",
    "UnsupportedExpressionError",
    "MissingTemporalContext",
    "TemporalError",
    "Timeline",
    "collect_values",
    "evaluate_expression",
    "evaluate_calculation",
    "check_constraints",
    "ConstraintResult",
    "ConstraintReport",
]


class EvaluationError(Exception):
    """An expression could not be evaluated."""


class UnknownNameError(EvaluationError):
    """A feature reference could not be resolved in scope."""


class UnsupportedExpressionError(EvaluationError):
    """An expression uses a construct outside the supported subset."""


# ---------------------------------------------------------------------------
# built-in functions (pint-aware)
# ---------------------------------------------------------------------------


def _sqrt(x):
    if isinstance(x, ureg.Quantity):
        return x**0.5
    return math.sqrt(x)


def _exp(x):
    if isinstance(x, ureg.Quantity):
        return math.exp(x.magnitude) * ureg.dimensionless
    return math.exp(x)


def _ln(x):
    if isinstance(x, ureg.Quantity):
        return math.log(x.magnitude) * ureg.dimensionless
    return math.log(x)


def _log(x, base=None):
    if isinstance(x, ureg.Quantity):
        x = x.magnitude
    if base is None:
        return math.log10(x) * ureg.dimensionless
    if isinstance(base, ureg.Quantity):
        base = base.magnitude
    return math.log(x, base) * ureg.dimensionless


def _floor(x):
    if isinstance(x, ureg.Quantity):
        return math.floor(x.magnitude) * x.units
    return math.floor(x)


def _ceil(x):
    if isinstance(x, ureg.Quantity):
        return math.ceil(x.magnitude) * x.units
    return math.ceil(x)


_FUNCTIONS = {
    "sqrt": _sqrt,
    "exp": _exp,
    "ln": _ln,
    "log": _log,
    "log2": lambda x: _log(x, 2.0),
    "log10": lambda x: _log(x, 10.0),
    "abs": abs,
    "min": min,
    "max": max,
    "floor": _floor,
    "ceil": _ceil,
    "round": round,
    "pow": pow,
}


# Kernel-library functions the constraint evaluator recognizes but cannot
# execute (issue #256).  Every name is declared in the bundled
# ``src/sysmlpy/library/kernel/OccurrenceFunctions.kerml``; the tuple is
# ``(declared parameter count, note)``.  A qualified spelling
# (``OccurrenceFunctions::isDuring``) and a bare imported one must reach
# the same verdict (#255 discipline), so both route through this table
# instead of the generic unknown-function error.
_KERNEL_LIBRARY_FUNCTIONS = {
    "OccurrenceFunctions": {
        "isDuring": (
            1,
            "'isDuring' tests whether this performance happens during the "
            "input occurrence, but constraint evaluation carries no "
            "occurrence start/end times to test containment with",
        ),
        "create": (
            1,
            "'create' starts an occurrence during this performance, which "
            "mutates occurrence structure outside the evaluable subset",
        ),
        "destroy": (
            1,
            "'destroy' ends an occurrence during this performance, which "
            "mutates occurrence structure outside the evaluable subset",
        ),
        "addNew": (
            2,
            "'addNew' inserts a new occurrence into a group, which mutates "
            "occurrence structure outside the evaluable subset",
        ),
        "addNewAt": (
            3,
            "'addNewAt' inserts a new occurrence into an ordered group, "
            "which mutates occurrence structure outside the evaluable subset",
        ),
        "removeOld": (
            2,
            "'removeOld' removes and destroys an occurrence, which mutates "
            "occurrence structure outside the evaluable subset",
        ),
        "removeOldAt": (
            2,
            "'removeOldAt' removes and destroys an indexed occurrence, "
            "which mutates occurrence structure outside the evaluable subset",
        ),
    },
}


def _kernel_library_function(name):
    """Issue #256: ``(package, bare, arity, note)`` for a kernel function.

    A qualified spelling must name the defining package exactly (mirroring
    the #255 rule for calc defs).  A bare spelling matches any package: the
    caller has already ruled out a visible model calc, so the name can only
    be the library function or an undefined name — and saying which library
    function it is beats "Unknown function" either way.
    """
    if not isinstance(name, str):
        return None
    package, sep, bare = name.rpartition("::")
    if sep:
        members = _KERNEL_LIBRARY_FUNCTIONS.get(package)
        if members is None or bare not in members:
            return None
        arity, note = members[bare]
        return package, bare, arity, note
    for pkg, members in _KERNEL_LIBRARY_FUNCTIONS.items():
        if name in members:
            arity, note = members[name]
            return pkg, name, arity, note
    return None


# ---------------------------------------------------------------------------
# temporal library functions (issues #287, #295)
# ---------------------------------------------------------------------------

#: Kernel functions whose answer comes from occurrence start/end times
#: rather than from the model text.  ``Clocks::TimeOf`` reads an
#: occurrence's start snapshot and ``Clocks::DurationOf`` the difference
#: between its end and start snapshots; the domain library re-declares
#: both in ``Time`` (``Time::TimeOf :> Clocks::TimeOf``), and issue #287
#: asks for that spelling too.  ``OccurrenceFunctions::isDuring`` takes
#: the container as its only input, the subject being the performance
#: that owns the call (``this``).  A model calc of the same name still
#: wins — these are only reached when no visible calc def matches (the
#: #255/#256 rule the kernel table follows).
_TEMPORAL_FUNCTIONS = {
    "Clocks": {
        "TimeOf": (1, "time_of"),
        "DurationOf": (1, "duration_of"),
        "isDuring": (1, "is_during"),
    },
    "Time": {
        "TimeOf": (1, "time_of"),
        "DurationOf": (1, "duration_of"),
    },
    "OccurrenceFunctions": {
        "isDuring": (1, "is_during"),
    },
}

#: Argument counts sysmlpy accepts beyond the declared arity, with the
#: wording that explains the extension.  #295 asks for the two-operand
#: ``isDuring(a, b)``; a clock may follow the occurrence in ``TimeOf`` and
#: ``DurationOf``.  The declaration still decides what is *invalid* — these
#: only widen the accepted range, and the #256 diagnostic quotes the
#: declared arity whenever a call falls outside it.
_TEMPORAL_EXTENSIONS = {
    "isDuring": ((1, 2), "a second operand naming the container"),
    "TimeOf": ((1, 2), "a clock as a second argument"),
    "DurationOf": ((1, 2), "a clock as a second argument"),
}


#: The package that declares each name for the purposes of a bare (unqualified,
#: unimported) call.  ``isDuring`` is declared by ``OccurrenceFunctions`` and
#: redefined by ``Clocks``; the diagnostic names the base declaration, which is
#: what #256 asks a reader to see.  ``TimeOf``/``DurationOf`` are declared by
#: ``Clocks``, with ``Time`` redefinitional aliases (``Time.sysml:53``).
_TEMPORAL_BASE = {
    "isDuring": "OccurrenceFunctions",
    "TimeOf": "Clocks",
    "DurationOf": "Clocks",
}


def _temporal_function(name):
    """``(package, bare, handler, arity)`` for a temporal kernel function."""
    if not isinstance(name, str):
        return None
    package, sep, bare = name.rpartition("::")
    if sep:
        members = _TEMPORAL_FUNCTIONS.get(package)
        if members is None or bare not in members:
            return None
        arity, handler = members[bare]
        return package, bare, handler, arity
    for pkg in (_TEMPORAL_BASE.get(name), *_TEMPORAL_FUNCTIONS):
        members = _TEMPORAL_FUNCTIONS.get(pkg)
        if members and name in members:
            arity, handler = members[name]
            return pkg, name, handler, arity
    return None


# ---------------------------------------------------------------------------
# namespace tree
# ---------------------------------------------------------------------------


class _Namespace:
    """A scope node in the collected namespace tree."""

    def __init__(self, name, qname=()):
        self.name = name
        self.qname = qname
        self.parent = None
        self.type_name = None
        # Full name path of the declared type (``("A", "R")`` for
        # ``requirement a : A::R``).  ``type_name`` keeps only the last
        # segment for evaluator lookups; the requirement-condition
        # inheritance pass needs the path to tell same-named definitions
        # in different packages apart (issue #328).
        self.type_path = ()
        self.values = {}  # attr/calc name -> ("expr", dict) / ("calc", dict)
        self.value_types = {}  # attr/calc name -> bare declared type name
        self.children = {}  # sub-namespace name -> _Namespace
        # Instance materialization (gap 4): usage nodes carry the
        # multiplicity declared on the usage, the supertypes named with
        # ``:>``, and any ``= <feature reference>`` instance binding.
        self.multiplicity = None  # (lower, upper) / upper None = unbounded
        self.supertypes = ()  # tuples of name segments
        self.instance_refs = {}  # feature name -> name-path tuple
        # True when the node stands for an occurrence introduced by a
        # usage (``part p { ... }``): such a node is what ``this`` refers
        # to inside a constraint it owns (issue #208).  Definitions hold
        # occurrences of themselves; packages and anonymous wrappers are
        # namespaces only and never provide a ``this`` context.
        self.usage = False
        self.definition = False
        # Element kind of the declaration that produced the node
        # (``PartUsage``, ``PartDefinition``, ...), or None for plain
        # namespaces.  Issue #290: the kind decides which library base
        # the element implicitly specializes.
        self.kind = None
        # Name path of the occurrence this node re-binds (``ref action x
        # = y``), or None.  Two names that reach the same occurrence
        # instance are the same occurrence (issue #209).
        self.alias = None
        # Name path of the inherited feature this one redefines
        # (``part drive : Motor :>> motor``), or ``()``.  A redefinition
        # takes the place of the member it renames, so composite
        # collections must count the pair once (issue #320).
        self.redefines = ()
        # Issue #280/#289: imports declared in this namespace, each a
        # ``(kind, names, recursive)`` triple — ``kind`` is
        # ``"membership"`` (``import A::f``) or ``"namespace"``
        # (``import A::*``).  The evaluator's calc lookup consults these
        # so an imported calc is as visible as a local one.
        self.imports = []


_IN_PROGRESS = object()
# sentinel: a name is not bound locally (no value yet in this body)
_NO_BINDING = object()


# ---------------------------------------------------------------------------
# collection pass
# ---------------------------------------------------------------------------

_CONSTRAINT_TYPES = ("AssertConstraintUsage", "ConstraintUsage")
_CALC_TYPES = ("CalculationDefinition", "CalculationUsage", "FunctionDefinition")


def _defines_type(name):
    """True when *name* is the wrapper element of a definition (#285).

    ``part def`` wraps its declaration in ``PartDefinition`` over an
    inner ``Definition``, but ``action def`` arrives as a single
    ``ActionDefinition`` carrying the declaration and body itself, and
    the remaining kind wrappers (``ItemDefinition``, ``StateDefinition``,
    ...) follow that same one-node shape — so the suffix, not a fixed
    list of names, identifies a definition.  A definition is the type a
    usage's declared name resolves through, so missing one leaves the
    type's members unreadable.
    """
    return name == "Package" or (isinstance(name, str) and name.endswith("Definition"))


# Issue #290: derived composite collections every item and part
# occurrence inherits from the standard library, with the kinds of
# composite sub-usage each one collects.  ``Items::Item::subparts``
# holds the composite parts, ``subitems`` the composite items and
# parts (a part is an item).
_LIBRARY_COLLECTIONS = {
    "subparts": frozenset({"PartUsage"}),
    "subitems": frozenset({"PartUsage", "ItemUsage"}),
    # Issue #326: ``Actions::Action::subactions`` is the action
    # counterpart of ``subparts`` — the composite action usages an
    # action owns directly, inherited by every action usage.
    "subactions": frozenset({"ActionUsage"}),
}

# Issue #326: the semantic layer's inherited-feature table lists
# ``Actions::Action``'s features but not the derived ``subactions``
# collection, so an action occurrence is also admitted by its own kind
# (or its definition's kind) instead of the library-lineage test alone.
_COLLECTION_OWNER_KINDS = {
    "subactions": frozenset({"ActionUsage", "ActionDefinition", "Action"}),
}


def _declared_name(decl):
    """Extract declaredName from a declaration-shaped dict (best effort).

    Digs through up to three declaration wrappers — e.g. a
    ConstraintUsage's ``CalculationUsageDeclaration → UsageDeclaration →
    FeatureDeclaration → Identification`` chain.
    """
    depth = 0
    while isinstance(decl, dict) and depth < 4:
        ident = decl.get("identification")
        if isinstance(ident, dict) and ident.get("declaredName") is not None:
            return ident.get("declaredName")
        decl = decl.get("declaration")
        depth += 1
    return None


def _return_reference_name(rpm):
    """Declared name of a value-less return parameter (`return z;`), or None.

    The visitor emits `return z;` as a ReturnParameterMember wrapping a
    DefaultReferenceUsage whose declaration names the result feature and
    whose value part is empty.
    """
    usage = _find_first(rpm, "DefaultReferenceUsage")
    if usage is None:
        return None
    return _declared_name(usage.get("declaration"))


def _find_first(node, want_name):
    """Depth-first search for the first dict with node['name'] == want_name."""
    if isinstance(node, dict):
        if node.get("name") == want_name:
            return node
        for v in node.values():
            found = _find_first(v, want_name)
            if found is not None:
                return found
    elif isinstance(node, list):
        for v in node:
            found = _find_first(v, want_name)
            if found is not None:
                return found
    return None


def _qualname_paths(node):
    """Name paths of every ``QualifiedName`` under ``node`` (in order)."""
    paths = []
    for item in _iter_nodes(node):
        if item.get("name") != "QualifiedName":
            continue
        names = item.get("names")
        if isinstance(names, list) and names:
            paths.append(tuple(str(n) for n in names))
    return paths


def _typing_name_paths(part):
    """Name paths of the types declared by a feature's ``Typings``.

    ``part p :>> holder : Box`` and ``part p : Box :>> holder`` declare
    the same type: the explicit type is the ``Typings`` member of the
    feature specialization part, while ``:>>`` (redefinition), ``:>``
    (subsetting) and ``::>`` (reference) name *other features*.  Reading
    whichever ``QualifiedName`` came first therefore picked up the
    redefinition target whenever the redefinition was written first
    (issue #283).  Empty when the part declares no typing at all.
    """
    if not isinstance(part, dict):
        return ()
    paths = []
    for key in ("specialization", "specialization2"):
        members = part.get(key)
        if not isinstance(members, list):
            continue
        for member in members:
            rel = member.get("ownedRelationship") if isinstance(member, dict) else None
            if not isinstance(rel, dict) or rel.get("name") != "Typings":
                continue
            paths.extend(_qualname_paths(rel))
    return tuple(paths)


def _typing_name_path(decl):
    """Full name path of a declaration's explicit type, or ``()``.

    ``_specialization_type_name`` keeps only the last segment for
    evaluator lookups; callers that must distinguish same-named types in
    different packages (#328) keep the whole path.
    """
    part = _specialization_part(decl)
    if part is None:
        return ()
    paths = _typing_name_paths(part)
    return paths[0] if paths else ()


def _specialization_type_name(decl):
    """Last segment of the declared type name in a declaration dict.

    The type comes from the grammar structure: the declaration wrapper
    is walked because it stacks differently by element kind (a
    ``PartUsage`` carries its ``FeatureDeclaration`` under
    ``UsageDeclaration``, an action usage adds an
    ``ActionUsageDeclaration`` / ``PerformActionUsageDeclaration`` on
    top), and the name is then read from the ``Typings`` member only,
    never from the first ``QualifiedName`` in the specialization part,
    so ``:>>`` before or after ``: Box`` cannot change the verdict
    (issues #283, #285).  A ``perform action`` declaration that types
    through an owned reference subsetting keeps its typing in
    ``fspart`` beside the declaration.
    """
    if not isinstance(decl, dict):
        return None
    node = decl
    spec = None
    for _ in range(5):
        if not isinstance(node, dict):
            break
        found = node.get("specialization")
        if isinstance(found, dict):
            spec = found
            break
        node = node.get("declaration")
    if spec is None:
        typed_by = _find_first(decl.get("fspart"), "TypedBy")
        qn = _find_first(typed_by, "QualifiedName")
        if qn is not None:
            names = qn.get("names")
            if isinstance(names, list) and names:
                return names[-1]
        return None
    if spec.get("name") == "FeatureSpecializationPart":
        # A feature without a ``: Type`` declares no type — its
        # redefinition/subsetting target is not one.
        paths = _typing_name_paths(spec)
        if paths:
            return paths[0][-1]
        return None
    # Any other shape (e.g. a definition's ``SubclassificationPart``)
    # keeps the historical first-QualifiedName reading.
    paths = _qualname_paths(spec)
    if paths:
        return paths[0][-1]
    return None


def _iter_nodes(node):
    """Yield every dict node under ``node`` in document order."""
    if isinstance(node, dict):
        yield node
        for value in node.values():
            yield from _iter_nodes(value)
    elif isinstance(node, list):
        for item in node:
            yield from _iter_nodes(item)


def _specialization_part(decl):
    """The ``FeatureSpecializationPart`` dict of a declaration, or None."""
    node = decl
    for _ in range(5):
        if not isinstance(node, dict):
            return None
        part = node.get("specialization")
        if isinstance(part, dict) and part.get("name") == "FeatureSpecializationPart":
            return part
        node = node.get("declaration")
    return None


_INFINITY = object()


def _multiplicity_bounds(decl):
    """``(lower, upper)`` of a usage's multiplicity; upper None unbounded.

    ``[3]`` -> ``(3, 3)``, ``[1..3]`` -> ``(1, 3)``, ``[*]`` /
    ``[0..*]`` -> ``(0, None)``.
    """
    part = _specialization_part(decl)
    if not isinstance(part, dict):
        return None
    mult = part.get("multiplicity")
    if not isinstance(mult, dict):
        return None
    bound = []
    for item in _iter_nodes(mult):
        name = item.get("name")
        if name == "LiteralInteger":
            try:
                bound.append(int(str(item.get("value"))))
            except (TypeError, ValueError):
                continue
        elif name == "LiteralInfinity":
            bound.append(_INFINITY)
    if not bound:
        return None
    if len(bound) == 1:
        only = bound[0]
        return (0, None) if only is _INFINITY else (only, only)
    lower, upper = bound[0], bound[1]
    return (
        0 if lower is _INFINITY else lower,
        None if upper is _INFINITY else upper,
    )


def _subsetting_paths(decl):
    """Name paths a ``:> x`` declaration subsets (issue #342).

    ``:>`` is recorded as ``Subsettings`` → ``OwnedSubsetting`` →
    ``subsettedFeature``, which is a different node from the
    ``SubclassificationPart`` of a definition's ``specializes``.
    """
    paths = []
    for item in _iter_nodes(decl):
        if item.get("name") != "OwnedSubsetting":
            continue
        for node in _iter_nodes(item):
            if node.get("name") != "QualifiedName":
                continue
            names = node.get("names")
            if isinstance(names, list) and names:
                paths.append(tuple(str(n) for n in names))
    return tuple(paths)


def _specialization_supertypes(decl):
    """Name paths declared as supertypes with ``:>`` (empty if none)."""
    node = decl
    for _ in range(5):
        if not isinstance(node, dict):
            return ()
        for key, value in node.items():
            if key == "name" or not isinstance(value, dict):
                continue
            if value.get("name") != "SubclassificationPart":
                continue
            paths = []
            for item in _iter_nodes(value):
                if item.get("name") == "QualifiedName":
                    names = item.get("names")
                    if isinstance(names, list) and names:
                        paths.append(tuple(str(n) for n in names))
            return tuple(paths)
        node = node.get("declaration")
    return ()


def _redefinition_target(decl):
    """Name path a ``:>> x`` / ``redefines x`` declaration refines, or None."""
    part = _specialization_part(decl)
    if not isinstance(part, dict):
        return None
    for item in _iter_nodes(part):
        if item.get("name") != "Redefinitions":
            continue
        names = _redefinition_parts(item)
        if names:
            return names
    return None


def _redefinition_parts(member):
    """Flatten one ``Redefinitions`` member to its full name path.

    The grammar splits a dotted target: ``:>> rack.sensor`` keeps
    ``rack`` in ``OwnedRedefinition.redefinedFeature`` and puts the
    remaining segments beside it as an owned feature chain.  Reading
    only the first ``QualifiedName`` recorded the alias
    ``("rack",)``, so ``probe == rack.sensor`` compared against the
    wrong feature (issue #341).
    """
    names = []
    for node in _iter_nodes(member):
        if node.get("name") != "OwnedRedefinition":
            continue
        for item in _iter_nodes(node):
            if item.get("name") != "QualifiedName":
                continue
            parts = item.get("names")
            if isinstance(parts, list):
                names.extend(str(n) for n in parts)
    return tuple(names) or None


def _connector_end_path(member):
    """Full name path of one ``ConnectorEnd`` (issue #340).

    A plain end keeps its target in ``OwnedReferenceSubsetting`` →
    ``referencedFeature``; a dotted end (``bind y = rack.sensor``)
    leaves ``referencedFeature`` empty and spells the path as an owned
    feature chain, so every ``QualifiedName`` is collected in document
    order and flattened.
    """
    for node in _iter_nodes(member):
        if node.get("name") != "ConnectorEnd":
            continue
        names = []
        for item in _iter_nodes(node):
            if item.get("name") != "QualifiedName":
                continue
            parts = item.get("names")
            if isinstance(parts, list):
                names.extend(str(n) for n in parts)
        return tuple(names) or None
    return None


def _usage_body(usage):
    """The body element of a usage node (``usage.completion.body.body``)."""
    completion = usage.get("completion")
    if not isinstance(completion, dict):
        return None
    body = completion.get("body")
    if isinstance(body, dict) and isinstance(body.get("body"), dict):
        return body["body"]
    return None


def _feature_chain_names(member):
    """Segments of a multi-member feature chain member."""
    names = []
    elem = member.get("ownedRelatedElement") if isinstance(member, dict) else None
    feature = elem.get("feature") if isinstance(elem, dict) else None
    for rel in (feature or {}).get("ownedRelationship") or []:
        chaining = rel.get("chainingFeature") if isinstance(rel, dict) else None
        if isinstance(chaining, dict) and isinstance(chaining.get("names"), list):
            names.extend(chaining["names"])
    return names


_NAME_PATH_RE = re.compile(r"^[A-Za-z_]\w*(?:::[A-Za-z_]\w*)*$")

# Single-child links of the expression spine: a parenthesised operand
# reaches its inner expression through exactly one of these keys at
# every level, so the table lets a reader step from an OwnedExpression
# down to the PrimaryExpression that carries the grouping.
_GROUPING_SPINE_KEYS = (
    "expression",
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
    "operand",
    "base",
)


def _grouped_expression(expr):
    """Inner expression when *expr* is nothing but a parenthesised one.

    The visitor parses ``(x)`` as a ``SequenceExpression`` owning a
    single ``OwnedExpression``; the parentheses carry no value of their
    own (KerML 1.0 §7.4.9.3), so a reader of the operand has to look
    through the wrapper.  Following the single-child expression spine
    keeps that unwrapping structural rather than textual: a level that
    carries operators, or a wrapper owning several relationships (a
    real collection literal), stays opaque, so grouping keeps its
    meaning everywhere else.  Returns ``None`` when *expr* is not a
    pure grouping.
    """
    node = expr
    for _ in range(40):
        if not isinstance(node, dict):
            return None
        name = node.get("name")
        if name == "SequenceExpression":
            rel = node.get("ownedRelationship")
            if isinstance(rel, list):
                if len(rel) != 1:
                    return None
                rel = rel[0]
            if not isinstance(rel, dict):
                return None
            if rel.get("name") != "OwnedExpression":
                return None
            inner = rel.get("expression")
            return inner if isinstance(inner, dict) else None
        if name == "BaseExpression":
            rel = node.get("ownedRelationship")
            if isinstance(rel, list):
                if len(rel) != 1:
                    return None
                rel = rel[0]
            if not isinstance(rel, dict):
                return None
            node = rel
            continue
        if node.get("operation") or node.get("operator"):
            return None
        child = None
        for key in _GROUPING_SPINE_KEYS:
            value = node.get(key)
            if isinstance(value, list):
                if not value:
                    continue
                if len(value) != 1:
                    return None
                value = value[0]
            if not isinstance(value, dict):
                continue
            if child is not None:
                return None
            child = value
        if child is None:
            return None
        node = child
    return None


def _name_path(expr):
    """Name path when ``expr`` is nothing but a feature reference."""
    text = _expression_text(expr)
    if isinstance(text, str):
        text = text.strip()
        if _NAME_PATH_RE.match(text):
            return tuple(text.split("::"))
    inner = _grouped_expression(expr)
    if inner is not None:
        return _name_path(inner)
    return None


_OCCURRENCE_SEGMENT = r"(?:'[^']*'|\"[^\"]*\"|<[^>]*>|[A-Za-z_]\w*)"
_OCCURRENCE_NAME_RE = re.compile(
    rf"^{_OCCURRENCE_SEGMENT}(?:(?:::|[.]){_OCCURRENCE_SEGMENT})*$"
)


def _declared_short_name(node):
    """declaredShortName of a usage node's Identification, or None."""
    decl = node.get("declaration") if isinstance(node, dict) else None
    fd = decl.get("declaration") if isinstance(decl, dict) else None
    ident = fd.get("identification") if isinstance(fd, dict) else None
    if isinstance(ident, dict):
        short_name = ident.get("declaredShortName")
        if short_name:
            text = str(short_name)
            # Issue #250: a re-parsed dict carries the bare short name
            # (``klen``) while the tree keeps the declared spelling
            # (``<klen>``); both must register the same unit name.
            if len(text) > 2 and text.startswith("<") and text.endswith(">"):
                text = text[1:-1]
            return text
    return None


def _find_all_named(node, name):
    """Every dict in *node*'s subtree named *name*, in document order."""
    found = []
    stack = [node]
    while stack:
        current = stack.pop(0)
        if isinstance(current, list):
            stack[:0] = current
            continue
        if not isinstance(current, dict):
            continue
        if current.get("name") == name:
            found.append(current)
        stack.extend(current.values())
    return found


# Issue #228: comparison operators, longest alternative first, used to
# find the rightmost comparison inside a glued expression.
_COMPARISON_OP_RE = re.compile(r"==|!=|>=|<=|<|>")


def _literal_number(expr):
    """Numeric value of the first literal in an expression subtree."""
    stack = [expr]
    while stack:
        current = stack.pop(0)
        if isinstance(current, list):
            stack.extend(current)
            continue
        if not isinstance(current, dict):
            continue
        if (
            str(current.get("name", "")).startswith("Literal")
            and current.get("value") is not None
        ):
            try:
                return float(current["value"])
            except (TypeError, ValueError):
                continue
        stack.extend(current.values())
    return None


_SI_PREFIX_FACTORS = {
    "quetta": 1e30,
    "ronna": 1e27,
    "yotta": 1e24,
    "zetta": 1e21,
    "exa": 1e18,
    "peta": 1e15,
    "tera": 1e12,
    "giga": 1e9,
    "mega": 1e6,
    "kilo": 1e3,
    "hecto": 1e2,
    "deka": 1e1,
    "deca": 1e1,
    "deci": 1e-1,
    "centi": 1e-2,
    "milli": 1e-3,
    "micro": 1e-6,
    "nano": 1e-9,
    "pico": 1e-12,
    "femto": 1e-15,
    "atto": 1e-18,
    "zepto": 1e-21,
    "yocto": 1e-24,
    "ronto": 1e-27,
    "quecto": 1e-30,
}

# Issue #298: the standard library's dimension-one unit.  It is not a
# unit *definition*, so the model walk below never sees it:
# ``MeasurementReferences`` declares ``attribute one : DimensionOneUnit
# [1] = new DimensionOneUnit();`` and ``DimensionOneUnit`` fixes
# ``unitPowerFactors = ()``, i.e. ``one`` is dimensionless by
# definition.  pint has no ``one`` entry, so ``1 [one]`` and a
# ``ConversionByConvention`` whose ``:>> referenceUnit = one`` were both
# rejected (EVALUATION_ERROR / UNSUPPORTED_EVALUATION).  Seeding the
# unit map leaves the declaration path untouched: a model-declared
# ``one`` still overrides this entry when it is registered.
_LIBRARY_DIMENSIONLESS_UNITS = {"one": ureg.dimensionless}


def _dimensionless_units():
    """Fresh unit map seeded with the library's dimension-one unit.

    A fresh mapping per collector and per bare evaluator keeps the
    seeding cheap and lets a model declaration shadow the entry.
    """
    return dict(_LIBRARY_DIMENSIONLESS_UNITS)


_NUMBER_TOKEN = r"\d+(?:\.\d+)?(?:[eE][+-]?\d+)?"


def _conversion_factor(expr):
    """Full numeric value of a ``conversionFactor`` expression (#257).

    Issue #257: only the first literal of the factor was consumed, so
    ``conversionFactor = RationalFunctions::rat(1, 100)`` silently
    became ``1.0`` and ``100 [ct] == 1 [m]`` reported ``False`` — a
    wrong verdict — while the literal ``0.01`` spelling passed.  The
    whole factor is consumed instead: plain numeric arithmetic
    (``1.0 / 100.0``) and the conventional
    ``RationalFunctions::rat(a, b)`` spelling reduce to their numeric
    factor.  A factor that cannot be reduced in full returns ``None``,
    which leaves the conversion unactionable (no silent first-literal
    approximation); the constraint then reports UNSUPPORTED_EVALUATION.
    """
    text = _expression_text(expr)
    if not isinstance(text, str):
        return None
    call = re.fullmatch(
        rf"(?:\w+(?:::|\.))*rat\s*\(\s*(-?{_NUMBER_TOKEN})\s*,\s*"
        rf"(-?{_NUMBER_TOKEN})\s*\)",
        text.strip(),
    )
    if call:
        numerator, denominator = float(call.group(1)), float(call.group(2))
        if denominator == 0.0:
            return None
        return numerator / denominator
    if not re.fullmatch(rf"(?:{_NUMBER_TOKEN}|\s|[()+\-*/.]|\*\*)*", text):
        return None
    if not re.search(_NUMBER_TOKEN, text):
        return None
    tree = ast.parse(text.strip(), mode="eval")

    def reduce_node(node):
        if (
            isinstance(node, ast.Constant)
            and isinstance(node.value, (int, float))
            and not isinstance(node.value, bool)
        ):
            return float(node.value)
        if isinstance(node, ast.BinOp) and isinstance(
            node.op, (ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Pow)
        ):
            left = reduce_node(node.left)
            right = reduce_node(node.right)
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Div):
                if right == 0:
                    raise ValueError(text)
                return left / right
            if right == 0 or abs(right) > 64:
                raise ValueError(text)
            return left**right
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.USub, ast.UAdd)):
            value = reduce_node(node.operand)
            return -value if isinstance(node.op, ast.USub) else value
        raise ValueError(text)

    try:
        return reduce_node(tree.body)
    except (ValueError, OverflowError, RecursionError):
        return None


def _unit_registry_name_candidates(name):
    """Quoted long-name spellings of *name* for the unit registry (#259).

    ``'pound-force per square inch (psi)'`` failed registry lookup with
    "'force' is not defined in the unit registry" while its canonical
    entry resolves.  The parenthetical alias is stripped and separator
    runs are normalised to underscores, yielding the registry spellings
    to retry before the unit is declared unknown.
    """
    text = str(name)
    candidates = []
    base = re.sub(r"\([^()]*\)", "", text).strip()
    for part in (base, text):
        normalised = re.sub(r"[\s\-.]+", "_", part.strip()).strip("_")
        if normalised and normalised not in candidates:
            candidates.append(normalised)
    return candidates


def _occurrence_name_path(node):
    """Name path of a reference that may spell out an owned feature.

    Unlike :func:`_name_path` the ``.`` separator is accepted, so
    ``host.original`` yields ``("host", "original")``.  A parenthesised
    operand is transparent (issue #292).
    """
    text = _expression_text(node)
    if isinstance(text, str):
        text = text.strip()
        if _OCCURRENCE_NAME_RE.match(text):
            return tuple(re.findall(_OCCURRENCE_SEGMENT, text))
    inner = _grouped_expression(node)
    if inner is not None:
        return _occurrence_name_path(inner)
    return None


def _declaration_value_path(decl):
    """Name path bound by ``= <reference>`` on a usage declaration.

    Action- and state-style usages carry their value part on the
    declaration wrapper (``ActionUsageDeclaration.valuepart``), so a
    ``ref action sameAction [1] = original`` binding never reaches
    :meth:`_Collector._handle_usage`.  Only a bare feature reference
    names another occurrence; a computed value part does not.
    """
    node = decl
    for _ in range(4):
        if not isinstance(node, dict):
            return None
        valuepart = node.get("valuepart")
        if isinstance(valuepart, dict):
            expr = _find_first(valuepart, "OwnedExpression")
            return _occurrence_name_path(expr) if expr is not None else None
        node = node.get("declaration")
    return None


def _redefinition_alias(decl, dn):
    """Alias path a ``:>>`` redefinition implies, or ``None`` (issue #276).

    ``local :>> original`` re-binds ``local`` to the occurrence the
    redefined feature names — exactly like the explicit ``= original``
    binding of issue #209: in the domain of the redefining feature the
    two names denote the same occurrence.  A nameless ``part :>> m0``
    keeps the inherited name, so its target equals the member's own
    name; no alias there, or the alias chase would cycle on itself and
    refuse the feature.
    """
    if not isinstance(decl, dict):
        return None
    target = _redefinition_target(decl)
    if not target or target[-1] == dn:
        return None
    return target


def _import_target(imp):
    """Import target as ``(kind, names, recursive)``, or ``None``.

    Issue #280/#289: the visitor emits an import as an ``Import`` node
    whose ``ownedRelationship`` names either an ``ImportedMembership``
    (``import A::f`` — one member, ``kind="membership"``) or an
    ``ImportedNamespace`` (``import A::*`` — a wildcard,
    ``kind="namespace"``).  ``names`` is the qualified-name tuple and
    ``recursive`` flags ``**``.
    """
    payload = imp.get("ownedRelationship")
    if not isinstance(payload, dict):
        return None
    kind = payload.get("name")
    if kind == "MembershipImport":
        member = payload.get("membership")
        if not isinstance(member, dict):
            return None
        qname = member.get("importedMembership") or {}
        names = tuple(qname.get("names") or ())
        if not names:
            return None
        return ("membership", names, bool(member.get("isRecursive")))
    if kind == "NamespaceImport":
        space = payload.get("namespace")
        if not isinstance(space, dict):
            return None
        qname = space.get("namespace") or {}
        names = tuple(qname.get("names") or ())
        if not names:
            return None
        return ("namespace", names, bool(space.get("isRecursive")))
    return None


class _Collector:
    """Walk the raw parser dict, building the namespace tree."""

    def __init__(self):
        self.root = _Namespace("", ())
        self.types = {}  # bare type name -> _Namespace (definitions)
        self.calcs = {}  # qname string -> (expr dict, scope namespaces)
        # (qname string, expr dict, scope namespaces,
        #  [(language, text), ...] textual representations)
        self.constraints = []
        # Issue #231: unit symbol -> pint Quantity built from the
        # model's ConversionByConvention declarations.  Issue #298:
        # seeded with the library's dimension-one unit ``one``.
        self.units = _dimensionless_units()
        self._anon = 0

    # -- entry ---------------------------------------------------------

    def collect(self, root_dict):
        for member in root_dict.get("ownedRelationship", []) or []:
            self._walk(member, self.root, (), [self.root])
        return self

    # -- walking -------------------------------------------------------

    def _walk(self, node, ns, qname, scope, kind=None):
        if not isinstance(node, dict):
            if isinstance(node, list):
                for item in node:
                    self._walk(item, ns, qname, scope, kind)
            return

        name = node.get("name")

        # attribute-like value carrier
        if name == "Usage":
            self._handle_usage(node, ns)

        # Issue #229: analysis-body assignments (`x = 2;`) and
        # ref-prefixed defaults (`out y = 2;`) arrive as
        # DefaultReferenceUsage members; their values must reach the
        # collector exactly like a plain Usage's valuepart does.
        if name == "DefaultReferenceUsage":
            self._handle_usage(node, ns)

        # constraint carrier (also a named container below)
        if name in _CONSTRAINT_TYPES:
            self._handle_constraint(node, qname, scope)

        # Issue #160: required-constraint bodies inside requirements
        # (`require constraint { ... }`) arrive wrapped in a
        # RequirementConstraintMember and never reached
        # _CONSTRAINT_TYPES, so check_constraints() silently skipped
        # them.  SysML 2.0 §7.21.2: required constraints are
        # conditions on satisfaction and are evaluated here; assumed
        # constraints are preconditions of the requirement and are
        # intentionally not checked as pass/fail conditions.
        if name == "RequirementConstraintMember":
            kind = node.get("kind")
            is_require = isinstance(kind, dict) and kind.get("requirement") == "require"
            if is_require:
                child = node.get("ownedRelatedElement")
                if (
                    isinstance(child, dict)
                    and child.get("name") == "RequirementConstraintUsage"
                ):
                    self._handle_constraint(child, qname, scope)

        # Issue #280/#289: an import is a member of the namespace that
        # declares it.  Record it on that namespace so calc lookup can
        # treat imported calcs like local ones (and prefer them over a
        # same-named built-in).
        if name == "Import":
            target = _import_target(node)
            if target is not None:
                ns.imports.append(target)
            return

        # typed usage carrying its own body: ``part vehicle { ... }``.
        # The feature belongs to the enclosing namespace; its members
        # form a new instance namespace so chains through the feature
        # (``vehicle.a.m0``) resolve in the instance's scope.
        usage_node = node.get("usage")
        if (
            name != "Usage"
            and isinstance(usage_node, dict)
            and usage_node.get("name") == "Usage"
        ):
            usage_decl = usage_node.get("declaration")
            self._handle_usage(usage_node, ns)
            dn = _declared_name(usage_decl)
            if dn is None:
                # ``part :>> x : T { ... }`` keeps the inherited name
                target = _redefinition_target(usage_decl)
                if target:
                    dn = target[-1]
            if dn is not None:
                child = self._instance_child(
                    ns, dn, qname, usage_decl, kind=kind or name
                )
                body = _usage_body(usage_node)
                if isinstance(body, dict):
                    self._walk_body(body, child, qname + (dn,), [child] + scope)
            for key, value in node.items():
                if key in ("usage", "name", "prefix"):
                    continue
                self._walk(value, ns, qname, scope)
            return

        # named container: declaration + body → push a namespace child
        decl = node.get("declaration")
        body = node.get("body")
        if isinstance(decl, dict) and isinstance(body, dict):
            dn = _declared_name(decl) or self._anon_name()
            is_definition = _defines_type(name)
            child = ns.children.get(dn)
            if child is None:
                child = _Namespace(dn, qname + (dn,))
                child.parent = ns
                ns.children[dn] = child
            if child.type_name is None:
                child.type_path = _typing_name_path(decl)
                child.type_name = (
                    _specialization_type_name(decl)
                    or self._redefined_type_name(decl, ns)
                    or self._subsetting_type_name(decl, ns)
                )
            if child.kind is None:
                # The wrapper (``PartDefinition``) names the element
                # kind; the inner ``Definition`` carries only the
                # declaration and body (issue #290).
                child.kind = kind or name
            if child.multiplicity is None:
                child.multiplicity = _multiplicity_bounds(decl)
            if not child.supertypes:
                child.supertypes = _specialization_supertypes(decl)
            if child.alias is None:
                # ``ref action x [1] = y`` re-binds ``x`` to the
                # occurrence ``y`` names: comparing the two is an
                # identity test (issue #209).  A ``local :>> original``
                # redefinition implies the same binding (issue #276) —
                # only on usages, not on definitions.
                child.alias = _declaration_value_path(decl) or (
                    None if is_definition else _redefinition_alias(decl, dn)
                )
            if not child.redefines:
                # Issue #320: a ``:>>`` redefinition renames the member
                # it refines instead of adding a second one.
                child.redefines = _redefinition_target(decl) or ()
            self._declaration_default_value(decl, ns, child, dn)
            if is_definition:
                self.types.setdefault(dn, child)
                if name != "Package":
                    child.definition = True
            new_scope = [child] + scope
            self._walk_body(body, child, qname + (dn,), new_scope)
            # calc result expressions are evaluated in the *enclosing*
            # scope (calc bodies see their parent's features), so the
            # calc is registered against the parent scope.
            if name in _CALC_TYPES:
                expr = self._body_expression(body)
                steps = self._calc_steps(body)
                if expr is not None:
                    # scope: the calc's own namespace first (body locals
                    # are visible), then the enclosing namespaces.
                    self.calcs["::".join(qname + (dn,))] = (
                        expr,
                        [child] + list(scope),
                        self._calc_parameters(body),
                        steps,
                    )
                    ns.values.setdefault(dn, ("calc", expr))
                elif steps:
                    # Issue #301: an executable body with no result
                    # expression is still a calculation; registering it
                    # lets evaluation report that its result is
                    # undetermined instead of "no such calculation".
                    self.calcs["::".join(qname + (dn,))] = (
                        None,
                        [child] + list(scope),
                        self._calc_parameters(body),
                        steps,
                    )
            for k, v in node.items():
                if k not in ("declaration", "body"):
                    self._walk(v, ns, qname, scope)
            return

        # ``do action run { ... }`` (issue #330): the state/part action
        # usage has no declaration of its own; its name lives on the
        # performed action usage in ``pau``.  Open a namespace for the
        # body so members are qualified through the action (``S::run``)
        # instead of inheriting the enclosing element's path.
        action_body = node.get("body")
        performed = node.get("pau")
        if (
            isinstance(action_body, dict)
            and isinstance(performed, dict)
            and not isinstance(node.get("declaration"), dict)
        ):
            pdecl = performed.get("declaration")
            dn = _declared_name(pdecl) if isinstance(pdecl, dict) else None
            if dn is not None:
                child = ns.children.get(dn)
                if child is None:
                    child = _Namespace(dn, qname + (dn,))
                    child.parent = ns
                    ns.children[dn] = child
                child.usage = True
                self._walk_body(action_body, child, qname + (dn,), [child] + scope)
                for k, v in node.items():
                    if k not in ("body", "pau"):
                        self._walk(v, ns, qname, scope)
                return

        # binding connector: ``bind y = x;`` aliases the two ends so
        # the unvalued end inherits the other's value (issue #340).
        if name == "BindingConnector":
            self._handle_binding(node, ns)
            return

        # generic descent (valuepart handled by _handle_usage)
        for k, v in node.items():
            if k == "valuepart":
                continue
            # ``PartDefinition`` wraps the ``Definition`` node holding
            # the declaration: the wrapper names the kind (#290).
            hint = name if k == "definition" else kind
            self._walk(v, ns, qname, scope, hint)

    def _anon_name(self):
        self._anon += 1
        return f"__anon{self._anon}"

    def _instance_child(self, ns, dn, qname, decl, kind=None):
        """Create or complete the instance namespace for a feature.

        The namespace carries the declared type, multiplicity and any
        ``:>`` supertypes so inherited defaults can be found later.
        *kind* is the wrapper element name (``PartUsage``, ...) that
        makes the namespace a composite part or item (issue #290).
        """
        child = ns.children.get(dn)
        if child is None:
            child = _Namespace(dn, qname + (dn,))
            child.parent = ns
            ns.children[dn] = child
        if kind is not None:
            child.kind = kind
        if child.type_name is None:
            child.type_path = _typing_name_path(decl)
            child.type_name = (
                _specialization_type_name(decl)
                or self._redefined_type_name(decl, ns)
                or self._subsetting_type_name(decl, ns)
            )
        if child.multiplicity is None:
            child.multiplicity = _multiplicity_bounds(decl)
        if not child.supertypes:
            child.supertypes = _specialization_supertypes(decl)
        if child.alias is None:
            # ``= y`` binding (#209) and ``:>> y`` redefinition (#276)
            # both re-bind the member to the occurrence ``y`` names.
            child.alias = _declaration_value_path(decl) or _redefinition_alias(decl, dn)
        if not child.redefines:
            # Issue #320: ``part drive : Motor :>> motor`` renames the
            # inherited member instead of adding a second subpart.
            child.redefines = _redefinition_target(decl) or ()
        child.usage = True
        return child

    def _walk_body(self, body, ns, qname, scope):
        for k, v in body.items():
            if k == "name":
                continue
            self._walk(v, ns, qname, scope)

    def _declaration_default_value(self, decl, ns, child, dn):
        """Register a named container's declaration default (issue #339).

        ``ref action steps [2] ordered : Step default (a, b)`` carries
        the default in the *declaration*
        (``ActionUsageDeclaration.valuepart``), not on the node's
        completion, so a usage that is also a named container never
        reached :meth:`_handle_usage` and ``steps`` stayed unbound:
        ``size(steps)`` then counted the feature's own occurrence — one
        item — while the identical ``part`` case, whose wrapper *is* a
        ``Usage``, registered ``(a, b)`` and answered 2.  The expression
        is registered here exactly as that path registers a value part,
        so the ordered collection yields both members.
        """
        if dn in ns.values:
            return
        valuepart = decl.get("valuepart")
        if not isinstance(valuepart, dict):
            return
        expr = _find_first(valuepart, "OwnedExpression")
        if expr is None:
            return
        ns.values[dn] = ("expr", expr)
        ns.value_types.setdefault(dn, _specialization_type_name(decl))
        # ``default (a, b)`` names a sequence of occurrences, so the
        # collection keeps that shape for chains and identity tests.
        path = _occurrence_name_path(expr)
        if path is not None:
            ns.instance_refs.setdefault(dn, path)

    def _subsetting_type_name(self, decl, ns):
        """Type inherited from a ``:>`` subsetting target (issue #342).

        ``attribute n [1] :> readings;`` writes no type of its own, so
        it keeps the type of the feature it subsets, exactly as a
        ``:>>`` redefinition keeps its target's type (issue #283).  The
        target may live in an enclosing namespace, so the search walks
        outwards from the declaring namespace.
        """
        paths = _subsetting_paths(decl)
        if not paths:
            return None
        seen = set()
        scope = ns
        while scope is not None and id(scope) not in seen:
            seen.add(id(scope))
            for path in paths:
                found = self._namespace_type_name(scope, path[-1], set())
                if found is not None:
                    return found
            scope = scope.parent
        return None

    def _binding_ends(self, node):
        """Name paths of a ``BindingConnector``'s two ends (issue #340)."""
        ends = []
        for member in node.get("ownedRelationship") or []:
            if not isinstance(member, dict):
                continue
            if member.get("name") != "ConnectorEndMember":
                continue
            path = _connector_end_path(member)
            if path:
                ends.append(path)
        return ends

    def _binding_scope(self, ns, name):
        """Namespace holding *name*, searched outwards (issue #340)."""
        seen = set()
        while ns is not None and id(ns) not in seen:
            seen.add(id(ns))
            if name in ns.values or name in ns.children or name in ns.instance_refs:
                return ns
            ns = ns.parent
        return None

    def _handle_binding(self, node, ns):
        """Propagate values across a ``bind`` connector (issue #340).

        ``bind y = x;`` states that both ends denote one value, so the
        end that has a value lends it to the end that has none —
        whichever side is written first, because a connector is a
        connection and not an assignment (``bind x = y;`` must behave
        the same way).  Only a genuinely unvalued end is re-bound, so a
        feature keeps its own initializer and no alias cycle can form.
        The initializer entry is copied verbatim, so the bound end
        evaluates it in its own scope exactly as ``= x`` would
        (issues #209 and #312 keep their own behaviour).
        """
        ends = self._binding_ends(node)
        if len(ends) != 2:
            return
        for target, source in ((ends[0], ends[1]), (ends[1], ends[0])):
            self._bind_feature(ns, target, source)

    def _bind_feature(self, ns, target, source):
        """Give the unvalued *target* end the value of *source* (#340)."""
        if len(target) != 1:
            return
        name = target[0]
        target_ns = self._binding_scope(ns, name)
        if target_ns is None:
            return
        if name in target_ns.values or name in target_ns.instance_refs:
            return
        source_ns = self._binding_scope(ns, source[0])
        if source_ns is None:
            return
        entry = source_ns.values.get(source[0])
        if entry is not None and len(source) == 1:
            target_ns.values[name] = entry
            if source[0] in source_ns.value_types:
                target_ns.value_types.setdefault(name, source_ns.value_types[source[0]])
            return
        path = source_ns.instance_refs.get(source[0])
        if path is not None and len(source) == 1:
            target_ns.instance_refs[name] = path
            return
        child = target_ns.children.get(name)
        if child is not None and child.alias is None:
            # ``bind sensor = rack.sensor``: the end names a feature
            # chain, so the bound end aliases the whole path.
            child.alias = source

    # -- carriers --------------------------------------------------------

    @staticmethod
    def _calc_parameters(body):
        """Ordered [(name, direction, default expr | None), ...] for the
        ``in``-parameter declarations in a calculation/function body.

        The visitor emits each parameter as a direction-bearing usage
        (``RefPrefix.direction``) inside the calc body; defaults come
        from the usage's value part.
        """
        params = []

        def scan(node):
            if isinstance(node, dict):
                name = node.get("name")
                prefix = node.get("prefix")
                direction = None
                if (
                    isinstance(name, str)
                    and name.endswith("Usage")
                    and isinstance(prefix, dict)
                ):
                    # the visitor emits RefPrefix both as the prefix
                    # node itself and nested under a "RefPrefix" key
                    ref_prefix = prefix.get("RefPrefix")
                    if (
                        not isinstance(ref_prefix, dict)
                        and prefix.get("name") == "RefPrefix"
                    ):
                        ref_prefix = prefix
                    if isinstance(ref_prefix, dict):
                        d = ref_prefix.get("direction")
                        if isinstance(d, dict):
                            for key in ("in", "inout", "out"):
                                if d.get(key):
                                    direction = key
                                    break
                if direction:
                    dn = _declared_name(node.get("declaration"))
                    if dn:
                        # defaults sit at usage.valuepart on calc-body
                        # items, and at completion.valuepart elsewhere
                        valuepart = node.get("valuepart")
                        if not isinstance(valuepart, dict):
                            completion = node.get("completion")
                            valuepart = (
                                completion.get("valuepart")
                                if isinstance(completion, dict)
                                else None
                            )
                        default = (
                            _find_first(valuepart, "OwnedExpression")
                            if isinstance(valuepart, dict)
                            else None
                        )
                        params.append((dn, direction, default))
                for v in node.values():
                    scan(v)
            elif isinstance(node, list):
                for item in node:
                    scan(item)

        scan(body)
        return params

    def _redefined_type_name(self, decl, ns, seen=None):
        """Type a ``:>>``-only declaration inherits from its target.

        A redefinition that declares no type of its own keeps the type
        of the feature it refines, so ``part r :>> holder;`` is still a
        ``Box`` when ``Base::holder : Box`` (issue #283).  A target that
        cannot be resolved leaves the feature untyped, as before.
        """
        target = _redefinition_target(decl)
        if not target:
            return None
        return self._namespace_type_name(ns, target[-1], seen)

    def _namespace_type_name(self, ns, name, seen=None):
        """Declared type of *name* in *ns* or its ``:>`` supertypes."""
        seen = set() if seen is None else seen
        if id(ns) in seen:
            return None
        seen.add(id(ns))
        if name in ns.value_types:
            return ns.value_types[name]
        child = ns.children.get(name)
        if child is not None and child.type_name:
            return child.type_name
        for part in ns.supertypes:
            target = self.types.get(part[-1])
            if target is None:
                continue
            found = self._namespace_type_name(target, name, seen)
            if found is not None:
                return found
        return None

    def _handle_usage(self, node, ns):
        completion = node.get("completion")
        valuepart = (
            completion.get("valuepart") if isinstance(completion, dict) else None
        )
        expr = (
            _find_first(valuepart, "OwnedExpression")
            if isinstance(valuepart, dict)
            else None
        )
        if expr is None:
            # Issue #229: analysis-body assignments (``x = 2;``,
            # ``out y = 2;``) parse as DefaultReferenceUsage nodes whose
            # value lives on the node itself, not in ``completion``.
            node_valuepart = node.get("valuepart")
            expr = (
                _find_first(node_valuepart, "OwnedExpression")
                if isinstance(node_valuepart, dict)
                else None
            )
        dn = _declared_name(node.get("declaration"))
        decl = node.get("declaration")
        # Issue #231: a model-declared unit (`<pt> pitch : LengthUnit`)
        # carries its conversion in a ConversionByConvention; register
        # it with the evaluator's unit map before use.
        short_name = _declared_short_name(node)
        if short_name:
            # Issue #239: a quoted spelling (``<'pt'>``) keeps the quote
            # characters in the short name, while use sites are normalized
            # to bare symbols (#230); register under the bare symbol and
            # with the quotes, so either spelling finds the conversion.
            for unit_key in _unit_registry_keys(short_name):
                self._register_unit(unit_key, node)
                tn = _specialization_type_name(node.get("declaration"))
                if (
                    unit_key not in self.units
                    and tn is not None
                    and tn.endswith("Unit")
                ):
                    # Declared unit without an actionable conversion: its
                    # name still belongs to the model, so it must never
                    # resolve to pint's coincidental stock symbol (#231).
                    self.units.setdefault(unit_key, False)
        if dn is None:
            # feature: it keeps the inherited name, so the instance
            # carries the redefined default under ``m0``.
            target = _redefinition_target(decl)
            if target:
                dn = target[-1]
        if dn is None:
            if expr is None:
                return
            dn = self._anon_name()
        if expr is not None:
            ns.values.setdefault(dn, ("expr", expr))
            # Keep the declared type name for ``istype``/``hastype``
            # type tests (issue #161): the expression itself loses it.
            vn = _specialization_type_name(decl)
            if vn is not None:
                ns.value_types.setdefault(dn, vn)
            # ``part a : Stage = s1;`` binds the feature to another
            # instance rather than to a scalar: remember the name path
            # so chains through ``a`` re-bind to ``s1``.  Issue #291: the
            # binding may spell out an owned feature (``proxy =
            # rack.sensor``), so the dotted spelling counts too.
            path = _occurrence_name_path(expr)
            if path:
                ns.instance_refs.setdefault(dn, path)
            return
        # No value — but a typed usage (``part w : W;``) still becomes a
        # chain-resolvable instance node.
        type_name = _specialization_type_name(decl)
        if type_name is None:
            type_name = self._redefined_type_name(decl, ns)
        if type_name is None:
            type_name = self._subsetting_type_name(decl, ns)
        if type_name is not None and dn not in ns.children:
            child = _Namespace(dn, ns.qname + (dn,))
            child.parent = ns
            child.type_name = type_name
            child.type_path = _typing_name_path(decl)
            child.multiplicity = _multiplicity_bounds(decl)
            child.supertypes = _specialization_supertypes(decl)
            child.usage = True
            ns.children[dn] = child

    def _register_unit(self, symbol, usage_node):
        """Collect a ConversionByConvention/ByPrefix for a declared unit (#231, #257, #261).

        A unit declared as ``<pt> pitch : LengthUnit { :>> unitConversion
        : ConversionByConvention { :>> referenceUnit = m;
        :>> conversionFactor = 2.0 } }`` becomes a pint Quantity
        ``2.0 m`` registered under ``pt``.  #257: the full factor
        expression is consumed (``RationalFunctions::rat(1, 100)`` and
        ``1.0 / 100.0`` both become ``0.01``) — a non-literal factor
        that cannot be reduced in full leaves the unit unregistered
        instead of silently using its first literal.  #261:
        ConversionByPrefix (``:>> prefix = kilo``) applies the declared
        SI prefix over the reference unit.  Units without an
        actionable conversion are left unregistered, so evaluation
        reports them as unevaluable instead of silently falling back
        to pint's stock symbol.
        """
        reference = None
        factor = None
        prefix = None
        for record in _conversion_member_records(usage_node):
            if reference is not None and factor is not None:
                break
            target = _redefinition_target(record.get("declaration"))
            if not target:
                continue
            feature = target[-1]
            valuepart = record["valuepart"]
            expr = (
                _find_first(valuepart, "OwnedExpression")
                if isinstance(valuepart, dict)
                else None
            )
            if expr is None:
                continue
            if feature == "referenceUnit" and reference is None:
                reference = _unit_name_from(expr)
            elif feature == "conversionFactor" and factor is None:
                # Issue #257: the full factor expression, never just
                # its first literal.
                factor = _conversion_factor(expr)
            elif feature == "prefix" and prefix is None:
                # Issue #261: ConversionByPrefix names an SI prefix
                # (``:>> prefix = kilo``) over the reference unit.
                prefix = _unit_name_from(expr)
        if factor is None and prefix is not None:
            # Only declared SI prefixes apply; anything else leaves the
            # conversion unactionable (reported as unevaluable).
            factor = _SI_PREFIX_FACTORS.get(str(prefix).strip())
        if reference is None or factor is None:
            return
        unit = self._reference_unit(reference)
        if unit is None:
            # a malformed conversion stays unregistered; evaluation
            # will report the unit as unknown rather than guess
            return
        try:
            self.units[symbol] = ureg.Quantity(factor, unit)
        except Exception:
            # a malformed conversion stays unregistered; evaluation
            # will report the unit as unknown rather than guess
            pass

    def _reference_unit(self, reference):
        """pint unit named by a conversion's ``referenceUnit`` (#298).

        A symbol already in the unit map wins over pint's registry, so
        a reference to the library's dimension-one ``one`` resolves to
        the dimensionless unit and a reference to another
        model-declared unit chains over that unit.  A symbol declared
        without an actionable conversion stays unactionable.  Registry
        symbols parse exactly as before.
        """
        if reference in self.units:
            known = self.units[reference]
            if known is False:
                return None
            if isinstance(known, ureg.Quantity):
                return known.units
            return known
        try:
            return ureg.Unit(reference)
        except Exception:
            return None

    def _handle_constraint(self, node, qname, scope):
        expr = self._body_expression(node.get("body"))
        textual = self._body_textual_representations(node.get("body"))
        if expr is None and not textual:
            body = node.get("body")
            # Issue #227: a body that still owns an expression (a local
            # declaration's initializer) has no result expression of its
            # own — register it so check_constraints reports unknown
            # instead of silently dropping it.
            if _find_first(body, "OwnedExpression") is None:
                return
        dn = _declared_name(node.get("declaration")) or self._anon_name()
        self.constraints.append(("::".join(qname + (dn,)), expr, list(scope), textual))

    @staticmethod
    def _body_expression(body):
        """First OwnedExpression inside a constraint/calc body."""
        if not isinstance(body, dict):
            return None
        rem = _find_first(body, "ResultExpressionMember")
        if rem is not None:
            oe = rem.get("ownedRelatedElement")
            if isinstance(oe, dict) and oe.get("name") == "OwnedExpression":
                return oe
        # Issue #133: the result may also be bound directly on the return
        # parameter (`return y = 2;`), which the visitor emits as a
        # ReturnParameterMember holding a DefaultReferenceUsage with a value
        # part.  That member must win over the generic first-expression
        # fallback, otherwise an earlier attribute's value is returned.
        rpm = _find_first(body, "ReturnParameterMember")
        if rpm is not None:
            oe = _find_first(rpm, "OwnedExpression")
            if oe is not None:
                return oe
            # `return z;` *names* the result rather than binding it, so the
            # body's first expression (an unrelated attribute value) is not
            # the answer: resolve the named feature instead.
            ref = _return_reference_name(rpm)
            if ref:
                try:
                    return _parse_expression_text(ref)
                except EvaluationError:
                    pass
        # Issue #227: the last-resort lookup must not return a local
        # declaration's initializer (`attribute flag = true;`), which
        # turns a non-assertion body into pass/fail on the declared
        # value.  Only a bare expression outside a value part counts.
        return _Collector._bare_body_expression(body)

    @staticmethod
    def _bare_body_expression(node):
        """First OwnedExpression of *node* outside a value part (#227)."""
        if isinstance(node, list):
            for item in node:
                expr = _Collector._bare_body_expression(item)
                if expr is not None:
                    return expr
            return None
        if not isinstance(node, dict):
            return None
        if node.get("name") == "OwnedExpression":
            return node
        for key, value in node.items():
            if key in ("valuepart", "node"):
                # a declaration's initializer is not the body's result
                # (#227); Issue #301: neither is the body of an action
                # node.  `assign scratch := 7;` *supplies* the value 7 to
                # `scratch`, it does not return it (SysML 2.0 §7.19.2),
                # so an action node's nested expressions must not be
                # mistaken for the calculation's result expression.
                continue
            expr = _Collector._bare_body_expression(value)
            if expr is not None:
                return expr
        return None

    # -- calculation body statements (issue #300) --------------------------

    @staticmethod
    def _calc_steps(body):
        """Executable statements of a calculation body, in body order.

        A calculation body is a sequence of actions (SysML 2.0 §7.19),
        so its result expression is evaluated *after* the statements
        that precede it.  A local feature's initial value is therefore
        not the value the result expression reads when the body assigns
        to it (issue #300: ``attribute n := 0; for i in (2, 3) {
        assign n := n + i; } n`` is ``5``, not ``0``).

        Returns tuples describing the statements the evaluator can
        execute, in order:

        ``("assign", name, expr)``           ``assign name := expr;``
        ``("for", var, collection, steps)``  ``for var in (2, 3) { ... }``

        A statement whose effect cannot be executed but which could
        change a local is returned as ``("unsupported", label)``, so
        evaluation reports an unsupported result instead of a stale
        value.  Declaration members (``attribute n := 0;``) execute
        nothing: the collector already registers their value.
        """
        if not isinstance(body, dict):
            return []
        steps = []
        for part in _Collector._owned_items(body, "part", "parts"):
            for item in _Collector._owned_items(part, "item", "items"):
                steps.extend(_Collector._action_body_steps(item))
        return steps

    @staticmethod
    def _owned_items(container, *keys):
        """The child elements of ``container`` under any of ``keys``.

        The parse dict nests children under ``part``/``item``, the
        round-trip dict built by the grammar classes under
        ``parts``/``items``; a single child may be stored unwrapped.
        """
        if not isinstance(container, dict):
            return []
        for key in keys:
            found = container.get(key)
            if isinstance(found, list):
                return [i for i in found if isinstance(i, dict)]
            if isinstance(found, dict):
                return [found]
        return []

    @staticmethod
    def _action_body_steps(container):
        """Steps of the ``ActionBodyItem`` held by ``container``."""
        item = _Collector._action_body_item(container)
        if item is None:
            return []
        rel = item.get("ownedRelationship")
        members = rel if isinstance(rel, list) else [rel]
        steps = []
        for member in members:
            step = _Collector._member_step(member)
            if step is not None:
                steps.append(step)
        return steps

    @staticmethod
    def _action_body_item(container, depth=0):
        """The first ``ActionBodyItem`` at or under ``container``."""
        if not isinstance(container, dict) or depth > 4:
            return None
        if container.get("name") == "ActionBodyItem":
            return container
        for key in ("item", "items"):
            found = container.get(key)
            children = found if isinstance(found, list) else [found]
            for child in children:
                item = _Collector._action_body_item(child, depth + 1)
                if item is not None:
                    return item
        return None

    @staticmethod
    def _member_step(member):
        """The step for one body member, or None when it runs nothing."""
        if not isinstance(member, dict):
            return None
        if member.get("name") != "ActionNodeMember":
            # A declaration member (`attribute n := 0;`, `ref x;`)
            # declares a local; nothing executes for it.
            return None
        element = member.get("ownedRelatedElement")
        node = element.get("node") if isinstance(element, dict) else None
        if not isinstance(node, dict):
            return None
        label = node.get("name") or "action node"
        if label == "AssignmentNode":
            return _Collector._assignment_step(node)
        if label == "ForLoopNode":
            return _Collector._for_step(node)
        if _find_first(node, "AssignmentNode") is not None:
            # `if`/`while`/`perform`/... bodies are not executed; when
            # one assigns to a local, the result expression would read a
            # stale value, so the statement is reported, not skipped.
            return ("unsupported", str(label))
        return None

    @staticmethod
    def _assignment_step(node):
        """``("assign", name, expr)`` for an ``AssignmentNode``."""
        decl = node.get("declaration")
        if not isinstance(decl, dict):
            return ("unsupported", "AssignmentNode")
        if decl.get("target") is not None:
            # `assign a.b := ...` rebinds a feature of another
            # occurrence, not a body local: not executed.
            return ("unsupported", "AssignmentNode")
        chain = decl.get("ownedRelationship1")
        element = chain.get("memberElement") if isinstance(chain, dict) else None
        names = element.get("names") if isinstance(element, dict) else None
        if not isinstance(names, list) or len(names) != 1:
            return ("unsupported", "AssignmentNode")
        value = _find_first(decl.get("ownedRelationship2"), "OwnedExpression")
        if value is None:
            return ("unsupported", "AssignmentNode")
        return ("assign", names[0], value)

    @staticmethod
    def _for_step(node):
        """``("for", var, collection, steps)`` for a ``ForLoopNode``."""
        source = node
        if not isinstance(node.get("variable"), str):
            # the round-trip dict keeps the header on the declaration
            decl = node.get("declaration")
            if isinstance(decl, dict):
                source = decl
        variable = source.get("variable")
        collection = source.get("collection")
        if not isinstance(variable, str) or not isinstance(collection, str):
            return ("unsupported", "ForLoopNode")
        nested = []
        for item in _Collector._owned_items(node.get("body"), "item", "items"):
            nested.extend(_Collector._action_body_steps(item))
        return ("for", variable.strip(), collection.strip(), tuple(nested))

    @staticmethod
    def _body_textual_representations(body):
        """[(language, text), ...] from `rep language "..." /* ... */` bodies.

        The visitor places TextualRepresentation dicts at
        body.part[].item[].item.ownedRelationship[] (CalculationBodyPart ->
        CalculationBodyItem -> ActionBodyItem).
        """
        out = []
        if not isinstance(body, dict):
            return out
        for part in body.get("part") or []:
            if not isinstance(part, dict):
                continue
            for item in part.get("item") or []:
                if not isinstance(item, dict):
                    continue
                abi = item.get("item")
                if not isinstance(abi, dict) or abi.get("name") != "ActionBodyItem":
                    continue
                rel = abi.get("ownedRelationship")
                rels = (
                    rel
                    if isinstance(rel, list)
                    else ([rel] if isinstance(rel, dict) else [])
                )
                for r in rels:
                    if isinstance(r, dict) and r.get("name") == "TextualRepresentation":
                        text = str(r.get("body") or "")
                        # Strip the /* */ comment markers the lexer keeps.
                        if text.startswith("/*") and text.endswith("*/"):
                            text = text[2:-2].strip()
                        out.append((r.get("language") or "", text))
        return out


# ---------------------------------------------------------------------------
# evaluation pass
# ---------------------------------------------------------------------------

# precedence-chain level -> child-level key (grammar nesting)
_LEVEL_CHILD = [
    ("NullCoalescingExpression", "implies"),
    ("ImpliesExpression", "or"),
    ("OrExpression", "xor"),
    ("XorExpression", "and"),
    ("AndExpression", "equality"),
    ("EqualityExpression", "classification"),
    ("ClassificationExpression", "relational"),
    ("RelationalExpression", "range"),
    ("RangeExpression", "additive"),
    ("AdditiveExpression", "multiplicitive"),
    ("MultiplicativeExpression", "exponential"),
    ("ExponentiationExpression", "unary"),
    ("UnaryExpression", "extent"),
    ("ExtentExpression", "primary"),
]

_BOOL_OPS = {"and", "or", "xor"}
# `implies` (issue #233): the visitor stores the operator text in the
# paired operator/operand lists of ImpliesExpression, and boolean truth
# is material implication: false implies true, true implies false is not.
_IMPLY_OPS = {"implies"}
# ``===``/``!==`` are declared over ``Anything`` in the bundled library
# (BaseFunctions.kerml), so they accept occurrences as well as values.
_CMP_OPS = {"==", "!=", "<", "<=", ">", ">="}
_IDENTITY_OPS = {"==", "!=", "===", "!=="}
# SysML spells exponentiation `^`; `**` appears in programmatic dicts and
# in KerML-styled text (issue #33).
_ARITH_OPS = {"+", "-", "*", "/", "%", "**", "^"}


class _Occurrence:
    """An operand that names an occurrence instead of holding a value.

    A reference feature (``ref action sameAction [1] = original``) is not
    a value, so evaluating it alone raises "is a structure, not a value".
    Equality operands keep the instance node instead, so ``==``/``===``
    can compare occurrences by identity (issue #209).
    """

    __slots__ = ("node", "message", "unbound")

    def __init__(self, node, message, unbound=False):
        self.node = node
        self.message = message
        # Issue #232: set when the node is an unbound typed attribute
        # (declared but never assigned or bound to a value).
        self.unbound = unbound

    def __repr__(self):
        return f"<occurrence {self.node.qname}>"


def _is_typed_valueless(node):
    """True for a typed usage that has no value and no instance binding."""
    return bool(
        getattr(node, "usage", False)
        and node.type_name
        and not node.values
        and not node.instance_refs
    )


def _is_unbound_attribute(node):
    """Issue #232/#243: True for a typed feature with no value.

    An unbound attribute (declared but never assigned or bound) has a
    type, no collected values and no instance reference; it is a name
    whose value is missing, not a structure.
    """
    return _is_typed_valueless(node) and node.alias is None


def _unbound_attribute_message(node):
    """Issue #243: identify the missing value instead of the structure."""
    name = getattr(node, "name", None) or "operand"
    type_name = node.type_name or "feature"
    return f"'{name}' is an unbound {type_name} — it has no value in " "this context"


# Kinds that declare the case subject — the occurrence a case is run
# against.  The visitor emits ``subject target : Box`` as a usage whose
# meta-element is SubjectUsage, whatever the enclosing case.
_SUBJECT_KINDS = frozenset({"SubjectUsage"})


def _is_unbound_subject(node):
    """Issue #318: True for a case subject declared but never bound.

    A subject names the occurrence the case is invoked against.  Until a
    binding supplies it (``subject target : Box = box``) the occurrence
    itself is unknown, so collections derived from *its own* sub-usages
    (``subparts``, ``subitems``) have no definite size.  Features its
    declared type contributes stay evaluable — ``rack.sensor.reading``
    reads a declared default (#291) — so this is deliberately narrower
    than "unbound feature".
    """
    return (
        getattr(node, "kind", None) in _SUBJECT_KINDS
        and node.usage
        and node.type_name
        and not node.values
        and not node.instance_refs
        and node.alias is None
    )


def _unbound_subject_message(node):
    """Issue #318: report the unbound subject as a missing input."""
    name = getattr(node, "name", None) or "subject"
    type_name = node.type_name or "feature"
    return (
        f"'{name}' is an unbound subject of type {type_name} — it has "
        "no value in this context"
    )


class _Evaluator:
    """Evaluate OwnedExpression dicts against a namespace scope."""

    def __init__(
        self,
        scope,
        bindings=None,
        memo=None,
        types=None,
        calcs=None,
        units=None,
        timeline=None,
    ):
        # scope: innermost-first list of _Namespace
        self.scope = list(scope)
        self.bindings = dict(bindings or {})
        self.memo = {} if memo is None else memo
        self.types = types if types is not None else {}
        # qname string -> (result expr dict, scope namespaces, params)
        self.calcs = calcs if calcs is not None else {}
        # Issue #231: model-declared unit symbols -> pint Quantity
        # derived from the model's ConversionByConvention.  Issue #298:
        # a bare evaluator also starts from the library's
        # dimension-one unit.
        self.units = units if units is not None else _dimensionless_units()
        # Issues #287/#295: the caller's occurrence times for this run.
        # None means no temporal context was supplied, which the temporal
        # functions report as a missing input rather than a wrong answer.
        self.timeline = timeline
        self._calc_depth = 0
        # Issue #322: the annotated element of the metadata application
        # that binds this constraint's ``annotatedElement`` redefinition,
        # or None when the metadata definition is never applied.
        self.metadata_annotated = None
        # Issue #322: the metadata definition that owns this scope, if any.
        # ``annotatedElement`` is redefined only there, so the special
        # resolution below must not capture a model feature that merely
        # uses the same name outside a metadata definition.
        self.metadata_definition = None

    def _apply_unit(self, value, name):
        """Multiply a value by a unit, model-declared symbols first.

        Issue #231: a model-declared unit deliberately shadows pint's
        coincidental stock symbol (the declaration is explicit), while
        names unknown to both still raise via the stock registry.
        """
        unit = self.units.get(name)
        if unit is False:
            # The model declares this name but its conversion is not
            # actionable: refuse instead of guessing (#231).  The verdict
            # is UNSUPPORTED_EVALUATION (#257), not EVALUATION_ERROR: an
            # unevaluable conversion is outside the evaluation subset,
            # not a failure of an otherwise evaluable expression.
            raise UnsupportedExpressionError(
                f"Unit '{name}' is declared by the model without an "
                "actionable conversion \u2014 not using pint's coincidental "
                "stock symbol"
            )
        if unit is None:
            try:
                unit = ureg(name)
            except Exception as e:
                # Issue #259: quoted long unit names ('pound-force per
                # square inch (psi)') must resolve like their canonical
                # bundled registry entries; retry the normalized
                # spellings before declaring the unit unknown.
                for candidate in _unit_registry_name_candidates(name):
                    try:
                        unit = ureg(candidate)
                        break
                    except Exception:
                        continue
                if unit is None:
                    raise EvaluationError(f"Unknown unit '{name}': {e}") from e
        try:
            return value * unit
        except TypeError as e:
            # Issue #242: pint refuses the multiplicative use of a
            # non-multiplicative (offset) unit (°C, dB), but applying a
            # unit to a scalar is unambiguous — the bracket form
            # ``2 ['°C']`` means the Quantity 2 degC, and comparisons
            # over same-dimension quantities are well defined.  Only
            # construct the Quantity as a fallback so every multiplicative
            # behavior (#228) is untouched.
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                try:
                    return ureg.Quantity(value, unit)
                except Exception:
                    pass
            raise EvaluationError(f"Cannot apply unit '{name}': {e}") from e

    # -- name resolution -------------------------------------------------

    def resolve(self, names):
        """Resolve a dotted name (list of segments) to a value."""
        first, rest = names[0], list(names[1:])
        if first == "this":
            # ``this`` is the contextual occurrence that owns the
            # constraint (issue #208).  Without it ``this.n`` fell through
            # to the unknown-name path even though the bare ``n``
            # evaluated, because no contextual binding existed at all.
            context = self._context_namespace()
            if context is not None:
                return self._descend(context, rest, names)
        if first in self.bindings:
            if rest:
                # Issue #244: a calc parameter that received an
                # occurrence (an _Occurrence from the caller's scope)
                # supports feature chains into that occurrence's
                # structure; value bindings still cannot be chained.
                binding = self.bindings[first]
                node = binding.node if isinstance(binding, _Occurrence) else None
                if node is not None:
                    return self._descend(node, rest, names)
                raise UnknownNameError(
                    f"Cannot chain into binding '{first}' " f"({'.'.join(names)})"
                )
            return self.bindings[first]
        for ns in self.scope:
            if first in ns.values:
                # Issue #240: a bound reference feature
                # (``ref part x : Cell = b.c``) is both a initializer and
                # an occurrence name.  When the chain CONTINUES into it,
                # navigate the occurrence's structure through its
                # declared type instead of materializing the initializer.
                child = ns.children.get(first)
                # Issue #319: a feature bound to an occurrence
                # (``subject target : Box = box``) *is* that occurrence,
                # so a continuing chain must navigate the bound
                # occurrence's structure, exactly as ``_find_feature``
                # does for a nested name.  The declared type is only the
                # stand-in for a feature nothing binds (#240).
                bound = ns.instance_refs.get(first)
                if rest and bound:
                    node = self._node_for_path(bound)
                    if node is not None:
                        return self._descend(node, rest, names)
                if rest and child is not None and child.type_name:
                    return self._descend(child, rest, names)
                return self._use_value(ns, first, rest, names)
            if first in ns.children:
                return self._descend(ns.children[first], rest, names)
            # Issue #343: a derived collection (``subactions``,
            # ``subparts``, ``subitems``) is declared by no namespace in
            # the model — it belongs to the occurrence the constraint is
            # evaluated on (``this``), so the member sweep above can
            # never see it.  Resolve the bare spelling through that same
            # occurrence's feature set, exactly as ``this.subactions``.
            if not rest:
                collection = self._composite_collection(ns, first)
                if collection is not None:
                    return collection
        # Issue #308: an imported name is visible exactly like a local
        # member, so it must be consulted before the "defined somewhere
        # in the model" fallbacks below.  Otherwise an unrelated
        # same-named feature nested under a part usage makes the lookup
        # ambiguous even though the import names the intended one.
        imported = self._imported_member(first)
        if imported is not None:
            child = imported.children.get(first)
            if rest and child is not None and child.type_name:
                return self._descend(child, rest, names)
            if first in imported.values:
                return self._use_value(imported, first, rest, names)
            return self._descend(child, rest, names)
        # type fallback: the first segment may name a definition
        tnode = self.types.get(first)
        if tnode is not None:
            return self._descend(tnode, rest, names)
        # global fallback: the name may be defined in an unrelated
        # namespace (e.g. evaluating a what-if expression at package
        # level).  Use it only when unambiguous.
        hits = [ns for ns in self._all_namespaces() if first in ns.values]
        if len(hits) == 1:
            return self._use_value(hits[0], first, rest, names)
        if len(hits) > 1:
            raise UnknownNameError(
                f"Ambiguous name '{first}' — defined in "
                f"{sorted('::'.join(ns.qname + (first,)) for ns in hits)}"
            )
        # Instance fallback (gap 4): ``first`` may name a structure
        # feature such as ``vehicle`` in ``vehicle.a.m0``, which is not
        # in the element scope but is unique in the model.  Same
        # uniqueness rule as for values.
        node_hits = [ns for ns in self._all_namespaces() if first in ns.children]
        if len(node_hits) == 1:
            return self._descend(node_hits[0].children[first], rest, names)
        if len(node_hits) > 1:
            raise UnknownNameError(
                f"Ambiguous name '{first}' — defined in "
                f"{sorted('::'.join(ns.qname + (first,)) for ns in node_hits)}"
            )
        # Glued-text fallback: the visitor collapses some complex operands
        # (e.g. ``mass / 4 [kg]`` with a unit bracket) into a single
        # QualifiedName string.  If the "name" looks like an expression,
        # re-parse and evaluate it in the current scope (same strategy as
        # ``const_fold`` in semantic.py).
        if first and _looks_like_expression(first):
            value = self._evaluate_glued(first)
            if value is not None:
                return value
        # Issue #252: a glued "name" that carries a collection literal
        # or sequence operations is an unsupported FORM, not an unknown
        # identifier — report the operation specifically.
        diagnosis = _unsupported_collection_diagnosis(first)
        if diagnosis:
            raise UnsupportedExpressionError(f"Unsupported evaluation: {diagnosis}")
        raise UnknownNameError(
            f"Unknown name '{'.'.join(names)}' — available: "
            f"{sorted(self._available_names())}"
        )

    def _all_namespaces(self):
        seen = set()
        stack = [ns for ns in self.scope]
        while stack:
            ns = stack.pop()
            if id(ns) in seen:
                continue
            seen.add(id(ns))
            yield ns
            stack.extend(ns.children.values())

    def _context_namespace(self):
        """The occurrence a constraint's ``this`` refers to (issue #208).

        The scope chain is innermost-first, so the first usage node
        stands for the occurrence that owns the expression.  A constraint
        declared directly in a definition body has no enclosing usage,
        so an instance of that definition (``self.types``) is the
        context.  Packages and anonymous wrappers are not occurrences,
        so a package-level ``this`` stays unevaluable.
        """
        for ns in self.scope:
            if ns.usage:
                return ns
        for ns in self.scope:
            if ns.definition:
                return ns
        return None

    def _use_value(self, ns, name, rest, full_names):
        """Use a feature's value, following an instance binding if any.

        ``part a : Stage = s1;`` makes ``a`` an alias for ``s1``, so a
        chain through ``a`` continues in ``s1``'s instance features.
        """
        target = ns.instance_refs.get(name)
        if target:
            node = self._node_for_path(target)
            if node is not None:
                return self._descend(node, rest, full_names)
        if not rest:
            return self._materialize_in(ns, ns.values[name], full_names)
        value = self._materialize_in(ns, ns.values[name], full_names)
        collected = self._collection_chain(value, rest, full_names)
        if collected is not None:
            return collected
        raise UnknownNameError(
            f"Cannot chain into value '{name}' "
            f"({'.'.join(str(n) for n in full_names)})"
        )

    def _node_for_path(self, path, _seen=None):
        """Resolve a feature name path to an instance node, if any.

        Issue #284: a path headed by ``this`` starts at the enclosing
        occurrence — the same context :meth:`resolve` gives a
        constraint's ``this`` — so a calculation argument spelled
        ``this`` binds the occurrence instead of failing as a
        structure.  Without a context the path resolves to nothing, so
        an unbound occurrence context stays a clean diagnostic rather
        than silently naming the model root.

        Issue #291: a feature bound to another occurrence (``proxy =
        rack.sensor``, ``named : Sensor = rack.sensor``) names that
        occurrence, so the registered binding wins over the feature's
        own — otherwise empty or type-only — namespace; without it a
        chain into the alias stops at the alias instead of walking the
        structure it is bound to.
        """
        if not path:
            return None
        node = None
        if path[0] == "this":
            node = self._context_namespace()
            if node is None:
                return None
        if node is None:
            for ns in self.scope:
                bound = ns.instance_refs.get(path[0])
                if bound and bound != path:
                    seen = set() if _seen is None else _seen
                    if path[0] not in seen:
                        node = self._node_for_path(bound, seen | {path[0]})
                        if node is not None:
                            break
                if path[0] in ns.children:
                    node = ns.children[path[0]]
                    break
                if path[0] in ns.values:
                    node = self._node_for_path(
                        ns.instance_refs.get(path[0]) or (), _seen
                    )
                    if node is not None:
                        break
        if node is None:
            node = self.types.get(path[0])
        if node is None:
            # the reference may point at a sibling instance outside the
            # current element scope (``vehicle::a.m0`` evaluated at
            # package level); accept it only when unambiguous
            hits = [ns for ns in self._all_namespaces() if path[0] in ns.children]
            if len(hits) == 1:
                node = hits[0].children[path[0]]
        if node is None:
            return None
        for seg in path[1:]:
            # Issue #306: identity resolution asks "does this path denote
            # a single occurrence?", not "what does this chain select".
            # A collection-typed feature along the way has no single
            # occurrence to name, so the multiplicity diagnostic raised
            # by value selection does not apply here — report "no single
            # node" instead and let the caller fall back to the feature's
            # own value.
            try:
                hit = self._find_feature(node, seg, path)
            except EvaluationError:
                return None
            if hit is None or hit[0] != "child":
                return None
            node = hit[1]
        return node

    def _alias_node(self, node):
        """Structure an alias path denotes in the aliasing element.

        ``local :>> original`` records the one-segment target
        ``original`` — a feature *inherited* from the redefined
        definition.  It must resolve lexically from the aliasing
        element, through its declared type and ``:>`` supertypes,
        before any global search runs; otherwise an unrelated
        same-named feature elsewhere makes the lookup ambiguous and the
        redefining feature unevaluable (issue #279).
        """
        path = node.alias
        if not path:
            return None
        for ns in self._alias_context(node):
            found = self._member_node(ns, path[0])
            if found is None:
                continue
            for seg in path[1:]:
                found = self._member_node(found, seg)
                if found is None:
                    return None
            return found
        return None

    def _alias_context(self, node):
        """Namespaces an alias is resolved in, innermost first."""
        owner = getattr(node, "parent", None)
        seen = set()
        for ns in [owner] + list(self.scope):
            if ns is None or id(ns) in seen:
                continue
            seen.add(id(ns))
            yield ns

    def _member_node(self, ns, seg):
        """Structure feature *seg* declared in or inherited by *ns*.

        Identity lookups name a feature, not a selected value, so no
        multiplicity check applies here (issue #279).
        """
        stack = [ns]
        seen = set()
        while stack:
            cur = stack.pop()
            if cur is None or id(cur) in seen:
                continue
            seen.add(id(cur))
            if seg in cur.children:
                return cur.children[seg]
            for name in self._related_type_names(cur):
                tdef = self._type_node(name)
                if tdef is not None:
                    stack.append(tdef)
        return None

    @staticmethod
    def _related_type_names(ns):
        """Type names *ns* is declared as or specializes."""
        names = []
        if ns.type_name:
            names.append(ns.type_name)
        for path in ns.supertypes:
            if path and path[-1]:
                names.append(path[-1])
        return names

    def _type_node(self, name):
        """Namespace a type name denotes, or ``None``.

        ``self.types`` holds definitions the collector registered by
        bare name, and an action or state definition is not among them
        (its node carries ``declaration``/``body`` directly, so the
        collector never treats it as a definition container).  Fall back
        to resolving the name path through the enclosing namespaces so
        an inherited feature stays reachable, as in issue #279.
        """
        if not name:
            return None
        text = str(name)
        node = self.types.get(text.rpartition("::")[2])
        if node is not None:
            return node
        parts = tuple(p for p in text.split("::") if p)
        return self._node_for_path(parts) if parts else None

    def _find_feature(self, ns, seg, full_names):
        """Locate one chain segment in an instance node's feature set.

        Returns ``(kind, payload, owner)`` — ``kind`` is ``"value"`` for
        a scalar feature (payload is the stored entry) or ``"child"``
        for a structure feature (payload is its namespace) — or None.
        Inherited features are searched in the declared type and its
        ``:>`` supertypes.
        """
        if seg in ns.values:
            target = ns.instance_refs.get(seg)
            if target:
                node = self._node_for_path(target)
                if node is not None:
                    return ("child", node, ns)
            return ("value", ns.values[seg], ns)
        if seg in ns.children:
            child = ns.children[seg]
            self._check_multiplicity(child, seg, full_names, owner=ns)
            return ("child", child, ns)
        if ns.type_name:
            # Issue #345: ``part box : B::Box`` names its definition
            # outright, so the bare-name table (first registration wins)
            # must not decide which ``Box`` the feature set comes from.
            tdef = (
                self.types.get(ns.type_name)
                if len(ns.type_path) < 2
                else _declared_type_namespace(ns, self.types)
            )
            if tdef is not None and tdef is not ns:
                hit = self._find_inherited(tdef, seg, full_names, set())
                if hit is not None:
                    return hit
        # Issue #290: ``subparts``/``subitems`` are derived from the
        # occurrence's own and inherited composite sub-usages, so no
        # model declares them; every item and part inherits them from
        # the standard library.
        items = self._composite_collection(ns, seg)
        if items is None:
            return None
        return ("value", items, ns)

    def _lineage(self, ns, seen=None):
        """Model definitions and library types *ns* specializes.

        Follows ``:>`` supertypes transitively, so a two-level chain
        (``Assembly :> Base :> Root``) reaches ``Root`` and not just its
        parent, and adds the standard-library base each definition kind
        implicitly specializes (``part def`` → ``Parts::Part``), which
        is how a definition with no explicit ``:>`` still inherits the
        library's features.  Returns ``(definitions, library_names)``,
        nearest first; *seen* guards against specializing cycles.
        """
        seen = set() if seen is None else seen
        names = []
        if ns.type_name:
            names.append(ns.type_name)
        names.extend(
            "::".join(str(part) for part in part_tuple) for part_tuple in ns.supertypes
        )
        if ns.definition:
            base = implied_library_base(ns.kind)
            if base is not None:
                names.append(base)
        defs, libs = [], []
        for name in names:
            leaf = name.rpartition("::")[2]
            if not leaf or leaf in seen:
                continue
            seen.add(leaf)
            tdef = self.types.get(leaf)
            if tdef is None:
                libs.append(name)
                continue
            defs.append(tdef)
            sub_defs, sub_libs = self._lineage(tdef, seen)
            defs.extend(sub_defs)
            libs.extend(sub_libs)
        return defs, libs

    def _composite_collection(self, ns, seg):
        """The standard library's derived composite collections (#290).

        ``Items::Item::subparts`` and ``Items::Item::subitems`` hold an
        item's composite sub-usages — its own and the ones its
        definition's lineage contributes — so a required subpart
        (``part unitA : Module[1]``) makes the collection nonempty
        (SysML 2.0 §8.4.7).

        Returns a sequence of the sub-usages, or None when *seg* is not
        one of these collections or when the occurrence's lineage does
        not inherit it, so an undeclared name keeps its unknown-name
        diagnostic.
        """
        kinds = _LIBRARY_COLLECTIONS.get(seg)
        if kinds is None:
            return None
        defs, libs = self._lineage(ns)
        composite = ns.usage or ns.definition
        if not composite and _COLLECTION_OWNER_KINDS.get(seg):
            # Issue #326: an action usage whose kind owns ``subactions``
            # is a composite occurrence even when the collector recorded
            # it as a plain container (``ActionUsage`` usages such as
            # ``action job : Job`` do not set ``usage``).
            composite = any(
                node.kind in _COLLECTION_OWNER_KINDS[seg]
                for node in (ns,) + tuple(defs)
            )
        if not composite:
            return None
        if not self._inherits_collection(seg, ns, defs, libs):
            return None
        if _is_unbound_subject(ns):
            # Issue #318: this collection enumerates the sub-usages of
            # the occurrence itself, and a case subject *is* an
            # occurrence supplied when the case runs.  Until something
            # binds it the count is unknown — not zero — even though the
            # declared type's features stay evaluable (#291).
            raise EvaluationError(_unbound_subject_message(ns))
        items, seen, present = [], set(), set()
        shadowed = set()
        for owner in (ns,) + tuple(defs):
            # Issue #320: a ``:>>`` redefinition renames an inherited
            # member (`part drive : Motor :>> motor`), so the replaced
            # name belongs to the redefining feature and must not be
            # counted a second time from the declaration it shadows.
            for name, child in owner.children.items():
                if child.kind not in kinds or not child.redefines:
                    continue
                # only the redefined member's own name is taken over
                target = child.redefines[-1]
                if target != name:
                    shadowed.add(target)
            for name, child in owner.children.items():
                # a locally declared subpart shadows the inherited one
                if name in seen or name in shadowed or child.kind not in kinds:
                    continue
                seen.add(name)
                # Issue #312: a value binding fixes how many occurrences
                # the feature contributes, so it outranks the declared
                # lower bound (`part m : Module[0..*] = (a, b)` composes
                # two parts, not none).
                bound = self._bound_occurrences(owner, name)
                if bound is not None:
                    # ... and the parts it names are the same parts, so
                    # one already composed stays counted once
                    for occ in bound:
                        if id(occ.node) in present:
                            continue
                        present.add(id(occ.node))
                        items.append(occ)
                    continue
                if id(child) in present:
                    # another feature's binding already composes it
                    continue
                present.add(id(child))
                message = (
                    f"'{'.'.join(str(n) for n in child.qname)}' "
                    "is a structure, not a value"
                )
                for _ in range(self._declared_count(child)):
                    items.append(_Occurrence(child, message))
        return items

    @staticmethod
    def _inherits_collection(seg, ns, defs, libs):
        """Whether *ns* inherits the derived collection *seg* (#290/#326).

        Library lineage decides for the collections the semantic layer
        models (``subparts``/``subitems``); a collection named in
        :data:`_COLLECTION_OWNER_KINDS` is additionally admitted for an
        occurrence whose own or definition's kind owns it, because the
        library feature table does not spell those derived names out.
        """
        if any(seg in inherited_library_features(name) for name in libs):
            return True
        owners = _COLLECTION_OWNER_KINDS.get(seg)
        if not owners:
            return False
        return any(node.kind in owners for node in (ns,) + tuple(defs))

    def _bound_occurrences(self, owner, name):
        """Occurrences named by a feature's value binding (issue #312).

        Returns the bound occurrences in binding order, or None when the
        feature carries no value binding or the binding is not a
        sequence of occurrences (``default null``, an unsupported
        expression), so the caller keeps the declared-count fallback.

        The binding is evaluated in the scope that declares it, like any
        other feature initializer (issue #307), so ``(a, b)`` names the
        declaring definition's ``a`` and ``b``.
        """
        entry = owner.values.get(name)
        if not isinstance(entry, tuple) or entry[0] not in ("expr", "calc"):
            return None
        try:
            value = self._materialize_in(owner, entry, owner.qname + (name,))
        except UnknownNameError as exc:
            # A binding that names one occurrence (`= spare`) is a
            # structure in value position, exactly as in a collection
            # literal (#294), so keep the occurrence it names.
            if "is a structure, not a value" not in str(exc):
                return None
            node = self._occurrence_node(entry[1])
            if node is None:
                return None
            return [_Occurrence(node, str(exc))]
        except (EvaluationError, RecursionError):
            return None
        if isinstance(value, _Occurrence):
            return [value]
        if isinstance(value, _Namespace):
            value = [value]
        if not isinstance(value, list):
            return None
        bound = []
        for item in value:
            if isinstance(item, _Occurrence):
                bound.append(item)
            elif isinstance(item, _Namespace):
                message = (
                    f"'{'.'.join(str(n) for n in item.qname)}' "
                    "is a structure, not a value"
                )
                bound.append(_Occurrence(item, message))
            else:
                return None
        return bound

    @staticmethod
    def _declared_count(child):
        """Instances a composite sub-usage contributes (issue #311).

        The multiplicity's lower bound is the number of instances the
        usage declares, so a collection that may be empty contributes
        none: ``Module[*]``, ``Module[0..3]`` and ``Module[0]`` add
        nothing to ``subparts``, while a required subpart (no
        multiplicity, ``[1]``, ``[1..*]``) contributes one and ``[3]``
        contributes three.
        """
        bounds = child.multiplicity
        if not bounds:
            return 1
        lower = bounds[0]
        if isinstance(lower, int):
            return lower
        return 1

    def _find_inherited(self, tdef, seg, full_names, seen):
        """Feature lookup through a definition and its ``:>`` supertypes."""
        if id(tdef) in seen:
            return None
        seen.add(id(tdef))
        if seg in tdef.values:
            target = tdef.instance_refs.get(seg)
            if target:
                node = self._node_for_path(target)
                if node is not None:
                    return ("child", node, tdef)
            return ("value", tdef.values[seg], tdef)
        if seg in tdef.children:
            child = tdef.children[seg]
            self._check_multiplicity(child, seg, full_names, owner=tdef)
            return ("child", child, tdef)
        found = []
        for supertype in tdef.supertypes:
            node = self.types.get(supertype[-1])
            if node is None:
                continue
            hit = self._find_inherited(node, seg, full_names, seen)
            if hit is not None:
                found.append((supertype[-1], hit))
        if len(found) > 1:
            raise EvaluationError(
                f"Feature '{seg}' has conflicting definitions in the "
                f"supertypes of '{tdef.name}' "
                f"({', '.join(sorted(name for name, _ in found))}) — "
                "multiplicity-1 selection is ambiguous"
            )
        return found[0][1] if found else None

    def _check_multiplicity(self, child, seg, full_names, owner=None):
        """Guard single-value selection on a structure feature.

        A feature may stand in for a value only when its multiplicity
        admits exactly one instance: a single instance is selected in
        declaration order, a finite upper bound of two or more (which
        would need a collection) is an error, and a zero upper bound
        selects nothing.  An unbounded upper does not establish a
        single operand either (issue #277): ``[2..*]`` can never
        supply exactly one value, and for ``[*]`` the declaration
        alone does not establish how many values exist, so a
        single-value selection is refused unless the feature is bound
        to one identified instance (``feature = s1`` recorded in the
        owning namespace's instance refs).
        """
        bounds = child.multiplicity
        if bounds is None:
            return
        lower, upper = bounds
        path_text = "'" + ".".join(str(n) for n in (full_names or ())) + "'"
        if upper == 0:
            raise EvaluationError(
                f"Feature '{seg}' has multiplicity 0 — "
                f"no value to select in "
                f"{path_text}"
            )
        if upper is not None and upper > 1:
            raise EvaluationError(
                f"Feature '{seg}' has multiplicity "
                f"[{lower}..{upper}] — cannot select a single value in "
                f"{path_text}"
            )
        if upper is not None:
            return
        # Issue #277: unbounded upper — the verdict must be unevaluable
        # with a multiplicity diagnostic, not a node-identity Boolean.
        if owner is not None and seg in owner.instance_refs:
            return
        if lower > 1:
            raise EvaluationError(
                f"Feature '{seg}' has multiplicity [{lower}..*] — "
                f"cannot supply exactly one value in "
                f"{path_text}"
            )
        raise EvaluationError(
            f"Feature '{seg}' has unbounded multiplicity "
            f"[{lower}..*] — the declaration alone does not establish "
            f"how many values exist, so no single value can be "
            f"selected in {path_text}"
        )

    def _collection_chain(self, value, rest, full_names):
        """Follow a feature chain through a collection of occurrences.

        KerML 1.0 §7.4.9.3: navigating a feature whose value collects
        several occurrences collects the remainder of the chain over
        each of them, preserving order (issue #294).  Returns ``None``
        when *value* is not a collection of occurrences, so the caller
        keeps its own diagnostic.
        """
        if not isinstance(value, list) or not value:
            return None
        nodes = []
        for item in value:
            node = item.node if isinstance(item, _Occurrence) else item
            if not isinstance(node, _Namespace):
                return None
            nodes.append(node)
        collected = []
        for node in nodes:
            result = self._descend(node, rest, full_names)
            if isinstance(result, list):
                collected.extend(result)
            else:
                collected.append(result)
        return collected

    def _descend(self, node, rest, full_names):
        """Walk remaining chain segments through namespace nodes."""
        current = node
        for i, seg in enumerate(rest):
            hit = self._find_feature(current, seg, full_names)
            if hit is None:
                raise UnknownNameError(
                    f"Unknown name "
                    f"'{'.'.join(str(n) for n in full_names)}' "
                    f"(no '{seg}' in scope)"
                )
            kind, payload, owner = hit
            if kind == "value":
                if i == len(rest) - 1:
                    return self._materialize_in(owner, payload, full_names)
                value = self._materialize_in(owner, payload, full_names)
                collected = self._collection_chain(value, rest[i + 1 :], full_names)
                if collected is not None:
                    return collected
                raise UnknownNameError(
                    f"Cannot chain into value '{seg}' "
                    f"({'.'.join(str(n) for n in full_names)})"
                )
            current = payload
        raise UnknownNameError(
            f"'{'.'.join(str(n) for n in full_names)}' is a structure, " "not a value"
        )

    def _materialize(self, entry, full_names):
        if not isinstance(entry, tuple):
            return entry
        kind, payload = entry
        if kind == "value":
            return payload
        key = ("lazy", id(payload))
        if key in self.memo:
            v = self.memo[key]
            if v is _IN_PROGRESS:
                raise EvaluationError(
                    "Circular value dependency evaluating "
                    f"'{'.'.join(str(n) for n in full_names or [])}'"
                )
            return v
        self.memo[key] = _IN_PROGRESS
        try:
            return self.evaluate(payload)
        finally:
            self.memo.pop(key, None)

    def _materialize_in(self, owner, entry, full_names):
        """Materialize a feature value in the scope of its own instance.

        A value declared inside an instance (``vehicle.combined``) must
        see its sibling features (``a.m0``), so it is evaluated with that
        instance on the scope chain instead of the caller's scope.

        Issue #307: collected entries arrive as ``("expr", dict)`` (and
        ``("calc", dict)``) — never ``("lazy", ...)``, so the scope
        substitution below never ran and every feature initializer was
        evaluated in the *caller's* scope.  A collection literal such as
        ``(a, b)`` declared in one definition then resolved against
        whatever same-named parts were visible at the call site, which
        is why an unrelated definition's ``a`` made it ambiguous.
        Already-materialized ``("value", v)`` entries stay untouched.
        """
        if owner is None or not isinstance(entry, tuple) or entry[0] == "value":
            return self._materialize(entry, full_names)
        payload = entry[1]
        key = ("lazy", id(payload), id(owner))
        if key in self.memo:
            value = self.memo[key]
            if value is _IN_PROGRESS:
                raise EvaluationError(
                    "Circular value dependency evaluating "
                    f"'{'.'.join(str(n) for n in full_names or [])}'"
                )
            return value
        saved = self.scope
        self.scope = _namespace_scope(owner)
        self.memo[key] = _IN_PROGRESS
        try:
            return self.evaluate(payload)
        finally:
            self.memo.pop(key, None)
            self.scope = saved

    def _available_names(self):
        names = set(self.bindings)
        for ns in self.scope:
            names |= set(ns.values)
            names |= set(ns.children)
        return names

    # -- expression evaluation -------------------------------------------

    def evaluate(self, node):
        if not isinstance(node, dict):
            raise EvaluationError(f"Cannot evaluate {node!r}")
        name = node.get("name")
        if name == "OwnedExpression":
            return self.evaluate(node.get("expression"))
        if name == "ConditionalExpression":
            return self._eval_conditional(node)
        for level, child_key in _LEVEL_CHILD:
            if name == level:
                return self._eval_chain(node, child_key)
        if name == "PrimaryExpression":
            return self._eval_primary(node)
        if name == "BaseExpression":
            return self._eval_base(node)
        if isinstance(name, str) and name.endswith("ExpressionReference"):
            # Standalone parses wrap right-hand boolean operands in
            # ``EqualityExpressionReference → EqualityExpressionMember →
            # EqualityExpression``; unwrap one level.
            rel = node.get("ownedRelationship") or {}
            inner = rel.get("ownedRelatedElement")
            if isinstance(inner, dict):
                return self.evaluate(inner)
            raise EvaluationError(f"Empty {name}")
        if name == "SequenceExpression":
            oe = node.get("ownedRelationship")
            return self.evaluate(oe) if isinstance(oe, dict) else None
        if name in ("LiteralInteger", "LiteralReal"):
            return _parse_number(node.get("value"))
        if name == "LiteralBoolean":
            return str(node.get("value")).strip().lower() == "true"
        if name == "LiteralString":
            v = node.get("value", "")
            return v.strip('"') if isinstance(v, str) else v
        if name == "LiteralInfinity":
            return math.inf
        if name == "LiteralNull":
            return None
        raise UnsupportedExpressionError(f"Unsupported expression construct: {name}")

    def _eval_conditional(self, node):
        operator = node.get("operator")
        operand = node.get("operand")
        # Structured shape: operator list carries the if/else markers and
        # operand carries [condition, then-expression, else-expression]
        # (the visitor currently emits ternaries as glued text, so this
        # shape mainly arises from programmatically built dicts).
        if (
            isinstance(operator, list)
            and len(operator) >= 2
            and isinstance(operand, list)
            and len(operand) >= 3
        ):
            cond = self.evaluate(operand[0])
            if not isinstance(cond, bool):
                raise EvaluationError(
                    "conditional condition must be boolean, got "
                    f"{type(cond).__name__}: {cond!r}"
                )
            return self.evaluate(operand[1] if cond else operand[2])
        if operator:
            raise UnsupportedExpressionError(
                "unsupported conditional operator shape "
                f"({operator!r} with {len(operand or [])} operand(s)) — "
                "the evaluator supports 'if <cond> ? <then> else <else>'"
            )
        if isinstance(operand, list) and operand:
            return self.evaluate(operand[0])
        raise EvaluationError("Empty conditional expression")

    def _eval_chain(self, node, child_key):
        child = node.get(child_key)
        if not isinstance(child, dict):
            raise EvaluationError(f"Malformed {node.get('name')} (no {child_key})")
        ops = node.get("operation") or []
        first_op = ops[0].get("operator") if ops else None
        result = self._eval_operand(child, first_op)
        for op in ops:
            operator = op.get("operator")
            operand = self._eval_operand(op.get("operand"), operator)
            result = _apply_binary(operator, result, operand)
        # UnaryExpression carries its operator as a plain string ("not",
        # "-", "+") applying to the extent value.
        if node.get("name") == "UnaryExpression":
            op = node.get("operator")
            if isinstance(op, str) and op.strip():
                result = _apply_unary(op.strip(), result)
        # ExponentiationExpression carries its operators in paired
        # operator/operand lists instead of an operation list.
        if node.get("name") == "ExponentiationExpression":
            for operator, operand in zip(
                node.get("operator") or [], node.get("operand") or []
            ):
                result = _apply_binary(operator, result, self.evaluate(operand))
        # Issue #233: OrExpression/XorExpression/ImpliesExpression carry
        # their operators in the same paired operator/operand lists, with
        # an empty operation list — the loop above therefore evaluated
        # only the first operand and returned it as the whole chain's
        # result (`false or true` used to come out False, and
        # `false implies true` still evaluates only its first operand).
        if node.get("name") in ("OrExpression", "XorExpression", "ImpliesExpression"):
            for operator, operand in zip(
                node.get("operator") or [], node.get("operand") or []
            ):
                result = _apply_binary(operator, result, self.evaluate(operand))
        return result

    def _eval_operand(self, expr, operator=None):
        """Evaluate a chain operand, keeping occurrence references.

        A reference feature is a name for an occurrence, not a value, so
        evaluating it on its own raises "is a structure, not a value".
        Equality operands keep the instance node instead of failing, so
        ``==``/``===`` can compare occurrences by identity (issue #209).
        Only the identity operators tolerate that diagnostic: for every
        other operator it propagates unchanged, so plain chains into
        structures still raise (the gap 4 contract) — except that an
        UNBOUND feature (issue #243) names its missing value instead of
        being called a structure.  The rewrite fires only when an
        operator is actually present: ``operator=None`` is plain spine
        recursion with no operator context, and its failure must stay
        the original UnknownNameError so outer operand wrapping (equality
        chains, calc arguments) keeps catching it.  Any other diagnostic
        is left exactly as it was.
        """
        try:
            return self.evaluate(expr)
        except UnknownNameError as exc:
            if "is a structure, not a value" not in str(exc):
                raise
            node = self._occurrence_node(
                expr, check_multiplicity=operator in _IDENTITY_OPS
            )
            if node is None:
                raise
            # Issue #232: an unbound typed attribute (declared but never
            # assigned or bound) reaches the comparison as an occurrence
            # flagged unbound; _apply_identity decides the verdict there
            # (same node stays identity-decidable, any other comparison
            # is undecidable — never False, never a silent pass).
            if operator not in _IDENTITY_OPS:
                # Issue #243: for a real non-identity operator an
                # unbound feature has nothing to compare — name the
                # missing value instead of the structure.  Issue #344:
                # the unbound feature may be the redefinition itself,
                # which the alias chase replaced with its untyped base.
                if operator is not None:
                    missing = self._unbound_declaration(expr, node)
                    if missing is not None:
                        raise EvaluationError(
                            _unbound_attribute_message(missing)
                        ) from exc
                raise
            occ = _Occurrence(node, str(exc))
            if _is_unbound_attribute(node):
                occ.unbound = True
            return occ

    def _occurrence_node(self, expr, check_multiplicity=False):
        """Instance node a plain feature reference denotes, or ``None``.

        With ``check_multiplicity`` the resolved node must itself stand
        for a single value (issue #277): the scope-chain lookup used for
        bare paths skips :meth:`_check_multiplicity`, so without this
        replay an unbounded or multivalued feature is compared by
        node identity instead of reported unevaluable.
        """
        names = _occurrence_name_path(expr)
        if not names:
            return None
        node = self._node_for_path(names)
        if node is None:
            return None
        seen = set()
        while node.alias:
            if id(node) in seen:
                return None
            seen.add(id(node))
            target = self._alias_node(node)
            if target is None:
                target = self._node_for_path(node.alias)
            if target is None:
                return None
            node = target
        if check_multiplicity:
            self._check_multiplicity(
                node, names[-1], names, owner=getattr(node, "parent", None)
            )
        return node

    def _unbound_declaration(self, expr, node):
        """The feature that names a missing value, or ``None`` (#344).

        ``attribute reading : Integer :>> raw`` declares its type on the
        redefinition but carries no value, so the alias chase in
        :meth:`_occurrence_node` lands on the untyped base ``raw`` — a
        node with neither type nor value, which is not an unbound
        attribute and therefore reads as a structure.  The declaration
        is the typed feature whose value is missing, so the diagnostic
        names that one; identity comparisons keep the chased node
        (issue #276), only the message is reattributed.
        """
        if _is_unbound_attribute(node):
            return node
        names = _occurrence_name_path(expr)
        if not names:
            return None
        declaration = self._node_for_path(names)
        if declaration is None or declaration is node:
            return None
        if _is_typed_valueless(declaration) and declaration.redefines:
            return declaration
        return None

    def _eval_primary(self, node):
        base = node.get("base")
        if not isinstance(base, dict):
            raise EvaluationError("PrimaryExpression without base")

        # feature chains (. / ->) via ownedRelationship1/2 — resolve the
        # combined dotted name directly (evaluating the base alone would
        # fail for structure references like ``wheels.radius``).
        names = self._chain_names(node)
        if names:
            base_parts = _base_reference_names(base)
            if base_parts is None:
                raise UnsupportedExpressionError(
                    "feature chains on non-reference values"
                )
            return self.resolve(base_parts + names)

        value = self.evaluate(base)

        # unit suffix: value [unit]
        operator = node.get("operator") or []
        operand = node.get("operand") or []
        if "[" in operator and operand:
            unit_name = _unit_name_from(operand[0])
            if unit_name:
                try:
                    # Issues #228/#231: model-declared units first; a
                    # non-unitifiable value (a glued comparison) is not
                    # multiplied — the bracket belongs to one operand.
                    value = self._apply_unit(value, unit_name)
                except UnsupportedExpressionError:
                    # Issue #257: an unactionable declared unit is
                    # outside the evaluation subset — keep the verdict
                    # UNSUPPORTED_EVALUATION, do not rewrap as an error.
                    raise
                except Exception as e:
                    raise EvaluationError(f"Unknown unit '{unit_name}': {e}") from e
        return value

    @staticmethod
    def _chain_names(primary):
        names = []
        for key in ("ownedRelationship1", "ownedRelationship2"):
            rel = primary.get(key)
            # rel may be a dict, a list of dicts, and the chain member
            # may sit directly on the item or one level down (ANTLR
            # shape varies between emits).
            candidates = rel if isinstance(rel, list) else [rel]
            for rel_item in candidates:
                if not isinstance(rel_item, dict):
                    continue
                member = rel_item
                if member.get("name") != "FeatureChainMember":
                    member = member.get("ownedRelationship")
                    if isinstance(member, list):
                        member = member[0] if member else None
                if (
                    isinstance(member, dict)
                    and member.get("name") == "FeatureChainMember"
                ):
                    me = member.get("memberElement")
                    if isinstance(me, dict):
                        qn = me.get("names")
                        if isinstance(qn, list):
                            names.extend(qn)
                        continue
                    # two or more chained members are emitted as an owned
                    # feature chain: FeatureChainMember.ownedRelatedElement
                    # -> OwnedFeatureChain.feature -> FeatureChain with one
                    # OwnedFeatureChaining per segment.
                    names.extend(_feature_chain_names(member))
        return names

    def _eval_base(self, node):
        rel = node.get("ownedRelationship")
        if isinstance(rel, list):
            rel = rel[0] if rel else None
        if not isinstance(rel, dict):
            raise EvaluationError("Empty BaseExpression")
        name = rel.get("name")
        if name == "FeatureReferenceExpression":
            members = rel.get("ownedRelationship") or []
            if isinstance(members, dict):
                members = members.get("ownedRelationship") or []
            parts = []
            for m in members:
                me = m.get("memberElement") if isinstance(m, dict) else None
                qn = me.get("names") if isinstance(me, dict) else None
                if isinstance(qn, list):
                    parts.extend(qn)
            if not parts:
                raise EvaluationError("Empty feature reference")
            return self.resolve(parts)
        if name == "InvocationExpression":
            return self._eval_invocation(rel)
        return self.evaluate(rel)

    def _evaluate_glued(self, text):
        """Evaluate glued expression text in the current scope.

        The visitor collapses some complex operands (e.g.
        ``mass / 4 [kg]`` — a non-literal value with a bracket unit)
        into a single FeatureReferenceMember carrying the raw text.
        Re-parsing that text reproduces the same glue (the structured
        climber does not handle bracket units), so split the unit
        bracket here and evaluate the value part in scope.
        """
        self._glue_depth = getattr(self, "_glue_depth", 0) + 1
        try:
            if self._glue_depth > 8:
                raise EvaluationError(
                    f"Cannot evaluate glued expression {text!r} " "(recursion limit)"
                )
            stripped = text.strip()
            if _has_bare_question(stripped):
                return self._eval_ternary_text(stripped)
            # Issue #161: the visitor glues postfix type tests
            # (``n istype ScalarValues::Integer``) into one name;
            # evaluate them here instead of reporting the whole text
            # as an unknown identifier.
            type_test = _split_type_test(stripped)
            if type_test is not None:
                operand_text, strict, type_ref = type_test
                return self._eval_type_test(operand_text, strict, type_ref)
            # Issue #292: the same glue swallows a parenthesised
            # operand and the navigation after it, so ``(x).y``
            # reaches here as one name.  Parentheses only group, so
            # evaluate the group, then navigate from its value.
            grouped_nav = _split_grouped_navigation(stripped)
            if grouped_nav is not None:
                return self._eval_grouped_navigation(*grouped_nav)
            # Issue #302: the postfix sequence index ``xs#(1)`` (KerML
            # 1.0 §7.4.9.3, one-based) is glued into the same single
            # name.  It must be handled before the collection-literal
            # branch below, which would read ``(1, 2)#(1)`` as a
            # three-element literal.
            if _split_sequence_index(stripped) is not None:
                return self._eval_sequence_index(stripped)
            # Issue #263: the visitor glues collection literals and
            # sequence-operator chains (``(1, 2, 3)``;
            # ``xs->select { ... }``; ``xs->collect { ... }->sum()``)
            # into a single FeatureReferenceMember name; evaluate them
            # in scope here instead of reporting them unsupported.
            if not stripped.startswith('"') and (
                stripped.startswith("(") or "->" in stripped
            ):
                result = self._eval_sequence_expression(stripped)
                if result is not None:
                    return result
            if (
                stripped.endswith("]")
                and "[" in stripped
                and not stripped.startswith('"')
            ):
                idx = stripped.index("[")
                value_text = stripped[:idx].strip()
                unit_text = stripped[idx + 1 : -1].strip()
                if value_text and unit_text:
                    try:
                        value = self._eval_text_in_scope(value_text)
                        # Issue #228: the bracket belongs to the right
                        # operand, not to the whole comparison — a
                        # boolean (e.g. `mass > 0 [kg]` glued as one
                        # FeatureReferenceMember) is not unitifiable.
                        return self._apply_unit(value, unit_text)
                    except EvaluationError:
                        # Issue #228: the bracket belongs to the right
                        # operand, not to the whole comparison — a
                        # boolean (e.g. `mass > 0 [kg]` glued as one
                        # FeatureReferenceMember) is not unitifiable.
                        repaired = self._reglue_comparison(value_text, unit_text)
                        if repaired is not None:
                            return repaired
            try:
                expr_dict = _parse_expression_text(text)
            except EvaluationError:
                return None
            try:
                return self.evaluate(expr_dict)
            except EvaluationError:
                return None
        finally:
            self._glue_depth -= 1

    def _reglue_comparison(self, value_text, unit_text):
        """Evaluate ``left <op> right [unit]`` for a glued comparison.

        Re-parsing the glued text re-glues the same text (the wrapped
        expression parse produces the identical FeatureReferenceMember),
        so split the comparison here instead: the unit applies to the
        right operand only.  Returns None when *value_text* is not a
        simple comparison.
        """
        matches = list(_COMPARISON_OP_RE.finditer(value_text))
        if not matches:
            return None
        match = matches[-1]
        left_text = value_text[: match.start()].strip()
        right_text = value_text[match.end() :].strip()
        if not left_text or not right_text:
            return None
        left = self._eval_text_in_scope(left_text)
        right = self._apply_unit(self._eval_text_in_scope(right_text), unit_text)
        return _apply_binary(match.group(0), left, right)

    def _eval_text_in_scope(self, text):
        """Parse *text* and evaluate it against this evaluator's scope."""
        expr_dict = _parse_expression_text(text)
        return self.evaluate(expr_dict)

    # -- navigation from a parenthesised operand (issue #292) ------------

    def _eval_grouped_navigation(self, head_text, rest_text):
        """Evaluate ``(head).seg...`` — a group only wraps its value.

        The parentheses are transparent for navigation (KerML 1.0
        §7.4.9.3), so resolve the group and keep walking the chain from
        the occurrence it denotes.
        """
        chain = []
        rest = rest_text
        while rest.startswith("."):
            match = re.match(r"\.\s*([A-Za-z_]\w*)", rest)
            if match is None:
                raise UnsupportedExpressionError(
                    f"Unsupported feature chain {rest_text!r}"
                )
            chain.append(match.group(1))
            rest = rest[match.end() :].lstrip()
        expr = _parse_expression_text(head_text)
        node = self._occurrence_node(expr)
        if node is None:
            raise UnsupportedExpressionError(
                f"Cannot navigate from a non-reference value " f"({head_text})"
            )
        names = tuple(_occurrence_name_path(expr) or ()) + tuple(chain)
        value = self._descend(node, chain, names)
        if not rest:
            return value
        if rest[0] not in "+-*/<>=!&|?":
            raise UnsupportedExpressionError(f"Unsupported feature chain {rest_text!r}")
        return self._eval_against_value(value, rest)

    def _eval_against_value(self, value, suffix):
        """Evaluate *suffix* with *value* standing in as its subject."""
        name = "__grouped_operand"
        absent = object()
        saved = self.bindings.get(name, absent)
        self.bindings[name] = value
        try:
            return self._eval_text_in_scope(name + " " + suffix)
        finally:
            if saved is absent:
                self.bindings.pop(name, None)
            else:
                self.bindings[name] = saved

    # -- postfix type tests (istype / hastype / @) -----------------------

    def _eval_type_test(self, operand_text, strict, type_ref):
        """Evaluate ``<operand> istype <TypeRef>`` (issues #161, #288).

        KerML 1.0 counts subtypes as instances of the target type, so the
        operand's declared type is tested against its whole specialization
        closure (``_type_closure``) rather than by name equality: a
        declared supertype — model-local (``B :> A``) or from the
        standard library (``Comment :> AnnotatingElement``) — conforms.
        A definite False is returned when no supertype matches.
        """
        target = type_ref.split("::")[-1]
        operand_type = self._type_name_of(operand_text)
        if operand_type is None:
            raise UnsupportedExpressionError(
                f"Cannot determine the declared type of type-test operand "
                f"{operand_text!r} — istype/hastype requires a declared "
                "typing on the operand"
            )
        return target in self._type_closure(operand_type)

    def _type_closure(self, type_name):
        """*type_name* plus every supertype the model or library declares.

        Model definitions answer through the ``:>`` walk the evaluator
        already follows (plus the Table 31 implied library base); a
        supertype the model does not define is a standard-library type
        and answers through the semantic layer's library index, so no
        element name is spelled out here (issue #288).
        """
        leaves, pending, seen = [], [type_name], set()
        while pending and len(seen) < 64:
            name = str(pending.pop(0))
            leaf = name.rpartition("::")[2]
            if not leaf or leaf in seen:
                continue
            seen.add(leaf)
            leaves.append(leaf)
            node = self.types.get(leaf)
            if node is None:
                pending.extend(library_supertype_closure(name))
                continue
            for path in node.supertypes:
                pending.append("::".join(str(part) for part in path))
            if node.definition:
                base = implied_library_base(node.kind)
                if base:
                    pending.append(base)
        return leaves

    def _type_name_of(self, text):
        """Best-effort declared type name for a type-test operand."""
        s = text.strip()
        if re.fullmatch(r"[0-9]+", s):
            return "Integer"
        if re.fullmatch(r"(?:[0-9]+\.[0-9]*|\.[0-9]+)", s):
            return "Real"
        if s in ("true", "false"):
            return "Boolean"
        if len(s) >= 2 and s.startswith('"') and s.endswith('"'):
            return "String"
        # Issue #322: inside a metadata definition the redefining feature
        # ``annotatedElement`` names the element its application annotates,
        # resolved from the application rather than from the definition's
        # own typing (which only says ``KerML::Root::Comment``).
        if self.metadata_definition is not None and (
            s == "annotatedElement" or s.startswith("annotatedElement.")
        ):
            return self._metadata_operand_type(s)
        # Issue #310: a name that is bound is the operand.  A sequence
        # lambda parameter (``->select { in x : Sensor; x istype Probe }``)
        # stands for the current element, so the element's declared type
        # answers and the enclosing scopes must not be consulted at all —
        # an unrelated ``part x`` in the model used to be substituted for
        # the parameter and the constraint answered wrongly instead of
        # failing loudly.
        if s in self.bindings:
            return self._binding_type(self.bindings[s])
        for ns in self.scope:
            # Issue #321: a ``ref part selected : Sensor = probe`` binds
            # the feature to another occurrence, so a type test on the
            # name is a test of the bound occurrence's type (``Probe``),
            # not of the declared type of the reference (``Sensor``).
            # The binding wins over ``value_types`` for the same reason
            # the identity comparison follows it.
            bound = ns.instance_refs.get(s)
            if bound:
                target = self._node_for_path(bound)
                if target is not None and target.type_name:
                    return str(target.type_name).rpartition("::")[2]
            if s in ns.value_types:
                return ns.value_types[s]
            child = ns.children.get(s)
            if child is not None and child.type_name:
                return child.type_name
            # value entries store (kind, payload); declared types live in
            # the parallel value_types map only
        # dotted chain: descend namespaces to the terminal segment,
        # following each intermediate feature's declared type (issue
        # #207: ``owner.child`` must resolve when ``child`` is declared
        # on ``owner``'s type rather than in a literal body).
        if "." in s:
            segs = [seg.strip() for seg in s.split(".")]
            for ns in self.scope:
                node = ns.children.get(segs[0])
                if node is None:
                    continue
                typed = self._chain_terminal_type(node, segs)
                if typed is not None:
                    return typed
        return None

    @staticmethod
    def _binding_type(value):
        """Declared type name of a bound value, or None (issue #310).

        A lambda parameter is bound to the sequence element, which is
        either an occurrence (``_Occurrence``, carrying the node of the
        sub-usage it names) or a namespace node.  A plain Python value
        answers with the same literal type names the literal branches of
        ``_type_name_of`` use.  None means "no declared typing", which
        keeps the type test unevaluable rather than guessing.
        """
        node = getattr(value, "node", value)
        name = getattr(node, "type_name", None)
        if name:
            return str(name).rpartition("::")[2]
        if isinstance(value, bool):
            return "Boolean"
        if isinstance(value, int):
            return "Integer"
        if isinstance(value, float):
            return "Real"
        if isinstance(value, str):
            return "String"
        return None

    def _metadata_operand_type(self, s):
        """Type name of a metadata definition's ``annotatedElement`` (#322).

        ``annotatedElement`` is the annotated element the metadata
        application names (the ``about`` target of the comment the
        metadata annotates); ``annotatedElement.annotatedElement`` is that
        element's own type.  Without an application there is nothing to
        resolve, which is a missing input (issue #323), never a ``False``.
        """
        annotated = self.metadata_annotated
        if annotated is None:
            raise UnknownNameError(
                "'annotatedElement' is not bound here \u2014 the metadata "
                "definition has no application in this model, so it has no "
                "value in this context"
            )
        if s == "annotatedElement":
            return "Comment"
        if s == "annotatedElement.annotatedElement":
            typed = annotated.type_name
            if typed:
                return str(typed).rpartition("::")[2]
            kind = str(annotated.kind or "").rpartition("::")[2]
            return kind or None
        raise UnsupportedExpressionError(
            f"Unsupported evaluation: metadata navigation {s!r} is outside "
            "the supported subset (annotatedElement, "
            "annotatedElement.annotatedElement)"
        )

    def _chain_terminal_type(self, node, segs):
        """Declared type name of the terminal feature of a dotted chain.

        Intermediate segments are located through ``_find_feature``, so a
        segment inherited from the previous feature's declared type (or
        one of its ``:>`` supertypes) is found as well as one declared
        in a literal body.  A segment the model does not declare is
        resolved through the library's declared feature types (issue
        #288: ``c.annotatedElement`` where ``c`` is a ``Comment``).  A
        segment that is a plain value contributes its declared type.
        Returns None when the chain does not resolve, which keeps a
        misspelled member unevaluable rather than raising.
        """
        current = node
        for index, seg in enumerate(segs[1:-1], start=1):
            hit = self._find_feature(current, seg, segs)
            if hit is None or hit[0] != "child":
                return self._library_chain_type(current, segs[index:])
            current = hit[1]
        last = segs[-1]
        child = current.children.get(last)
        if child is not None:
            return child.type_name
        hit = self._find_feature(current, last, segs)
        if hit is None:
            return self._library_chain_type(current, [last])
        kind, payload, owner = hit
        if kind == "child":
            return payload.type_name
        return owner.value_types.get(last)

    def _library_chain_type(self, node, segs):
        """Declared type of a chain tail the model does not declare (#288).

        ``c.annotatedElement``: the feature is inherited from a standard
        library type (``AnnotatingElement``), not declared in the model,
        so resolve the remaining segments through the semantic layer's
        library feature types instead of failing the type test.
        """
        type_name = node.type_name
        for seg in segs:
            if not type_name:
                return None
            type_name = library_feature_type(type_name, seg)
            if type_name is None:
                return None
        return type_name

    def _eval_invocation(self, rel):
        owned = rel.get("ownedRelationship") or {}
        type_node = owned.get("type") or {}
        qn = (type_node.get("type") or {}).get("names") or []
        # Issue #255: keep the full qualification — a qualified call
        # (``OccurrenceFunctions::isDuring(...)``) must not collapse to
        # its last segment and hijack an unrelated package's calc.
        func_name = "::".join(qn) if qn else None
        args = []
        arg_list = rel.get("arg_list") or {}
        pos = (arg_list.get("pos_list") or {}).get("ownedRelationship") or []
        for member in pos:
            arg = member.get("ownedRelatedElement")
            if isinstance(arg, dict):
                val = arg.get("ownedRelationship")
                if isinstance(val, dict):
                    oe = val.get("ownedRelatedElement")
                    if isinstance(oe, dict):
                        try:
                            args.append(self.evaluate(oe))
                        except UnknownNameError as exc:
                            # Issue #244: a calc ``in`` parameter taking
                            # an occurrence (`in d : Device`) must
                            # receive the instance, not a materialized
                            # value; preserve the occurrence reference so
                            # the calc body can chain into it.
                            occurrence = self._occurrence_node(oe)
                            if (
                                occurrence is None
                                or "is a structure, not a value" not in str(exc)
                            ):
                                raise
                            occ = _Occurrence(occurrence, str(exc))
                            if _is_unbound_attribute(occurrence):
                                occ.unbound = True
                            args.append(occ)
        func = _FUNCTIONS.get(func_name)
        # Issue #275: a model calculation visible in this scope shadows a
        # same-named built-in for both spellings — bare ``ln(1)`` and
        # qualified ``P::ln(1)`` must reach the model calc, not be
        # captured by the built-in table first.  Only when no matching
        # model calc exists does the built-in table answer.
        if func is not None and self._lookup_calc(func_name) is None:
            return func(*args)
        # Issue #252: library sequence/collection ops reached in
        # function-call spelling (``sum(pair)``, ``size(xs)``,
        # ``includes(xs, x)``) reuse the same operator handlers as the
        # '->' chain spelling (#263).  A model calc of the same name
        # shadows the library function (#275 rule, checked first).
        cap = _COLLECTION_FUNCTION_CAPTURE(func_name)
        if cap is not None and self._lookup_calc(func_name) is None:
            return self._invoke_collection_function(cap, args)
        return self._invoke_calc(func_name, args)

    def _eval_fragment(self, text):
        """Evaluate one conditional part: nested ternaries recurse,
        everything else parses and evaluates in scope."""
        frag = text.strip()
        if frag.startswith("if") and _has_bare_question(frag):
            value = self._eval_ternary_text(frag)
            if value is None:
                raise EvaluationError(f"Cannot evaluate conditional fragment {frag!r}")
            return value
        return self._eval_text_in_scope(frag)

    # -- collection literals and sequence operator chains (issue #263) --

    def _eval_sequence_expression(self, text):
        """Evaluate ``(1, 2, 3)`` or ``xs->op ... ->op`` forms (#263).

        Returns ``None`` when *text* is not one of these glued forms so
        the caller falls back to the regular expression parse; raises
        (UnknownNameError / UnsupportedExpressionError / EvaluationError)
        when the form is recognized but fails to evaluate.
        """
        chain = _split_sequence_chain(text)
        if chain is None:
            literal = _split_collection_literal(text)
            if literal is None:
                return None
            return [self._eval_sequence_element(e) for e in literal]
        base_text, ops = chain
        value = self._eval_sequence_base(base_text)
        for name, arg in ops:
            # Issue #327/#324: accept the library-qualified spelling
            # (``ControlFunctions::select``) as well as the bare name;
            # an operation qualified by any other package stays
            # unsupported rather than being silently evaluated.
            captured = _COLLECTION_FUNCTION_CAPTURE(name)
            handler = _SEQUENCE_OP_TABLE.get(captured) if captured is not None else None
            if handler is None:
                raise UnsupportedExpressionError(
                    f"Unsupported evaluation: sequence operation "
                    f"'{name}' is outside the supported subset "
                    f"({', '.join(sorted(_SEQUENCE_OP_TABLE))})"
                )
            value = getattr(self, handler)(value, arg)
        return value

    def _eval_sequence_base(self, text):
        """Evaluate the head of a sequence-operator chain (#263)."""
        literal = _split_collection_literal(text)
        if literal is not None:
            return [self._eval_sequence_element(e) for e in literal]
        if "->" in text and _split_sequence_chain(text) is not None:
            inner = self._eval_sequence_expression(text)
            if inner is not None:
                return inner
        return self._eval_text_in_scope(text)

    def _eval_sequence_element(self, text):
        """Evaluate one collection-literal element (#263)."""
        text = text.strip()
        if ("(" in text or "->" in text) and (
            _split_collection_literal(text) is not None
            or _split_sequence_chain(text) is not None
        ):
            inner = self._eval_sequence_expression(text)
            if inner is not None:
                return inner
        try:
            return self._eval_text_in_scope(text)
        except UnknownNameError as exc:
            # Issue #294: a collection literal may collect occurrences,
            # not just values (``ref part sensors[2] = (a, b)``), so a
            # structure reference is kept as the occurrence it names.
            if "is a structure, not a value" not in str(exc):
                raise
            node = self._occurrence_node(_parse_expression_text(text))
            if node is None:
                raise
            return _Occurrence(node, str(exc))

    # -- postfix sequence index (issue #302) -----------------------------

    def _eval_sequence_index(self, text):
        """Evaluate ``base#(index)`` — one-based sequence indexing.

        KerML 1.0 §7.4.9.3 selects the *index*-th element of a
        sequence, counting from one.  Returns ``None`` only when *text*
        is not an index form, so the caller can fall back to the
        regular expression parse; a recognized form either yields the
        selected element or raises.
        """
        split = _split_sequence_index(text)
        if split is None:
            return None
        base_text, index_text = split
        value = self._eval_sequence_base(base_text)
        return self._index_sequence(
            value, self._eval_text_in_scope(index_text), index_text
        )

    def _index_sequence(self, value, index, index_text):
        """Select element *index* (one-based) of *value* (issue #302).

        An out-of-range or non-positive index and a non-sequence
        operand are evaluation errors that name the operator: folding
        them to ``None`` or to the last element would let a broken
        constraint read as a verdict.
        """
        operator = f"#({index_text})"
        if not isinstance(value, (list, tuple)):
            raise EvaluationError(
                f"Sequence index operator '{operator}' requires a "
                f"sequence operand, got {type(value).__name__}: "
                f"{value!r}"
            )
        if isinstance(index, bool) or not isinstance(index, int):
            raise EvaluationError(
                f"Sequence index operator '{operator}' requires an "
                f"integer index, got {type(index).__name__}: {index!r}"
            )
        if index < 1:
            raise EvaluationError(
                f"Sequence index operator '{operator}' is one-based "
                f"(KerML 1.0 \u00a77.4.9.3), so index {index} is out "
                f"of range"
            )
        if index > len(value):
            raise EvaluationError(
                f"Sequence index operator '{operator}' is out of range "
                f"for a sequence of {len(value)} element(s)"
            )
        return value[index - 1]

    def _eval_lambda(self, body_text, element):
        """Evaluate a select/collect body ``in x : T; <expr>`` (#263).

        ``in`` parameter declarations are stripped and their names bound
        to the current element; the last top-level ``;`` fragment is the
        body expression (assignment fragments are outside the supported
        subset).  With several declared parameters, each name is bound
        to the same element; single-parameter bodies are the supported
        subset.
        """
        names = []
        body = body_text.strip()
        while True:
            m = _LAMBDA_PARAM_RE.match(body)
            if m is None:
                break
            names.append(m.group(1))
            body = body[m.end() :]
        if not body:
            raise UnsupportedExpressionError(
                "Unsupported evaluation: sequence lambda has an empty body"
            )
        fragments = [f.strip() for f in _split_top_level(body, ";")]
        expr = fragments[-1] if fragments else body
        if not expr:
            raise UnsupportedExpressionError(
                "Unsupported evaluation: sequence lambda has an empty "
                "body expression"
            )
        child = _Evaluator(
            self.scope,
            bindings={n: element for n in names},
            types=self.types,
            calcs=self.calcs,
            units=self.units,
            timeline=self.timeline,
        )
        return child._eval_text_in_scope(expr)

    @staticmethod
    def _sequence_items(value):
        """One feature value as an item sequence (scalar = [value])."""
        if isinstance(value, (list, tuple)):
            return list(value)
        return [value]

    def _op_select(self, value, arg):
        if arg is None:
            raise UnsupportedExpressionError(
                "Unsupported evaluation: 'select' requires a lambda body"
            )
        return [it for it in self._sequence_items(value) if self._eval_lambda(arg, it)]

    def _op_reject(self, value, arg):
        if arg is None:
            raise UnsupportedExpressionError(
                "Unsupported evaluation: 'reject' requires a lambda body"
            )
        return [
            it for it in self._sequence_items(value) if not self._eval_lambda(arg, it)
        ]

    def _op_forAll(self, value, arg):
        # Issue #324: ``xs->forAll { in x : T; p(x) }`` is true when the
        # predicate holds for every element (vacuously true for an empty
        # sequence) and false as soon as one element fails it.
        if arg is None:
            raise UnsupportedExpressionError(
                "Unsupported evaluation: 'forAll' requires a lambda body"
            )
        for it in self._sequence_items(value):
            outcome = self._eval_lambda(arg, it)
            if not outcome:
                return False
        return True

    def _op_collect(self, value, arg):
        if arg is None:
            raise UnsupportedExpressionError(
                "Unsupported evaluation: 'collect' requires a lambda body"
            )
        return [self._eval_lambda(arg, it) for it in self._sequence_items(value)]

    def _op_sum(self, value, arg):
        if arg:
            raise UnsupportedExpressionError(
                "Unsupported evaluation: 'sum' takes no arguments"
            )
        items = self._sequence_items(value)
        if not items:
            return 0
        total = items[0]
        for it in items[1:]:
            total = _apply_binary("+", total, it)
        return total

    def _op_size(self, value, arg):
        if arg:
            raise UnsupportedExpressionError(
                "Unsupported evaluation: 'size' takes no arguments"
            )
        return len(self._sequence_items(value))

    def _op_first(self, value, arg):
        if arg:
            raise UnsupportedExpressionError(
                "Unsupported evaluation: 'first' takes no arguments"
            )
        items = self._sequence_items(value)
        if not items:
            raise EvaluationError("'first' of an empty collection")
        return items[0]

    def _op_last(self, value, arg):
        if arg:
            raise UnsupportedExpressionError(
                "Unsupported evaluation: 'last' takes no arguments"
            )
        items = self._sequence_items(value)
        if not items:
            raise EvaluationError("'last' of an empty collection")
        return items[-1]

    def _op_isEmpty(self, value, arg):
        if arg:
            raise UnsupportedExpressionError(
                "Unsupported evaluation: 'isEmpty' takes no arguments"
            )
        return not self._sequence_items(value)

    def _op_contains(self, value, arg):
        if arg is None or not arg.strip():
            raise UnsupportedExpressionError(
                "Unsupported evaluation: 'contains' requires an argument"
            )
        return self._eval_text_in_scope(arg) in self._sequence_items(value)

    def _op_excludes(self, value, arg):
        return not self._op_contains(value, arg)

    def _invoke_collection_function(self, name, args):
        """Library function-call spelling of a sequence op (#252).

        ``sum(pair)``, ``size(xs)``, ``includes(xs, x)`` and the
        qualified spellings from the sequence/collection library
        packages route into the same handlers as the '->' chain
        spelling (#263).  Malformed calls raise a specific
        unsupported-evaluation diagnostic naming the operation, never
        the generic unknown-function error.
        """
        handler = getattr(self, _SEQUENCE_OP_TABLE[name])
        if name in ("includes", "contains", "excludes"):
            if len(args) != 2:
                raise UnsupportedExpressionError(
                    f"Unsupported evaluation: '{name}' takes a collection "
                    f"and an item argument, got {len(args)} arguments"
                )
            contained = args[1] in self._sequence_items(args[0])
            return not contained if name == "excludes" else contained
        if len(args) != 1:
            raise UnsupportedExpressionError(
                f"Unsupported evaluation: '{name}' takes one collection "
                f"argument, got {len(args)} arguments"
            )
        return handler(args[0], None)

    # -- user-defined calc invocation --------------------------------

    def _lookup_calc(self, name):
        """Find a collected calc def by bare or qualified name.

        A qualified call matches full qnames only (#255): the suffix
        fallback never fires for ``OccurrenceFunctions::isDuring``.  A
        bare name falls back to last-segment matches, but only calcs
        that are visible from the caller's scope chain — either a
        defining namespace shared with the caller (a calc declared in
        the caller's own or an enclosing namespace) or a namespace the
        caller imports (#280/#289).  The shared model root does not make
        every package visible to every caller (#255).

        Local and imported matches run through this one path: a calc
        that resolves at all is returned here, and every caller of
        :meth:`_lookup_calc` — built-in dispatch included — sees the
        same answer.
        """
        calcs = self.calcs or {}
        entry = calcs.get(name)
        if entry is not None:
            return entry
        if "::" in name:
            return None
        local = []
        imported = []
        for qname, candidate in calcs.items():
            if qname.rsplit("::", 1)[-1] != name:
                continue
            if self._calc_visible(candidate):
                local.append((qname, candidate))
            elif self._calc_imported(qname):
                imported.append((qname, candidate))
        matches = local or imported
        if len(matches) == 1:
            return matches[0][1]
        if len(matches) > 1:
            raise EvaluationError(
                f"Ambiguous calculation '{name}' — defined as "
                f"{sorted(q for q, _ in matches)}"
            )
        return None

    def _imported_member(self, name):
        """Namespace whose import in the scope chain brings ``name`` in.

        Issue #308: imports are members of the namespace that declares
        them, so a wildcard import (``import Defaults::*``) or a
        membership import (``import Defaults::limitValue``) makes the
        name visible exactly like a locally declared member.  The search
        walks the whole caller scope chain (an import is visible from the
        importing namespace and everything nested in it), descends into
        nested namespaces only for a recursive (``::**``) import, and
        returns ``None`` when no import names the member.
        """
        by_qname = {}
        for ns in self._all_namespaces():
            by_qname.setdefault(tuple(ns.qname), ns)
        for ns in self.scope:
            for kind, names, recursive in ns.imports:
                if kind == "membership":
                    if not names or names[-1] != name:
                        continue
                    owner = by_qname.get(tuple(names[:-1]))
                    if owner is not None:
                        return owner
                    continue
                prefix = tuple(names)
                owner = by_qname.get(prefix)
                if owner is None:
                    continue
                if name in owner.values or name in owner.children:
                    return owner
                if not recursive:
                    continue
                for qname, candidate in by_qname.items():
                    if len(qname) <= len(prefix) or qname[: len(prefix)] != prefix:
                        continue
                    if name in candidate.values or name in candidate.children:
                        return candidate
        return None

    def _calc_imported(self, qname):
        """Issue #280/#289: does an import in the caller chain name it?

        Imports are members of the namespace that declares them, so they
        are visible from that namespace and every nested scope — hence
        the walk over the whole caller scope chain.  A membership import
        (``import A::f``) names the calc exactly; a wildcard import
        (``import A::*``) names its direct members, and ``A::**`` its
        members at any depth.
        """
        segments = tuple(qname.split("::"))
        for ns in self.scope:
            for kind, names, recursive in ns.imports:
                if kind == "membership":
                    if segments == names:
                        return True
                    if (
                        recursive
                        and len(segments) > len(names)
                        and segments[: len(names)] == names
                    ):
                        return True
                    continue
                depth = len(names)
                if len(segments) <= depth or segments[:depth] != names:
                    continue
                if recursive or len(segments) == depth + 1:
                    return True
        return False

    def _calc_visible(self, entry):
        """Issue #255: bare-name fallback visibility of a collected calc.

        ``entry`` is ``(expr, scope, params)`` with ``scope[0]`` the
        calc's own namespace and ``scope[1:]`` its defining chain; the
        calc is visible from a caller whose scope chain shares a
        non-root defining namespace.  A calc declared outside any
        package is visible everywhere by default.
        """
        defining = {id(ns) for ns in entry[1][1:] if ns.qname}
        if not defining:
            return True
        caller = {id(ns) for ns in self.scope if ns.qname}
        return bool(defining & caller)

    def _invoke_calc(self, name, args):
        entry = self._lookup_calc(name)
        if entry is None:
            temporal = _temporal_function(name)
            if temporal is not None:
                return self._invoke_temporal(*temporal, args=args)
            kernel = _kernel_library_function(name)
            if kernel is not None:
                package, bare, arity, note = kernel
                if len(args) != arity:
                    raise UnsupportedExpressionError(
                        f"Unsupported evaluation: '{bare}' takes {arity} "
                        f"argument(s) as declared in {package}, got "
                        f"{len(args)}"
                    )
                raise UnsupportedExpressionError(
                    f"Unsupported evaluation: {note} ({package}::{bare})"
                )
            raise UnsupportedExpressionError(
                f"Unknown function '{name}' — supported built-ins: "
                f"{sorted(_FUNCTIONS)}; calc defs must be defined in the "
                "model to be invocable"
            )
        expr, scope, params, steps = _calc_entry(entry)
        bindings = _bind_calc_args(
            params,
            args,
            scope,
            self.types,
            self.calcs,
            self._calc_depth,
            name,
            units=self.units,
            timeline=self.timeline,
        )
        child = _Evaluator(
            scope,
            bindings=bindings,
            types=self.types,
            calcs=self.calcs,
            units=self.units,
            timeline=self.timeline,
        )
        child._calc_depth = self._calc_depth + 1
        if child._calc_depth > _CALC_RECURSION_LIMIT:
            raise EvaluationError(
                f"calc recursion limit ({_CALC_RECURSION_LIMIT}) "
                f"exceeded evaluating '{name}'"
            )
        return child._evaluate_calc_body(expr, steps, name)

    # -- temporal library functions (issues #287, #295) -------------------

    def _invoke_temporal(self, package, bare, handler, arity, args):
        """Answer a temporal kernel function from the bound ``Timeline``.

        ``Clocks::TimeOf`` reads an occurrence's start instant,
        ``Clocks::DurationOf`` its length, and
        ``OccurrenceFunctions::isDuring`` tests containment of occurrence
        extents (KerML 1.0 §9.4.18).  None of that is decidable from the
        model text, so a call without a bound temporal context is a
        missing input rather than a wrong answer (issues #287, #295).
        """
        # Issue #256: a call the declaration rejects is malformed whatever
        # the data situation — a three-operand isDuring is wrong even with
        # a timeline bound — so the arity complaint comes first, and it
        # quotes the declared arity and the declaring package.
        accepted = _TEMPORAL_EXTENSIONS.get(bare, ((arity,), None))
        counts, hint = accepted[0], accepted[1]
        if len(args) not in counts:
            message = (
                f"Unsupported evaluation: '{bare}' takes {arity} "
                f"argument(s) as declared in {package}, got {len(args)}"
            )
            if hint is not None:
                message += f" (sysmlpy also accepts {hint})"
            raise UnsupportedExpressionError(message)
        timeline = self._require_timeline(package, bare, arity)
        if bare == "isDuring":
            if len(args) == 2:
                inner, outer = args
            else:
                # One-argument form: the subject is the performance that
                # owns the call (``this``), so take the innermost scoped
                # name the timeline has a recorded extent for.
                candidates = self._context_names()
                inner = timeline.first_known(candidates)
                if inner is None:
                    raise MissingTemporalContext(
                        "'isDuring' tests the occurrence that owns the "
                        "constraint (this) against "
                        f"{self._occurrence_label(args[0])}, but none of "
                        f"{candidates} has a recorded start/end time — add "
                        "the owning occurrence to the timeline, or pass the "
                        "subject explicitly as the first argument"
                    )
                outer = args[0]
            return timeline.is_during(
                self._temporal_target(inner, bare),
                self._temporal_target(outer, bare),
            )
        target = self._temporal_target(args[0], bare)
        clock = args[1] if len(args) == 2 else None
        if bare == "TimeOf":
            return timeline.time_of(target, clock=clock)
        return timeline.duration_of(target, clock=clock)

    def _require_timeline(self, package, bare, arity):
        """The bound ``Timeline``, or why there is nothing to answer from.

        Issue #256: the message names the kernel definition — the package
        that declares it and the arity it declares — so a reader can tell a
        call to the library function from a call to a model calc that
        happens to share the name.
        """
        if self.timeline is None:
            raise MissingTemporalContext(
                f"'{package}::{bare}' takes {arity} argument(s) as declared "
                f"in {package} and reads occurrence start/end times on a "
                "clock (the kernel defaults the clock to localClock), but "
                "no temporal context is bound for this run — pass a "
                "sysmlpy.Timeline with the recorded occurrences to "
                "check_constraints() or evaluate_expression()"
            )
        return self.timeline

    def _context_names(self):
        """Candidate occurrence names for ``this``, innermost first.

        Scope nodes that no qualified name reaches (the anonymous root)
        are dropped: the timeline cannot key them.
        """
        candidates = []
        context = self._context_namespace()
        if context is not None:
            candidates.append(context)
        candidates.extend(self.scope)
        names = []
        for candidate in candidates:
            try:
                name = _temporal_name(candidate)
            except TypeError:
                continue
            if name not in names:
                names.append(name)
        return names

    def _occurrence_label(self, value):
        """A readable name for an occurrence operand, for diagnostics.

        An occurrence wraps a structural node, so the label comes from
        the node's qualified name, never from ``str(node)`` (which is
        an object repr and tells the model author nothing).
        """
        if isinstance(value, _Occurrence):
            node = value.node
            if isinstance(node, (tuple, list)):
                return "::".join(str(part) for part in node)
            try:
                return _temporal_name(node)
            except (TypeError, TemporalError):
                name = getattr(node, "name", None)
                return (
                    name if isinstance(name, str) and name else "the given occurrence"
                )
        try:
            return _temporal_name(value)
        except (TypeError, TemporalError):
            return "the given occurrence"

    def _temporal_target(self, value, function="TimeOf"):
        """The timeline key for an occurrence operand.

        A model element keys the timeline by its qualified name; an
        operand with no name at all cannot be looked up, and saying so
        keeps the answer a missing input instead of a ``TypeError``
        escaping to the caller (the #287/#295 rule).
        """
        if isinstance(value, _Occurrence):
            return value.node
        if isinstance(value, (str, tuple, list)):
            return value
        if value is not None:
            try:
                return _temporal_name(value)
            except (TypeError, TemporalError):
                pass
        raise MissingTemporalContext(
            f"'{function}' needs an occurrence with a qualified name, "
            "but the argument did not resolve to one "
            f"(got {type(value).__name__})"
        )

    def _evaluate_calc_body(self, expr, steps, name):
        """Run a calc body's statements, then evaluate its result.

        Issue #300: statements run first, in body order, so a result
        expression that reads a local sees what the body assigned to
        it.  Issue #301: a body with no result expression supplies no
        value for the return parameter (SysML 2.0 §7.19.2), so the
        result is undetermined — an assignment's right-hand side is
        not the calculation's result.
        """
        if steps:
            self._run_steps(steps)
        if expr is None:
            raise UnsupportedExpressionError(
                f"Unsupported evaluation: calculation '{name}' has no "
                "result expression, so its result is undetermined "
                "(SysML 2.0 \u00a77.19.2)"
            )
        return self.evaluate(expr)

    def _run_steps(self, steps):
        """Execute calculation-body statements against ``self.bindings``.

        Only the statement kinds the collector reports as executable
        are handled (``assign`` and ``for`` over a literal sequence);
        anything else raises :class:`UnsupportedExpressionError`, so a
        caller never receives a stale value dressed as a verdict.
        """
        for step in steps:
            kind = step[0]
            if kind == "assign":
                self.bindings[step[1]] = self.evaluate(step[2])
            elif kind == "for":
                self._run_for_step(step)
            else:
                raise UnsupportedExpressionError(
                    "Unsupported evaluation: cannot execute "
                    f"'{step[1]}' in a calculation body, so the result "
                    "is undetermined"
                )

    def _run_for_step(self, step):
        """``for var in <sequence> { ... }`` — issue #300."""
        _, variable, collection, nested = step
        items = self._loop_items(collection)
        saved = self.bindings.get(variable, _NO_BINDING)
        try:
            for item in items:
                self.bindings[variable] = item
                self._run_steps(nested)
        finally:
            if saved is _NO_BINDING:
                self.bindings.pop(variable, None)
            else:
                self.bindings[variable] = saved

    def _loop_items(self, collection):
        """The sequence a body ``for`` loop iterates, or unsupported."""
        text = collection.strip()
        items = self._eval_sequence_expression(text)
        if items is None and _NAME_PATH_RE.match(text):
            items = self._eval_text_in_scope(text)
        if isinstance(items, tuple):
            items = list(items)
        if not isinstance(items, list):
            raise UnsupportedExpressionError(
                "Unsupported evaluation: cannot iterate over "
                f"{collection!r} in a calculation body"
            )
        return items

    # -- conditional expressions --------------------------------------

    def _eval_ternary_text(self, text):
        """Evaluate glued text containing a conditional expression.

        Handles both ``if <cond> ? <then> else <else>`` at the top of
        the text and conditional expressions embedded in parentheses
        inside a larger glued expression (the latter via placeholder
        substitution — the sub-values are bound, not stringified, so
        pint quantities keep their units).
        """
        stripped = text.strip()
        if stripped.startswith("if") and len(stripped) > 4:
            parts = _split_ternary(stripped)
            if parts is None:
                return None
            cond_text, then_text, else_text = parts
            cond = self._eval_fragment(cond_text)
            if not isinstance(cond, bool):
                raise EvaluationError(
                    "conditional condition must be boolean, got "
                    f"{type(cond).__name__}: {cond!r}"
                )
            return self._eval_fragment(then_text if cond else else_text)
        regions = _paren_ternary_regions(stripped)
        if not regions:
            return None
        bindings = {}
        skeleton = []
        last = 0
        for start, end in regions:
            value = self._eval_ternary_text(stripped[start + 1 : end - 1])
            if value is None:
                return None
            name = f"__t{len(bindings)}"
            bindings[name] = value
            skeleton.append(stripped[last:start])
            skeleton.append(name)
            last = end
        skeleton.append(stripped[last:])
        sub = _Evaluator(
            self.scope,
            bindings={**self.bindings, **bindings},
            types=self.types,
            calcs=self.calcs,
            units=self.units,
            timeline=self.timeline,
        )
        sub._calc_depth = self._calc_depth
        try:
            expr_dict = _parse_expression_text("".join(skeleton))
        except EvaluationError:
            return None
        return sub.evaluate(expr_dict)


def _looks_like_expression(text):
    """Heuristic: a "name" containing operators is glued expression text."""
    return isinstance(text, str) and (
        (any(c in text for c in "+-*/%([<>?=!") and not text.strip().startswith('"'))
        or _split_type_test(text.strip()) is not None
    )


def _split_top_level(text, sep):
    """Split *text* on *sep* at bracket depth 0 (quotes respected)."""
    parts = []
    depth = 0
    start = 0
    i = 0
    n = len(text)
    ln = len(sep)
    while i < n:
        c = text[i]
        if c in "[{(\"'":
            depth += 1
            if c in "\"'":
                i += 1
                while i < n and text[i] != c:
                    if text[i] == "\\":
                        i += 1
                    i += 1
        elif c in "]})":
            depth = max(0, depth - 1)
        elif depth == 0 and text.startswith(sep, i):
            parts.append(text[start:i])
            i += ln
            start = i
            continue
        i += 1
    parts.append(text[start:])
    return parts


def _split_sequence_chain(text):
    """Split ``base->op ... ->op`` for the #263 sequence forms.

    Returns ``(base_text, [(name, lambda_or_arg_text or None), ...])``
    or ``None`` when *text* is not a chain (no depth-0 ``->``).
    """
    parts = [p.strip() for p in _split_top_level(text, "->")]
    if len(parts) < 2 or not all(parts[1:]):
        return None
    base = parts[0].strip()
    if not base:
        return None
    segments = []
    for seg in parts[1:]:
        # Issue #327/#324: the operation may be written with its library
        # package path (``ControlFunctions::select``), so consume every
        # ``::``-joined segment of the name before the argument text.
        m = re.match(r"([A-Za-z_]\w*(?:::[A-Za-z_]\w*)*)\s*(.*)$", seg, re.S)
        if m is None:
            return None
        name = m.group(1)
        rest = m.group(2).strip()
        arg = None
        if rest:
            if rest.startswith("{") and rest.endswith("}"):
                arg = rest[1:-1]
            elif rest.startswith("(") and rest.endswith(")"):
                arg = rest[1:-1]
            else:
                return None
        segments.append((name, arg))
    return base, segments


def _split_collection_literal(text):
    """Split ``(a, b, c)``; element texts, or None when not a literal."""
    if not (text.startswith("(") and text.endswith(")")):
        return None
    elements = [e.strip() for e in _split_top_level(text[1:-1], ",")]
    if len(elements) < 2 or not all(elements):
        return None
    return elements


_SEQUENCE_INDEX_RE = re.compile(r"#\s*\(")


def _matching_paren(text, start):
    """Index of the ``)`` closing the ``(`` at *start*, or None."""
    depth = 0
    for i in range(start, len(text)):
        if text[i] == "(":
            depth += 1
        elif text[i] == ")":
            depth -= 1
            if depth == 0:
                return i
    return None


def _split_sequence_index(text):
    """Split ``base#(index)`` for the postfix sequence index (#302).

    The visitor glues ``xs#(1)`` into a single QualifiedName name, so
    the form reaches the evaluator as text.  Returns
    ``(base_text, index_text)`` when *text* ends with a depth-0
    ``#(index)`` suffix, else ``None``.  KerML 1.0 §7.4.9.3 makes the
    index one-based.
    """
    if not isinstance(text, str):
        return None
    stripped = text.strip()
    if not stripped.endswith(")"):
        return None
    found = None
    depth = 0
    i = 0
    n = len(stripped)
    while i < n:
        c = stripped[i]
        if c in "\"'":
            i += 1
            while i < n and stripped[i] != c:
                if stripped[i] == "\\":
                    i += 1
                i += 1
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            depth = max(0, depth - 1)
        elif c == "#" and depth == 0:
            match = _SEQUENCE_INDEX_RE.match(stripped, i)
            if match is not None:
                open_at = match.end() - 1
                close = _matching_paren(stripped, open_at)
                if close == n - 1:
                    base = stripped[:i].strip()
                    inner = stripped[open_at + 1 : close].strip()
                    if base and inner:
                        found = (base, inner)
                if close is not None:
                    i = close
        i += 1
    return found


_LAMBDA_PARAM_RE = re.compile(r"^in\s+([A-Za-z_]\w*)\s*(?::\s*[^;{}]+)?;\s*", re.S)

_SEQUENCE_OP_TABLE = {
    "select": "_op_select",
    "reject": "_op_reject",
    "collect": "_op_collect",
    "sum": "_op_sum",
    "size": "_op_size",
    "count": "_op_size",
    "first": "_op_first",
    "last": "_op_last",
    "isEmpty": "_op_isEmpty",
    "contains": "_op_contains",
    "includes": "_op_contains",
    "excludes": "_op_excludes",
    # Issue #324: ``forAll``/``exists`` style quantification over a
    # sequence; only ``forAll`` is given value semantics.
    "forAll": "_op_forAll",
}

# Issue #252: sequence ops in function-call spelling.  A bare name may
# be captured anywhere (a model calc shadows it first); a qualified
# name only when its qualifier is a real collection/sequence library
# package, so unrelated ``P::size(...)`` calls stay name-resolution
# failures instead of being hijacked by the last segment.
_COLLECTION_LIBRARY_QUALIFIERS = {
    "SequenceFunctions",
    "CollectionFunctions",
    # Issue #324/#327: ``ControlFunctions`` also names the standard
    # sequence/collection control operations (``forAll``, ``select``,
    # ``exists``) in the Systems Library.
    "ControlFunctions",
}


def _COLLECTION_FUNCTION_CAPTURE(func_name):
    """Bare sequence-op name for ``func_name`` in call spelling, or None."""
    if func_name in _SEQUENCE_OP_TABLE:
        return func_name
    if "::" in func_name:
        qualifier, _, last = func_name.rpartition("::")
        if qualifier in _COLLECTION_LIBRARY_QUALIFIERS and last in _SEQUENCE_OP_TABLE:
            return last
    return None


def _unsupported_collection_diagnosis(text):
    """Specific diagnostic for glued unsupported forms (#252, #263).

    The visitor collapses collection literals (``(1, 2)``) and
    sequence-operator chains (``xs->select { ... }->collect { ...
    }->sum()``) into single ``QualifiedName`` strings, so name
    resolution sees the WHOLE expression text as an unknown name.
    Since #263 the evaluator evaluates the recognizable glued forms at
    the glue site (``_eval_sequence_expression``), so this diagnostic
    only fires for residual or malformed collection text; plain
    identifiers (genuine unknown names) get ``None`` and keep the
    resolution failure.
    """
    if not isinstance(text, str):
        return None
    stripped = text.strip()
    if re.fullmatch(r"[A-Za-z_]\w*(::[A-Za-z_]\w*)*", stripped):
        return None
    ops = []
    for op in re.findall(r"->\s*([A-Za-z_]\w*)", stripped):
        if op not in ops:
            ops.append(op)
    # Residual forms (post-#263): a multi-element collection literal
    # that did not evaluate (e.g. glued inside a larger unsupported
    # form) or lambda bodies that failed to route through the #263
    # chain evaluator.  A bare reduction like 'xss->sum()' over an
    # unknown base keeps its name-resolution failure (genuine unknown
    # name).
    if stripped.startswith("(") and stripped.endswith(")") and "," in stripped:
        return (
            f"collection literal '{stripped}' — collection elements "
            "are not materialized"
        )
    if "{" not in stripped:
        return None
    if ops:
        listed = ", ".join(f"'{op}'" for op in ops)
        return (
            f"sequence operation(s) {listed} with lambda bodies "
            f"({stripped!r}) — collection elements are not "
            "materialized"
        )
    return None


# Issue #161: postfix classification operators glued into glued names by
# the visitor.  ``istype``/``@`` test subtype conformance; ``hastype``
# tests direct typing (SysML 2.0 / KerML 1.0 §8.4.3.6).  The evaluator
# tracks only direct declared types, so both reduce to a direct-type
# comparison here (documented limit, see _eval_type_test).
_TYPE_TEST_RE = re.compile(
    r"^(?P<operand>.+?)\s+(?P<op>istype|hastype|@)\s+"
    r"(?P<typeref>[A-Za-z_]\w*(?:::[A-Za-z_]\w*)*)$"
)


def _split_grouped_navigation(text):
    """Split ``(head).seg...<rest>`` into ``(head, ".seg...<rest>")``.

    The visitor glues a parenthesised operand and everything after it —
    including a whole trailing comparison — into one dotted name
    (``(x).y``, ``(a.b).c == 7``), so the navigation has to be recovered
    from the text here (issue #292).  Returns ``None`` unless the text
    starts with a balanced group that a ``.`` chain follows.
    """
    if not isinstance(text, str) or not text.startswith("("):
        return None
    depth = 0
    quoted = False
    for i, ch in enumerate(text):
        if ch == '"':
            quoted = not quoted
            continue
        if quoted:
            continue
        if ch == "(":
            depth += 1
        elif ch == ")":
            depth -= 1
            if depth == 0:
                head = text[1:i].strip()
                rest = text[i + 1 :].strip()
                if not head or not rest.startswith("."):
                    return None
                return head, rest
    return None


def _split_type_test(text):
    """Split ``<operand> istype <TypeRef>`` into parts, or return None."""
    m = _TYPE_TEST_RE.match(text)
    if m is None:
        return None
    strict = m.group("op") in ("istype", "@")
    return m.group("operand").strip(), strict, m.group("typeref")


# ---------------------------------------------------------------------------
# conditional-expression text splitting (v0.85.0 — Goal 11 Batch 6)
# ---------------------------------------------------------------------------

# The vendored grammar's conditional spelling is
# ``IF ownedExpression QUESTION ownedExpression ELSE ownedExpression``
# (no ``then`` keyword, no ``? :`` form).  The visitor cannot structure
# ternaries and falls back to glued text (``getText()`` — all whitespace
# stripped), so the evaluator splits the glued text here.

_CALC_RECURSION_LIMIT = 32


def _has_bare_question(text):
    """True when *text* contains a ``?`` ternary operator anywhere.

    Skips string literals and the ``?.`` / ``??`` tokens (feature-chain
    and null-coalescing), which are different lexer tokens.  A bare
    ``?`` inside parentheses still counts — that is exactly the shape
    of a conditional embedded in a larger glued expression.
    """
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c in ('"', "'"):
            i += 1
            while i < n and text[i] != c:
                if text[i] == "\\":
                    i += 1
                i += 1
        elif c == "?":
            nxt = text[i + 1 : i + 2]
            if nxt in (".", "?"):
                i += 2
                continue
            return True
        i += 1
    return False


def _find_bare_question(text, start, end=None):
    """Index of the first top-level bare ``?`` in text[start:end]."""
    depth = 0
    i = start
    n = len(text) if end is None else end
    while i < n:
        c = text[i]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth = max(0, depth - 1)
        elif c in ('"', "'"):
            i += 1
            while i < n and text[i] != c:
                if text[i] == "\\":
                    i += 1
                i += 1
        elif depth == 0 and c == "?":
            nxt = text[i + 1 : i + 2]
            if nxt in (".", "?"):
                i += 2
                continue
            return i
        i += 1
    return -1


def _top_level_occurrences(text, word, start, end=None):
    """Yield start indices of *word* at bracket depth 0 (strings skipped)."""
    depth = 0
    i = start
    n = len(text) if end is None else end
    lw = len(word)
    while i < n:
        c = text[i]
        if c in "([{":
            depth += 1
        elif c in ")]}":
            depth = max(0, depth - 1)
        elif c in ('"', "'"):
            i += 1
            while i < n and text[i] != c:
                if text[i] == "\\":
                    i += 1
                i += 1
        elif depth == 0 and text.startswith(word, i):
            yield i
            i += lw
            continue
        i += 1


def _split_ternary(text):
    """Split ``if <cond> ? <then> else <else>`` text into its three parts.

    Handles glued text (whitespace stripped by ``getText()``) and spaced
    text alike.  ``else`` candidates are tried left to right and both
    sides must parse, which protects against identifiers that happen to
    contain "else".  Unparenthesized nested ternaries in the *then*
    position cannot be disambiguated from glued text and are not
    supported (parenthesize them).

    Returns ``(cond, then, else)`` strings or ``None``.
    """
    s = text.strip()
    if not s.startswith("if") or len(s) <= 4:
        return None
    qi = _find_bare_question(s, 2)
    if qi <= 2:
        return None
    cond = s[2:qi]
    for ei in _top_level_occurrences(s, "else", qi + 1):
        then_part = s[qi + 1 : ei].strip()
        else_part = s[ei + 4 :].strip()
        if not then_part or not else_part:
            continue
        if _fragment_ok(cond) and _fragment_ok(then_part) and _fragment_ok(else_part):
            return cond, then_part, else_part
    return None


def _respace_ternary_glue(text):
    """Re-add the spacing ``getText()`` stripped from a ternary.

    The visitor falls back to glued text for conditional expressions
    (``ifx>0?1.0else2.0``), which does not re-parse — ``ifx`` lexes as
    an identifier.  Splitting and re-spacing (``if x>0 ? 1.0 else
    2.0``) restores a parseable spelling that re-glues to the same
    text, so models carrying ternaries dump-round-trip.  Used by
    ``QualifiedName.dump``.

    Returns the spaced text, or ``None`` when *text* is not a glued
    ternary.
    """
    if (
        not isinstance(text, str)
        or not text.startswith("if")
        or not _has_bare_question(text)
    ):
        return None
    parts = _split_ternary(text)
    if parts is None:
        return None
    # The split parts keep whatever spacing the input had, so re-spacing
    # already-spaced text added a space per pass (`if  cond  ? …`, and one more
    # on every round trip) — strip before re-joining (issue #40).
    cond, then_part, else_part = (part.strip() for part in parts)
    return f"if {cond} ? {then_part} else {else_part}"


def _fragment_ok(text):
    """A ternary part validates if it parses outright or is itself a
    splittable conditional (nested else-chains glue their ``if`` into
    the preceding identifier, so a plain re-parse cannot see them)."""
    if _expression_parses(text):
        return True
    return (
        text.startswith("if")
        and _has_bare_question(text)
        and _split_ternary(text) is not None
    )


def _paren_ternary_regions(text):
    """Top-level ``(if ... ? ... else ...)`` regions as (start, end) pairs.

    *end* lies just past the closing paren.  Only regions whose content
    starts with ``if`` and carries a bare ``?`` qualify.
    """
    regions = []
    depth = 0
    open_idx = -1
    i = 0
    n = len(text)
    while i < n:
        c = text[i]
        if c in ('"', "'"):
            i += 1
            while i < n and text[i] != c:
                if text[i] == "\\":
                    i += 1
                i += 1
        elif c == "(":
            if depth == 0:
                open_idx = i
            depth += 1
        elif c == ")":
            depth = max(0, depth - 1)
            if depth == 0 and open_idx >= 0:
                inner = text[open_idx + 1 : i].strip()
                if inner.startswith("if") and _has_bare_question(inner):
                    regions.append((open_idx, i + 1))
                open_idx = -1
        i += 1
    return regions


def _expression_parses(text):
    """Cheap check that *text* parses as a SysML expression."""
    try:
        _parse_expression_text(text)
        return True
    except EvaluationError:
        return False


def _bind_calc_args(
    params, args, scope, types, calcs, depth, calc_name, units=None, timeline=None
):
    """Bind invocation arguments to ``in`` parameters positionally.

    Unbound parameters fall back to their declared default value
    (``in a : Real := 1.0``), evaluated in the calc scope with the
    bindings accumulated so far.
    """
    bindings = {}
    args = list(args or [])
    in_params = [prm for prm in params if prm[1] in ("in", "inout")]
    if len(args) > len(in_params):
        raise EvaluationError(
            f"calc '{calc_name}' expects at most {len(in_params)} "
            f"argument(s), got {len(args)}"
        )
    for (pname, _direction, _default), value in zip(in_params, args):
        bindings[pname] = value
    for pname, _direction, default_expr in in_params[len(args) :]:
        if default_expr is None:
            raise EvaluationError(
                f"calc '{calc_name}': missing value for parameter "
                f"'{pname}' (and no declared default)"
            )
        tmp = _Evaluator(
            scope,
            bindings=dict(bindings),
            types=types,
            calcs=calcs,
            units=units,
            timeline=timeline,
        )
        tmp._calc_depth = depth + 1
        bindings[pname] = tmp.evaluate(default_expr)
    return bindings


def _base_reference_names(base):
    """Name segments of a BaseExpression feature reference, or None."""
    if not isinstance(base, dict) or base.get("name") != "BaseExpression":
        return None
    rel = base.get("ownedRelationship")
    if isinstance(rel, list):
        rel = rel[0] if rel else None
    if not isinstance(rel, dict) or rel.get("name") != "FeatureReferenceExpression":
        return None
    members = rel.get("ownedRelationship") or []
    if isinstance(members, dict):
        members = members.get("ownedRelationship") or []
    parts = []
    for m in members:
        me = m.get("memberElement") if isinstance(m, dict) else None
        qn = me.get("names") if isinstance(me, dict) else None
        if isinstance(qn, list):
            parts.extend(qn)
    return parts or None


def _parse_number(text):
    if isinstance(text, (int, float)):
        return text
    s = str(text).strip()
    try:
        return int(s)
    except ValueError:
        return float(s)


def _unit_name_from(seq_expr):
    """Extract a unit name from a ``[unit]`` operand dict."""
    qn = _find_first(seq_expr, "QualifiedName")
    if not isinstance(qn, dict):
        return None
    names = qn.get("names")
    if isinstance(names, list) and names:
        # Issue #230: a quoted spelling (`2 ['kg']`) keeps the quote
        # characters in the visitor's names; pint must see the bare
        # unit name.
        return ".".join(str(n).strip("'\"") for n in names)
    return None


def _unit_registry_keys(short_name):
    """Registry keys for a declared unit short name (#239).

    The use site strips quote characters from the unit name (#230), so the
    declared spelling must be registered at least under the bare symbol;
    keep the raw spelling too, so a quoted use site (normalized to bare by
    #230 as well) and any direct lookup of the raw key both resolve.
    """
    raw = str(short_name)
    bare = raw.strip("'\"")
    if bare and bare != raw:
        return [bare, raw]
    return [raw]


def _conversion_member_records(usage_node):
    """Redefinition member records inside a ConversionByConvention body.

    The plain spelling ``:>> referenceUnit = m`` parses as a
    DefaultReferenceUsage that carries ``declaration`` and ``valuepart``
    at the record top, while the ``attribute :>> referenceUnit = m``
    spelling (#241) parses as an AttributeUsage whose inner ``usage``
    node carries ``declaration`` directly and keeps the initializer one
    level down, under ``completion.valuepart``.  Yield both shapes in one
    normalized form: a mapping with ``declaration`` and ``valuepart``.
    """
    for dru in _find_all_named(usage_node, "DefaultReferenceUsage"):
        if dru.get("declaration") and isinstance(dru.get("valuepart"), dict):
            yield dru
    for au in _find_all_named(usage_node, "AttributeUsage"):
        usage = au.get("usage")
        if not isinstance(usage, dict) or not usage.get("declaration"):
            continue
        completion = usage.get("completion")
        vp = completion.get("valuepart") if isinstance(completion, dict) else None
        if isinstance(vp, dict):
            record = dict(usage)
            record["valuepart"] = vp
            yield record


def _apply_unary(operator, value):
    if operator == "not":
        if not isinstance(value, bool):
            raise EvaluationError(
                f"'not' requires a boolean operand, got {type(value).__name__}"
            )
        return not value
    if operator == "-":
        return -value
    if operator == "+":
        return +value
    raise UnsupportedExpressionError(f"Unsupported unary operator '{operator}'")


def _apply_identity(operator, left, right):
    """Compare occurrences by identity (issue #209).

    Two operands that resolve to the same occurrence instance are the
    same occurrence; a value and an occurrence are never the same thing.
    """
    left_node = left.node if isinstance(left, _Occurrence) else None
    right_node = right.node if isinstance(right, _Occurrence) else None
    if operator not in _IDENTITY_OPS:
        # Arithmetic on an occurrence has no value to work with: keep the
        # original "is a structure, not a value" diagnostic.
        for side in (left, right):
            if isinstance(side, _Occurrence):
                raise UnknownNameError(side.message)
        raise UnsupportedExpressionError(f"Unsupported operator '{operator}'")
    if (left_node is None) != (right_node is None):
        side = left if left_node is not None else right
        # Issue #243: comparing an unbound typed attribute with a value
        # is undecidable — name the missing value instead of calling the
        # feature an "occurrence".
        if isinstance(side, _Occurrence) and getattr(side, "unbound", False):
            raise EvaluationError(
                _unbound_attribute_message(side.node)
                + ", so the comparison is undecidable"
            )
        raise EvaluationError(
            f"Cannot compare an occurrence with a value using '{operator}'"
        )
    if left_node is None:
        same = bool(left == right)
    else:
        # Issue #232: an unbound attribute has no value, so unless both
        # sides resolve to the very same occurrence (identity still
        # holds) the comparison is undecidable — an error surfaced as an
        # unknown verdict, never a silent False/True.  Bound occurrences
        # keep the issue #209 identity comparison.
        if getattr(left, "unbound", False) or getattr(right, "unbound", False):
            if left_node is right_node:
                same = True
            else:
                name = getattr(left_node, "name", None) or "operand"
                raise EvaluationError(
                    f"'{name}' is an unbound attribute — the comparison "
                    "is undecidable in this context"
                )
        else:
            same = left_node is right_node
    return same if operator in ("==", "===") else not same


def _apply_binary(operator, left, right):
    if isinstance(left, _Occurrence) or isinstance(right, _Occurrence):
        return _apply_identity(operator, left, right)
    if operator in _ARITH_OPS:
        try:
            if operator == "+":
                return left + right
            if operator == "-":
                return left - right
            if operator == "*":
                return left * right
            if operator == "/":
                return left / right
            if operator == "%":
                return left % right
            if operator in ("**", "^"):
                return left**right
        except Exception as e:
            raise EvaluationError(f"{left!r} {operator} {right!r}: {e}") from e
    if operator in _CMP_OPS:
        try:
            if operator in ("==", "==="):
                return left == right
            if operator in ("!=", "!=="):
                return left != right
            if operator == "<":
                return left < right
            if operator == "<=":
                return left <= right
            if operator == ">":
                return left > right
            if operator == ">=":
                return left >= right
        except Exception as e:
            raise EvaluationError(
                f"cannot compare {left!r} {operator} {right!r}: {e}"
            ) from e
    if operator in _BOOL_OPS:
        if not isinstance(left, bool) or not isinstance(right, bool):
            raise EvaluationError(
                f"'{operator}' requires boolean operands, got "
                f"{type(left).__name__} and {type(right).__name__}"
            )
        if operator == "and":
            return left and right
        if operator == "or":
            return left or right
        if operator == "xor":
            return left != right
    if operator in _IMPLY_OPS:
        if not isinstance(left, bool) or not isinstance(right, bool):
            raise EvaluationError(
                f"'{operator}' requires boolean operands, got "
                f"{type(left).__name__} and {type(right).__name__}"
            )
        if operator == "implies":
            return (not left) or right
    raise UnsupportedExpressionError(f"Unsupported operator '{operator}'")


# ---------------------------------------------------------------------------
# public API
# ---------------------------------------------------------------------------


@dataclass
class ConstraintResult:
    """Result of evaluating one constraint body.

    On an errored (undecidable) constraint, ``reason`` carries a stable
    machine-readable code for aggregating/reporting consumers (issue
    #245); it stays ``None`` whenever a verdict exists (passed/failed):

    =========================  =========================================
    ``MISSING_INPUT``          declared feature with no bound value
    ``UNSUPPORTED_EVALUATION`` capability outside the supported subset
                               (textual bodies, ``UnsupportedExpressionError``)
    ``EVALUATION_ERROR``       the expression evaluated to a non-boolean
                               or failed evaluation
    ``NO_RESULT_EXPRESSION``   constraint body without a result expression
    ``UNCLASSIFIED``           failure the classifier cannot attribute
    =========================  =========================================
    """

    qualified_name: str
    expression_text: str = ""
    value: object = None
    error: str = None
    reason: object = None

    MISSING_INPUT = "MISSING_INPUT"
    UNSUPPORTED_EVALUATION = "UNSUPPORTED_EVALUATION"
    EVALUATION_ERROR = "EVALUATION_ERROR"
    NO_RESULT_EXPRESSION = "NO_RESULT_EXPRESSION"
    UNCLASSIFIED = "UNCLASSIFIED"

    @property
    def passed(self):
        return self.value is True and self.error is None

    @property
    def failed(self):
        return self.value is False and self.error is None

    @property
    def errored(self):
        return self.error is not None


@dataclass
class ConstraintReport:
    """All constraint evaluation results for a model."""

    results: list = field(default_factory=list)

    @property
    def passed(self):
        return [r for r in self.results if r.passed]

    @property
    def failed(self):
        return [r for r in self.results if r.failed]

    @property
    def errored(self):
        return [r for r in self.results if r.errored]

    def to_text(self):
        lines = [
            f"Constraint check: {len(self.results)} constraints, "
            f"{len(self.passed)} passed, {len(self.failed)} failed, "
            f"{len(self.errored)} errors"
        ]
        for r in self.results:
            if r.passed:
                status = "PASS"
            elif r.failed:
                status = "FAIL"
            else:
                status = "ERROR"
            lines.append(f"- [{status}] {r.qualified_name}: {r.expression_text}")
            if r.error:
                lines.append(f"    {r.error}")
        return "\n".join(lines)

    def to_json(self):
        return {
            "summary": {
                "total": len(self.results),
                "passed": len(self.passed),
                "failed": len(self.failed),
                "errors": len(self.errored),
            },
            "constraints": [
                {
                    "name": r.qualified_name,
                    "expression": r.expression_text,
                    "value": str(r.value) if not _json_safe(r.value) else r.value,
                    "error": r.error,
                    "reason": r.reason,
                }
                for r in self.results
            ],
        }


def _json_safe(v):
    return isinstance(v, (bool, int, float, str, type(None)))


def _expression_text(expr_dict):
    """Human-readable text of an expression dict (via its grammar class)."""
    try:
        import sysmlpy.grammar.classes as gc

        cls = getattr(gc, expr_dict.get("name", ""), None)
        if cls is not None:
            return cls(expr_dict).dump()
    except Exception:
        pass
    return None


def _tree_member_name(member):
    """Declared name found in a root-member dict, or ``None``."""
    if isinstance(member, dict):
        name = member.get("declaredName")
        if isinstance(name, str):
            return name
        for value in member.values():
            if isinstance(value, (dict, list)):
                found = _tree_member_name(value)
                if found is not None:
                    return found
    elif isinstance(member, list):
        for value in member:
            if isinstance(value, (dict, list)):
                found = _tree_member_name(value)
                if found is not None:
                    return found
    return None


def _tree_declared_names(tree, names=None):
    """Every ``declaredName`` string carried anywhere in a subtree."""
    if names is None:
        names = set()
    if isinstance(tree, dict):
        declared = tree.get("declaredName")
        if isinstance(declared, str):
            names.add(declared)
        for value in tree.values():
            if isinstance(value, (dict, list)):
                _tree_declared_names(value, names)
    elif isinstance(tree, list):
        for value in tree:
            if isinstance(value, (dict, list)):
                _tree_declared_names(value, names)
    return names


def _append_merged_members(source, members):
    """Add top-level members the root tree is missing.

    A model loaded with ``library=`` owns merged library namespaces as
    children, but the root grammar keeps only the model's own members, so
    the tree alone would lose them.  Each missing child contributes its own
    grammar dict, wrapped exactly like a parsed root member.  Returns
    ``False`` when a missing child has no usable tree, which sends the call
    to the dump/re-parse path.
    """
    if type(source).__name__ != "Model":
        return True
    children = getattr(source, "children", None) or []
    if not children:
        return True
    covered = {_tree_member_name(member) for member in members}
    covered.discard(None)
    root_names = None
    for child in children:
        name = getattr(child, "name", None)
        if name is not None and name in covered:
            continue
        grammar = getattr(child, "grammar", None)
        get_definition = getattr(grammar, "get_definition", None)
        if get_definition is None:
            return False
        try:
            child_tree = get_definition()
        except Exception:
            return False
        if not isinstance(child_tree, dict):
            return False
        # Issue #297: ``loads()`` wraps a package-less source in a
        # synthetic root ``Package`` whose ``name`` is ``None``.  The root
        # grammar already carries that package as its member, but a
        # nameless child can never match its own member by name, so the
        # body used to be merged a second time and one element collected
        # two anonymous namespaces (``__anon1::X`` and ``__anon2::X``).
        # Coverage of a nameless child is therefore decided by the
        # declared names it carries: already present means "covered".
        # Anything else is not guessed at -- the caller re-parses instead,
        # so no member is ever dropped here.
        if name is None:
            if root_names is None:
                root_names = _tree_declared_names(members)
            if _tree_declared_names(child_tree) <= root_names:
                continue
            return False
        members.append(
            {
                "name": "PackageMember",
                "ownedRelatedElement": {
                    "name": "DefinitionElement",
                    "ownedRelatedElement": child_tree,
                },
            }
        )
        covered.add(name)
    return True


def _tree_root_dict(source):
    """Root parser dict rebuilt from an existing parse tree, or ``None``.

    Issue #250: a parsed model already holds its parse tree, so the
    collector's input can be rebuilt in Python instead of serializing the
    model and re-running ANTLR over the text.  ``None`` means "no usable
    tree" (a programmatically built model, an empty model, or an input
    shape this function does not understand), leaving the caller on the
    dump/re-parse path.

    ``source`` may be a :class:`~sysmlpy.definition.Model`, a grammar tree
    (``Model.grammar``), a ``Package`` object, or an already-built parser
    dict.
    """
    if isinstance(source, dict):
        return source
    # Issue #304: a programmatic edit updates the edited child's grammar but
    # not the model-level body, so a cached tree read can return stale
    # values and ``check_constraints()`` can pass a constraint that should
    # fail.  Fall back to the dump/re-parse path until the next sync.
    synced = getattr(source, "_synced_revision", None)
    if synced is not None and synced != _revision.current():
        return None
    grammar = getattr(source, "grammar", None)
    if grammar is None:
        grammar = source
    get_definition = getattr(grammar, "get_definition", None)
    if get_definition is None:
        return None
    try:
        tree = get_definition()
    except Exception:
        return None
    if not isinstance(tree, dict):
        return None
    members = tree.get("ownedRelationship") or []
    if not members:
        # A ``Package`` keeps its members one level down, in ``body``;
        # an empty relationship list anywhere else means the tree carries
        # no parsed content (a programmatic model).
        body = tree.get("body")
        if isinstance(body, dict):
            members = body.get("ownedRelationship") or []
        if not members:
            return None
        if not _append_merged_members(source, members):
            return None
        return {"name": "PackageBodyElement", "ownedRelationship": members}
    if not _append_merged_members(source, members):
        return None
    return tree


def _parse_root_dict(model):
    """Raw, faithful parser dictionary for the model (dump + re-parse)."""
    from sysmlpy import load_grammar

    try:
        text = model.dump()
    except ValueError:
        text = ""
    if not text.strip():
        return {"name": "PackageBodyElement", "ownedRelationship": []}
    return load_grammar(text)


def _model_root_dict(model):
    """Raw parser dictionary for the model, avoiding a re-parse when possible."""
    root = _tree_root_dict(model)
    if root is not None:
        return root
    return _parse_root_dict(model)


def _api_constraint_count(source):
    """Number of ``constraint`` usages visible in the public object tree."""
    stack = list(getattr(source, "children", None) or [])
    count = 0
    while stack:
        node = stack.pop()
        if type(node).__name__ == "Constraint":
            count += 1
        stack.extend(getattr(node, "children", None) or [])
    return count


def _grammar_nodes(node):
    """Every dict in a grammar tree, outermost first (issue #322)."""
    stack = [node]
    while stack:
        current = stack.pop()
        if isinstance(current, dict):
            yield current
            stack.extend(current.values())
        elif isinstance(current, list):
            stack.extend(current)


def _grammar_first(node, kind):
    """The first subtree of *node* whose structural name is *kind*."""
    for child in _grammar_nodes(node):
        if child is not node and child.get("name") == kind:
            return child
    return None


def _grammar_names(node, kind):
    """The ``::``-joined name held by a *kind* node below *node*, if any."""
    found = _grammar_first(node, kind)
    if found is None:
        return None
    for entry in _grammar_nodes(found):
        names = entry.get("names")
        if isinstance(names, list) and names:
            return "::".join(str(part) for part in names if str(part))
    return None


def _grammar_declared_name(node):
    """The ``declaredName`` of the identification inside *node*."""
    for entry in _grammar_nodes(node):
        name = entry.get("declaredName")
        if isinstance(name, str) and name:
            return name
    return None


def _scan_metadata_applications(root):
    """Annotated-element paths per metadata definition name (issue #322).

    The collector models metadata definitions but not the applications
    that bind their ``annotatedElement`` redefinition, so the grammar
    tree is consulted directly: a ``MetadataFeature`` usage typed by a
    metadata definition carries an ``about`` annotation naming a comment,
    and that comment's own annotation names the element it is about.
    Returns ``{definition name: [element path, ...]}``.
    """
    comments, features = {}, []
    for node in _grammar_nodes(root):
        kind = node.get("name")
        if kind == "CommentSysML":
            name = _grammar_declared_name(node)
            target = _grammar_names(node, "Annotation")
            if name and target:
                comments[name.rpartition("::")[2]] = target
        elif kind == "MetadataFeature":
            typed = _grammar_names(node, "OwnedFeatureTyping")
            target = _grammar_names(node, "Annotation")
            if typed and target:
                features.append((typed.rpartition("::")[2], target.rpartition("::")[2]))
    applied = {}
    for definition, comment in features:
        element = comments.get(comment)
        if element:
            applied.setdefault(definition, []).append(element)
    return applied


def _collect_model(source):
    """Collect namespaces from a model, a grammar tree, or a parser dict."""
    root = _tree_root_dict(source)
    tree_path = root is not None
    if root is None:
        root = _parse_root_dict(source)
    collector = _Collector()
    collector.collect(root)
    # Issue #250: a member appended to ``model.children`` lives only in the
    # public tree until ``dump()`` merges it into the grammar body, so a
    # strictly larger API-side constraint count means the tree is stale and
    # the dump/re-parse path is the authoritative one.
    # Issue #304: when the tree was already rejected as stale, the parse
    # above synchronized the grammar body -- re-parsing again is wasted.
    if tree_path and _api_constraint_count(source) > len(collector.constraints):
        collector = _Collector()
        collector.collect(_parse_root_dict(source))
    # Issue #322: metadata applications live only in the grammar tree, so
    # they are scanned once here and reused for every constraint row.
    collector.metadata_applications = _scan_metadata_applications(root)
    return collector


def _iter_namespaces(root):
    stack = [(root, ())]
    while stack:
        ns, qname = stack.pop()
        yield ns, qname
        for child in ns.children.values():
            stack.append((child, qname + (child.name,)))


def collect_values(model, bindings=None, timeline=None):
    """Evaluate every attribute default in the model.

    Returns a dict mapping qualified names (``"Pkg::Part::attr"``) and
    bare names (``"attr"``) to values (pint ``Quantity``, int, float,
    bool, str, or None).  Values referencing other attributes are
    evaluated transitively; cycles raise :class:`EvaluationError`
    (reported as ``<error: ...>`` entries).
    """
    collector = _collect_model(model)
    bindings = bindings or {}
    out = {}
    for ns, qname in _iter_namespaces(collector.root):
        evaluator = _Evaluator(
            _namespace_scope(ns),
            bindings=bindings,
            types=collector.types,
            calcs=collector.calcs,
            units=collector.units,
            timeline=timeline,
        )
        for name in ns.values:
            if name in ns.instance_refs:
                # a re-binding (``part a : T = s1``) names a structure,
                # not a value; the target is evaluated on its own
                continue
            full = "::".join(qname + (name,))
            if name in bindings:
                # an explicit binding overrides the attribute's own value
                value = bindings[name]
            else:
                try:
                    value = evaluator._materialize(ns.values[name], [name])
                except EvaluationError as e:
                    value = f"<error: {e}>"
            out[full] = value
            out.setdefault(name, value)
    return out


def _namespace_scope(ns):
    """Innermost-first namespace chain for *ns* (itself included)."""
    chain = []
    node = ns
    while node is not None:
        chain.append(node)
        node = node.parent
    return chain


def _scope_chain_for(collector, element_qname):
    """Namespace chain (innermost first) for a qualified element name."""
    parts = [p for p in element_qname.split("::") if p]
    node = collector.root
    chain = []
    for seg in parts:
        child = node.children.get(seg)
        if child is None:
            raise UnknownNameError(
                f"No element '{seg}' in model scope "
                f"(available under '{node.name or '<root>'}': "
                f"{sorted(node.children)})"
            )
        node = child
        chain.append(node)
    if not chain:
        return [collector.root]
    scope = list(reversed(chain))  # innermost first
    scope.append(collector.root)
    return scope


def _namespace_contains(outer, inner):
    """True when *inner* is *outer* or a descendant of *outer*."""
    node = inner
    while node is not None:
        if node is outer:
            return True
        node = node.parent
    return False


def _descend_namespace(start, path):
    """Follow *path* through ``children`` from *start*; None if it breaks."""
    node = start
    for seg in path:
        if node is None:
            return None
        node = node.children.get(seg)
    return node


def _namespace_root(ns):
    """Uppermost ancestor of *ns* — the model root."""
    node = ns
    while node.parent is not None:
        node = node.parent
    return node


def _imported_type_namespace(ns, name, root):
    """Definition an explicit import visible from *ns* brings in, or None.

    Issue #346: ``private import B::R;`` is a membership import that puts
    ``R`` in scope and ``private import B::*;`` puts every member of
    ``B`` there, so a usage typed ``: R`` means the imported definition
    — the import must be honoured before any model-wide short-name
    search.  Imports of enclosing namespaces are visible too, so the
    chain is walked outwards; membership imports are consulted first
    because they name the member outright.
    """
    if not name:
        return None
    chain = []
    node = ns
    while node is not None:
        chain.append(node)
        node = node.parent
    by_qname = None
    for kind in ("membership", "namespace"):
        for owner in chain:
            for import_kind, names, _recursive in owner.imports:
                if import_kind != kind or not names:
                    continue
                if kind == "membership" and names[-1] != name:
                    continue
                if by_qname is None:
                    by_qname = {
                        tuple(other.qname): other
                        for other, _qname in _iter_namespaces(root)
                    }
                if kind == "membership":
                    target = by_qname.get(tuple(names[:-1]))
                else:
                    target = by_qname.get(tuple(names))
                    if target is None:
                        # A relative import (``import B::*`` inside
                        # ``A``) resolves from the importing namespace.
                        target = _descend_namespace(owner, names)
                if target is not None and name in target.children:
                    return target.children[name]
    return None


def _declared_type_namespace(ns, types):
    """Definition namespace named by a usage's declared type (#328/#345/#346).

    ``type_name`` alone keeps only the last segment, so ``A::R`` and
    ``B::R`` are indistinguishable and the collector's ``setdefault``
    table answers with whichever definition it saw first — a verdict
    that depends on file order (#345, #346).  The full typing path is
    resolved lexically from the usage outwards first; then an explicit
    import visible from the usage is honoured; an explicitly qualified
    path that survives both is matched by its full name path; only then
    does the bare name fall back to the model-wide table.
    """
    name = ns.type_name
    path = ns.type_path
    node = ns.parent
    while node is not None:
        if path:
            hit = _descend_namespace(node, path)
            if hit is not None:
                return hit
        node = node.parent
    if name and len(path) < 2:
        imported = _imported_type_namespace(ns, name, _namespace_root(ns))
        if imported is not None:
            return imported
    if path:
        matches = [
            other
            for other, _qname in _iter_namespaces(_namespace_root(ns))
            if other.qname[-len(path) :] == path
        ]
        if len(matches) == 1:
            return matches[0]
    return types.get(name) if name else None


def _resolve_declared_type(collector, ns):
    """Definition namespace named by a usage's declared type (#328).

    ``type_name`` alone keeps only the last segment, so ``A::R`` and
    ``B::R`` are indistinguishable.  The full typing path is resolved
    lexically from the usage outwards first; an explicitly qualified
    path that is not lexically visible is matched by its full name
    path.  Returns None when no single definition can be named.
    """
    return _declared_type_namespace(ns, collector.types)


def _inherited_supertypes(collector, definition):
    """Requirement definitions *definition* specializes, transitively (#329)."""
    found = []
    seen = {id(definition)}
    stack = [definition]
    while stack:
        current = stack.pop()
        for path in current.supertypes:
            target = None
            node = current.parent
            while node is not None and target is None:
                target = _descend_namespace(node, path)
                node = node.parent
            if target is None:
                continue
            if id(target) in seen:
                continue
            seen.add(id(target))
            found.append(target)
            stack.append(target)
    return found


def _inherited_requirement_constraints(collector):
    """Per-usage copies of a definition's required conditions (#286).

    SysML 2.0 §7.21: a requirement usage supplies the context for its
    definition, so a condition declared in the definition is also a
    condition on each usage, evaluated with that usage's redefined
    inputs bound.  The definition-level result stays in the report (it
    is unknown while the definition's own inputs are unbound).

    Usages are matched to a condition through the *definition namespace*
    their declared type resolves to, plus the definitions that one
    specializes transitively — not through the bare last segment of the
    type name, which merged same-named definitions in different packages
    (#328) and dropped usages typed by a specialization (#329).
    """
    usages = []
    for ns, _qname in _iter_namespaces(collector.root):
        if ns.definition or not ns.type_name:
            continue
        definition = _resolve_declared_type(collector, ns)
        if definition is None:
            continue
        definitions = {id(definition)}
        for inherited in _inherited_supertypes(collector, definition):
            definitions.add(id(inherited))
        usages.append((ns, definitions))
    if not usages:
        return []
    extra = []
    for qname, expr, scope, textual in collector.constraints:
        owner = scope[0] if scope else None
        if owner is None or not owner.definition:
            continue
        if owner.kind != "RequirementDefinition":
            continue
        label = qname.rsplit("::", 1)[-1]
        # The definition stays in the chain behind the usage: a feature
        # the usage does not redefine is inherited from the definition,
        # so an unbound input stays unbound instead of resolving to a
        # same-named feature elsewhere in the model.
        outer = [owner] + [ns for ns in scope if ns is not owner]
        for usage, definitions in usages:
            if id(owner) not in definitions:
                continue
            if _namespace_contains(owner, usage):
                continue
            extra.append(
                ("::".join(usage.qname + (label,)), expr, [usage] + outer, textual)
            )
    return extra


def evaluate_expression(expr, model=None, element=None, bindings=None, timeline=None):
    """Evaluate a standalone SysML expression against a model scope.

    Parameters
    ----------
    expr : str
        SysML v2 expression text (e.g. ``"mass * speed"``).
    model : Model, optional
        Model providing attribute values for name resolution.
    element : str, optional
        Qualified name of the element whose scope to use (e.g.
        ``"VehicleSpec::Vehicle"``) — names resolve against that
        element's attributes first, then outward.
    bindings : dict, optional
        Explicit name → value overrides (what-if).  Values may be
        numbers, bools, strings or pint Quantities.

    Returns
    -------
    The evaluated value (number, pint Quantity, bool, or str).
    """
    if model is not None:
        collector = _collect_model(model)
        scope = _scope_chain_for(collector, element) if element else [collector.root]
        evaluator = _Evaluator(
            scope,
            bindings=bindings,
            types=collector.types,
            calcs=collector.calcs,
            units=collector.units,
            timeline=timeline,
        )
    else:
        evaluator = _Evaluator([], bindings=bindings, timeline=timeline)
    expr_dict = _parse_expression_text(expr)
    return evaluator.evaluate(expr_dict)


def _calc_entry(entry):
    """``(expression, scope, parameters, steps)`` of a collected calc.

    The statement list (issue #300) is the fourth field; entries
    collected by an older path carry three, and run nothing.
    """
    expression, scope, params = entry[:3]
    steps = entry[3] if len(entry) > 3 else ()
    return expression, scope, params, steps


def evaluate_calculation(model, calc_name, bindings=None, args=None, timeline=None):
    """Evaluate a named ``calc def`` result expression.

    ``args`` binds the calc's ``in`` parameters positionally (declared
    defaults fill any gap); ``bindings`` supplies name overrides on top
    (e.g. what-if values).  Returns the evaluated value.
    """
    collector = _collect_model(model)
    entry = collector.calcs.get(calc_name)
    if entry is None:
        for qname, candidate in collector.calcs.items():
            if qname.rsplit("::", 1)[-1] == calc_name:
                entry = candidate
                break
    if entry is None:
        raise UnknownNameError(
            f"No calculation named '{calc_name}' — found: " f"{sorted(collector.calcs)}"
        )
    expr, scope, params, steps = _calc_entry(entry)
    call_bindings = _bind_calc_args(
        params,
        args,
        scope,
        collector.types,
        collector.calcs,
        0,
        calc_name,
        collector.units,
        timeline=timeline,
    )
    if bindings:
        call_bindings.update(bindings)
    evaluator = _Evaluator(
        scope,
        bindings=call_bindings,
        types=collector.types,
        calcs=collector.calcs,
        units=collector.units,
        timeline=timeline,
    )
    return evaluator._evaluate_calc_body(expr, steps, calc_name)


def check_constraints(model, bindings=None, timeline=None):
    """Evaluate every constraint body in the model.

    ``model`` may be a :class:`~sysmlpy.definition.Model` returned by
    :func:`~sysmlpy.loads`/:func:`~sysmlpy.load`, its grammar tree
    (``model.grammar``), a ``Package``, or a raw parser dict.  A parsed
    tree is used as-is, so no serialization or re-parse happens per call
    (issue #250); programmatic models fall back to ``dump()`` + re-parse.

    Returns a :class:`ConstraintReport`.
    """
    collector = _collect_model(model)
    results = []
    entries = list(collector.constraints)
    entries.extend(_inherited_requirement_constraints(collector))
    for qname, expr, scope, textual in entries:
        results.append(
            _constraint_result(
                collector, qname, expr, scope, textual, bindings, timeline
            )
        )
    return ConstraintReport(results=results)


def _constraint_result(
    collector, qname, expr, scope, textual, bindings=None, timeline=None
):
    """One :class:`ConstraintResult`; never raises (issue #278).

    The report is a sum of independent results, so the recovery path
    for a single constraint has to be total: a failure while
    evaluating the body, or a second failure while explaining the
    first one, is recorded on *this* result and cannot cost the caller
    the rest of the report.
    """
    result = ConstraintResult(qualified_name=qname)
    try:
        _fill_constraint_result(
            result, collector, expr, scope, textual, bindings, timeline
        )
    except Exception as e:  # defect in evaluation or in recovery itself
        result.value = None
        result.error = f"{type(e).__name__}: {e}"
        result.reason = ConstraintResult.UNCLASSIFIED
    return result


def _metadata_definition(scope):
    """The metadata definition that owns a constraint's *scope*, if any."""
    return next((ns for ns in scope if ns.kind == "MetadataDefinition"), None)


def _metadata_annotation_for(collector, scope):
    """The element a metadata application binds ``annotatedElement`` to.

    Returns the ``_Namespace`` of the element annotated by the metadata
    definition that owns *scope*, or ``None`` when that definition has no
    application in the model (issue #323) or its target is not a model
    element (issue #322).
    """
    definition = _metadata_definition(scope)
    if definition is None:
        return None
    for text in getattr(collector, "metadata_applications", {}).get(
        definition.name, ()
    ):
        segs = [part for part in text.split("::") if part]
        # The annotation names the element from the metadata usage's own
        # scope, so search outward from the definition's namespace: a plain
        # leaf name is resolved inside the enclosing package, not at the
        # root (issue #322).
        base = definition
        while base is not None:
            node = base
            for seg in segs:
                node = node.children.get(seg) if node is not None else None
                if node is None:
                    break
            if node is not None and node is not definition:
                return node
            base = base.parent
    return None


def _fill_constraint_result(
    result, collector, expr, scope, textual, bindings=None, timeline=None
):
    """Populate ``result`` in place; may raise (caught by the caller)."""
    # Issue #262: the constraint's own namespace joins the scope
    # chain, so locally-declared names resolve in the constraint's
    # scope first instead of colliding with sibling constraints or
    # being ignored behind a package-level feature.  An anonymous
    # constraint's stored qname is only a label (the anon counter
    # behind it may not match the namespace tree), so the rebuild
    # is best-effort and falls back to the collected walk scope.
    try:
        scope = _scope_chain_for(collector, result.qualified_name)
    except Exception:
        pass
    evaluator = _Evaluator(
        scope,
        bindings=bindings,
        types=collector.types,
        calcs=collector.calcs,
        units=collector.units,
        timeline=timeline,
    )
    # Issue #322: a metadata definition's constraint sees the element its
    # application annotates; issue #323: with no application there is no
    # such binding, and the operand is reported as missing input.
    evaluator.metadata_definition = _metadata_definition(scope)
    evaluator.metadata_annotated = _metadata_annotation_for(collector, scope)
    if expr is None:
        if textual:
            language, text = textual[0]
            result.expression_text = text
            result.error = (
                "not machine-evaluable \u2014 textual body in language "
                f"'{language or 'unspecified'}': {text!r}"
            )
            # Issue #245: a textual body is outside the supported
            # evaluation subset, not an evaluation failure.
            result.reason = ConstraintResult.UNSUPPORTED_EVALUATION
        else:
            # Issue #227: no result expression — the honest verdict is
            # unknown, not silent success.
            result.error = (
                "constraint body has no result expression \u2014 " "verdict is unknown"
            )
            result.reason = ConstraintResult.NO_RESULT_EXPRESSION
        return
    result.expression_text = _expression_text(expr)
    try:
        value = evaluator.evaluate(expr)
        if not isinstance(value, bool):
            result.error = (
                f"constraint did not evaluate to a boolean "
                f"(got {type(value).__name__}: {value!r})"
            )
            result.value = value
            result.reason = ConstraintResult.EVALUATION_ERROR
        else:
            result.value = value
    except UnsupportedExpressionError as e:
        result.error = str(e)
        result.reason = ConstraintResult.UNSUPPORTED_EVALUATION
    except MissingTemporalContext as e:
        # Issues #287/#295: a temporal predicate whose occurrence times
        # were never supplied is an unknown, never a false.
        result.error = str(e)
        result.reason = ConstraintResult.MISSING_INPUT
    except EvaluationError as e:
        result.error = str(e)
        # Issue #251/#260: a whole-body "structure" escape over an
        # unbound typed attribute is a missing value, not a structure.
        # Issue #278: the lookup is advisory, so it degrades to the
        # primary message instead of raising a second time.
        name = _mentioned_structure_name(result.error)
        if name is not None:
            node = _unbound_body_reference(evaluator, expr, name)
            if node is not None:
                result.error = _unbound_attribute_message(node)
        if _is_missing_input_message(result.error):
            # Issue #245: a declared input with no bound value (#243
            # wording) is distinguishable from a hard evaluation error.
            result.reason = ConstraintResult.MISSING_INPUT
        else:
            result.reason = ConstraintResult.EVALUATION_ERROR
    except Exception as e:  # pint dimensionality errors etc.
        result.error = f"{type(e).__name__}: {e}"
        result.reason = ConstraintResult.UNCLASSIFIED


def _is_missing_input_message(message):
    """True for the unbound-feature wording (#232/#243) — a declared
    input with no bound value, e.g.
    ``'n' is an unbound Integer — it has no value in this context``.
    The one-sided ``==`` undecidable suffix keeps the same wording, so
    those constraints classify as MISSING_INPUT too.
    """
    return "no value in this context" in message


def _mentioned_structure_name(message):
    """The quoted feature name of an escaped structure error (#251/#260)."""
    match = re.search(r"'([^']+)' is a structure", message)
    return match.group(1) if match else None


def _unbound_body_reference(evaluator, expr, name):
    """The unbound typed attribute ``name`` cited in the body, or None.

    ``_eval_operand`` (issues #232/#243) rewrites structure escapes only
    when the failing operand carries an operator context; a bare
    ``flag`` and the ``not flag`` spine recurse with ``operator=None``,
    so the diagnostic escapes whole-body evaluation.  At the constraint
    level the missing value is still the honest verdict: if the named
    reference in the body resolves to an unbound typed attribute,
    classify the constraint as missing input instead of an error.
    """
    stack = [expr]
    while stack:
        node = stack.pop()
        if not isinstance(node, dict):
            continue
        try:
            occurrence = evaluator._occurrence_node(node)
        except Exception:
            # Issue #278: this is an advisory lookup made while
            # explaining a primary failure.  Resolving the *other*
            # operand can fail on its own (e.g. #277 unbounded
            # multiplicity), and that secondary failure must not
            # replace the primary diagnostic — report "no rewrite".
            occurrence = None
        if occurrence is not None and getattr(occurrence, "name", None) == name:
            return occurrence
        if occurrence is not None:
            # Issue #344: a redefinition (``reading : Integer :>> raw``)
            # names its missing value on the declaration, while the
            # resolution above chases the alias to the base feature, so
            # the cited name belongs to the declaration rather than to
            # the resolved occurrence.
            declaration = evaluator._unbound_declaration(node, occurrence)
            if declaration is not None and getattr(declaration, "name", None) == name:
                return declaration
        for value in node.values():
            if isinstance(value, dict):
                stack.append(value)
            elif isinstance(value, list):
                stack.extend(item for item in value if isinstance(item, dict))
    return None


def _parse_expression_text(expr):
    """Parse a standalone expression into an OwnedExpression dict."""
    import sys
    from sysmlpy import load_grammar
    from sysmlpy.antlr_parser import SysMLSyntaxError

    wrapper = (
        "package __eval__ { part __p__ { attribute __e : Real := "
        + expr.strip().rstrip(";")
        + "; } }"
    )
    # The parse may happen deep inside evaluator recursion (glued-text
    # fallback); ANTLR's ATN lookahead walks need extra stack headroom.
    old_limit = sys.getrecursionlimit()
    sys.setrecursionlimit(max(old_limit, 5000))
    try:
        try:
            d = load_grammar(wrapper)
        except SysMLSyntaxError as e:
            raise EvaluationError(f"Cannot parse expression {expr!r}: {e}") from e
    finally:
        sys.setrecursionlimit(old_limit)
    oe = _find_first(d, "OwnedExpression")
    if oe is None:
        raise EvaluationError(f"Cannot parse expression {expr!r}")
    return oe
