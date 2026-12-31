"""Issue #354: interface endpoint resolution must not depend on file order.

An anonymous ``InterfaceUsage`` has no declared name, so its scope frame was
keyed by the bare container name.  Two anonymous interfaces in different
packages shared a key, and the port typed lookup for ``device.signalPort``
then landed in whichever package happened to register last: ``A`` alone and
``B+A`` resolved, ``A+B`` reported ``UNRESOLVED_INTERFACE_END``.  Scope
frames now carry a path unique key as well as the container name.
"""

import pytest

import sysmlpy as sp

A = """
package A {
    part def Device { port signalPort; }
    part assembly {
        part device : Device;
        port localPort;
        interface localPort to device.signalPort;
    }
}
"""
B = """
package B {
    part def Other { port auxPort; }
    part assembly { part device : Other; }
}
"""

ORDERS = [("A", A), ("A+B", A + B), ("B+A", B + A)]


def _errors(text: str) -> list[tuple[str, str]]:
    issues = sp.analyze(sp.loads(text), style_checks=False)
    return [(i.code, i.reference) for i in issues.errors]


@pytest.mark.parametrize("label,text", ORDERS)
def test_endpoint_resolves_in_every_order(label, text):
    assert _errors(text) == []


@pytest.mark.parametrize("label,text", ORDERS)
def test_unknown_endpoint_still_reports(label, text):
    broken = text.replace("device.signalPort", "device.noSuchPort")
    assert [ref for _code, ref in _errors(broken)] == ["device.noSuchPort"]
