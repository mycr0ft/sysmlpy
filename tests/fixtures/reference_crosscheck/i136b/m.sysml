package P {
    item def Node { attribute code; ref item peer; }
    item def LinkedNode :> Node { :>> peer : Node; attribute x = peer.code; }
}
