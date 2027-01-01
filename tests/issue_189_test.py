"""#189: procedure actions inside verification definitions must be visible
through ``VerificationCase.children`` and ``Model.find()``.
"""

import sysmlpy


def test_procedure_action_inside_definitions():
    for kind in ("action", "verification"):
        source = "package P { action def Test; %s def A { action run : Test; } }" % kind
        model = sysmlpy.loads(source)
        a = model.find_one("A")
        assert a is not None
        assert [c.name for c in a.children] == ["run"], kind
        assert len(model.find("run")) == 1, kind
        # typing survives a round trip through dump()
        assert "action run : Test;" in model.dump().replace("    ", ""), kind
