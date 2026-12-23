"""Issue #236: mid-chain member hidden by an intermediate usage's body.

``_is_resolved`` descends ``satisfy ... by device.assembly.sensor`` one
segment at a time.  The issue #213(c) fix stamps the FIRST segment's scope
with the usage's declared type, but the same situation arises at every
later hop: ``part assembly : Assembly { part display; }`` has its own
body, so ``scope._scope_for_member('assembly', ...)`` returns that body
scope.  The body scope holds ``display`` but not ``Assembly``'s
``sensor``, and it carried no ``_scope_source_type``, so the next
navigation step had no declared-type fallback and the whole chain
reported UNRESOLVED_SATISFY_PART even though ``sensor`` is a real part of
``Assembly``.

The fix mirrors #213(c) onto the intermediate descent: a body scope that
came from a typed segment is stamped with the segment's declared type,
keeping it visible alongside the body's own members.  The controls pin
that a bad member after a body-carrying segment still unresolved.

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


# The reported case: an intermediate typed usage with a local body.
_MID_BODY = """package P {
    part def Assembly { part sensor; }

    part def Device {
        part assembly : Assembly {
            part display;
        }

        part def Subassembly {
            part unit : Assembly {
                part screen;
            }
        }
        part subassembly : Subassembly;
    }

    requirement spec {
        subject device : Device;
        requirement r;
        satisfy r by device.assembly.sensor;
    }

    requirement spec2 {
        subject device : Device;
        requirement r2;
        satisfy r2 by device.subassembly.unit.sensor;
    }
}"""


def test_mid_chain_body_segment_resolves():
    """device.assembly.sensor and a 3-hop variant both resolve."""
    assert _unresolved(_MID_BODY) == []


def test_control_bad_member_after_body_segment():
    """A misspelled member after a body-carrying segment stays flagged."""
    bad = """package P {
    part def Assembly { part sensor; }

    part def Device {
        part assembly : Assembly { part display; }
    }

    requirement spec {
        subject device : Device;
        requirement r;
        satisfy r by device.assembly.senso;
    }
}"""
    assert _unresolved(bad) == ["device.assembly.senso"]


def test_control_bodyless_intermediate_still_resolves():
    """The pre-#236 happy path (no body) is unchanged."""
    good = """package P {
    part def Assembly { part sensor; }

    part def Device {
        part assembly : Assembly;
    }

    requirement spec {
        subject device : Device;
        requirement r;
        satisfy r by device.assembly.sensor;
    }
}"""
    assert _unresolved(good) == []
