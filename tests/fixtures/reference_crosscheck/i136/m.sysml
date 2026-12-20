package P {
    item def Node { ref item peer; }
    item def LinkedNode :> Node { :>> peer : Node; }
}
