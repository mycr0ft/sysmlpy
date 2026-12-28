# How-to guides: timing questions

Task-shaped recipes for the occurrence-timing API. Each one is
self-contained: copy the block into a script, change the names, run it.
Every block here is executed by `scripts/check_temporal_docs.py`, so the
`# expect:` comments are checked claims.

New to the feature? Read the [tutorial](temporal-tutorial.md) first. For
signatures and error messages see the [reference](temporal.md).

---

## Log a run from start/end events

Simulators and test harnesses emit transitions, not extents. Fold the
events into a timeline once, in whatever order they arrive:

```python
import sysmlpy as sp

events = [
    ('start', 'Rover::rover', 0.0),
    ('start', 'Rover::scan', 10.0),
    ('end', 'Rover::scan', 30.0),
    ('end', 'Rover::rover', 60.0),
]

timeline = sp.Timeline()
for kind, name, at in events:
    if kind == 'start':
        timeline.set_occurrence(name, at)
    else:
        timeline.end_occurrence(name, at)

print(timeline.names())
print(timeline.duration_of('Rover::scan'))
# expect: ['Rover::rover', 'Rover::scan']
# expect: 20.0
```

`set_occurrence(name, start)` opens an extent, `end_occurrence(name, end)`
closes it, so an end has to arrive after its start (`end_occurrence` on an
unknown name is an error). Beyond that, order does not matter: each event
writes one instant, and interleaved names fold independently. A repeated
`start` for a name that is already open replaces the whole extent,
including any end, so the last start wins.

If a run never ends (a killed process, a cut capture), close the extent at
the last observed tick and record the truncation in the fixture name. Do
not close it at the shutdown time, that invents data.

---

## Ask whether one occurrence ran inside another

```python
import sysmlpy as sp

timeline = sp.Timeline(occurrences={
    'Mission::window': (0.0, 10.0),
    'Mission::inside': (0.0, 5.0),
    'Mission::tail': (5.0, 10.0),
    'Mission::straddle': (4.0, 9.0),
})

print(timeline.is_during('Mission::inside', 'Mission::window'))
print(timeline.is_during('Mission::tail', 'Mission::window'))
print(timeline.is_during('Mission::straddle', 'Mission::window'))
print(timeline.is_during('Mission::window', 'Mission::inside'))
# expect: True
# expect: True
# expect: False
# expect: False
```

Containment is inclusive at both ends: an occurrence that ends exactly when
its container ends is still contained (`tail`), and so is one that starts
with it (`inside`). Anything crossing either boundary is not
(`straddle`), and the question is not symmetric.

`contains(outer, inner)` is the same predicate with the arguments in the
reading order. Prefer whichever makes the call site read like the sentence
you would say out loud.

---

## Compare two instants

`time_of` returns an `Instant`; subtract two of them for the gap between
them:

```python
import sysmlpy as sp

timeline = sp.Timeline(occurrences={'Rover::drive': (0.0, 60.0), 'Rover::scan': (10.0, 30.0)})
start = timeline.time_of('Rover::scan')
print(start, start.value)
print(timeline.time_of('Rover::drive') - start)
print(timeline.time_of('Rover::scan') - timeline.time_of('Rover::drive'))
# expect: Instant(10 s @local) 10.0
# expect: -10.0
# expect: 10.0
```

Subtraction is `later - earlier` and returns a plain number of ticks, with
the sign left alone when you have it backwards. Both instants must be on
the same clock, and mixing them is refused rather than guessed at:

```python
import sysmlpy as sp

try:
    sp.Instant(2.0, sp.Clock('seconds', 's')) - sp.Instant(1.0, sp.Clock('millis', 'ms'))
except sp.MissingTemporalContext as exc:
    print(exc)
# expect: cannot compare an instant on clock 'seconds' with one on clock 'millis'
```

Convert one side first with `timeline.convert(instant, 'seconds')`.

---

## Read a millisecond log and report seconds

Register the second clock and a conversion from milliseconds, then name
the destination clock at the call site:

```python
import sysmlpy as sp

timeline = sp.Timeline(clock=sp.Clock('millis', 'ms'))
timeline.add_clock('seconds', 's')
timeline.add_conversion('millis', 'seconds', lambda ms: ms / 1000.0)
timeline.set_occurrence('Rover::scan', 2000.0, 3500.0)

print(timeline.duration_of('Rover::scan'))
print(timeline.duration_of('Rover::scan', clock='seconds'))
print(timeline.time_of('Rover::scan', clock='seconds'))
# expect: 1500.0
# expect: 1.5
# expect: Instant(2 s @seconds)
```

