"""Interface end paths are validated (issue #67 follow-up).

A connection end that names a feature the target part does not have is
reported as ``UNRESOLVED_CONNECTOR_END``; interface ends that go through
the same path forms produced nothing.  They are now reported as
``UNRESOLVED_INTERFACE_END``.  All three declaration forms are covered
here (anonymous, named binary, explicit ``end`` in the body) and each
distinguishes an unknown part from a misspelled member and from a member
that belongs to a different part.
"""

import sysmlpy

HEADER = """package DemoX {{
    part def LeftX {{ port aX; }}
    part def RightX {{ port bX; }}
    part leftX : LeftX;
    part rightX : RightX;
{body}
}}
"""

FORMS = {
    "anonymous": "    interface {left} to {right};\n",
    "named": "    interface linkX connect {left} to {right};\n",
    "ends": "    interface linkX {{\n        end pX ::> {left};\n"
    "        end qX ::> {right};\n    }}\n",
}


def _issues(form, left, right):
    body = FORMS[form].format(left=left, right=right)
    model = sysmlpy.loads(HEADER.format(body=body))
    assert model.find("leftX") is not None and model.find("rightX") is not None
    return [
        i
        for i in sysmlpy.analyze(model, style_checks=False)
        if i.code == "UNRESOLVED_INTERFACE_END"
    ]


def test_valid_endpoints_report_nothing():
    for form in FORMS:
        assert _issues(form, "leftX.aX", "rightX.bX") == [], form


def test_unknown_member_is_reported():
    for form in FORMS:
        found = _issues(form, "leftX.zzz", "rightX.bX")
        assert len(found) == 1, (form, found)
        assert found[0].severity == "error"
        assert "'zzz' is not a feature of 'LeftX'" in found[0].message, found[0].message


def test_unknown_part_is_reported():
    for form in FORMS:
        found = _issues(form, "nosuchX.aX", "rightX.bX")
        assert len(found) == 1, (form, found)
        assert "'nosuchX' is not declared" in found[0].message, found[0].message


def test_member_of_another_part_is_reported():
    for form in FORMS:
        found = _issues(form, "leftX.bX", "rightX.bX")
        assert len(found) == 1, (form, found)
        assert "not accessible through 'leftX'" in found[0].message, found[0].message
        assert "'RightX'" in found[0].message, found[0].message


def test_right_end_is_checked_too():
    for form in FORMS:
        found = _issues(form, "leftX.aX", "rightX.zzz")
        assert len(found) == 1, (form, found)
        assert "rightX.zzz" in found[0].message, found[0].message


def test_unverifiable_container_is_skipped():
    """Library-typed parts have no local members to check against."""
    src = """package LibX {
    part def HostX;
    part leftX : HostX;
    part rightX : HostX;
    interface linkX connect leftX.anything to rightX.whatever;
}
"""
    model = sysmlpy.loads(src)
    found = [
        i
        for i in sysmlpy.analyze(model, style_checks=False)
        if i.code == "UNRESOLVED_INTERFACE_END"
    ]
    assert found == [], found


def test_named_interface_reports_its_own_name():
    """The name rides a deeper declaration spine than a ConnectionUsage."""
    for form in ("named", "ends"):
        found = _issues(form, "leftX.zzz", "rightX.bX")
        assert "Interface 'linkX' end" in found[0].message, found[0].message
    found = _issues("anonymous", "leftX.zzz", "rightX.bX")
    assert found[0].message.startswith("Interface end "), found[0].message


def test_nested_member_path_resolves():
    src = """package NestedX {
    port def BusX;
    part def LeafX { port pX; }
    part def HostX { part innerX : LeafX; }
    part hostX : HostX;
    part peerX : LeafX;
    interface linkX connect hostX.innerX.pX to peerX.pX;
}
"""
    model = sysmlpy.loads(src)
    found = [
        i
        for i in sysmlpy.analyze(model, style_checks=False)
        if i.code == "UNRESOLVED_INTERFACE_END"
    ]
    assert found == [], [i.message for i in found]

    broken = src.replace("hostX.innerX.pX", "hostX.innerX.qX")
    model = sysmlpy.loads(broken)
    found = [
        i
        for i in sysmlpy.analyze(model, style_checks=False)
        if i.code == "UNRESOLVED_INTERFACE_END"
    ]
    assert len(found) == 1, [i.message for i in found]
    assert "'qX' is not a feature of 'LeafX'" in found[0].message
