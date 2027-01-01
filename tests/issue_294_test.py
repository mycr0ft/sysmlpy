"""#294: feature navigation over a collection of occurrences.

Navigating a feature whose value collects several occurrences applies
the rest of the chain to every element (KerML 1.0 §7.4.9.3) and
collects the results in order.  Before #294 the chain failed as soon as
the first segment evaluated to a collection rather than a single
occurrence, and a collection literal could not even hold occurrences.
"""

import sysmlpy as sp
from sysmlpy.evaluator import UnknownNameError

MODEL = """
package P {
    part def Sensor { attribute reading : ScalarValues::Integer; }
    part def Rack {
        part a : Sensor { attribute :>> reading = 3; }
        part b : Sensor { attribute :>> reading = 7; }
        ref part sensors[2] ordered : Sensor = (a, b);
    }
    part rack : Rack;
    assert constraint { SequenceFunctions::size(rack.sensors.reading) == 2 }
}
"""

NESTED = """
package P {
    part def Sensor { attribute reading : ScalarValues::Integer; }
    part def Rack {
        part a : Sensor { attribute :>> reading = 3; }
        part b : Sensor { attribute :>> reading = 7; }
        ref part sensors[2] ordered : Sensor = (a, b);
    }
    part def Room {
        part r1 : Rack;
        part r2 : Rack;
        ref part racks[2] ordered : Rack = (r1, r2);
    }
    part room : Room;
    calc def First { room.racks.sensors.reading#(1) }
    calc def Second { room.racks.sensors.reading#(2) }
    calc def Count { SequenceFunctions::size(room.racks.sensors.reading) }
    calc def Total { room.racks.sensors.reading->sum() }
    calc def HasThree {
        room.racks.sensors.reading->contains(3)
    }
    calc def NotEmpty { room.racks.sensors.reading->isEmpty() }
    calc def LacksFive {
        room.racks.sensors.reading->excludes(5)
    }
}
"""

COMPOSITE = """
package P {
    part def Sensor { attribute reading : ScalarValues::Integer; }
    part def Rack {
        part a : Sensor { attribute :>> reading = 3; }
        part b : Sensor { attribute :>> reading = 7; }
        ref part sensors[2] ordered : Sensor = (a, b);
    }
    part def Room {
        part r1 : Rack;
        part r2 : Rack;
    }
    part room : Room;
    calc def Count {
        SequenceFunctions::size(room.subparts.sensors.reading)
    }
    calc def Total { room.subparts.sensors.reading->sum() }
}
"""

VALUES = """
package P {
    attribute vals[3] := (1, 2, 3);
    calc def Second { vals#(2) }
    calc def Count { SequenceFunctions::size(vals) }
    calc def Chains { vals.reading }
}
"""

FALSY = """
package P {
    part def Sensor { attribute reading : ScalarValues::Integer; }
    part def Rack {
        part a : Sensor { attribute :>> reading = 3; }
        part b : Sensor { attribute :>> reading = 7; }
        ref part sensors[2] ordered : Sensor = (a, b);
    }
    part rack : Rack;
    assert constraint { SequenceFunctions::size(rack.sensors.reading) == 3 }
}
"""


def _value(model, name):
    return sp.evaluate_calculation(sp.loads(model), name)


def test_feature_chain_over_collection():
    m = sp.loads(MODEL)
    assert sp.check_constraints(m).results[0].value is True


def test_chain_collects_every_element_in_order():
    assert _value(NESTED, "First") == 3
    assert _value(NESTED, "Second") == 7


def test_chain_flattens_nested_collections():
    assert _value(NESTED, "Count") == 4
    assert _value(NESTED, "Total") == 20


def test_sequence_operations_accept_a_collected_chain():
    assert _value(NESTED, "HasThree") is True
    assert _value(NESTED, "NotEmpty") is False
    assert _value(NESTED, "LacksFive") is True


def test_chain_through_composite_collections():
    assert _value(COMPOSITE, "Count") == 4
    assert _value(COMPOSITE, "Total") == 20


def test_plain_value_sequences_are_unchanged():
    assert _value(VALUES, "Second") == 2
    assert _value(VALUES, "Count") == 3


def test_chaining_into_non_occurrences_still_fails():
    try:
        _value(VALUES, "Chains")
    except UnknownNameError as exc:
        assert "Cannot chain into value 'vals'" in str(exc)
    else:
        raise AssertionError("expected UnknownNameError")


def test_collected_chain_drives_constraint_verdicts():
    result = sp.check_constraints(sp.loads(FALSY)).results[0]
    assert result.value is False
    assert result.error is None
