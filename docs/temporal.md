# Occurrences over Time (`TimeOf`, `DurationOf`, `isDuring`)

SysML text says *when* things happen only in prose: an occurrence has a
start and an end, but the model does not carry the numbers. The temporal
kernel functions therefore need something the text does not contain — an
observation of what actually started and ended, and on which clock.

`sysmlpy` makes that observation an explicit argument. With a `Timeline`
bound, `Clocks::TimeOf`, `Clocks::DurationOf` and
`OccurrenceFunctions::isDuring` answer from the recorded extents; without
one they report `MISSING_INPUT` and never guess. This is the same contract
the evaluator already uses for unbound attribute values.

```python
import sysmlpy as sp
from sysmlpy import Clock, Timeline, check_constraints, evaluate_expression

model = sp.loads('''
package Mission {
  part def Vehicle;
  part rover : Vehicle;
  part scan : Vehicle;

  constraint roverRunning { isDuring(Mission::scan, Mission::rover) }
  constraint scanStarted  { TimeOf(Mission::scan) > 0.0 }
  constraint scanLong     { DurationOf(Mission::scan) > 30.0 }
}
''')

timeline = Timeline()
timeline.set_occurrence('Mission::rover', 50.0, 500.0)   # start=50 s, end=500 s
timeline.set_occurrence('Mission::scan', 100.0, 160.0)

report = check_constraints(model, timeline=timeline)
for result in report.results:
    print(result.qualified_name, result.value)
# Mission::roverRunning True
# Mission::scanStarted  True
# Mission::scanLong     True
```

## What the three functions mean

| Function | Declared in | Answer |
|----------|-------------|--------|
| `Clocks::TimeOf(o, clock = localClock)` | `kernel/Clocks.kerml` | the instant `o` started |
| `Clocks::DurationOf(o, clock = localClock)` | `kernel/Clocks.kerml` | `end - start` of `o` |
| `OccurrenceFunctions::isDuring(container)` | `kernel/OccurrenceFunctions.kerml` | is the calling performance inside `container`? |

`Time::TimeOf` and `Time::DurationOf` specialize the `Clocks` pair, so
both spellings dispatch to the same implementation; a `calc def` of the
same name in the model always wins.

`is_during` treats touching boundaries as contained (`[10, 20]` is during
`[10, 20]`), and an open-ended outer extent swallows any closed inner one.

## Recording extents

```python
tl = Timeline()                                 # default clock: Clock('local', 's')
tl.set_occurrence('Mission::scan', 100.0)       # still running
tl.end_occurrence('Mission::scan', 160.0)       # now 100..160
tl.extent('Mission::scan').duration             # 60.0
tl.remove_occurrence('Mission::scan')
'Mission::scan' in tl, len(tl), tl.names()      # membership and bookkeeping
```

A timeline survives a process boundary:

```python
tl.save('timeline.json')
Timeline.load('timeline.json')                  # also to_dict()/from_dict()
```

## Clocks

`Clock(name, unit)` is a named axis with a unit string. Every reading is an
`Instant(value, clock)`, so arithmetic across clocks without a conversion
is a `MissingTemporalContext` rather than a silent wrong number:

```python
tl = Timeline(clock=Clock('millis', 'ms'))
tl.add_clock('seconds', 's')
tl.add_conversion('millis', 'seconds', lambda value: value / 1000.0)

tl.set_occurrence('Mission::scan', 1000.0, 5000.0)
tl.duration_of('Mission::scan')                      # 4000.0  (ms)
tl.duration_of('Mission::scan', clock='seconds')     #    4.0  (s)
tl.time_of('Mission::scan', clock='seconds').value   #    1.0  (s)
```

Both ends are converted, so a scale change cannot leave a millisecond start
subtracting from a second end. A clock argument in a constraint may be a
model element (`DurationOf(Mission::scan, Mission::seconds)`); it resolves
to a registered clock by its trailing name, and an unregistered or
unconvertible clock is `MISSING_INPUT`, not a verdict.

Conversions are functions, so they do not survive a save. The saved file
records which pairs were needed and `load` refuses rather than answering a
cross-clock question differently than before:

```python
tl.save('clocked.json')
Timeline.load('clocked.json')
# TemporalError: this timeline was saved with clock conversions (millis->seconds);
# pass conversions={(source, destination): function} ...
Timeline.load('clocked.json',
              conversions={('millis', 'seconds'): lambda v: v / 1000.0})
```

## When the answer is unknown

Every undecidable case raises `MissingTemporalContext`, which the constraint
checker turns into `ConstraintResult.MISSING_INPUT` with the reason in
`.error`:

- no `Timeline` was passed at all;
- the occurrence was never recorded, or its name matches more than one
  recorded extent (a qualified name disambiguates);
- the occurrence is still running, so `DurationOf` and containment of it are
  unknown;
- the two readings are on different clocks with no registered conversion;
- the clock argument names no registered clock.

`value` is `None` in all of these. A `False` verdict always means the
extents really are disjoint.

```python
check_constraints(model).results[0].reason      # 'MISSING_INPUT'
```

## One-argument `isDuring`

`isDuring(container)` is the declared form: the subject is the performance
that owns the constraint. `sysmlpy` resolves that to the innermost scoped
name with a recorded extent, so a constraint written inside `part scan { … }`
is about `Mission::scan`. When no enclosing occurrence has a recorded extent
the result is `MISSING_INPUT`, and the message lists the candidates it tried.

`isDuring(subject, container)` (two arguments) is accepted too but is a
`sysmlpy` extension: it is not in the kernel and neither other implementation
accepts it (see below). Because of that extension, the smallest call the
kernel declaration rejects is three operands, and a three-operand call reports
*"isDuring" takes 1 argument(s) as declared in OccurrenceFunctions* — the
arity complaint comes before the missing-context one, since a malformed call
is malformed whatever is recorded.

## Conformance notes

Measured with `scripts/crosscheck.py <case> --backends sysmlpy,reference,opensysml`:

| Question | Pilot reference (sysml2.intercax.com) | OpenSysML 0.12.1 | sysmlpy |
|----------|---------------------------------------|------------------|---------|
| `isDuring(a, b)` | error: *Must correspond to one input parameter of the invoked type* | error: *isDuring takes 1 argument(s), found 2* | accepted (extension) |
| bare `TimeOf` / `isDuring`, no import | error: *Couldn't resolve reference to Element 'TimeOf'* | error: *unresolved reference: TimeOf — did you mean Time::TimeOf or Clocks::TimeOf?* | accepted (convenience) |
| `DurationOf(scan) > 1.0` | no complaint | warning: *incommensurable-operands: operator '>' combines incommensurable quantities* (`DurationValue (dimension T)` vs dimensionless) | passes: no dimension system |

So: do not cite "we accept it" as conformance evidence, and do not expect
unit mismatch to be diagnosed. The recorded numbers are base-unit floats.

## See also

- `check_constraints` / `evaluate_expression` / `collect_values` — all three
  take `timeline=`.
- `docs/requirement-satisfaction.md`, `docs/collection-navigation.md` —
  the same "missing input instead of a wrong verdict" contract.
