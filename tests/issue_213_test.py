"""Issue #213: valid feature chains in ``satisfy ... by`` false-flag.

``_is_resolved`` descends a dotted chain segment by segment, looking each
one up strictly inside the current scope's own symbol table.  A chain that
names a feature reached through a *type* therefore failed even though the
plain name resolves: the scope holding the head usage does not itself
declare the members of that usage's type.  Three forms were reported:

(a) ``satisfy r by device.sensor`` where ``device`` is the enclosing
    requirement's ``subject``.  Subjects are stored by the API as a
    ``(name, type)`` pair rather than as a child element, so the head of
    the chain was not in any scope at all.
(b) ``satisfy r1 by camera.sensor`` with ``part camera : Camera`` and
    ``part def Camera :> Device`` declaring ``sensor`` on the supertype.
(c) ``satisfy r2 by unit.sensor`` with ``part unit : Device { part display; }``:
    the usage has its own body, and that body became the scope, hiding the
    declared type's members.

Each of the three now resolves.  The controls below pin that a genuinely
bad chain still reports UNRESOLVED_SATISFY_PART: a misspelled member at
package level and inside a requirement body, a chain that descends through
a non-namespace feature, and a chain whose head names nothing.

All fixtures are hand-authored inline strings; nothing here touches a
network host.
"""

import sysmlpy


def _unresolved(source):
    """Sorted references that still report UNRESOLVED_SATISFY_PART."""
    model = sysmlpy.loads(source)
    return sorted(
        issue.reference
        for issue in sysmlpy.analyze(model, style_checks=False)
        if issue.code == "UNRESOLVED_SATISFY_PART"
    )


def _undefined(source):
    """Sorted references that still report UNDEFINED_SYMBOL."""
    model = sysmlpy.loads(source)
    return sorted(
        issue.reference
        for issue in sysmlpy.analyze(model, style_checks=False)
        if issue.code == "UNDEFINED_SYMBOL"
    )


def _package(satisfy):
    """The shared fixture, with ``satisfy`` statements appended in-package."""
    return """
package P {
    part def Device { part sensor; }
    part def Camera :> Device;
    part camera : Camera;
    part unit : Device { part display; }
    requirement r1;
    requirement r2;
    %s
}
""" % satisfy


def test_issue_213_subject_chain_in_nested_satisfy_resolves():
    """(a) A satisfy nested in a requirement body sees the subject's type."""
    assert _unresolved("""
package P {
    part def Device { part sensor; }
    requirement spec {
        subject device : Device;
        requirement r;
        satisfy r by device.sensor;
    }
}
""") == []


def test_issue_213_subject_chain_in_subject_expression_resolves():
    """(a) The same subject feature is visible to a subject's own expression."""
    assert _undefined("""
package P {
    part def Device { part sensor; }
    requirement spec {
        subject device : Device;
        requirement r { subject s = device.sensor; }
    }
}
""") == []


def test_issue_213_chain_through_inherited_feature_resolves():
    """(b) ``Camera :> Device`` contributes ``sensor`` to the chain."""
    assert _unresolved(_package("satisfy r1 by camera.sensor;")) == []


def test_issue_213_chain_through_usage_with_own_body_resolves():
    """(c) A usage body does not hide the declared type's members."""
    assert _unresolved(_package("satisfy r2 by unit.sensor;")) == []


def test_issue_213_chain_into_own_body_member_resolves():
    """(c) Members declared by the usage body itself stay visible too."""
    assert _unresolved(_package("satisfy r2 by unit.display;")) == []


def test_issue_213_multiple_valid_chains_resolve_together():
    """All three reported forms in one model clear at the same time."""
    assert _unresolved("""
package P {
    part def Device { part sensor; }
    part def Camera :> Device;
    part camera : Camera;
    part unit : Device { part display; }

    requirement spec {
        subject device : Device;
        requirement r { subject s = device.sensor; }
        satisfy r by device.sensor;
    }
    requirement r1;
    requirement r2;
    satisfy r1 by camera.sensor;
    satisfy r2 by unit.sensor;
}
""") == []


def test_issue_213_misspelled_segment_still_flags():
    """Control: a misspelled member of a typed usage still flags."""
    assert _unresolved(
        _package("satisfy r1 by camera.missingSensor;")
    ) == ["camera.missingSensor"]


def test_issue_213_misspelled_subject_segment_still_flags():
    """Control: the subject fallback does not accept a misspelled member."""
    assert _unresolved("""
package P {
    part def Device { part sensor; }
    requirement spec {
        subject device : Device;
        requirement r;
        satisfy r by device.missingSensor;
    }
}
""") == ["device.missingSensor"]


def test_issue_213_undeclared_head_still_flags():
    """Control: a chain whose head names nothing still flags."""
    assert _unresolved(_package("satisfy r1 by nowhere.sensor;")) == [
        "nowhere.sensor"]


def test_issue_213_descent_through_non_namespace_feature_still_flags():
    """Control: descending into a nameless feature is still undefined."""
    assert _unresolved(
        _package("satisfy r1 by camera.sensor.deep;")
    ) == ["camera.sensor.deep"]
