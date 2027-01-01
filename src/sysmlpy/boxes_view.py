#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Adapter that renders a sysmlpy state machine as a `diagramboxes`
Diagram. (The `boxes` package was renamed to `diagramboxes` in v0.3.0
to avoid a PyPI name collision.)

Walks the visitor dict produced by :func:`sysmlpy.load_grammar` to find
StateDefinition / StateUsage / TransitionUsage / EntryTransitionMember nodes
and emits a diagramboxes Diagram with:

- rounded ``Node`` (stereotype ``«state»``) for each ``state`` member
- a filled ``StartNode`` (initial pseudostate) for each ``entry; then X;``
- an ``Edge`` from the initial pseudostate to the target state (no arrowhead)
- an ``Edge`` between states for each ``transition X first A accept B then C``
  with the trigger name as the label

The diagramboxes pseudostate shapes already match UML/SysML notation:
``StartNode`` = filled circle (initial), ``DoneNode`` = bullseye (final),
``DecisionNode`` = diamond (choice), ``ForkJoinNode`` = thick bar (fork/join),
``TerminateNode`` = X-in-circle (terminate). These are imported and re-aliased
as the state-machine pseudostates to make intent explicit in client code.

Public API
----------
``as_state_transition_view_boxes(model, focus=None) -> diagramboxes.Diagram``
    Build a Diagram from a parsed model (or a SysML text string).
``render_state_transition_view(model, focus=None, routing='orthogonal') -> str``
    Convenience: build + render to terminal braille string.
``render_state_transition_view_svg(model, focus=None, routing='orthogonal') -> str``
    Convenience: build + render to SVG string.
