"""Issue #359: loading a use case must keep subject and actor bodies.

The visitor harvested the subject/actor features but the loader had no
``SubjectMember`` arm and no ``grammar.completion.body`` fallback, so
``actor technician { perform action assessUnit { out item sample; } }`` lost
the whole body and ``assessUnit.sample`` was unresolved.  The dotted
feature-chain descent was missing too, so ``assessUnit.sample`` never walked
from the performed action to its output.
"""

import sysmlpy as sp

SOURCE = """
package P {
    use case scan {
        subject device { attribute sampleLimit; }
        actor technician { perform action assessUnit { out item sample; } }
    }
    part worker :> scan.technician { item received = assessUnit.sample; }
}
"""


def _errors(text: str) -> list[tuple[str, str]]:
    issues = sp.analyze(sp.loads(text), style_checks=False)
    return [(i.code, i.reference) for i in issues.errors]


def test_subject_and_actor_bodies_load():
    assert _errors(SOURCE) == []


def test_subject_and_actor_bodies_survive_the_dump():
    dumped = sp.loads(SOURCE).dump()
    assert "attribute sampleLimit;" in dumped
    assert "perform action assessUnit" in dumped
    assert _errors(dumped) == []


def test_unknown_output_still_reports():
    assert _errors(SOURCE.replace("assessUnit.sample", "assessUnit.nope"))


def test_unknown_performed_action_still_reports():
    assert _errors(SOURCE.replace("assessUnit.sample", "noSuchAction.sample"))
