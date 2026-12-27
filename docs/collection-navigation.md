# Navigating Collections of Parts

A feature may hold *several* occurrences, not just one. When a chain
navigates *through* such a feature, KerML 1.0 §7.4.9.3 says the rest of
the chain applies to each element and the results are collected in
order. sysmlpy implements that rule in the expression evaluator, so a
constraint like

```sysml
assert constraint { SequenceFunctions::size(rack.sensors.reading) == 2 }
```

now evaluates instead of failing with `Cannot chain into value
'sensors'`.

## Why it matters

Architecture models constantly ask aggregate questions: total mass of
these parts, the worst-case latency of those stages, whether any sensor
is out of range. Before this feature the only way to ask was to spell
every element out by name:

```sysml
assert constraint {
    rack.a.reading + rack.b.reading == 10   // works, but brittle
}
```

Add a third sensor and every such expression has to be edited. Written
against the collection, the expression stays correct as the collection
grows.

## Quickstart

The runnable example lives in the repository:

- `examples/collection_navigation.sysml` — the model
- `examples/collection_navigation.py` — evaluates every case below

```bash
python examples/collection_navigation.py
```

```
SensorCount          2  expected      2  ok
SensorTotal         10  expected     10  ok
SecondReading        7  expected      7  ok
DeepCount            4  expected      4  ok
DeepTotal           20  expected     20  ok
DeepFirst            3  expected      3  ok
HasSeven          True  expected   True  ok
CompositeCount       4  expected      4  ok
CompositeTotal      20  expected     20  ok
PlainValue           2  expected      2  ok
PlainSize            3  expected      3  ok
```

The core of it:

```sysml
part def Rack {
    part a : Sensor { attribute :>> reading = 3; }
    part b : Sensor { attribute :>> reading = 7; }
    ref part sensors[2] ordered : Sensor = (a, b);
}
part rack : Rack;

calc def SensorCount { SequenceFunctions::size(rack.sensors.reading) }  // 2
calc def SensorTotal { rack.sensors.reading->sum() }                    // 10
calc def SecondReading { rack.sensors.reading#(2) }                     // 7
```

From Python:

```python
import sysmlpy as sp

m = sp.loads(open("examples/collection_navigation.sysml").read())
print(sp.evaluate_calculation(m, "SensorTotal"))      # 10
```

The postfix index counts from one, exactly as it does over a declared
attribute sequence, and it indexes the *collected* result, so `#(1)` is
the first sensor's reading and `#(2)` the second's.

## What is supported

| Model shape | Example | Result |
|---|---|---|
| Ordered `ref part` sequence | `rack.sensors.reading` | collected in declaration order |
| Composite `part` collection | `hall.subparts.sensors.reading` | collected per subpart |
| Nested collections | `room.racks.sensors.reading` | one flat sequence, order preserved |
| Postfix index | `...reading#(2)` | element of the collected sequence |
| Sequence operations | `->sum()`, `->contains(3)`, `->isEmpty()`, `->excludes(5)`, `SequenceFunctions::size(...)` | applied to the collected sequence |

Nested collections flatten because each link maps and concatenates:
`room.racks.sensors.reading` over two racks of two sensors is a
four-element sequence, and `->sum()` over it adds all four.

```sysml
part def Room {
    part r1 : Rack;
    part r2 : Rack;
    ref part racks[2] ordered : Rack = (r1, r2);
}
part room : Room;

calc def DeepCount { SequenceFunctions::size(room.racks.sensors.reading) }  // 4
calc def DeepTotal { room.racks.sensors.reading->sum() }                    // 20
calc def DeepFirst { room.racks.sensors.reading#(1) }                       // 3
calc def HasSeven  { room.racks.sensors.reading->contains(7) }              // true
```

Composite navigations work the same way: `subparts` is itself a
collection, so `hall.subparts.sensors.reading` collects two readings
per subpart (four in total for two racks).

One caveat worth knowing: `subparts` includes reference features
declared inside the owner as well as ownership features. Walking
`subparts` through an owner that also declares the `ref part` collection
therefore reaches the same occurrences twice. Model the composite walk
over an owner that does not redeclare the collection (as `Hall` does in
the example) when counting.

## Verdicts, not just values

Because the collected chain produces an ordinary value sequence, it can
sit inside a constraint and drive a pass/fail result. A false constraint
reports `False` with no error:

```python
m = sp.loads("""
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
""")
r = sp.check_constraints(m).results[0]
print(r.value, r.error)      # False None
```

## What does not change

- A collection of plain values behaves exactly as before:
  `attribute vals[3] := (1, 2, 3)` still gives `vals#(2) == 2` and
  `SequenceFunctions::size(vals) == 3`.
- Chaining into something that is not an occurrence still raises
  `UnknownNameError` with the original message, so a typo or a genuine
  modeling mistake is not silently turned into an empty collection:

  ```
  Cannot chain into value 'vals' (vals.reading)
  ```

- `->forAll(...)`, `->exists(...)` and the lambda-predicate operators
  `->select(...)`, `->reject(...)`, `->collect(...)` remain outside the
  supported evaluator subset: the predicate parameter is not bound, so
  they report an unknown name rather than a wrong answer. That is
  independent of collection navigation and unchanged by it.

## Where it lives

- Evaluator: `_collection_chain()` in `src/sysmlpy/evaluator.py`,
  called from `_use_value()` and `_descend()`; collection literals
  accept occurrence elements in `_eval_sequence_element()`.
- Tests: `tests/issue_294_test.py` (eight cases: one collection,
  ordering and index, nesting, composite collections, sequence
  operations, plain value sequences, unsupported chain, constraint
  verdicts).
- Example: `examples/collection_navigation.{sysml,py}`.
