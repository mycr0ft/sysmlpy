"""Issue #361: a feature chain through a performed action must resolve.

``station.runJob.reading`` walks a part to a performed action to an output the
action only inherits.  The chain walk looked at the current element's declared
type alone, so the inherited output was invisible; when the performer declared
no type the walk has to fall back to the enclosing scope's types.
"""

import sysmlpy as sp

SOURCE = """
package P {
    action def Job { out item reading; }
    action collect : Job;
    part station { perform action runJob references collect; }
    item received = station.runJob.reading;
}
"""

CLAUSES = ["references collect", ":> collect", ": Job references collect"]


def _errors(text: str) -> list[tuple[str, str]]:
    issues = sp.analyze(sp.loads(text), style_checks=False)
    return [(i.code, i.reference) for i in issues.errors]


def test_chain_resolves_in_every_spelling():
    assert [
        _errors(SOURCE.replace("references collect", clause)) for clause in CLAUSES
    ] == [
        [],
        [],
        [],
    ]


def test_unknown_output_still_reports():
    text = SOURCE.replace("station.runJob.reading", "station.runJob.nope")
    assert [ref for _code, ref in _errors(text)] == ["station.runJob.nope"]


def test_unknown_action_still_reports():
    text = SOURCE.replace("station.runJob.reading", "station.noSuch.reading")
    assert [ref for _code, ref in _errors(text)] == ["station.noSuch.reading"]
