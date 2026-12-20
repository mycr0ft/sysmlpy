package P {
    metadata def M {
        :> annotatedElement : SysML::ActionDefinition;
        ref x [*] = annotatedElement.owner;
    }
}
