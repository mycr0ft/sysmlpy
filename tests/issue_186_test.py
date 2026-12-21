"""Issue #186: a ``require constraint { ... }`` member of a requirement
definition was dropped from the Requirement element.

The grammar retained the member (the package-level dump kept the text),
but ``Requirement.load_from_grammar`` had a ``pass`` arm for
``RequirementConstraintMember``, so ``req_constraints`` stayed empty and
``r.dump()`` omitted the constraint.
"""

import sysmlpy

SRC = """package R {
    private import ScalarValues::*;
    part def Bike {
        attribute massKg : Real = 15;
    }
    requirement def <'R1'> MaxMass {
        doc /* Bike mass is at most 20 kg */
        subject bike : Bike;
        require constraint { bike.massKg <= 20 }
        assume constraint { bike.massKg > 0 }
    }
}"""


def _requirement(model):
    return model.packages[0].requirements[0]


def test_require_constraint_reaches_requirement_object():
    req = _requirement(sysmlpy.loads(SRC))
    assert any("<= 20" in c for c in req.req_constraints), req.req_constraints
    assert any("> 0" in c for c in req.assume_constraints), req.assume_constraints


def test_requirement_dump_contains_constraint():
    req = _requirement(sysmlpy.loads(SRC))
    assert "<= 20" in req.dump()


def test_load_dump_round_trip_keeps_constraint():
    model = sysmlpy.loads(SRC)
    reloaded = sysmlpy.loads(model.dump())
    req = _requirement(reloaded)
    assert any("<= 20" in c for c in req.req_constraints), req.req_constraints
    assert "<= 20" in req.dump()