"""

from __future__ import annotations

from typing import Any, Optional, Union

try:
    from diagramboxes import (
        Diagram,
        Node,
        Edge,
        InitialPseudostate,
        JunctionPseudostate,
        ChoicePseudostate,
        ForkPseudostate,
        JoinPseudostate,
        FinalState,
        TerminatePseudostate,
        HistoryPseudostate,
        EntryPoint,
        ExitPoint,
        StateNode,
        OPEN,
        NONE,
        DASHED,
    )
except ImportError as _exc:  # pragma: no cover
    raise ImportError(
        "boxes_view requires the 'diagramboxes' package. Install with:\n"
        "  pip install 'sysmlpy[boxes]'   (or)   pip install diagramboxes"
    ) from _exc


def _assert_diagramboxes_capable(diagram_cls=Diagram) -> None:
    """Raise a clear error when the installed diagramboxes is too old (issue #17).

    The v2 action-flow shapes (``chamfer=`` octagons, ``action_start()``
    solid diamonds) landed in diagramboxes 0.15.1; the ``boxes`` extra
    used to be unconstrained, so stale environments surfaced raw
    ``TypeError: Diagram.add_node() got an unexpected keyword argument
    'chamfer'`` instead of actionable guidance.
    """
    import inspect

    add_node = getattr(diagram_cls, "add_node", None)
    if add_node is not None and "chamfer" in inspect.signature(add_node).parameters:
        return
    raise ImportError(
        "boxes_view's v2 action-flow shapes need diagramboxes >= 0.15.1\n"
        "(the 'chamfer=' octagons and 'action_start()' solid diamonds).\n"
        "The installed diagramboxes is older than that. Upgrade with:\n"
        "  pip install -U 'diagramboxes>=0.15.1'"
    )


def _iter_dict(node: Any):
    """Yield ``(name, dict)`` tuples for every dict with a ``name`` field."""
    if isinstance(node, dict):
        if "name" in node:
            yield node
        for v in node.values():
            yield from _iter_dict(v)
    elif isinstance(node, list):
        for it in node:
            yield from _iter_dict(it)


def _extract_target_from_succession(transition_succession: dict) -> Optional[str]:
    """Pull the target state name out of a ``TransitionSuccession`` dict.

    Structure: ``TransitionSuccession.ownedRelationship[0]
    = ConnectorEndMember.ownedRelatedElement[0] = ConnectorEnd
    .ownedRelationship[0] = OwnedReferenceSubsetting
    .ownedRelatedElement[0] = OwnedFeatureChain.feature
    = FeatureChain.ownedRelationship[*] = OwnedFeatureChaining
    .chainingFeature.names``

    The feature chain may have multiple ``OwnedFeatureChaining`` steps
    for dotted names like ``S2.S3`` — concatenate them with ``.`` to
    preserve the intended target.
    """
    fc = _find_named(transition_succession, "FeatureChain")
    if fc is None:
        # Fallback: pick the single QualifiedName if any.
        qn = _find_named(transition_succession, "QualifiedName")
        if qn and isinstance(qn.get("names"), list) and qn["names"]:
            return qn["names"][-1]
        return None

    # Walk the FeatureChain's ownedRelationship collecting every
    # OwnedFeatureChaining.chainingFeature.names.  Ordered by appearance
    # = outermost-to-innermost segment of the chain.
    def collect_chains(node, parts):
        if isinstance(node, dict):
            if node.get("name") == "OwnedFeatureChaining" and isinstance(
                node.get("chainingFeature"), dict
            ):
                cf = node["chainingFeature"]
                if (
                    cf.get("name") == "QualifiedName"
                    and isinstance(cf.get("names"), list)
                    and cf["names"]
                ):
                    parts.append(cf["names"][-1])
            for v in node.values():
                collect_chains(v, parts)
        elif isinstance(node, list):
            for it in node:
                collect_chains(it, parts)

    parts: list[str] = []
    collect_chains(fc, parts)
    if not parts:
        return None
    return ".".join(parts)


def _extract_accept_trigger(transition_usage: dict) -> Optional[str]:
    """Return the accept-trigger signal name from a TransitionUsage dict."""

    def find_first_named(n, target):
        if isinstance(n, dict):
            if n.get("name") == target:
                return n
            for v in n.values():
                r = find_first_named(v, target)
                if r is not None:
                    return r
        elif isinstance(n, list):
            for it in n:
                r = find_first_named(it, target)
                if r is not None:
                    return r
        return None

    payload = find_first_named(transition_usage, "PayloadParameter")
    if not payload:
        return None
    qn = find_first_named(payload, "QualifiedName")
    if qn and isinstance(qn.get("names"), list) and qn["names"]:
        return qn["names"][-1]
    return None


def _extract_transition_elements(transition_usage: dict) -> dict:
    """Return dict with keys: source, target, trigger, guard, name."""
    info = {
        "name": None,
        "source": None,
        "target": None,
        "trigger": None,
        "guard": None,
        "effect": None,
    }
    decl = transition_usage.get("declaration", {})
    decl_decl = decl.get("declaration", {}) if isinstance(decl, dict) else {}
    ident = decl_decl.get("identification", {}) if isinstance(decl_decl, dict) else {}
    if isinstance(ident, dict):
        info["name"] = ident.get("declaredName")

    for rel in transition_usage.get("ownedRelationship", []):
        nm = rel.get("name")
        if nm == "TransitionSourceMember":
            member = rel.get("memberElement", {})
            if isinstance(member, dict):
                names = member.get("names")
                if isinstance(names, list) and names:
                    info["source"] = names[-1]
        elif nm == "TransitionSuccessionMember":
            orel = rel.get("ownedRelatedElement", {})
            tgt = _extract_target_from_succession(orel)
            if tgt:
                info["target"] = tgt
        elif nm == "TriggerActionMember":
            # Shorthand ``accept <Sig> [when <expr>]``: the trigger
            # name AND its guard both live in this member.  Prefer the
            # payload's declared name; fall back to the generic search.
            trigger, guard = _payload_trigger_guard(rel)
            if trigger:
                info["trigger"] = trigger
            else:
                info["trigger"] = _extract_accept_trigger(transition_usage)
            if guard and info["guard"] is None:
                info["guard"] = guard
        elif nm == "GuardExpressionMember":
            info["guard"] = _extract_guard_expression(rel)
        elif nm == "EffectBehaviorMember":
            info["effect"] = _effect_text(rel) or rel.get("text")
    return info


def _extract_guard_expression(guard_member: dict) -> Optional[str]:
    """Try to recover a short textual form of the guard expression.

    The visitor emits GuardExpressionMember with ownedRelatedExpression
    that nests many levels of operator precedence.  We attempt to find a
    leaf ``QualifiedName`` (a single name like ``guard1``) for use as a
    label snippet.  If the expression is complex we return ``None`` and
    the caller will simply omit the guard from the diagram label.
    """

    def find_first_named(n, target):
        if isinstance(n, dict):
            if n.get("name") == target:
                return n
            for v in n.values():
                r = find_first_named(v, target)
                if r is not None:
                    return r
        elif isinstance(n, list):
            for it in n:
                r = find_first_named(it, target)
                if r is not None:
                    return r
        return None

    qn = find_first_named(guard_member, "QualifiedName")
    if qn and isinstance(qn.get("names"), list) and qn["names"]:
        return qn["names"][-1]
    return None


def _walk_named(node, target):
    """Yield every dict named *target* anywhere under *node*."""
    if isinstance(node, dict):
        if node.get("name") == target:
            yield node
        for v in node.values():
            yield from _walk_named(v, target)
    elif isinstance(node, list):
        for item in node:
            yield from _walk_named(item, target)


def _as_list(value):
    """Normalize grammar dict memberships: dict OR list OR None."""
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _qualified_name_leaf(node):
    """Last name of the first QualifiedName under *node* (or None)."""
    for qn in _walk_named(node, "QualifiedName"):
        names = qn.get("names")
        if isinstance(names, list) and names:
            return names[-1]
    return None


def _payload_trigger_guard(trigger_member: dict) -> tuple:
    """Recover ``(trigger_name, guard_text)`` from a TriggerActionMember.

    In the ``accept <Sig> [when <expr>]`` shorthand both the trigger
    name and its guard live inside the single TriggerActionMember::

        TriggerAction -> AcceptParameterPart -> PayloadParameterMember
        -> PayloadParameter

    The payload's ``identification.declaredName`` is the trigger signal
    name.  Its guard expression tree lives in ``PayloadParameter.tvp``
    (TriggerValuePart) -> TriggerExpression with ``kind.isWhen`` set.
    (The earlier generic QualifiedName search tripped over the guard
    here: ``accept Engage when key`` was reported as trigger ``key`` —
    the guard's own feature name.)

    A time trigger (``accept after 30 [s]`` / ``accept at t > 5``) has no
    ``identification`` at all, so it used to fall through to the generic
    QualifiedName search and surface as a signal named ``s``.  It is
    rendered here as ``after 30 [s]`` / ``at …`` — the same text the
    simulator's time-trigger classifier and ``send`` accept.
    """
    from sysmlpy.evaluator import _expression_text

    trigger_action = trigger_member.get("ownedRelatedElement") or {}
    part = trigger_action.get("part") or {}
    for part_rel in _as_list(part.get("ownedRelationship")):
        if part_rel.get("name") != "PayloadParameterMember":
            continue
        payload = part_rel.get("ownedRelatedElement") or {}
        ident = payload.get("identification") or {}
        trigger = ident.get("declaredName")
        guard = None
        tvp = payload.get("tvp") or {}
        for tfv in _as_list(tvp.get("ownedRelationship")):
            trigger_expr = tfv.get("ownedRelatedElement") or {}
            if trigger_expr.get("name") != "TriggerExpression":
                continue
            kind = trigger_expr.get("kind") or {}
            if kind.get("isAfter") or kind.get("isAt"):
                expr_text = None
                for oem in _as_list(trigger_expr.get("ownedRelationship")):
                    expr = (oem.get("ownedRelatedElement") or {}).get("expression")
                    if expr:
                        expr_text = _expression_text(expr) or _qualified_name_leaf(expr)
                        if expr_text:
                            break
                word = "after" if kind.get("isAfter") else "at"
                trigger = f"{word} {expr_text}" if expr_text else word
                break
            if not kind.get("isWhen"):
                continue
            for oem in _as_list(trigger_expr.get("ownedRelationship")):
                expr = (oem.get("ownedRelatedElement") or {}).get("expression")
                if expr:
                    guard = _expression_text(expr) or _qualified_name_leaf(expr)
        return trigger, guard
    return None, None


def _effect_text(effect_member: dict):
    """Recover a readable effect name/text from an EffectBehaviorMember."""
    from sysmlpy.evaluator import _expression_text

    node = (
        effect_member.get("memberElement")
        or effect_member.get("ownedRelatedElement")
        or {}
    )
    if not isinstance(node, dict):
        return None
    # Assignment effect (``do x := 5``): perform declaration with a
    # reference target and a value part — render ``target := value``.
    usage = node.get("usage") if isinstance(node.get("usage"), dict) else None
    decl = usage.get("declaration") if usage else None
    if isinstance(decl, dict) and decl.get("valuepart"):
        target = _qualified_name_leaf(decl.get("ownedRelationship") or {})
        value = None
        for expr in _walk_named(decl["valuepart"], "OwnedExpression"):
            value = _expression_text(expr.get("expression") or expr)
            if value:
                break
        if target and value:
            return f"{target} := {value}"
    for expr in _walk_named(node, "OwnedExpression"):
        text = _expression_text(expr.get("expression") or expr)
        if text:
            return text
    name = _qualified_name_leaf(node)
    if name:
        return name
    # send/accept/assignment effects carry their declaration as raw
    # ``text`` (the visitor's fallback for the alternatives it does not
    # class-construct).
    text = node.get("text")
    return text if isinstance(text, str) and text else None


def _state_action_label(member_name: str) -> str:
    """Visitor ``member_name`` → short label used inside a state box."""
    return {
        "EntryActionMember": "entry",
        "DoActionMember": "do",
        "ExitActionMember": "exit",
    }.get(member_name, "")


def _extract_action_reference(state_action_usage: dict) -> Optional[str]:
    """Try to recover a short action-name reference for entry/do/exit."""

    def find_first_named(n, target):
        if isinstance(n, dict):
            if n.get("name") == target:
                return n
            for v in n.values():
                r = find_first_named(v, target)
                if r is not None:
                    return r
        elif isinstance(n, list):
            for it in n:
                r = find_first_named(it, target)
                if r is not None:
                    return r
        return None

    qn = find_first_named(state_action_usage, "QualifiedName")
    if qn and isinstance(qn.get("names"), list) and qn["names"]:
        return qn["names"][-1]
    return None


def _find_named(node, target):
    """Recursive depth-first walk that returns the *first* dict
    whose ``name`` field equals ``target``.  Used as a convenience
    helper in places where the structure is irregular."""
    if isinstance(node, dict):
        if node.get("name") == target:
            return node
        for v in node.values():
            r = _find_named(v, target)
            if r is not None:
                return r
    elif isinstance(node, list):
        for it in node:
            r = _find_named(it, target)
            if r is not None:
                return r
    return None


def _top_member(item, target):
    """Return the first ``ownedRelationship`` dict at StateBodyItem-level
    whose ``name`` equals *target*, or None.  This is a *shallow* lookup
    that does not descend into sub-bodies (which we need to do
    separately for composite states).
    """
    if not isinstance(item, dict):
        return None
    for r in item.get("ownedRelationship", []):
        if isinstance(r, dict) and r.get("name") == target:
            return r
    return None


def _pseudostate_kind(usage: dict) -> Optional[str]:
    """Classify a usage inside a state body as a pseudostate marker.

    Recognizes history pseudostates: ``state h : HistoryUsage;`` /
    ``h : HistoryUsage;`` (typed) and — for bare *reference* usages
    only, as a name convention — ``h;``/``history;`` (untyped).
    Returns ``"history"`` or ``None``.
    """
    if not isinstance(usage, dict):
        return None
    decl = usage.get("declaration") or {}
    is_state = usage.get("name") == "StateUsage"

    def _hunt(x):
        if isinstance(x, dict):
            if (
                x.get("name") == "QualifiedName"
                and isinstance(x.get("names"), list)
                and x["names"]
            ):
                qns.append(x["names"])
            for v in x.values():
                _hunt(v)
        elif isinstance(x, list):
            for v in x:
                _hunt(v)

    qns: list = []
    _hunt(decl)
    typed_history = any(ns and ns[-1] == "HistoryUsage" for ns in qns)
    if typed_history:
        return "history"
    if is_state:
        return None  # a real state named h is a state, not a marker
    fd = decl.get("declaration") or {}
    name = (fd.get("identification") or {}).get("declaredName")
    if name in ("history", "h"):
        return "history"
    return None


def _state_declared_name(state_usage: dict) -> Optional[str]:
    """Extract the declaredName from a StateUsage dict."""
    decl = state_usage.get("declaration", {})
    cur = decl
    while isinstance(cur, dict):
        ident = cur.get("identification")
        if isinstance(ident, dict) and ident.get("declaredName"):
            return ident["declaredName"]
        cur = cur.get("declaration")
    return None


def _collect_state_body(
    items: list, prefix: str = "", is_parallel: Optional[bool] = None
) -> dict:
    """Walk one ``StateDefBody`` / ``StateUsageBody`` item list.

    Returns a dict with keys::

        {
          "parallel": bool,
          "states": [{name, body, parallel, entry, do, exit,
                      states, initial, transitions, composites}, ...],
          "initial": <state name:str>|None,
          "transitions": [ {name, source, target, trigger, guard}, ... ],
          "composites": [ {name, items, ...}, ... ],
          "pseudostates": [ {name, kind}, ... ],
          "entry": <action label str|None>,
          "do": <action label str|None>,
          "exit": <action label str|None>,
        }
    """
    result = {
        "parallel": bool(is_parallel),
        "states": [],
        "initial": None,
        "transitions": [],
        "composites": [],
        "pseudostates": [],
        "entry": None,
        "do": None,
        "exit": None,
    }

    for item in items:
        if not isinstance(item, dict):
            continue
        # Check for a top-level Target/Source/Transition member first —
        # they can appear alongside a StateUsage in the same StateBodyItem
        # (the ``accept X then Y`` shorthand tucked in after ``state S;``).
        # The StateUsage branch below intentionally only fires when the
        # only thing in this item is a state declaration, to avoid the
        # shorthand getting swallowed by the StateUsage continue.

        ttu_member = _top_member(item, "TargetTransitionUsageMember")
        if ttu_member is not None:
            ttu = ttu_member.get("ownedRelatedElement", {})
            if isinstance(ttu, dict):
                t = _extract_target_transition_usage(ttu)
                if t is not None:
                    result["transitions"].append(t)
            # The item may ALSO contain a StateUsage for the source —
            # we still want to register that state below, so don't continue.

        ss = _top_member(item, "SourceSuccessionMember")
        if ss is not None:
            t = _extract_accept_then_shorthand(item)
            if t is not None:
                result["transitions"].append(t)

        tu_member = _top_member(item, "TransitionUsageMember")
        if tu_member is not None:
            orel = tu_member.get("ownedRelatedElement", {})
            if isinstance(orel, dict) and orel.get("name") == "TransitionUsage":
                result["transitions"].append(_extract_transition_elements(orel))
            continue

        # entry/do/exit on the enclosing state (only when no other
        # recognizable member is present — these are members of the
        # enclosing region, not of a substate)
        entry_do_exit_handled = False
        for member_key, slot in (
            ("EntryActionMember", "entry"),
            ("DoActionMember", "do"),
            ("ExitActionMember", "exit"),
        ):
            am = _top_member(item, member_key)
            if am is not None:
                orel = am.get("ownedRelatedElement", {})
                ref = (
                    _extract_action_reference(orel) if isinstance(orel, dict) else None
                )
                if ref:
                    if prefix and ref.startswith(prefix):
                        ref = ref[len(prefix) :]
                    result[slot] = ref
                else:
                    result[slot] = result[slot] or ""
                entry_do_exit_handled = True
                break
        et = _top_member(item, "EntryTransitionMember")
        if et is not None:
            tgt = _extract_target_from_succession(et.get("ownedRelatedElement", {}))
            if tgt:
                result["initial"] = tgt

        bm = _top_member(item, "BehaviorUsageMember")
        if bm is not None:
            orel = bm.get("ownedRelatedElement", {})
            if isinstance(orel, dict) and orel.get("name") == "BehaviorUsageElement":
                su = orel.get("ownedRelationship", {})
                if isinstance(su, dict) and su.get("name") == "StateUsage":
                    if _pseudostate_kind(su):
                        sname = _state_declared_name(su)
                        if sname:
                            result["pseudostates"].append(
                                {"name": sname, "kind": "history"}
                            )
                        continue
                    sname = _state_declared_name(su)
                    if sname:
                        sub_body = su.get("body", {})
                        sub_def_body = (
                            sub_body.get("body", {})
                            if isinstance(sub_body, dict)
                            else {}
                        )
                        sub_part = (
                            sub_def_body.get("part", {})
                            if isinstance(sub_def_body, dict)
                            else {}
                        )
                        sub_items = (
                            sub_part.get("item", [])
                            if isinstance(sub_part, dict)
                            else []
                        )
                        sub_parallel = (
                            bool(sub_def_body.get("isParallel"))
                            if isinstance(sub_def_body, dict)
                            else False
                        )
                        if sub_items:
                            inner = _collect_state_body(
                                sub_items,
                                prefix=f"{prefix}{sname}.",
                                is_parallel=sub_parallel,
                            )
                            result["composites"].append(
                                {
                                    "name": sname,
                                    "items": sub_items,
                                    **inner,
                                }
                            )
                            result["states"].append({"name": sname, **inner})
                        else:
                            result["states"].append(
                                {
                                    "name": sname,
                                    "parallel": False,
                                    "entry": None,
                                    "do": None,
                                    "exit": None,
                                    "states": [],
                                    "initial": None,
                                    "transitions": [],
                                    "composites": [],
                                    "pseudostates": [],
                                }
                            )
                        continue

        # History / pseudostate markers as bare references in a state
        # body (``h;``, ``history;``, ``h : HistoryUsage;``).  They are
        # not states; sim treats transitions targeting them as history
        # re-entries.
        ps_name, ps_kind = None, None
        for member_name in ("NonOccurrenceUsageMember", "OccurrenceUsageMember"):
            pm = _top_member(item, member_name)
            if pm is None:
                continue
            orel = pm.get("ownedRelatedElement")
            orel_list = (
                orel
                if isinstance(orel, list)
                else ([orel] if isinstance(orel, dict) else [])
            )
            for oe in orel_list:
                usage = oe.get("ownedRelatedElement") if isinstance(oe, dict) else None
                if isinstance(usage, dict):
                    kind = _pseudostate_kind(usage)
                    if kind:
                        ps_name, ps_kind = usage, kind
        if ps_name is not None:
            fd = (ps_name.get("declaration") or {}).get("declaration") or {}
            nm = (fd.get("identification") or {}).get("declaredName")
            if nm:
                result["pseudostates"].append({"name": nm, "kind": ps_kind})
            continue

        # If this item was a pure entry/do/exit member, we already
        # handled it above and there's nothing else to register.
        if entry_do_exit_handled:
            continue
        # entry/do/exit on the enclosing state
        for member_key, slot in (
            ("EntryActionMember", "entry"),
            ("DoActionMember", "do"),
            ("ExitActionMember", "exit"),
        ):
            am = _find_named(item, member_key)
            if am is not None:
                orel = am.get("ownedRelatedElement", {})
                ref = (
                    _extract_action_reference(orel) if isinstance(orel, dict) else None
                )
                if ref:
                    # Strip the running prefix already attached to deeper names
                    if prefix and ref.startswith(prefix):
                        ref = ref[len(prefix) :]
                    result[slot] = ref
                else:
                    # Empty action — still represent it (e.g. ``entry;``)
                    result[slot] = result[slot] or ""
                break
        # entry; then X;
        et = _find_named(item, "EntryTransitionMember")
        if et is not None:
            tgt = _extract_target_from_succession(et.get("ownedRelatedElement", {}))
            if tgt:
                result["initial"] = tgt
    return result


def _extract_target_transition_usage(ttu: dict) -> Optional[dict]:
    """Extract a transition from a ``TargetTransitionUsage`` shorthand.

    Structure (from inspecting the visitor output):
      ownedRelationship1 = TriggerActionMember (accept trigger)
      ownedRelationship2 = optional GuardExpressionMember
      ownedRelationship3 = optional EffectBehaviorMember
      ownedRelationship4 = TransitionSuccessionMember (target via
        ``TransitionSuccession.ownedRelationship[0]
        .ownedRelatedElement[0].ownedRelationship[0]
        .ownedRelatedElement[0].feature.ownedRelationship[0]
        .chainingFeature.names[-1]``)

    The source state is the lexically previous declared state in the
    enclosing region.  We set ``source=None`` here so the build phase
    can back-fill it from "the most recently emitted state".
    """
    info = {
        "name": None,
        "source": None,
        "target": None,
        "trigger": None,
        "guard": None,
    }
    info["effect"] = None
    rel1 = ttu.get("ownedRelationship1", {})
    if isinstance(rel1, dict) and rel1.get("name") == "TriggerActionMember":
        trigger, guard = _payload_trigger_guard(rel1)
        if trigger:
            info["trigger"] = trigger
        else:
            payload = _find_named(rel1, "PayloadParameter")
            if payload is not None:
                qn = _find_named(payload, "QualifiedName")
                if qn and isinstance(qn.get("names"), list) and qn["names"]:
                    info["trigger"] = qn["names"][-1]
        if guard and info["guard"] is None:
            info["guard"] = guard
    rel2 = ttu.get("ownedRelationship2", {})
    if isinstance(rel2, dict) and rel2.get("name") == "GuardExpressionMember":
        info["guard"] = _extract_guard_expression(rel2)
    rel3 = ttu.get("ownedRelationship3", {})
    if isinstance(rel3, dict) and rel3.get("name") == "EffectBehaviorMember":
        info["effect"] = _effect_text(rel3) or rel3.get("text")
    rel4 = ttu.get("ownedRelationship4", {})
    if isinstance(rel4, dict) and rel4.get("name") == "TransitionSuccessionMember":
        orel = rel4.get("ownedRelatedElement", {})
        tgt = _extract_target_from_succession(orel)
        if tgt:
            info["target"] = tgt
    if info["target"] is None:
        return None
    return info


def _extract_accept_then_shorthand(state_body_item: dict) -> Optional[dict]:
    """Convert the ``accept X then Y`` shorthand into a TransitionUsage-like dict.

    The shorthand succession lives in StateBodyItem as:
      SourceSuccessionMember → SourceSuccession (with a source behavior usage,
      usually an unnamed accept action) ... then GuardedTargetSuccession with
      the target name.  In practice this is rare in real models — most
    writers use named transitions.  If we cannot recover a clean (source,
    target, trigger) triple, return None.
    """
    # Locate the accept trigger via TriggerActionMember / AcceptActionUsage
    trigger = None

    def find_first_named(n, target):
        if isinstance(n, dict):
            if n.get("name") == target:
                return n
            for v in n.values():
                r = find_first_named(v, target)
                if r is not None:
                    return r
        elif isinstance(n, list):
            for it in n:
                r = find_first_named(it, target)
                if r is not None:
                    return r
        return None

    payload = find_first_named(state_body_item, "PayloadParameter")
    if payload:
        qn = find_first_named(payload, "QualifiedName")
        if qn and isinstance(qn.get("names"), list) and qn["names"]:
            trigger = qn["names"][-1]

    # Target: SuccessionFlow or QualifiedName on GuardedTargetSuccession
    target = None
    gts = find_first_named(state_body_item, "GuardedTargetSuccession")
    if gts is not None:
        tgt_qn = find_first_named(gts, "QualifiedName")
        if tgt_qn and isinstance(tgt_qn.get("names"), list) and tgt_qn["names"]:
            target = tgt_qn["names"][-1]

    # Source is the closest declared state in the enclosing region; we
    # don't know it locally here, so leave it as None and let the caller
    # resolve it as "previous declared state".  For now return None unless
    # both trigger and target are present.
    if trigger is not None and target is not None:
        return {
            "name": None,
            "source": None,
            "target": target,
            "trigger": trigger,
            "guard": None,
        }
    return None


def _state_body_items(state_def_like: dict) -> tuple:
    """Return (items, is_parallel) for a StateDefinition *or* a composite
    StateUsage. The two have the same body shape: ``.body.part.item`` and
    ``.body.isParallel``. The StateUsage wraps its StateDefBody one level
    deeper — ``.body.body.part.item`` — so we handle both.

    Returns ([], False) if the body structure cannot be found.
    """
    body = state_def_like.get("body", {})
    # StateDefinition: body.part.item / body.isParallel
    if isinstance(body, dict) and "part" in body:
        part = body.get("part") or {}
        items = part.get("item", []) if isinstance(part, dict) else []
        is_parallel = bool(body.get("isParallel")) if isinstance(body, dict) else False
        return items, is_parallel
    # StateUsage: body.body.part.item / body.body.isParallel
    inner = body.get("body", {}) if isinstance(body, dict) else {}
    if isinstance(inner, dict) and "part" in inner:
        part = inner.get("part") or {}
        items = part.get("item", []) if isinstance(part, dict) else []
        is_parallel = (
            bool(inner.get("isParallel")) if isinstance(inner, dict) else False
        )
        return items, is_parallel
    return [], False


def _collect_state_machine(visit_dict: dict) -> list:
    """Return a list of state-machine descriptors.

    Each descriptor is a dict::

        {
          "name": <state def / state usage name>,
          "parallel": bool,
          "states": [{name, body, parallel, ...}, ...],
          "initial": <state name:str>|None,
          "transitions": [{name, source, target, trigger, guard}, ...],
          "composites": [{name, items, ...}, ...],
        }

    Both top-level ``state def X { … }`` (StateDefinition) and top-level
    ``state X { … }`` (StateUsage with a body) are recognized, so models
    that put their state machine at package level (the common pattern
    used by the INCOSE flashlight / OMG Simple State Example) work too.

    Nested StateUsages inside another StateDefinition/StateUsage — the
    substates — are *not* emitted as standalone machines; they are
    handled by the recursive ``_collect_state_body`` walk.
    """
    machines: list[dict] = []
    # Track IDs of every StateUsage dict nested inside an already-collected
    # machine — so we don't duplicate them as their own top-level machines.
    nested_state_usage_ids: set = set()

    def _mark_nested_state_usages(node_obj):
        if isinstance(node_obj, dict):
            if node_obj.get("name") == "StateUsage":
                nested_state_usage_ids.add(id(node_obj))
            for v in node_obj.values():
                _mark_nested_state_usages(v)
        elif isinstance(node_obj, list):
            for it in node_obj:
                _mark_nested_state_usages(it)

    for node in _iter_dict(visit_dict):
        nm = node.get("name")
        if nm not in ("StateDefinition", "StateUsage"):
            continue
        if id(node) in nested_state_usage_ids:
            continue
        items, is_parallel = _state_body_items(node)
        if nm == "StateUsage" and not items:
            continue

        decl = node.get("declaration", {})
        sm_name = None
        # Walk the declaration chain looking for an identification
        cur = decl
        while isinstance(cur, dict) and sm_name is None:
            ident = cur.get("identification")
            if isinstance(ident, dict) and ident.get("declaredName"):
                sm_name = ident["declaredName"]
                break
            cur = cur.get("declaration")
            if cur is None or not isinstance(cur, dict):
                break

        sm = {
            "name": sm_name,
            "parallel": is_parallel,
            "states": [],
            "initial": None,
            "transitions": [],
            "composites": [],
        }
        sm.update(_collect_state_body(items, is_parallel=is_parallel))
        # Mark every StateUsage reachable from this machine's items tree
        # as nested, so the outer _iter_dict pass skips them when it
        # surfaces them later.
        _mark_nested_state_usages(items)
        machines.append(sm)
    return machines


def as_state_transition_view_boxes(
    model: Union[str, "sysmlpy.Model", dict],
    focus: Optional[str] = None,
    include_legend: bool = False,
):
    """Build a ``boxes.Diagram`` from a parsed SysML state machine.

    Parameters
    ----------
    model
        Either:
        - raw SysML text (will be parsed via ``load_grammar``)
        - a dict returned by ``sysmlpy.load_grammar()``
        - a ``sysmlpy.Model`` object returned by ``sysmlpy.loads()``
    focus
        Name of the ``state def`` to render. If None and only one state def
        is present, it is chosen automatically; otherwise the first is used
        (and a note is printed when multiple are present).
    include_legend
        Currently unused; reserved for a future ASCII legend.

    Returns
    -------
    boxes.Diagram
    """
    import sysmlpy

    if isinstance(model, str):
        visit_dict = sysmlpy.load_grammar(model)
    elif isinstance(model, dict):
        visit_dict = model
    elif hasattr(model, "children"):  # parsed Model
        # Re-parse from dump() to obtain the visitor dict.
        visit_dict = sysmlpy.load_grammar(model.dump())
    else:
        raise TypeError(f"Unsupported model type: {type(model).__name__}")

    machines = _collect_state_machine(visit_dict)
    if not machines:
        return Diagram()

    if focus is not None:
        candidates = [m for m in machines if m["name"] == focus]
        if not candidates:
            raise ValueError(
                f"No state def named {focus!r}; found {[m['name'] for m in machines]}"
            )
        sm = candidates[0]
    elif len(machines) == 1:
        sm = machines[0]
    else:
        sm = machines[0]
        print(
            f"[boxes_view] multiple state defs found: {[m['name'] for m in machines]}; rendering {sm['name']!r}. Pass focus= to choose."
        )

    d = Diagram()
    state_nodes: dict[str, Node] = {}
    # Cache the implicit "done" final-state node per container namespace so
    # multiple incoming transitions into `done` reuse one bullseye.
    final_cache: dict[str, object] = {}

    def _state_attributes(level: dict) -> list:
        attrs = []
        if level.get("entry") is not None:
            attrs.append(f"entry / {level['entry']}" if level["entry"] else "entry /")
        if level.get("do") is not None:
            attrs.append(f"do / {level['do']}" if level["do"] else "do /")
        if level.get("exit") is not None:
            attrs.append(f"exit / {level['exit']}" if level["exit"] else "exit /")
        return attrs

    def _build(level: dict, namespace: str, parent_node=None):
        """Emit states + transitions for one level of the state machine.

        Composite (nested) states are emitted as <StateNode> instances
        *nested inside their parent node* (diagramboxes v0.4.0 composite
        structure), and their sub-states and transitions are emitted as
        children of the composite.  Names stay namespace-qualified in
        ``state_nodes`` for resolution.  Transition endpoints that
        resolve via unqualified NAME are matched locally; if not found
        locally they fall back to being prefixed with the parent
        namespace.
        """
        composite_names = {comp["name"] for comp in level.get("composites", [])}

        # States list can be either plain names (strings) or dicts with
        # entry/do/exit/parallel metadata — handle both shapes.
        plain_states = []
        for state in level["states"]:
            if isinstance(state, dict):
                plain_states.append(state)
            else:
                plain_states.append({"name": state, "parallel": False})

        # Emit composite states and recurse
        for comp in level.get("composites", []):
            comp_full = comp["name"] if not namespace else f"{namespace}.{comp['name']}"
            attrs = _state_attributes(comp)
            if comp.get("parallel"):
                # indicate parallel composition by adding a «parallel»
                # stereotype alongside the default «state» stereotype.
                state_nodes[comp_full] = d.add_node(
                    comp["name"],
                    stereotypes=["state", "parallel"],
                    attributes=attrs,
                    rounded=True,
                    parent=parent_node,
                )
            else:
                state_nodes[comp_full] = d.add_node(
                    comp["name"],
                    stereotypes=["state"],
                    attributes=attrs,
                    rounded=True,
                    parent=parent_node,
                )
            _build(comp, namespace=comp_full, parent_node=state_nodes[comp_full])

        # Emit plain (non-composite) states so they're registered.
        # Prefer the dict form for entry/do/exit attribute population.
        for state in plain_states:
            sname = state["name"]
            if sname in composite_names:
                continue  # already emitted as a composite
            full = sname if not namespace else f"{namespace}.{sname}"
            attrs = _state_attributes(state)
            state_nodes[full] = d.add_node(
                sname,
                stereotypes=["state"],
                attributes=attrs,
                rounded=True,
                parent=parent_node,
            )

    _build(sm, namespace="")

    def _resolve(name: str, namespace: str):
        """Try resolving a transition endpoint to a registered node.

        First try the bare name; then try namespace-qualified name; then
        walk up the namespace chain.  Special-case `done`, which is the
        SysML v2 implicit final state (see spec §7.18) — we synthesize a
        bullseye final state node on first encounter in each container
        namespace.
        """
        if name == "done":
            # Synthesize / reuse a final-state bullseye for this region,
            # nested inside the region's composite state (v0.4.0).
            key = namespace or "_top"
            if key not in final_cache:
                region_node = state_nodes.get(namespace)
                final_cache[key] = d.add_final_state(parent=region_node)
            return final_cache[key]
        if name in state_nodes:
            return state_nodes[name]
        if namespace:
            full = f"{namespace}.{name}"
            if full in state_nodes:
                return state_nodes[full]
            parts = namespace.split(".")
            for i in range(len(parts) - 1, 0, -1):
                candidate = f"{'.'.join(parts[:i])}.{name}"
                if candidate in state_nodes:
                    return state_nodes[candidate]
        # Last-segment fallback (diagramboxes v0.4.0 nesting): an
        # unqualified name may refer to a state nested inside a
        # composite declared in this region (e.g. `transition Running
        # then Stopped;` where Stopped lives inside Running).
        cands = [full for full in state_nodes if full.endswith("." + name)]
        if len(cands) == 1:
            return state_nodes[cands[0]]
        if len(cands) > 1:
            if namespace:
                pref = [c for c in cands if c.startswith(namespace + ".")]
                cands = pref or cands
            print(
                f"[boxes_view] ambiguous endpoint {name!r}: {cands}; using {cands[0]!r}"
            )
            return state_nodes[cands[0]]
        return None

    def _emit_transitions(level: dict, namespace: str):
        initial_node = None
        # Back-fill implicit-source transitions from the most-recently
        # declared state in this region (SysML v2 ``accept X then Y``
        # shorthand attaches the transition to the preceding ``state X;``).
        most_recent_state = None
        for s in level["states"]:
            sname = s["name"] if isinstance(s, dict) else s
            full = sname if not namespace else f"{namespace}.{sname}"
            if full in state_nodes:
                most_recent_state = state_nodes[full]

        if level["initial"] is not None:
            region_node = state_nodes.get(namespace)
            initial_node = d.add_initial(parent=region_node)
            tgt = _resolve(level["initial"], namespace)
            if tgt is not None:
                d.add_edge(initial_node, tgt, source_style=NONE, target_style=NONE)
            else:
                print(
                    f"[boxes_view] initial target {level['initial']!r} not resolvable from namespace {namespace!r}"
                )
        for tr in level["transitions"]:
            if tr["source"] is None:
                # Implicit source = most-recent declared state in region
                src = most_recent_state
            else:
                src = _resolve(tr["source"], namespace)
            dst = _resolve(tr["target"], namespace)
            if src is None or dst is None:
                print(
                    f"[boxes_view] transition {tr.get('name')!r}: missing endpoint (src={tr['source']}, dst={tr['target']}) [ns={namespace!r}]"
                )
                continue
            # Compose trigger and guard into the edge label.
            label_parts = []
            if tr.get("trigger"):
                label_parts.append(tr["trigger"])
            if tr.get("guard"):
                label_parts.append(f"[{tr['guard']}]")
            if tr.get("name") and not tr.get("trigger"):
                label_parts.append(tr["name"])
            label = " ".join(label_parts) if label_parts else None
            d.add_edge(src, dst, target_style=OPEN, label=label)
        for comp in level.get("composites", []):
            comp_full = comp["name"] if not namespace else f"{namespace}.{comp['name']}"
            _emit_transitions(comp, namespace=comp_full)

    _emit_transitions(sm, namespace="")

    return d


def render_state_transition_view(
    model: Union[str, "sysmlpy.Model", dict],
    focus: Optional[str] = None,
    routing: str = "orthogonal",
    **layout_kw,
) -> str:
    """Convenience: build + render to terminal braille string."""
    d = as_state_transition_view_boxes(model, focus=focus)
    return d.render(routing=routing, **layout_kw)


def render_state_transition_view_svg(
    model: Union[str, "sysmlpy.Model", dict],
    focus: Optional[str] = None,
    routing: str = "orthogonal",
    scale: float = 1.5,
    **layout_kw,
) -> str:
    """Convenience: build + render to SVG string."""
    d = as_state_transition_view_boxes(model, focus=focus)
    return d.render_svg(routing=routing, scale=scale, **layout_kw)


__all__ = [
    "as_state_transition_view_boxes",
    "render_state_transition_view",
    "render_state_transition_view_svg",
    "InitialPseudostate",
    "JunctionPseudostate",
    "ChoicePseudostate",
    "ForkPseudostate",
    "JoinPseudostate",
    "FinalState",
    "TerminatePseudostate",
    "HistoryPseudostate",
    "EntryPoint",
    "ExitPoint",
    "StateNode",
    # declared SysML v2 views (issue #269)
    "as_declared_view_boxes",
    "render_declared_view",
    "render_declared_view_svg",
]


def _iv_find_direction(grammar_obj):
    """Recover ``'in' / 'out' / 'inout'`` from a grammar object tree.

    Ports carry their direction in a nested ``FeatureDirection`` object
    (``in port p ...`` → ``PortUsage.prefix → RefPrefix.direction``;
    typed ports get it from the port definition's directed item prefix).
    The visitor classifies every tree as ``children`` (a list, a single
    child, or None — see ``_afv_kids``) *and* direct attribute values, so
    both are walked, guarded against self/iterable surprises.
    """
    if grammar_obj is None:
        return None
    try:
        cname = grammar_obj.__class__.__name__
    except AttributeError:
        return None
    if cname == "FeatureDirection":
        if getattr(grammar_obj, "isIn", False):
            return "in"
        if getattr(grammar_obj, "isOut", False):
            return "out"
        if getattr(grammar_obj, "isInOut", False):
            return "inout"
        return None

    def _values(node):
        try:
            result = list(getattr(node, "children", None) or [])
        except TypeError:
            result = []
        try:
            result.extend(vars(node).values())
        except TypeError:
            pass
        return result

    def _walk(node, depth, seen):
        if depth > 16 or node is None:
            return None
        nid = id(node)
        if nid in seen:
            return None
        seen.add(nid)
        try:
            if node.__class__.__name__ == "FeatureDirection":
                return _iv_find_direction(node)
        except AttributeError:
            return None
        for v in _values(node):
            if v is None or isinstance(v, (str, int, float, bool, dict)):
                continue
            for item in (v if isinstance(v, list) else [v]):
                if hasattr(item, "__class__"):
                    inner = seen  # share: an object classified once is walked once
                    found = _walk(item, depth + 1, inner)
                    if found:
                        return found
        return None

    return _walk(grammar_obj, 0, set())


def _iv_def_of(model, typed_by: Optional[str]):
    """Resolve a ``typed_by`` name to its definition element (or None)."""
    if not typed_by:
        return None
    from sysmlpy.plantuml import _resolve_typed_def

    d_el = _resolve_typed_def(model, typed_by)
    return d_el if getattr(d_el, "is_definition", False) else None


def _iv_definition_chain(model, typed_by: Optional[str]):
    """Yield the definition element per link of the specializes chain."""
    seen = set()
    cur = typed_by
    while cur:
        base = cur.split("::")[-1]
        if base in seen:
            return
        seen.add(base)
        d_el = _iv_def_of(model, cur)
        if d_el is None:
            return
        yield d_el
        cur = (getattr(d_el, "specializes_names", None) or [None])[0]


def as_interconnection_view_boxes(
    model: Union[str, "sysmlpy.Model", dict],
    focus: Optional[str] = None,
    include_external: bool = False,
) -> "Diagram":
    """Build a boxes (diagramboxes) interconnection diagram from a model.

    Renders a SysML v2 interconnection view:

    - ``part`` usages as solid boxes in official SysML v2 notation: the
      usage's type rides in the name row (``«part» engine : Engine``);
      usages nested inside other part usages are nested as
      composite children (``Node.add_child``).
    - ``ref`` (reference) usages as dashed boxes (``«ref»``, typed
      usages as ``«ref» name : Type``).
    - ``attribute`` usages (own or inherited through the typed
      definition chain) in the box's attribute compartment
      (``+ name : Type``).
    - ``port`` usages as boundary ports (``node.add_port``) with the
      direction recovered from the port's grammar (`in port`/`out port`
      prefix or a directed item of its port definition) — ``in`` ports
      draw on the left, ``out`` ports on the right; directionless ports
      keep the classic source-right / target-left side choice.
    - ``connection`` usages as edges: chained endpoints
      (``connect a.p to b.q``) connect port-to-port, plain endpoints
      connect box-to-box; the connector's type shows in the edge label
      (``clutch : ClutchType``).

    Parameters
    ----------
    model : str, sysmlpy.Model, or dict
        SysML v2 text, a loaded Model, or a parsed definition dict.
    focus : str, optional
        Restrict the view to connections touching this part.
    include_external : bool, optional
        If True (default False), parts outside the focus scope that
        still participate in connections are included.

    Returns
    -------
    diagramboxes.Diagram
    """
    from sysmlpy.plantuml import _extract_connections

    import sysmlpy as _sysmlpy

    if isinstance(model, str):
        model = _sysmlpy.loads(model)
    elif isinstance(model, dict):
        model = _sysmlpy.loads(_sysmlpy.dump(model))
    if not hasattr(model, "all"):
        raise TypeError(f"Unsupported model type: {type(model).__name__}")

    # ---- 1. catalog part / reference usages with their part parent ------
    catalog: dict = {}  # name -> [element, parent_name | None]

    def _scan(el, pkey):
        st = getattr(el, "sysml_type", None)
        nm = getattr(el, "name", None)
        is_def = getattr(el, "is_definition", False)
        if st in ("part", "reference") and not is_def:
            if nm and nm not in catalog:
                catalog[nm] = [el, pkey]
            if st == "part":
                pkey = nm
            for c in getattr(el, "children", None) or []:
                _scan(c, pkey)
            return
        if is_def:
            # Members of a definition are not usages of a rendered box;
            # ports/attributes surface through the typed-by chain instead.
            return
        for c in getattr(el, "children", None) or []:
            _scan(c, pkey)

    top = getattr(model, "children", None) or []
    if (
        len(top) == 1
        and getattr(top[0], "sysml_type", None) == "package"
        and getattr(top[0], "name", None) == "Model"
    ):
        top = top[0].children or []
    for c in top:
        _scan(c, None)

    # ---- 2. connections + their typed labels ----------------------------
    conns = []
    for from_names, to_names, cname in _extract_connections(model):
        if not from_names or not to_names:
            continue
        if focus is not None:
            focus_root = focus.split(".")[0]
            ends = (from_names[0], to_names[0])
            if focus_root not in ends:
                continue
        conns.append((from_names, to_names, cname))

    if not conns:
        raise ValueError(
            "as_interconnection_view_boxes: no connections found"
            + (f" touching {focus!r}" if focus else "")
        )

    conn_type: dict = {}
    for ce in model.all("connection"):
        if getattr(ce, "is_definition", False):
            continue
        nm = getattr(ce, "name", None)
        if nm and nm not in conn_type:
            tb = getattr(ce, "typed_by_name", None)
            conn_type[nm] = tb.split("::")[-1] if tb else None

    # ---- 3. inclusion: participants + their part-usage ancestors --------
    # Every participant is drawn; so is each ancestor part usage AND each
    # chained segment naming a nested part/ref usage — a v2 connector
    # binds that nested element, so it must be visible (Node.add_child).
    included: set = set()
    for from_names, to_names, _n in conns:
        for names in (from_names, to_names):
            included.add(names[0])
            for nm in names[1:]:
                if nm in catalog:
                    included.add(nm)
    for nm in list(included):
        cur = nm
        while cur in catalog:
            parent_name = catalog[cur][1]
            if not parent_name or parent_name not in catalog:
                break
            included.add(parent_name)
            cur = parent_name

    # ---- 4. nodes (parents created before children) ----------------------
    # Composite re-anchoring stays OFF: a v2 connection binding a nested
    # part usage reaches the nested part itself (the IBD convention of
    # retargeting cross-boundary connectors to the owning composite is
    # v1 behavior and hides the bound element).
    d = Diagram()
    d.reanchor_nested = False
    nodes: dict = {}

    def _depth(nm):
        depth = 0
        cur = nm
        while cur in catalog and catalog[cur][1]:
            depth += 1
            cur = catalog[cur][1]
        return depth

    def _typed_label_part(nm, el):
        tb = getattr(el, "typed_by_name", None)
        return tb.split("::")[-1] if tb else None

    def _attr_labels(el):
        """``+ name : Type`` for own + inherited attribute usages."""
        labels = []
        seen = set()

        def add(a):
            aname = getattr(a, "name", None)
            if not aname or aname in seen:
                return
            seen.add(aname)
            atb = getattr(a, "typed_by_name", None)
            labels.append(f"+ {aname} : {atb.split('::')[-1]}" if atb else f"+ {aname}")

        if el is None:
            return []
        for c in getattr(el, "children", None) or []:
            if getattr(c, "sysml_type", "") == "attribute" and not getattr(
                c, "is_definition", False
            ):
                add(c)
        tb = getattr(el, "typed_by_name", None)
        for d_el in _iv_definition_chain(model, tb):
            for c in getattr(d_el, "children", None) or []:
                if getattr(c, "sysml_type", "") == "attribute" and not getattr(
                    c, "is_definition", False
                ):
                    add(c)
        return labels

    def _port_dir(el):
        """``in/out/inout`` from the port usage grammar or its def chain."""
        direction = _iv_find_direction(getattr(el, "grammar", None))
        if direction:
            return direction
        tb = getattr(el, "typed_by_name", None)
        for d_el in _iv_definition_chain(model, tb):
            direction = _iv_find_direction(getattr(d_el, "grammar", None))
            if direction:
                return direction
        return None

    def _ports_of(el):
        """Own port usages + ports inherited through the typed-by chain."""
        result = []
        if el is None or getattr(el, "sysml_type", "") != "part":
            return result
        for c in getattr(el, "children", None) or []:
            if getattr(c, "sysml_type", "") == "port" and not getattr(
                c, "is_definition", False
            ):
                result.append(c)
        tb = getattr(el, "typed_by_name", None)
        for d_el in _iv_definition_chain(model, tb):
            for c in getattr(d_el, "children", None) or []:
                if getattr(c, "sysml_type", "") == "port" and not getattr(
                    c, "is_definition", False
                ):
                    result.append(c)
        return result

    port_of: dict = {}  # (node id, label) -> Port

    def _add_port(node, label, direction, is_source):
        if not label:
            return None
        key = (id(node), label)
        if key in port_of:
            return port_of[key]
        existing = next((p for p in node.ports if p.label == label), None)
        if existing is not None:
            port_of[key] = existing
            return existing
        if direction is not None:
            side = "left" if direction == "in" else "right"
        else:
            side = "right" if is_source else "left"
        same = [p for p in node.ports if p.side == side]
        offset = (len(same) + 1) / 4.0 if same else None
        if offset is not None and offset > 1.0:
            offset = 0.5
        p = node.add_port(
            label,
            side=side,
            offset=None if len(same) == 0 else offset,
            direction=direction,
            label_inside=True,
        )
        port_of[key] = p
        return p

    for nm in sorted(included, key=lambda n: (_depth(n), n)):
        entry = catalog.get(nm)
        el = entry[0] if entry else None
        parent_name = entry[1] if entry else None
        parent_node = nodes.get(parent_name) if parent_name else None
        is_ref = el is not None and getattr(el, "sysml_type", "") == "reference"
        if is_ref:
            stereotypes = ["ref"]
            ref_type = _typed_label_part(nm, el)
            # Official SysML v2 notation: the usage's type rides in the
            # name row (``«ref» fuelLevel : Tank``), never as a second
            # stereotype keyword.
            display = f"{nm} : {ref_type}" if ref_type else nm
            nodes[nm] = d.add_node(
                display,
                stereotypes=stereotypes,
                attributes=[],
                rounded=False,
                dashed=True,
                parent=parent_node,
            )
        else:
            stereotypes = ["part"]
            typed = _typed_label_part(nm, el)
            display = f"{nm} : {typed}" if typed else nm
            nodes[nm] = d.add_node(
                display,
                stereotypes=stereotypes,
                attributes=_attr_labels(el),
                rounded=True,
                parent=parent_node,
            )
        # Boundary ports with a known direction are created here; ports
        # without one take their side from the connection role below.
        for p_el in _ports_of(el):
            label = getattr(p_el, "name", None)
            if label in {"in", "out", "inout"}:
                continue  # never confuse a direction keyword for a label
            direction = _port_dir(p_el)
            if direction:
                _add_port(nodes[nm], label, direction, is_source=None)

    # ---- 5. connector edges ------------------------------------------------
    def _port(node, label, is_source):
        # Ports with a known direction were pre-created in step 4 and are
        # found (and reused) by label here; directionless ports join now
        # and take their side from the connection role.
        if node is None or not label:
            return None
        return _add_port(node, label, None, is_source)

    for from_names, to_names, cname in conns:
        # A qualified connect endpoint descends through catalog members:
        # intermediate segments naming part/ref usages bind the NESTED
        # element itself (v2 connection semantics — the connector ties
        # the nested usage, not a synthesized port on the composite);
        # the final segment is the port label unless it also names a
        # catalog member.
        def _endpoint(names):
            node = nodes.get(names[0])
            if node is None:
                return None, ""
            for seg in names[1:-1]:
                node = nodes.get(seg) or node
            leaf = names[-1] if len(names) > 1 else ""
            if leaf:
                leaf_node = nodes.get(leaf)
                if leaf_node is not None and leaf in catalog:
                    return leaf_node, ""
                return node, leaf
            return node, ""

        src, sp_label = _endpoint(from_names)
        dst, tp_label = _endpoint(to_names)
        if src is None or dst is None:
            print(f"[boxes_view] connection {cname!r}: unresolved endpoint")
            continue
        sp = _port(src, sp_label, True)
        tp = _port(dst, tp_label, False)
        label = None
        if cname and not _afv_uuid_like(cname):
            ctype = conn_type.get(cname)
            label = f"{cname} : {ctype}" if ctype else cname
        if sp is not None and tp is not None:
            d.add_edge(
                src, dst, source_port=sp, target_port=tp, label=label, target_style=OPEN
            )
        else:
            d.add_edge(src, dst, label=label, target_style=OPEN)

    return d


def render_interconnection_view_boxes(
    model: Union[str, "sysmlpy.Model", dict],
    focus: Optional[str] = None,
    routing: str = "orthogonal",
    **layout_kw,
) -> str:
    """Convenience: build + render the boxes interconnection view (braille)."""
    d = as_interconnection_view_boxes(model, focus=focus)
    return d.render(routing=routing, **layout_kw)


def render_interconnection_view_boxes_svg(
    model: Union[str, "sysmlpy.Model", dict],
    focus: Optional[str] = None,
    routing: str = "orthogonal",
    scale: float = 1.5,
    **layout_kw,
) -> str:
    """Convenience: build + render the boxes interconnection view as SVG."""
    d = as_interconnection_view_boxes(model, focus=focus)
    return d.render_svg(routing=routing, scale=scale, **layout_kw)


# ---------------------------------------------------------------------------
# Action flow view (afv) via boxes
# ---------------------------------------------------------------------------


def _afv_kids(value):
    """Normalize a grammar ``children`` value to a list.

    Grammar objects store ``children`` as a list, a single child
    object, or None depending on cardinality — this hides that from
    the walkers below.
    """
    if value is None:
        return []
    if isinstance(value, list):
        return value
    return [value]


def _afv_flow_end(end_member):
    """``(owner, param)`` from one FlowEndMember of a flow grammar.

    The flow-end grammar nests as::

        FlowEndMember → FlowEnd
            → FlowEndSubsetting → QualifiedName(names)     # owning feature
            → FlowFeatureMember → FlowFeature
                  → FlowRedefinition → QualifiedName(names)  # parameter

    Either part may be absent (e.g. ``flow t to inject.i`` has a
    subsetting name but no parameter chain on the source end).
    """
    owner = param = None
    for fe in _afv_kids(getattr(end_member, "children", None)):
        if fe.__class__.__name__ != "FlowEnd":
            continue
        for sub in _afv_kids(getattr(fe, "children", None)):
            cname = sub.__class__.__name__
            if cname == "FlowEndSubsetting":
                for q in _afv_kids(getattr(sub, "children", None)):
                    if q.__class__.__name__ == "QualifiedName" and getattr(
                        q, "names", None
                    ):
                        owner = list(q.names)
            elif cname == "FlowFeatureMember":
                for ff in _afv_kids(getattr(sub, "children", None)):
                    for fr in _afv_kids(getattr(ff, "children", None)):
                        for q in _afv_kids(getattr(fr, "children", None)):
                            if q.__class__.__name__ == "QualifiedName" and getattr(
                                q, "names", None
                            ):
                                param = list(q.names)
    return owner, param


def _afv_flow_grammar_ends(flow_grammar):
    """``((owner, param), (owner, param))`` from a FlowConnectionUsage grammar."""
    decl = getattr(flow_grammar, "declaration", None)
    members = _afv_kids(getattr(decl, "children", None))
    ends = [_afv_flow_end(m) for m in members[1:]]
    if len(ends) >= 2:
        return ends[0], ends[1]
    return None, None


def _afv_action_params(grammar_obj):
    """``[(name, direction)]`` declared parameters of an action def/usage.

    Walks the action body grammar
    (``body → ActionBodyItem → NonOccurrenceUsageMember →
    NonOccurrenceUsageElement → <usage>.prefix.direction`` +
    ``.declaration.declaration.identification.declaredName``).
    Direction comes from ``FeatureDirection`` (isIn/isOut/isInOut).
    """
    body = getattr(grammar_obj, "body", None)
    params = []
    for item in _afv_kids(getattr(body, "children", None)):
        for member in _afv_kids(getattr(item, "children", None)):
            for elem in _afv_kids(getattr(member, "children", None)):
                for ref in _afv_kids(getattr(elem, "children", None)):
                    decl = getattr(ref, "declaration", None)
                    fd = (
                        getattr(decl, "declaration", None) if decl is not None else None
                    )
                    if fd is None or fd.__class__.__name__ != "FeatureDeclaration":
                        continue
                    ident = getattr(fd, "identification", None)
                    name = (
                        getattr(ident, "declaredName", None)
                        if ident is not None
                        else None
                    )
                    if not name:
                        continue
                    direction = getattr(getattr(ref, "prefix", None), "direction", None)
                    side = (
                        "in"
                        if getattr(direction, "isIn", None)
                        else (
                            "out"
                            if getattr(direction, "isOut", None)
                            else (
                                "inout" if getattr(direction, "isInOut", None) else None
                            )
                        )
                    )
                    params.append((name, side))
    return params


def _afv_flows_in_body(grammar_obj, out, depth=0):
    """Recursively collect FlowConnectionUsage/Definition grammar objects."""
    if depth > 24:
        return
    body = getattr(grammar_obj, "body", None)
    if body is not None and body is not grammar_obj:
        _afv_flows_in_body(body, out, depth + 1)
    for child in _afv_kids(getattr(grammar_obj, "children", None)):
        if child.__class__.__name__ in (
            "FlowConnectionUsage",
            "FlowConnectionDefinition",
        ):
            out.append(child)
        else:
            _afv_flows_in_body(child, out, depth + 1)


def _afv_successions_in_body(grammar_obj, out, depth=0):
    """Recursively collect ``Succession`` grammar objects."""
    if depth > 24:
        return
    body = getattr(grammar_obj, "body", None)
    if body is not None and body is not grammar_obj:
        _afv_successions_in_body(body, out, depth + 1)
    for child in _afv_kids(getattr(grammar_obj, "children", None)):
        if child.__class__.__name__ == "Succession":
            out.append(child)
        else:
            _afv_successions_in_body(child, out, depth + 1)


def _afv_succession_ends(succ):
    """``[names]`` — OwnedReferenceSubsetting name lists of both ends."""
    ends = []
    for mem in _afv_kids(getattr(succ, "children", None)):
        for end in _afv_kids(getattr(mem, "children", None)):
            for ref in _afv_kids(getattr(end, "children", None)):
                if ref.__class__.__name__ != "OwnedReferenceSubsetting":
                    continue
                seg = []
                rf = getattr(ref, "referencedFeature", None)
                if rf is not None and getattr(rf, "names", None):
                    seg.extend(rf.names)
                for chain in getattr(ref, "elements", None) or []:
                    for oc in _afv_kids(getattr(chain, "children", None)):
                        cf = getattr(oc, "chainingFeature", None)
                        if cf is not None and getattr(cf, "names", None):
                            seg.extend(cf.names)
                if seg:
                    ends.append(seg)
    return ends


def _afv_uuid_like(name):
    """True for anonymous-element UUID names (suppress as edge labels)."""
    if not name:
        return True
    return (
        len(name) == 36
        and name.count("-") == 4
        and all(c in "0123456789abcdef" for c in name.replace("-", ""))
    )


def as_action_flow_view_boxes(
    model: Union[str, "sysmlpy.Model", dict],
    focus: Optional[str] = None,
) -> "Diagram":
    """Build a boxes (diagramboxes) action flow diagram from a model.

    Renders action usages as boxes («action», or «action def» when the
    box is a definition that contains structure), declared action
    parameters as boundary ports (``in`` on the left, ``out`` on the
    right), and flow connections as edges — port-to-port when an end
    chains through a parameter (``flow providePower.torque to
    injectFuel.fuelCommand``), direct box-to-box otherwise.  Actions
    nested in an inline action usage or an action definition render as
    composite children (diagramboxes v0.4.0 nesting).

    Definitions without nested actions or internal flows are not drawn
    as boxes — their parameters surface on the typed usage's ports.

    Successions between nested actions
    (``succession s1 first torque then inject;``) render as dashed
    edges (``..>`` per the official notation).

    Parameters
    ----------
    model : str, sysmlpy.Model, or dict
        SysML v2 text, a loaded Model, or a parsed definition dict.
    focus : str, optional
        Restrict to the subtree of this action (def or usage) plus any
        flows touching its actions (partners included).

    Returns
    -------
    diagramboxes.Diagram
    """
    # The v2 glyphs (chamfer= octagons / action_start() diamonds)
    # require diagramboxes >= 0.15.1 — fail with guidance, not a raw
    # TypeError from add_node (issue #17).
    _assert_diagramboxes_capable()

    import sysmlpy as _sysmlpy

    if isinstance(model, str):
        model = _sysmlpy.loads(model)
    elif isinstance(model, dict):
        model = _sysmlpy.loads(_sysmlpy.dump(model))

    if not hasattr(model, "all"):
        raise TypeError(f"Unsupported model type: {type(model).__name__}")

    # ---- 1. collect actions with their nearest action ancestor -------
    usages = []  # (element, parent_action_element_or_None)
    defs = []  # action definitions
    order = {}  # element id -> creation order (stable node placement)

    def _walk(el, chain):
        st = getattr(el, "sysml_type", None)
        if st == "action":
            if getattr(el, "is_definition", False):
                defs.append(el)
                order[id(el)] = len(order)
            else:
                parent = next(
                    (
                        a
                        for a in reversed(chain)
                        if getattr(a, "sysml_type", None) == "action"
                    ),
                    None,
                )
                usages.append((el, parent))
                order[id(el)] = len(order)
        for c in getattr(el, "children", None) or []:
            _walk(c, chain + [el])

    _walk(model, [])

    if not usages and not defs:
        raise ValueError("as_action_flow_view_boxes: no actions found")

    # ---- 2. collect flows (usage-level + grammar-level with container) --
    flows = []  # (flow_grammar, flow_name, container_element_or_None)
    successions = []  # (Succession grammar, name, container_element)
    visited_ids = set()

    def _scan(el):
        eid = id(el)
        if eid in visited_ids:
            return
        visited_ids.add(eid)

        g = getattr(el, "grammar", None)
        if getattr(el, "sysml_type", "") == "flow" and g is not None:
            flows.append((g, getattr(el, "name", None), None))
        if g is not None:
            found = []
            _afv_flows_in_body(g, found)
            for fgo in found:
                if id(fgo) not in visited_ids:
                    visited_ids.add(id(fgo))
                    flows.append((fgo, None, el))
            succs = []
            _afv_successions_in_body(g, succs)
            for so in succs:
                if id(so) not in visited_ids:
                    visited_ids.add(id(so))
                    successions.append((so, getattr(so, "name", None), el))
        for c in getattr(el, "children", None) or []:
            _scan(c)

    for child in getattr(model, "children", None) or []:
        _scan(child)

    # ---- 3. resolve endpoints: name -> action element -------------------
    action_by_name = {}
    for el in defs:
        action_by_name.setdefault(getattr(el, "name", None), el)
    for el, _p in usages:
        action_by_name.setdefault(getattr(el, "name", None), el)

    param_names = {}  # element id -> {param name: direction}
    for el in defs + [u for u, _ in usages]:
        g = getattr(el, "grammar", None)
        if g is not None:
            param_names[id(el)] = {n: side for n, side in _afv_action_params(g)}
    # typed usages inherit their def's parameters
    typed_def = {}
    for el, _p in usages:
        tn = getattr(el, "typed_by_name", None)
        if tn and not param_names.get(id(el)):
            base = tn.split("::")[-1]
            de = action_by_name.get(base)
            if de is not None and getattr(de, "is_definition", False):
                typed_def[id(el)] = de
                if id(de) not in param_names:
                    dg = getattr(de, "grammar", None)
                    param_names[id(de)] = (
                        {n: s for n, s in _afv_action_params(dg)}
                        if dg is not None
                        else {}
                    )

    def _resolve_end(owner, param, container):
        """Map an (owner, param) flow end to (element, port_name) or None."""
        if owner:
            key = ".".join(owner)
            el = action_by_name.get(key) or action_by_name.get(owner[-1])
            if el is not None:
                return el, (param[-1] if param else None)
            # owner may name a parameter of the enclosing def/usage
            if container is not None:
                cn = param_names.get(id(container)) or {}
                if owner[0] in cn:
                    return container, owner[0]
        elif container is not None and param:
            # bare parameter reference of the enclosing context
            cn = param_names.get(id(container)) or {}
            if param[-1] in cn:
                return container, param[-1]
        return None, None

    # the same grammar body is reachable through more than one semantic
    # element (a package contains the def whose body holds the flow) —
    # keep the FIRST collection of each grammar object; the later,
    # tighter scan otherwise duplicates every flow/succession edge
    _seen_fg = set()
    flows2 = []
    for fgo, fname, fco in flows:
        if id(fgo) in _seen_fg:
            continue
        _seen_fg.add(id(fgo))
        flows2.append((fgo, fname, fco))
    flows = flows2
    _seen_sg = set()
    succ2 = []
    for so, sname, sco in successions:
        if id(so) in _seen_sg:
            continue
        _seen_sg.add(id(so))
        succ2.append((so, sname, sco))
    successions = succ2

    resolved = []  # (from_elem, from_port, to_elem, to_port, label[, dashed])
    succession_ref_edges = []  # chain-ref pairs w/ a keyword control end
    _drawn_edges = set()

    def _edge_once(src, dst, label, **kw):
        # semantic wrappers re-create grammar objects, so the same
        # statement can be collected twice under different ids — dedupe
        # on the drawn pair's content
        key = (id(src), id(dst), label)
        if key in _drawn_edges:
            return
        _drawn_edges.add(key)
        d.add_edge(src, dst, label=label, **kw)

    for fgo, fname, container in flows:
        ends = _afv_flow_grammar_ends(fgo)
        if not ends or ends[0] is None or ends[1] is None:
            continue
        ends_resolved = []
        for owner, param in ends:
            ends_resolved.append(_resolve_end(owner, param, container))
        (fe, fport), (te, tport) = ends_resolved
        if fe is None or te is None:
            continue  # unresolvable ends are simply not drawn
        if fe is te:
            continue
        # Skip container-to-own-child flows: they would re-anchor to a
        # self edge in the nested layout (e.g. a def's parameter port
        # feeding its own nested action).
        if container is not None and (fe is container or te is container):
            continue
        label = None if _afv_uuid_like(fname) else fname
        resolved.append((fe, fport, te, tport, label))

    for so, sname, container in successions:
        if sname is None:
            ident = getattr(
                getattr(getattr(so, "declaration", None), "declaration", None),
                "identification",
                None,
            )
            sname = getattr(ident, "declaredName", None)
        ends = _afv_succession_ends(so)
        if len(ends) < 2:
            continue
        # v2: an end naming the start/done/terminate keyword binds a
        # control node (the deck's providePower: 'succession s1 first
        # start then trigger1' — solid start diamond).  Such ends emit
        # through the chain-ref path (section 6), with the keyword
        # resolved to the same primitive the control-chain pass uses.
        KW = {
            "start": ("initial",),
            "initial": ("initial",),
            "done": ("final",),
            "terminate": ("final",),
        }
        kw_refs = []
        plain_ends = []
        kw_present = False
        for seg in ends[:2]:
            leaf = seg[-1] if seg else None
            if leaf in KW:
                kw_refs.append(KW[leaf])
                kw_present = True
            else:
                plain_ends.append(seg)
        label = None if _afv_uuid_like(sname) else sname
        if kw_present:
            if len(kw_refs) == 1 and len(plain_ends) == 1:
                fe, _fport = _resolve_end(plain_ends[0], None, container)
                if fe is None:
                    continue
                if container is not None and fe is container:
                    continue
                succession_ref_edges.append((kw_refs[0], ("action", fe), None))
            elif len(kw_refs) == 2:
                succession_ref_edges.append((kw_refs[0], kw_refs[1], None))
            continue
        ends_resolved = []
        for owner in ends[:2]:
            ends_resolved.append(_resolve_end(owner, None, container))
        (fe, fport), (te, tport) = ends_resolved
        if fe is None or te is None or fe is te:
            continue
        if container is not None and (fe is container or te is container):
            continue
        resolved.append((fe, fport, te, tport, label, True))

    # ---- 3b. which definitions need a box ------------------------------
    parents_needed = {id(p) for _e, p in usages if p is not None}
    containers_needed = {id(c) for _fgo, _n, c in flows if c is not None}
    defs_to_draw = [
        d for d in defs if id(d) in parents_needed or id(d) in containers_needed
    ]

    # ---- 3c. focus filter ----------------------------------------------
    keep_ids = None
    if focus is not None:
        focus_el = action_by_name.get(focus)
        if focus_el is None:
            raise ValueError(
                f"as_action_flow_view_boxes: no action named {focus!r}; "
                f"found {sorted(n for n in action_by_name if n)}"
            )
        # Subtree of the focus action: itself plus every usage whose
        # parent chain (nested actions / owning def) reaches it.
        parent_chain = {}  # element id -> parent element id
        for el, parent in usages:
            if parent is not None:
                parent_chain[id(el)] = id(parent)
        subtree = {id(focus_el)}
        for el, _parent in usages:
            walk = parent_chain.get(id(el))
            while walk is not None:
                if walk == id(focus_el):
                    subtree.add(id(el))
                    break
                walk = parent_chain.get(walk)
        keep_ids = subtree

    # ---- 4. build nodes --------------------------------------------------
    d = Diagram()
    nodes = {}  # element id -> Node
    ctrl_boxes = {}  # control-chain ref -> diagramboxes primitive

    def _stereo(el, is_def):
        if is_def:
            return ["action def"]
        return ["action"]  # the usage's type rides in the name row now

    def _draw(el, is_def, parent_node=None):
        name = getattr(el, "name", None) or "action"
        tn = getattr(el, "typed_by_name", None)
        if tn:
            name = "{0} : {1}".format(name, tn.split("::")[-1])
        nodes[id(el)] = d.add_node(
            name,
            stereotypes=_stereo(el, is_def),
            attributes=[],
            chamfer=8,
            rounded=True,
            parent=parent_node,
        )
        for pname, direction in _params(el, is_def):
            side = "left" if direction == "in" else "right"
            nodes[id(el)].add_port(pname, side=side, label_inside=True)
        return nodes[id(el)]

    # parent lookup for usages (element id -> parent element)
    parent_of = {id(u): p for u, p in usages}

    def _params(el, is_def):
        own = param_names.get(id(el))
        if own:
            return list(own.items())
        de = typed_def.get(id(el))
        if de is not None:
            return list((param_names.get(id(de)) or {}).items())
        return []

    # draw defs that need boxes (with their nested usages)
    for de in defs_to_draw:
        if keep_ids is not None and id(de) not in keep_ids:
            continue
        _draw(de, True)
    for el, parent in usages:
        if keep_ids is not None and id(el) not in keep_ids:
            continue
        pnode = nodes.get(id(parent)) if parent is not None else None
        if id(el) in nodes:
            continue
        _draw(el, False, parent_node=pnode)

    # ---- 5. edges ---------------------------------------------------------
    port_cache = {}

    def _port(node, label, is_source):
        if node is None or not label:
            return None
        key = (id(node), label)
        if key in port_cache:
            return port_cache[key]
        existing = next((p for p in node.ports if p.label == label), None)
        if existing is not None:
            port_cache[key] = existing
            return existing
        side = "right" if is_source else "left"
        same = [p for p in node.ports if p.side == side]
        offset = None
        if len(same) >= 1:
            offset = (len(same) + 1) / 4.0
            if offset > 1.0:
                offset = 0.5
        p = node.add_port(label, side=side, offset=offset, label_inside=True)
        port_cache[key] = p
        return p

    for item in resolved:
        fe, fport, te, tport, label = item[:5]
        dashed = item[5] if len(item) > 5 else False
        if keep_ids is not None and not (id(fe) in keep_ids or id(te) in keep_ids):
            continue
        # Under focus, flow partners outside the subtree are still
        # drawn (top-level) so the touching flow has both endpoints.
        for el in (fe, te):
            if id(el) not in nodes:
                _draw(el, bool(getattr(el, "is_definition", False)))
        src = nodes.get(id(fe))
        dst = nodes.get(id(te))
        if src is None or dst is None or src is dst:
            continue
        sp = _port(src, fport, True)
        tp = _port(dst, tport, False)
        kw = {}
        if dashed:
            kw["line_style"] = DASHED
        if sp is not None and tp is not None:
            _edge_once(src, dst, label, source_port=sp, target_port=tp, **kw)
        else:
            _edge_once(src, dst, label, **kw)

    # ---- 6. control nodes (initial/final/decide/merge/fork/join) ---------
    # Chains are extracted from action grammar bodies by the shared
    # plantuml extractor.  Boxes map: start -> solid v2 start diamond,
    # done/terminate targets -> done bullseye, decide/merge -> diamonds,
    # fork/join -> synchronization bars.  Chain edges render as dashed
    # successions with guard conditions as labels.
    try:
        from sysmlpy.plantuml import _extract_control_chains

        chains = _extract_control_chains(model)
    except Exception:
        chains = []

    def _ctrl_box(ref, owner_node=None):
        # Chain-scoped node identity: one initial/final per chain,
        # control nodes keyed by their grammar object.
        if ref == ("initial",):
            key = ("initial", "owner%s" % id(owner_node))
            if key not in ctrl_boxes:
                # the v2 start node is a solid diamond (the deck's
                # providePower/p58 start notation, validated 10/10)
                ctrl_boxes[key] = d.action_start(parent=owner_node)
            return ctrl_boxes[key]
        if ref == ("final",):
            key = ("final", "owner%s" % id(owner_node))
            if key not in ctrl_boxes:
                ctrl_boxes[key] = d.add_done("", parent=owner_node)
            return ctrl_boxes[key]
        kind = ref[0]
        if kind == "control":
            key = ("control", id(ref[1]))
            if key not in ctrl_boxes:
                kw = getattr(ref[1], "keyword", None)
                nm = getattr(ref[1], "declared_name", None) or ""
                if kw == "decide":
                    ctrl_boxes[key] = d.add_decision(nm, parent=owner_node)
                elif kw == "merge":
                    ctrl_boxes[key] = d.add_merge(nm, parent=owner_node)
                elif kw == "fork":
                    ctrl_boxes[key] = d.add_fork(name=nm, parent=owner_node)
                else:  # join
                    ctrl_boxes[key] = d.add_join(name=nm, parent=owner_node)
            return ctrl_boxes[key]
        if kind == "action":
            return nodes.get(id(ref[1]))
        return None

    for owner, c_nodes, c_edges, _seen in chains:
        owner_node = nodes.get(id(owner))
        if owner_node is None:
            continue  # owning action not drawn (pruned / unrendered)

        for src_ref, dst_ref, label in c_edges:
            src = _ctrl_box(src_ref, owner_node)
            dst = _ctrl_box(dst_ref, owner_node)
            if src is None or dst is None or src is dst:
                continue
            if keep_ids is not None and id(owner) not in keep_ids:
                continue
            _edge_once(src, dst, label, line_style=DASHED, target_style=OPEN)

    # successions naming a control keyword end (start/done/terminate)
    # bind the same primitives through their refs — STANDALONE: the
    # chains extract legitimately returns [] for models with only
    # named succession statements, and the ref-pairs still bind.  The
    # control primitive parents to the anchor action's owner box.
    def _ref_owner(ref):
        if ref and ref[0] == "action":
            par = getattr(ref[1], "parent", None)
            if par is not None and id(par) in nodes:
                return nodes[id(par)]
        return None

    for src_ref, dst_ref, label in succession_ref_edges:
        if keep_ids is not None:
            anchor = dst_ref[1] if dst_ref[0] == "action" else None
            if anchor is None:
                anchor = src_ref[1] if src_ref[0] == "action" else None
            if anchor is None or id(anchor) not in keep_ids:
                continue
        owner_par = _ref_owner(src_ref) or _ref_owner(dst_ref)
        src = _ctrl_box(src_ref, owner_par)
        dst = _ctrl_box(dst_ref, owner_par)
        if src is None or dst is None or src is dst:
            continue
        _edge_once(src, dst, label, line_style=DASHED, target_style=OPEN)

    return d


def render_action_flow_view_boxes(
    model: Union[str, "sysmlpy.Model", dict],
    focus: Optional[str] = None,
    routing: str = "orthogonal",
    **layout_kw,
) -> str:
    """Convenience: build + render the boxes action flow view (braille)."""
    d = as_action_flow_view_boxes(model, focus=focus)
    return d.render(routing=routing, **layout_kw)


def render_action_flow_view_boxes_svg(
    model: Union[str, "sysmlpy.Model", dict],
    focus: Optional[str] = None,
    routing: str = "orthogonal",
    scale: float = 1.5,
    **layout_kw,
) -> str:
    """Convenience: build + render the boxes action flow view as SVG."""
    d = as_action_flow_view_boxes(model, focus=focus)
    return d.render_svg(routing=routing, scale=scale, **layout_kw)


# ---------------------------------------------------------------------------
# Declared views (issue #269): project a ``view def`` body into a Diagram
# ---------------------------------------------------------------------------
#
# A SysML v2 view is *declared*: a ``view`` usage names a ``view def`` whose
# body carries ``expose`` members (what to show), ``filter`` members (what to
# restrict to) and a ``render`` member (how to show it).  The functions below
# turn that declaration into a boxes Diagram:
#
#   1. resolve the view usage by name and follow its typing to the view def
#   2. collect the exposure set from the ``expose`` members
#   3. apply the ``filter`` members
#   4. read ``render`` to pick the diagram kind and dispatch
#
# The projection is then handed to the matching boxes walker, and the drawing
# is pruned to the projected elements, so what the view declares is exactly
# what the diagram draws.

_VIEW_BODY_PROXY_TYPES = frozenset({"expose", "filter", "render"})

#: rendering name -> diagram kind, for the renderings sysmlpy can draw
_DECLARED_RENDERING_KINDS = (
    (("state transition", "statetransition", "stv", "state"), "state"),
    (("interconnection", "interconnect", "iv"), "interconnection"),
    (("action flow", "actionflow", "afv", "action"), "action"),
    (
        (
            "block definition",
            "blockdefinition",
            "bdd",
            "block",
            "definition",
            "tree",
            "general",
            "gv",
            "g",
        ),
        "block",
    ),
)


# Frame-kind tags (SysML v1 diagram-kind labels, Delligatti §2.4) chosen
# for each declared-view diagram kind.
_DECLARED_FRAME_KINDS = {
    "block": "bdd",
    "state": "stm",
    "interconnection": "ibd",
    "action": "act",
}


def _declared_attach_frame(diagram, chain, tag, view_def, view_usage):
    """Stamp view provenance onto a composed declared-view diagram.

    The frame labels the drawing as a view (``kind [view] ViewDef``) so the
    rendered art says which declared view produced it; comment notes record
    the ``expose`` and ``filter`` members that were applied.
    """
    def_name = getattr(view_def, "name", None) if view_def is not None else None
    usage_name = getattr(view_usage, "name", None) if view_usage is not None else None
    diagram.add_frame(
        tag,
        element_kind="view",
        element_name=def_name,
        diagram_name=(
            f"{usage_name} : {def_name}"
            if usage_name and def_name
            else usage_name or def_name
        ),
    )
    for expose in _declared_body_members(chain, "expose"):
        label = getattr(expose, "path", None) or getattr(expose, "name", None)
        if label:
            diagram.add_comment(f"expose {label};")
    for filt in _declared_body_members(chain, "filter"):
        expr = getattr(filt, "expression_name", None) or getattr(filt, "name", None)
        if expr:
            diagram.add_comment(f"filter {expr};")


def _declared_norm_model(model: Union[str, "sysmlpy.Model", dict]):
    """Normalize ``model`` (SysML text / Model / visitor dict) to a Model."""
    import sysmlpy

    if isinstance(model, str):
        return sysmlpy.loads(model)
    if isinstance(model, dict):
        return sysmlpy.loads(sysmlpy.dump(model))
    if hasattr(model, "all"):
        return model
    raise TypeError(f"Unsupported model type: {type(model).__name__}")


def _declared_children(element) -> list:
    """Named model children of *element*, minus view-body proxies.

    ``expose`` / ``filter`` / ``render`` members are view declarations, not
    members of the namespace that owns them, so they never enter an
    exposure set.
    """
    out = []
    for child in getattr(element, "children", None) or []:
        if getattr(child, "sysml_type", None) in _VIEW_BODY_PROXY_TYPES:
            continue
        if not getattr(child, "name", None):
            continue
        out.append(child)
    return out


def _declared_roots(model) -> list:
    """Top-level nameless ``Model`` package unwrapped to its members."""
    top = list(getattr(model, "children", None) or [])
    if len(top) == 1 and getattr(top[0], "name", None) == "Model":
        return _declared_children(top[0])
    return [c for c in top if getattr(c, "name", None)]


def _declared_walk(element):
    """Yield *element* and all its descendants (view proxies skipped)."""
    yield element
    for child in _declared_children(element):
        yield from _declared_walk(child)


def _declared_find(model, path: Optional[str]):
    """Resolve a possibly qualified name (``A::B::C``) to a model element.

    ``Model.find`` matches on the leaf name only and happily returns an
    ``expose`` member, so view resolution walks the tree itself: qualified
    paths descend from the top-level package, a bare name searches the whole
    model and prefers a definition over a usage of the same name.
    """
    parts = [p for p in str(path or "").split("::") if p]
    if not parts:
        return None
    if len(parts) > 1:
        scope = None
        for root in _declared_roots(model):
            if getattr(root, "name", None) == parts[0]:
                scope = root
                break
        if scope is None:
            return None
        for segment in parts[1:]:
            scope = next(
                (
                    c
                    for c in _declared_children(scope)
                    if getattr(c, "name", None) == segment
                ),
                None,
            )
            if scope is None:
                return None
        return scope

    leaf = parts[0]
    matches = [
        el
        for root in _declared_roots(model)
        for el in _declared_walk(root)
        if getattr(el, "name", None) == leaf
    ]
    if not matches:
        return None
    definitions = [el for el in matches if getattr(el, "is_definition", False)]
    return (definitions or matches)[0]


def _declared_views(model) -> list:
    """Every view (definition or usage) in the model, for error messages."""
    return [
        el
        for root in _declared_roots(model)
        for el in _declared_walk(root)
        if getattr(el, "sysml_type", None) == "view"
    ]


def _declared_super_chain(model, element, seen=None) -> list:
    """Definitions along *element*'s specializes chain, base-most first."""
    seen = set() if seen is None else seen
    out = []
    for base in _declared_supertype_names(element):
        parent = _declared_find(model, base)
        if parent is None:
            continue
        key = id(parent)
        if key in seen:
            continue
        seen.add(key)
        out.extend(_declared_super_chain(model, parent, seen))
        out.append(parent)
    return out


def _declared_view_scope(model, view_name: str):
    """Resolve *view_name* to ``(chain, view_def, view_usage)``.

    *chain* is the ordered list of elements whose bodies contribute members:
    the view def (and its supertypes), then the view usage itself, so a usage
    body can add exposes or override the rendering.
    """
    element = _declared_find(model, view_name)
    if element is None:
        raise ValueError(
            f"No view named {view_name!r} in the model; "
            f"available views: {sorted(getattr(v, 'name', '?') for v in _declared_views(model))}"
        )
    if getattr(element, "sysml_type", None) != "view":
        raise ValueError(
            f"{view_name!r} is a {getattr(element, 'sysml_type', 'element')} "
            f"named {getattr(element, 'name', view_name)!r}, not a view"
        )
    if getattr(element, "is_definition", False):
        return _declared_super_chain(model, element) + [element], element, None

    typed_by = getattr(element, "typed_by_name", None)
    if not typed_by:
        # A self-contained view usage: its own body declares the view.
        own = [
            c
            for c in (getattr(element, "children", None) or [])
            if getattr(c, "sysml_type", None) in _VIEW_BODY_PROXY_TYPES
        ]
        if not own:
            raise ValueError(
                f"View usage {view_name!r} does not type a view def and has no "
                f"view body of its own"
            )
        return _declared_super_chain(model, element) + [element], None, element

    view_def = _declared_find(model, typed_by)
    if view_def is None:
        raise ValueError(
            f"View usage {view_name!r} types {typed_by!r}, which is not in the model"
        )
    if getattr(view_def, "sysml_type", None) != "view":
        raise ValueError(
            f"View usage {view_name!r} types {typed_by!r}, a "
            f"{getattr(view_def, 'sysml_type', 'element')} definition, not a view def"
        )
    if not getattr(view_def, "is_definition", False):
        raise ValueError(
            f"View usage {view_name!r} types {typed_by!r}, a view usage, not a view def"
        )
    return (
        _declared_super_chain(model, view_def) + [view_def, element],
        view_def,
        element,
    )


def _declared_body_members(chain, sysml_type: str) -> list:
    """Every direct member of *chain*'s bodies with the given ``sysml_type``."""
    out = []
    for element in chain:
        for child in getattr(element, "children", None) or []:
            if getattr(child, "sysml_type", None) == sysml_type:
                out.append(child)
    return out


def _declared_exposed(model, chain) -> list:
    """Ordered, de-duplicated projection set from the view's ``expose`` members.

    - ``expose a;``            membership — the named element itself
    - ``expose P::*;``         namespace — every member of ``P``
    - ``expose P::**;``        recursive — every member of ``P`` transitively
    """
    projection: list = []
    seen = set()

    def _add(element):
        if element is None or id(element) in seen:
            return
        seen.add(id(element))
        projection.append(element)

    for expose in _declared_body_members(chain, "expose"):
        path = getattr(expose, "path", None) or getattr(expose, "qualified_name", None)
        target = _declared_find(model, path)
        if target is None:
            print(f"[boxes_view] expose {path!r}: unresolved name")
            continue
        recursive = bool(getattr(expose, "is_recursive", False))
        if getattr(expose, "is_namespace", False) or recursive:
            for member in _declared_members(target, recursive):
                _add(member)
        else:
            _add(target)
    return projection


def _declared_members(container, recursive: bool):
    """Members of *container*; *recursive* descends into each member."""
    for child in _declared_children(container):
        yield child
        if recursive:
            yield from _declared_members(child, recursive)


def _declared_metadata_leaves(element) -> set:
    """Leaf names of the metadata annotations applied to *element*."""
    leaves = set()
    for annotation in getattr(element, "annotations", None) or []:
        name = getattr(annotation, "type_name", None) or getattr(
            annotation, "typed_by_name", None
        )
        if name:
            leaves.add(str(name).split("::")[-1])
    return leaves


def _declared_apply_filters(model, chain, projection) -> list:
    """Restrict *projection* by the view's ``filter`` members.

    A filter expression of the form ``@X`` (optionally qualified) keeps the
    elements annotated with metadata ``X``; several filters combine with
    ``and``.  Anything else is rejected rather than silently ignored, so a
    view never renders more than it declares.
    """
    expressions = [
        getattr(f, "expression_name", None) or getattr(f, "name", None)
        for f in _declared_body_members(chain, "filter")
    ]
    expressions = [e for e in expressions if e]
    if not expressions:
        return projection

    selected = list(projection)
    for expression in expressions:
        text = str(expression).strip()
        if text.endswith(";"):
            text = text[:-1].strip()
        if not text.startswith("@"):
            raise ValueError(
                f"Unsupported filter expression {text!r}: only metadata filters "
                f"of the form '@Metadata' can be evaluated"
            )
        metadata = text[1:].strip()
        leaf = metadata.split("::")[-1]
        selected = [el for el in selected if leaf in _declared_metadata_leaves(el)]
    return selected


def _declared_rendering_kind(rendering: str) -> str:
    """Map a ``render`` name to a diagram kind, or raise naming it."""
    key = "".join(ch for ch in str(rendering).lower() if ch.isalnum() or ch == " ")
    key = " ".join(key.split())
    for names, kind in _DECLARED_RENDERING_KINDS:
        for name in names:
            if key == name or (len(name) > 2 and name in key):
                return kind
    supported = sorted({kind for _, kind in _DECLARED_RENDERING_KINDS})
    raise ValueError(
        f"Unsupported rendering {rendering!r}: no boxes renderer matches. "
        f"Supported renderings: state transition (stv), interconnection (iv), "
        f"action flow (afv), block definition (bdd). "
        f"Mapped diagram kinds: {supported}"
    )


def _declared_supertype_names(element) -> list:
    """Declared supertype names of a definition (``part def X :> A, B``).

    The loader keeps parsed specializations on the grammar object
    (``definition.declaration.subclassificationpart``) rather than on
    ``_specializes_names``, which only programmatic ``set_specializes``-style
    callers fill, so read both.
    """
    names = [str(n) for n in (getattr(element, "_specializes_names", None) or [])]
    # Part/state/action defs hang the declaration off ``grammar.definition``;
    # a view def's grammar object *is* the definition.
    grammar = getattr(element, "grammar", None)
    declaration = getattr(
        getattr(grammar, "definition", None) or grammar, "declaration", None
    )
    part = getattr(declaration, "subclassificationpart", None)
    for child in getattr(part, "children", None) or []:
        try:
            name = (child.dump() or "").strip() or None
        except Exception:
            name = None
        if not name:
            raw = getattr(child, "name", None)
            name = str(raw) if raw else None
        if name:
            names.append(str(name))
    return names


def _declared_attribute_lines(element) -> list:
    """Attribute / part / port compartment lines for a block-definition box."""
    lines = []
    for child in _declared_children(element):
        if getattr(child, "is_definition", False):
            continue
        if getattr(child, "sysml_type", None) not in ("attribute", "part", "port"):
            continue
        typed = getattr(child, "typed_by_name", None) or getattr(
            child, "type_name", None
        )
        leaf = str(typed).split("::")[-1] if typed else None
        line = f"+ {child.name}"
        if leaf and leaf != child.name:
            line += f" : {leaf}"
        lines.append(line)
    return lines


def _declared_block_definition_diagram(projection) -> "Diagram":
    """Block definition (bdd) drawing of the projected elements.

    Each element becomes a box — ``«part def»`` style stereotype, name, and an
    attribute compartment — and a ``specializes`` edge joins each pair whose
    classifier is also in the projection.
    """
    d = Diagram()
    nodes: dict = {}
    for element in projection:
        kind = getattr(element, "sysml_type", "element") or "element"
        stereotype = f"{kind} def" if getattr(element, "is_definition", False) else kind
        nodes[element.name] = d.add_node(
            element.name,
            stereotypes=[stereotype],
            attributes=_declared_attribute_lines(element),
        )
    for element in projection:
        node = nodes.get(element.name)
        if node is None:
            continue
        for base in _declared_supertype_names(element):
            parent = nodes.get(str(base).split("::")[-1])
            if parent is not None and parent is not node:
                d.generalize(node, parent)
    return d


def _declared_allowed_names(projection) -> set:
    """Node names a walker may keep: each projected element and its contents.

    Exposing a container (a state machine, a package, a part) implies showing
    what it contains, so descendants count as projected too.
    """
    allowed = set()
    for element in projection:
        for item in _declared_walk(element):
            if getattr(item, "name", None):
                allowed.add(item.name)
    return allowed


def _declared_prune(diagram, allowed) -> "Diagram":
    """Drop every node whose element name is not in *allowed*, and its edges.

    Nameless diagram objects (pseudostates live in ``diagram.activities``,
    not in ``nodes``) are never dropped: they are not attributable to an
    exposed element, and an edge to one stays only if the named endpoint
    survives.
    """
    keep = []
    dropped = set()
    for node in diagram.nodes:
        base = str(getattr(node, "name", "")).split(" : ")[0].strip()
        if base in allowed:
            keep.append(node)
        else:
            dropped.add(id(node))
    if not keep:
        return Diagram()
    for node in diagram.nodes:
        if id(node) in dropped:
            if node.parent is not None and node in node.parent.children:
                node.parent.children.remove(node)
            node.parent = None
    for node in keep:
        if node.parent is not None and id(node.parent) in dropped:
            if node in node.parent.children:
                node.parent.children.remove(node)
            node.parent = None
    diagram.nodes[:] = keep
    diagram.edges[:] = [
        e
        for e in diagram.edges
        if id(e.source) not in dropped and id(e.target) not in dropped
    ]
    return diagram


def as_declared_view_boxes(
    model: Union[str, "sysmlpy.Model", dict],
    view_name: str,
) -> "Diagram":
    """Render a declared SysML v2 view into a boxes Diagram (issue #269).

    Resolves ``view_name`` (a ``view`` usage or definition), follows the
    usage's typing to its ``view def``, collects the exposure set from the
    ``expose`` members, applies the ``filter`` members, then reads ``render``
    to choose the diagram kind:

    - ``state transition`` / ``stv`` → :func:`as_state_transition_view_boxes`
    - ``interconnection`` / ``iv``   → :func:`as_interconnection_view_boxes`
    - ``action flow`` / ``afv``      → :func:`as_action_flow_view_boxes`
    - ``block definition`` / ``bdd`` / ``tree`` / ``general`` / ``g`` →
      the block definition projection (definitions, compartments and
      generalization edges)

    The drawing is pruned to the projected elements, so the diagram shows
    exactly what the view declares.  The returned diagram is stamped with
    view provenance: a frame labeled as a view (``bdd [view] Hierarchy``)
    plus comment notes recording the ``expose`` and ``filter`` members
    applied.

    Parameters
    ----------
    model : str, sysmlpy.Model, or dict
        SysML v2 text, a loaded Model, or a parsed definition dict.
    view_name : str
        Name of the view usage (``'v1'``) or view definition (``'V1'``).

    Returns
    -------
    diagramboxes.Diagram

    Raises
    ------
    ValueError
        When the view does not exist, does not type a view def, declares no
        ``render`` member, or names a rendering no boxes walker can draw.
    """
    model = _declared_norm_model(model)
    chain, _view_def, _view_usage = _declared_view_scope(model, view_name)

    projection = _declared_apply_filters(model, chain, _declared_exposed(model, chain))

    renders = _declared_body_members(chain, "render")
    if not renders:
        raise ValueError(
            f"View {view_name!r} declares no render member, so no diagram kind "
            f"can be chosen. Add 'render <rendering>;' to the view body."
        )
    rendering = getattr(renders[-1], "rendering_name", None) or renders[-1].name
    if not rendering:
        raise ValueError(
            f"View {view_name!r} has a render member with no rendering name"
        )
    kind = _declared_rendering_kind(rendering)

    tag = _DECLARED_FRAME_KINDS[kind]
    if not projection:
        print(f"[boxes_view] view {view_name!r} projects no elements")
        diagram = Diagram()
        _declared_attach_frame(diagram, chain, tag, _view_def, _view_usage)
        return diagram

    names = _declared_allowed_names(projection)
    if kind == "block":
        diagram = _declared_block_definition_diagram(projection)
    else:
        if kind == "state":
            # The stv walker picks one state machine; when the view exposes
            # exactly one, name it so an unrelated machine in the same model
            # cannot win.
            states = [
                el
                for el in projection
                if getattr(el, "sysml_type", None) == "state"
                and getattr(el, "is_definition", False)
            ]
            focus = states[0].name if len(states) == 1 else None
            diagram = as_state_transition_view_boxes(model, focus=focus)
        elif kind == "interconnection":
            diagram = as_interconnection_view_boxes(model)
        else:
            diagram = as_action_flow_view_boxes(model)
        diagram = _declared_prune(diagram, names)

    _declared_attach_frame(diagram, chain, tag, _view_def, _view_usage)
    return diagram


def render_declared_view(
    model: Union[str, "sysmlpy.Model", dict],
    view_name: str,
    routing: str = "orthogonal",
    **layout_kw,
) -> str:
    """Convenience: build a declared view + render to terminal braille."""
    d = as_declared_view_boxes(model, view_name)
    return d.render(routing=routing, **layout_kw)


def render_declared_view_svg(
    model: Union[str, "sysmlpy.Model", dict],
    view_name: str,
    routing: str = "orthogonal",
    scale: float = 1.5,
    **layout_kw,
) -> str:
    """Convenience: build a declared view + render to an SVG string."""
    d = as_declared_view_boxes(model, view_name)
    return d.render_svg(routing=routing, scale=scale, **layout_kw)