The default answer stays in the timeline's own clock; you opt into a
different one per call, and the returned `Instant` records which clock
produced it.

Ask for a clock nobody registered and you get a refusal, not a raw number:

```python
import sysmlpy as sp

timeline = sp.Timeline(occurrences={'Rover::scan': (0.0, 1.0)})
try:
    timeline.time_of('Rover::scan', clock='seconds')
except sp.MissingTemporalContext as exc:
    print(exc)
# expect: unknown clock 'seconds' (known: ['local'])
```

Conversions are directional. Register `('millis', 'seconds')` and a request
for `millis` from a seconds-valued instant fails the same way. Add the
inverse function if you need both directions.

---

## Ask a timing question without writing a constraint

Two entry points take a timeline. `evaluate_expression` answers one
expression:

```python
import sysmlpy as sp

timeline = sp.Timeline()
timeline.set_occurrence('Rover::scan', 10.0, 30.0)

model = sp.loads('package Rover { part scan; }')
print(sp.evaluate_expression('DurationOf(Rover::scan)', model=model, timeline=timeline))
print(sp.evaluate_expression('TimeOf(Rover::scan)', model=model, timeline=timeline))
# expect: 20.0
# expect: Instant(10 s @local)
```

`collect_values` evaluates every attribute value expression in the model
and returns a dictionary keyed by both the qualified and the short name:

```python
import sysmlpy as sp

timeline = sp.Timeline()
timeline.set_occurrence('Rover::scan', 10.0, 30.0)

model = sp.loads('''package Rover {
  part scan;
  attribute scanDuration = DurationOf(Rover::scan);
}''')
print(sp.collect_values(model, timeline=timeline))
# expect: {'Rover::scanDuration': 20.0, 'scanDuration': 20.0}
```

Both raise `MissingTemporalContext` when you forget the timeline, so a
call that silently returned `None` is not a thing you have to defensively
handle.

---

## Diagnose a `MISSING_INPUT` verdict

Print the reason and the message side by side, then match the message
against this table:

```python
import sysmlpy as sp

model = sp.loads('''package Rover {
  part rover;
  part scan { constraint withinRover { isDuring(Rover::rover) } }
}''')
result = sp.check_constraints(model).results[0]
print(result.reason)
print(result.error[:100])
# expect: MISSING_INPUT
# expect: 'OccurrenceFunctions::isDuring' takes 1 argument(s) as declared in OccurrenceFunctions
```

| message (as printed) | what is missing | fix |
|---|---|---|
| `'OccurrenceFunctions::isDuring' takes 1 argument(s) … but no temporal context is bound for this run` | no `Timeline` was passed | pass `timeline=` to `check_constraints` / `evaluate_expression` / `collect_values` |
| `no temporal facts for 'A::nope' — its start and end times are not known` | the name is not recorded | record it, or fix the name (see below) |
| `'A::x' is still running — its end time is not known, so its duration is unknown` | the extent has no end | `end_occurrence` with the observed end |
| `unknown clock 'seconds' (known: ['local'])` | the clock or the conversion was not registered | `add_clock` and `add_conversion` |
| `'scan' matches more than one recorded occurrence (A::scan, B::scan) — use a qualified name` | the short name is ambiguous | pass the full name |
| `no conversion from clock 'a' to clock 'local'` | both ends must share a clock | record both ends on one clock, or convert |
| `occurrence ends (1) before it starts (5)` | the extent is inverted | check the log, this is a `TemporalError` at record time |

The first column is a prefix, the runtime text is one line each. Log
`result.reason` and `result.error` together: the reason is what to branch
on, the message is what a human reads at 2am.

---

## Store a timeline next to a fixture

`to_dict` / `from_dict` embed a timeline in JSON without touching the
filesystem:

```python
import json
import sysmlpy as sp

original = sp.Timeline()
original.set_occurrence('Rover::scan', 10.0, 30.0)
payload = json.dumps(original.to_dict())
print(sorted(json.loads(payload)))

replay = sp.Timeline.from_dict(json.loads(payload))
print(replay.duration_of('Rover::scan'))
# expect: ['clock', 'clocks', 'conversions', 'occurrences']
# expect: 20.0
```

