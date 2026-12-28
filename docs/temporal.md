# Occurrences over Time (`TimeOf`, `DurationOf`, `isDuring`)

**Reference.** For a guided first run see the
[tutorial](temporal-tutorial.md); for task recipes see the
[how-to guides](temporal-howto.md).

SysML text says *when* things happen only in prose: an occurrence has a
start and an end, but the model does not carry the numbers. The temporal
kernel functions therefore need something the text does not contain: an
observation of what actually started and ended, and on which clock.

`sysmlpy` makes that observation an explicit argument. With a `Timeline`
bound, `Clocks::TimeOf`, `Clocks::DurationOf` and
`OccurrenceFunctions::isDuring` answer from the recorded extents; without
one they report `MISSING_INPUT` and never guess. This is the same contract
the evaluator already uses for unbound attribute values.

```python
import sysmlpy as sp
from sysmlpy import Clock, TemporalError, Timeline, check_constraints, evaluate_expression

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
# expect: Mission::roverRunning True
# expect: Mission::scanStarted True
# expect: Mission::scanLong True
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

## API

`Timeline` is the only object you construct. Every other name is a value
type or an exception.

| `Timeline` member | Signature | Notes |
|---|---|---|
| constructor | `Timeline(clock=None, occurrences=None)` | `clock` accepts a `Clock` or a name (unit `s`); `occurrences` is `{name: (start, end_or_None)}` |
| `set_occurrence` | `(name, start, end=None)` | records or replaces the whole extent |
| `end_occurrence` | `(name, end)` | closes an open extent; unknown name raises |
| `remove_occurrence` | `(name)` | deletes the record |
| `extent` | `(name) -> Extent` | `start`, `end`, `ongoing`, `duration` |
| `names` | `() -> list[str]` | insertion order |
| `contains` | `(outer, inner) -> bool` | reading order of the sentence |
| `is_during` | `(subject, container) -> bool` | `sysmlpy` extension, see below |
| `time_of` | `(name, clock=None) -> Instant` | |
| `duration_of` | `(name, clock=None) -> float` | ticks on the destination clock |
| `first_known` | `(names)` | first recorded extent among the candidates |
| `add_clock` | `(name, unit)` | registers a second axis |
| `add_conversion` | `(source, destination, function)` | one-way |
| `clock_named` | `(name) -> Clock` | resolves by exact name or unique suffix |
| `convert` | `(instant, clock) -> Instant` | uses registered conversions |
| `clear` | `()` | empties in place |
| `save` / `load` | `(path)` / `(path, conversions=None)` | JSON, see below |
| `to_dict` / `from_dict` | `()` / `(data, conversions=None)` | same shape, no filesystem |
| `__len__`, `__contains__`, `__repr__` | | `len(timeline)`, `'name' in timeline` |

| Value | Members |
|---|---|
| `Clock(name, unit)` | `name`, `unit`, `instant(value) -> Instant`, `convert(instant) -> Instant` (uses the conversions registered on the timeline that owns it) |
| `Instant(value, clock)` | `value`, `clock`; `Instant - Instant -> float`; prints as `Instant(10 s @local)` |
| `Extent` | `start`, `end` (an `Instant` or `None`), `ongoing`, `duration` |
| `TemporalError` | base class for refusals at record, save or load time |
| `MissingTemporalContext(TemporalError)` | an answer was asked of facts that are not there |

Every reading is a `float` on some `Clock`; units are carried as strings for
display only. There is no dimension analysis, which is why
`DurationOf(scan) > 1.0` compares without complaint (see conformance notes).

## Recording extents

```python
tl = Timeline()                                 # default clock: Clock('local', 's')
tl.set_occurrence('Mission::scan', 100.0)       # still running
print(tl.extent('Mission::scan').ongoing)
tl.end_occurrence('Mission::scan', 160.0)       # now 100..160
print(tl.extent('Mission::scan').duration)
print('Mission::scan' in tl, len(tl), tl.names())
tl.remove_occurrence('Mission::scan')
print(tl.names())
# expect: True
# expect: 60.0
# expect: True 1 ['Mission::scan']
# expect: []
```

Setting an extent twice replaces it: `set_occurrence('x', 0.0, 5.0)` after
`set_occurrence('x', 0.0)` yields `0..5`, not an error. An end earlier than
the start raises `TemporalError` immediately, because an inverted extent
cannot be repaired by a later question.

## Saved form

```python
import json
import tempfile
from pathlib import Path

folder = Path(tempfile.mkdtemp())
tl2 = Timeline()
tl2.set_occurrence('Mission::scan', 100.0, 160.0)
tl2.save(folder / 'timeline.json')
print(json.loads((folder / 'timeline.json').read_text()))
print(Timeline.load(folder / 'timeline.json').duration_of('Mission::scan'))
# expect: {'clock': {'name': 'local', 'unit': 's'}, 'clocks': {'local': 's'}, 'conversions': [], 'occurrences': {'Mission::scan': {'clock': 'local', 'end': 160.0, 'start': 100.0}}}
# expect: 60.0
```

The file records clock names, extents, and the *pairs* of conversions that
were registered. It never records conversion code, so a timeline that
needed one refuses to load until you supply the functions (next section).

## Clocks

`Clock(name, unit)` is a named axis with a unit string. Every reading is an
`Instant(value, clock)`, so arithmetic across clocks without a conversion
is a `MissingTemporalContext` rather than a silent wrong number:

```python
tl = Timeline(clock=Clock('millis', 'ms'))
tl.add_clock('seconds', 's')
tl.add_conversion('millis', 'seconds', lambda value: value / 1000.0)

tl.set_occurrence('Mission::scan', 1000.0, 5000.0)
print(tl.duration_of('Mission::scan'))
print(tl.duration_of('Mission::scan', clock='seconds'))
print(tl.time_of('Mission::scan', clock='seconds').value)
# expect: 4000.0
# expect: 4.0
# expect: 1.0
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
path = folder / 'clocked.json'
tl.save(path)
try:
    Timeline.load(path)
except TemporalError as exc:
    print(str(exc).split(';')[0])
replay = Timeline.load(path, conversions={('millis', 'seconds'): lambda v: v / 1000.0})
print(replay.duration_of('Mission::scan', clock='seconds'))
# expect: this timeline was saved with clock conversions (millis->seconds)
# expect: 4.0
```

`load` is `from_dict` plus a file handle; the
keyword is `conversions={(source, destination): function}`. `TemporalError`
is raised before any question can be asked, so a replay cannot silently
fall back to raw ticks.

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
print(check_constraints(model).results[0].reason)
print(check_constraints(model).results[0].error[:60])
# expect: MISSING_INPUT
# expect: 'OccurrenceFunctions::isDuring' takes 1 argument(s)
```

Messages, verbatim, with what to do about each one:
[troubleshooting table](temporal-howto.md#diagnose-a-missing_input-verdict).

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
*"isDuring" takes 1 argument(s) as declared in OccurrenceFunctions*. The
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

- [Tutorial: timing a rover mission](temporal-tutorial.md): build the
  model, record extents, watch `MISSING_INPUT` turn into verdicts.
- [How-to guides](temporal-howto.md): log a run, report seconds, store a
  timeline with a fixture, keep CI honest.
- `check_constraints` / `evaluate_expression` / `collect_values`: all three
  take `timeline=`.
- `docs/requirement-satisfaction.md`, `docs/collection-navigation.md`:
  the same "missing input instead of a wrong verdict" contract.
