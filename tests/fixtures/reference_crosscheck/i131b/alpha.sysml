package <A> Alpha {
    part def Box { part onlyA; }
    part p : A::Box { part :>> onlyA; part :>> onlyB; }
}