A timeline that used conversions refuses to come back without them:

```python
import sysmlpy as sp

original = sp.Timeline(clock=sp.Clock('millis', 'ms'))
original.add_clock('seconds', 's')
original.add_conversion('millis', 'seconds', lambda ms: ms / 1000.0)
original.set_occurrence('Rover::scan', 2000.0, 3500.0)
data = original.to_dict()

try:
    sp.Timeline.from_dict(data)
except sp.TemporalError as exc:
    print(exc)
# expect: millis->seconds
```

Pass the functions to get the answers back:

```python
import sysmlpy as sp

original = sp.Timeline(clock=sp.Clock('millis', 'ms'))
original.add_clock('seconds', 's')
original.add_conversion('millis', 'seconds', lambda ms: ms / 1000.0)
original.set_occurrence('Rover::scan', 2000.0, 3500.0)
replay = sp.Timeline.from_dict(
    original.to_dict(),
    conversions={('millis', 'seconds'): lambda ms: ms / 1000.0},
)
print(replay.duration_of('Rover::scan', clock='seconds'))
# expect: 1.5
```

Store the conversion functions in the fixture module, keyed by the same
`(source, destination)` pairs the JSON records, so a fixture cannot drift
from the code that reads it.

---

## Fix a name that does not resolve

Short names resolve by unique suffix. Two recorded occurrences that share a
suffix make the short name ambiguous and the call refuses:

```python
import sysmlpy as sp

timeline = sp.Timeline(occurrences={'A::scan': (0.0, 1.0), 'B::scan': (0.0, 2.0)})
print(timeline.duration_of('A::scan'))
try:
    timeline.duration_of('scan')
except sp.MissingTemporalContext as exc:
    print(exc)
# expect: 1.0
# expect: 'scan' matches more than one recorded occurrence (A::scan, B::scan) — use a qualified name
```

Unknown names are a different message and a different bug:

```python
import sysmlpy as sp

timeline = sp.Timeline(occurrences={'A::scan': (0.0, 1.0)})
try:
    timeline.time_of('A::drive')
except sp.MissingTemporalContext as exc:
    print(exc)
# expect: no temporal facts for 'A::drive'
```

Names resolve by unique suffix, which is why `A::scan` worked and `scan`
did not. Pick one spelling (usually the model's qualified name), use it in
the log, the fixture, and the constraint, and the suffix rule never has to
decide anything.

---

## Keep CI honest

A timing test that passes because the timeline never reached the checker
is worse than no test. Assert on `reason` as well as `passed`:

```python
import sysmlpy as sp

MODEL = 'package Rover { part rover; part scan; constraint s { TimeOf(Rover::scan) > 0.0 } }'


def answers(model, timeline):
    report = sp.check_constraints(model, timeline=timeline)
    assert not report.errored, [r.error for r in report.errored]
    return {r.qualified_name: r.value for r in report.results}


timeline = sp.Timeline()
timeline.set_occurrence('Rover::scan', 10.0, 30.0)
print(answers(sp.loads(MODEL), timeline))
# expect: {'Rover::s': True}
```

The `assert not report.errored` line is the whole recipe: without it a
timeline typo turns every verdict into `MISSING_INPUT` and a suite of
`assert result.value is not False` checks stays green.

For a negative control, flip one recorded instant and assert the verdict
follows, so the test proves it is reading the timeline at all.

---

## Inspect a timeline interactively

```python
import sysmlpy as sp

timeline = sp.Timeline()
timeline.set_occurrence('Rover::rover', 0.0, 60.0)
timeline.set_occurrence('Rover::scan', 10.0)

print(repr(timeline))
print(len(timeline), timeline.names())
print(timeline.extent('Rover::scan').ongoing)
timeline.clear()
print(timeline.names())
# expect: Timeline(clock='local', occurrences=2)
# expect: 2 ['Rover::rover', 'Rover::scan']
# expect: True
# expect: []
```

`repr` shows the clock and the count, `len` counts extents, `names` lists
them in insertion order, and `extent(...)` hands back an object with
`start`, `end`, `ongoing`, and `duration`. `clear()` empties the timeline
in place, which is the cheap way to reuse one across scenarios in a REPL.
