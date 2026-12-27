package CollectionNavigation {
    part def Sensor {
        attribute reading : ScalarValues::Integer;
    }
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
    part def Hall {
        part left : Rack;
        part right : Rack;
    }
    part rack : Rack;
    part room : Room;
    part hall : Hall;

    attribute vals[3] := (1, 2, 3);

    calc def SensorCount {
        SequenceFunctions::size(rack.sensors.reading)
    }
    calc def SensorTotal {
        rack.sensors.reading->sum()
    }
    calc def SecondReading {
        rack.sensors.reading#(2)
    }
    calc def DeepCount {
        SequenceFunctions::size(room.racks.sensors.reading)
    }
    calc def DeepTotal {
        room.racks.sensors.reading->sum()
    }
    calc def DeepFirst {
        room.racks.sensors.reading#(1)
    }
    calc def HasSeven {
        room.racks.sensors.reading->contains(7)
    }
    calc def CompositeCount {
        SequenceFunctions::size(hall.subparts.sensors.reading)
    }
    calc def CompositeTotal {
        hall.subparts.sensors.reading->sum()
    }
    calc def PlainValue {
        vals#(2)
    }
    calc def PlainSize {
        SequenceFunctions::size(vals)
    }
}
