"""Regression tests for issue #157.

Fully qualified redefinition targets (``Items::Item::subparts``,
``Parts::Part::ownedPorts``, ``Items::Item::subitems``) were reported
``UNDEFINED_SYMBOL`` because ``library_facts._walk_body()`` looked only for
``body``/``completion`` directly on a container node, while parsed
``ItemDefinition``/``PartDefinition`` visitor dicts store their members under
``definition.body``. The bundled library index therefore carried empty
member maps for ``Items::Item`` and ``Parts::Part``.
"""

import sysmlpy


def _undefined(source):
    model = sysmlpy.loads(source)
    return [
        issue.reference
        for issue in sysmlpy.analyze(model, style_checks=False)
        if issue.code == "UNDEFINED_SYMBOL"
    ]


_VALID = """package P {
    part def Box {
        part lids : Box [0..*] :>> Items::Item::subparts;
        port sockets : Ports::Port [0..*] :>> Parts::Part::ownedPorts;
    }
    item def Piece {
        item pieces : Piece [0..*] :>> Items::Item::subitems;
    }
}"""

_TYPO = """package P {
    part def Box {
        part lids : Box [0..*] :>> Items::Item::badSubparts;
        port sockets : Ports::Port [0..*] :>> Parts::Part::badOwnedPorts;
    }
    item def Piece {
        item pieces : Piece [0..*] :>> Items::Item::badSubitems;
    }
}"""


def test_issue_157_qualified_library_members_resolve():
    assert _undefined(_VALID) == []


def test_issue_157_typo_segments_still_report():
    assert sorted(_undefined(_TYPO)) == [
        "Items::Item::badSubitems",
        "Items::Item::badSubparts",
        "Parts::Part::badOwnedPorts",
    ]
