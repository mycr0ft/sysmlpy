package RequirementSatisfaction {
    requirement def MinReading {
        attribute actual : ScalarValues::Integer;
        attribute minimum : ScalarValues::Integer;
        require constraint { actual >= minimum }
    }

    requirement good : MinReading {
        attribute :>> actual = 8;
        attribute :>> minimum = 5;
    }
    requirement bad : MinReading {
        attribute :>> actual = 2;
        attribute :>> minimum = 5;
    }
    requirement pending : MinReading {
        attribute :>> minimum = 5;
    }

    part sensor;
    assert satisfy good by sensor;
    assert satisfy bad by sensor;
    assert satisfy pending by sensor;
}
