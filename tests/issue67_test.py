"""Regression tests for issue #67.

A binary connection inside a package (not inside a part definition) must
resolve its ends in the enclosing package scope, while a name that is not
visible there must still be reported as unresolved.
"""

import re

import sysmlpy

SOURCE = """package DemoX {{
    {kind} def NodeX;
    part def SiblingX {{ {kind} hiddenX : NodeX; }}
    {body}
}}"""

CONNECTION = """        {kind} leftX : NodeX [*];
        {kind} rightX : NodeX [*];
        connection linkX connect leftX to {target};
"""


def _ends(label, kind, target, nested=True):
    """Return the reported connector-end names for one connection."""
    body = CONNECTION.format(kind=kind, target=target)
    if nested:
        body = "part def FrameX {" + body + "}"
    model = sysmlpy.loads(SOURCE.format(kind=kind, body=body))
    assert model.find("leftX") and model.find("rightX")
    names = []
    for issue in sysmlpy.analyze(model, style_checks=False):
        if issue.code != "UNRESOLVED_CONNECTOR_END":
            continue
        match = re.search(r" end '(.*)' does not resolve", issue.message)
        names.append(match[1] if match else issue.message)
    return names


def test_part_ends_inside_a_part_definition_resolve():
    assert _ends("nested parts", "part", "rightX") == []


def test_part_ends_at_package_level_resolve():
    assert _ends("package parts", "part", "rightX", nested=False) == []


def test_port_ends_inside_a_part_definition_resolve():
    assert _ends("nested ports", "port", "rightX") == []


def test_port_ends_at_package_level_resolve():
    assert _ends("package ports", "port", "rightX", nested=False) == []


def test_repeated_end_name_resolves():
    assert _ends("repeated part", "part", "leftX") == []


def test_unknown_name_still_reported():
    assert _ends("typo", "part", "missingX") == ["missingX"]


def test_sibling_member_is_not_in_scope():
    """``hiddenX`` belongs to SiblingX, not to the connection's scope."""
    assert _ends("sibling", "part", "hiddenX") == ["hiddenX"]
