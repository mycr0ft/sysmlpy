"""Issue #368: directed action parameters are recorded whatever their kind.

``action def Job { in item request; out reply; }`` declares two parameters,
and so does ``action def Job { in attribute request; out attribute reply; }``.
Only the undirected ``in request;`` form reached ``action_parameters``,
because the directed forms are ``OccurrenceUsageMember``s whose direction
lives in a prefix wrapper the extractor did not unwrap.
"""

import pytest

import sysmlpy as sp

SOURCE = """
package P {
    action def Job { in KIND request; out KIND reply; }
}
"""


@pytest.mark.parametrize("kind", ["", "item", "attribute"])
def test_directed_parameters_are_recorded(kind):
    model = sp.loads(SOURCE.replace("KIND", kind))
    job = next(
        element
        for element in model.find()
        if getattr(element, "name", None) == "Job"
    )
    assert [(p.direction, p.name) for p in job.action_parameters] == [
        ("in", "request"),
        ("out", "reply"),
    ]


@pytest.mark.parametrize("kind", ["", "item", "attribute"])
def test_parameters_dump_with_their_kind_and_direction(kind):
    model = sp.loads(SOURCE.replace("KIND", kind))
    line = next(
        line.strip()
        for line in model.dump().splitlines()
        if "request" in line
    )
    assert line.startswith("in ")
    assert line.endswith("request;")
