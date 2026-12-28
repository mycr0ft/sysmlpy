# Tutorial: timing a rover mission

This tutorial builds a small mission model, records what happened on a
clock, and asks three timing questions of it. By the end you will have a
working script that answers:

- when did the scan start?
- how long did the rover run?
- did the scan happen while the rover was running?

The point of the exercise is not the arithmetic. It is learning what
`sysmlpy` does when the facts are missing, because that is where timing
models usually go wrong: a checker that quietly answers `False` when it
has no data is worse than one that refuses.

You need `sysmlpy` installed (`pip install sysmlpy`, Python 3.9 or newer).
Nothing else: no solver, no simulation engine, no clock library.

Every fenced Python block below is executed by
`scripts/check_temporal_docs.py`, top to bottom in one namespace, so the
blocks build on each other and the `# expect:` comments are checked
claims rather than prose.

---

## Step 1. Write the model

Three pieces of a rover mission: a vehicle definition, a rover, and a scan.
Each timing question is a SysML constraint written in the kernel's own
vocabulary, `TimeOf`, `DurationOf`, and `isDuring`.

```python
import sysmlpy as sp

MISSION = '''package Rover {
  part def Vehicle;
  part rover : Vehicle;
  part scan : Vehicle {
    constraint withinRover {
      doc /* the scan happens while the rover is running */
      isDuring(Rover::rover)
    }
  }
  constraint scanStarts {
    TimeOf(Rover::scan) > 0.0
  }
  constraint roverLastsAMinute {
    DurationOf(Rover::rover) == 60.0
  }
  attribute scanDuration = DurationOf(Rover::scan);
}'''

model = sp.loads(MISSION)
report = sp.check_constraints(model)
print(f'{len(report.results)} constraints')
# expect: 3 constraints
```

Two things are worth noticing now, because they come back later.

The `withinRover` constraint sits *inside* the `scan` part and calls
`isDuring` with one argument. That argument is the container. The subject
is implicit: the occurrence that owns the constraint, which here is
`Rover::scan`. This is the kernel shape, and it is why the constraint is
nested rather than written at package level.

The functions are written bare (`TimeOf`, not `Clocks::TimeOf`). A
conforming tool wants the qualified name or an import; `sysmlpy` resolves
the bare name to the kernel declaration as a convenience. See
[Conformance notes](temporal.md#conformance-notes) for the exact
divergence.

---

## Step 2. Ask the question with no data

Nothing has happened yet. There is no recording, no clock, no instants.
Ask anyway:

```python
for result in report.results:
    print(f'{result.qualified_name}: value={result.value!r} reason={result.reason!r}')
# expect: Rover::scan::withinRover: value=None reason='MISSING_INPUT'
# expect: Rover::scanStarts: value=None reason='MISSING_INPUT'
# expect: Rover::roverLastsAMinute: value=None reason='MISSING_INPUT'
```

Three results, no verdicts. `value` is `None` and `reason` is
`MISSING_INPUT`. That is the central contract of the feature: **missing
data is not a false verdict**. A constraint that cannot be decided is
reported as undecided, and `report.failed` stays `0`.

The readable form of the same report spells out what is missing:

```python
print(report.to_text())
# expect: Constraint check: 3 constraints, 0 passed, 0 failed, 3 errors
# expect: 'OccurrenceFunctions::isDuring' takes 1 argument(s) as declared in OccurrenceFunctions
```

Read one message in full to see how much it tells you:

```python
print(report.results[0].error)
# expect: reads occurrence start/end times on a clock
# expect: pass a sysmlpy.Timeline with the recorded occurrences to check_constraints() or evaluate_expression()
```

The message names the kernel function that needed the clock, the
declaration it came from, and the call you have to make to supply it. It
does not guess a clock, and it does not treat "no data" as "did not
happen".

---

## Step 3. Record what happened

A `Timeline` is your record of observed extents: a clock, and a start and
end instant per occurrence. Record the two things you know:

```python
timeline = sp.Timeline()
timeline.set_occurrence('Rover::rover', 100.0, 160.0)
timeline.set_occurrence('Rover::scan', 110.0, 130.0)

print(timeline.extent('Rover::rover'))
print(timeline.extent('Rover::scan'))
# expect: Extent(100..160 s)
# expect: Extent(110..130 s)
```

`set_occurrence` takes a name, a start, and an optional end. Leave the end
off and the occurrence is *ongoing*, which step 6 comes back to. Names are
matched by unique suffix when unambiguous, so `timeline.extent('scan')`
also works here, but prefer the full name in code that reads from a log.

Numbers carry the timeline's clock, which defaults to `local` with unit
`s`. Nothing about your clock is assumed beyond "numbers increase".

---

## Step 4. Ask again, now that the facts exist

Pass the timeline to the same call:

```python
answered = sp.check_constraints(model, timeline=timeline)
print(answered.to_text())
# expect: Constraint check: 3 constraints, 3 passed, 0 failed, 0 errors
# expect: - [PASS] Rover::scan::withinRover: isDuring(Rover::rover)
# expect: - [PASS] Rover::scanStarts: TimeOf(Rover::scan) > 0.0
# expect: - [PASS] Rover::roverLastsAMinute: DurationOf(Rover::rover) == 60.0
```

Same call, one extra argument, three verdicts. A decided constraint has
`reason=None`, `value` set to `True` or `False`, and it lands in
`report.passed` or `report.failed` instead of `report.errored`.

---

## Step 5. Make an answer come out false

Timing verdicts are only believable if they can fail. Move the scan so it
starts before the rover does:

```python
early = sp.Timeline()
early.set_occurrence('Rover::rover', 100.0, 160.0)
early.set_occurrence('Rover::scan', 90.0, 130.0)

wrong = sp.check_constraints(model, timeline=early)
print(wrong.to_text())
# expect: 3 constraints, 2 passed, 1 failed, 0 errors
# expect: - [FAIL] Rover::scan::withinRover: isDuring(Rover::rover)
```

One failure, and it is the containment question, exactly as intended. The
scan still starts after zero and the rover still runs for 60 seconds, so
those two pass.

A `False` here means "recorded, and the answer is no". Compare it with
step 2: `False` never means "I don't know". That distinction is the whole
reason `reason` exists, and it is the thing to assert on in tests (recipe
[Keep CI honest](temporal-howto.md#keep-ci-honest)).

---

## Step 6. Work with partial knowledge

Real logs arrive unfinished. Record a start but no end:

```python
partial = sp.Timeline()
partial.set_occurrence('Rover::rover', 100.0)
print(partial.extent('Rover::rover'))
print(partial.extent('Rover::rover').ongoing)
print(partial.extent('Rover::rover').duration)
# expect: Extent(100..ongoing s)
# expect: True
# expect: None
```

Ask the duration question against an unfinished extent and you get a
message, not a zero:

```python
unfinished = sp.check_constraints(model, timeline=partial)
print(unfinished.results[2].error)
# expect: 'Rover::rover' is still running — its end time is not known, so its duration is unknown
```

Now close the extent and re-run the same report:

```python
partial.end_occurrence('Rover::rover', 160.0)
print(sp.check_constraints(model, timeline=partial).to_text())
# expect: - [PASS] Rover::roverLastsAMinute: DurationOf(Rover::rover) == 60.0
```

`end_occurrence` fills in a known end. Use `set_occurrence` again with both
arguments to correct the whole extent, and `remove_occurrence` to take a
recorded extent back out of the timeline entirely.

---

## Step 7. Read the numbers directly

Inside a constraint you express timing in SysML. Inside Python, ask the
timeline:

```python
print(timeline.time_of('Rover::scan'))
print(timeline.duration_of('Rover::scan'))
print(timeline.is_during('Rover::scan', 'Rover::rover'))
print(timeline.contains('Rover::rover', 'Rover::scan'))
# expect: Instant(110 s @local)
# expect: 20.0
# expect: True
# expect: True
```

`time_of` returns an `Instant`, which carries its clock (and with it the
unit) and subtracts from other instants on the same clock. `duration_of`
returns a number of ticks. `is_during(a, b)` is the explicit two-operand
question and `contains(b, a)` is its mirror image; both answer `True` when
the extents touch at an endpoint and one is contained in the other.

`is_during` here is a `sysmlpy` extension: the kernel declares
`isDuring` with one parameter. In model text, prefer the one-argument form
from step 1. From Python there is no `this`, so the subject has to be
named.

---

## Step 8. Read milliseconds, report seconds

Logs usually tick in milliseconds and reports want seconds. A clock
conversion is a function you supply:

```python
clocked = sp.Timeline(clock=sp.Clock('millis', 'ms'))
clocked.add_clock('seconds', 's')
clocked.add_conversion('millis', 'seconds', lambda ms: ms / 1000.0)
clocked.set_occurrence('Rover::rover', 1000.0, 7000.0)
clocked.set_occurrence('Rover::scan', 2000.0, 3500.0)

print(clocked.duration_of('Rover::scan'))
print(clocked.duration_of('Rover::scan', clock='seconds'))
print(clocked.time_of('Rover::scan', clock='seconds'))
# expect: 1500.0
# expect: 1.5
# expect: Instant(2 s @seconds)
```

Ask for a clock you never registered and the timeline says so rather than
returning a raw number:

```python
try:
    clocked.duration_of('Rover::scan', clock='weeks')
except sp.MissingTemporalContext as exc:
    print(exc)
# expect: unknown clock 'weeks' (known: ['millis', 'seconds'])
```

Conversions are one-way unless you register the inverse, and both ends of
an extent are converted, so an extent can never be half milliseconds and
half seconds. Recording the two ends on different clocks is refused at
record time.

---

## Step 9. Save the timeline and replay it

A recorded timeline serializes to JSON: clocks, extents, and the *names* of
the conversions, never their code.

```python
import json
import tempfile
from pathlib import Path

path = Path(tempfile.mkdtemp()) / 'rover-timeline.json'
clocked.save(path)
print(json.loads(path.read_text()).keys())
# expect: dict_keys(['clock', 'clocks', 'conversions', 'occurrences'])
print(json.loads(path.read_text())['conversions'])
# expect: [['millis', 'seconds']]
```

Loading it back without the conversion functions is refused, on purpose:
the numbers would survive but the answers would silently change.

```python
try:
    sp.Timeline.load(path)
except sp.TemporalError as exc:
    print(exc)
# expect: this timeline was saved with clock conversions (millis->seconds)
# expect: pass conversions={(source, destination): function}
```

Supply the functions and the reloaded timeline answers exactly as before:

```python
replay = sp.Timeline.load(path, conversions={('millis', 'seconds'): lambda ms: ms / 1000.0})
print(replay.duration_of('Rover::scan', clock='seconds'))
print(replay.names())
# expect: 1.5
# expect: ['Rover::rover', 'Rover::scan']
```

`save`/`load` are the file form. `to_dict`/`from_dict` are the same pair
for embedding a timeline in a fixture or an API payload, with the same
refusal rule.

---

## Step 10. Put it together

One script, no interactive state, prints a four-line report:

```python
import sysmlpy as sp

MISSION = '''package Rover {
  part def Vehicle;
  part rover : Vehicle;
  part scan : Vehicle {
    constraint withinRover {
      doc /* the scan happens while the rover is running */
      isDuring(Rover::rover)
    }
  }
  constraint scanStarts {
    TimeOf(Rover::scan) > 0.0
  }
  constraint roverLastsAMinute {
    DurationOf(Rover::rover) == 60.0
  }
}'''

model = sp.loads(MISSION)
run = sp.Timeline()
run.set_occurrence('Rover::rover', 100.0, 160.0)
run.set_occurrence('Rover::scan', 110.0, 130.0)

report = sp.check_constraints(model, timeline=run)
print(f'constraints: {len(report.results)}')
print(f'passed: {len(report.passed)} failed: {len(report.failed)} errored: {len(report.errored)}')
print(f"scan lasted {run.duration_of('Rover::scan')} {run.clock.unit}")
print(f'started at {run.time_of("Rover::scan").value} (zero is mission start)')
# expect: constraints: 3
# expect: passed: 3 failed: 0 errored: 0
# expect: scan lasted 20.0 s
# expect: started at 110.0 (zero is mission start)
```

`report.passed`, `report.failed`, and `report.errored` are lists of results,
so a script can branch on `errored` without parsing prose. (`to_text` calls
that column "errors"; the attribute kept the longer name.)

---

## What you learned, and where to go next

- Missing facts produce `MISSING_INPUT`, never `False`.
- An extent can be open-ended; duration questions against an open extent
  stay unanswered until the end is recorded.
- Numbers belong to a clock; conversions are caller-supplied functions and
  must be re-supplied when a timeline is reloaded.
- `isDuring(a, b)` from Python is an extension; in model text use the
  one-argument kernel form.

Continue with:

- [How-to guides](temporal-howto.md) for recipes: logging a run, reporting
  seconds, keeping fixtures honest.
- [Reference](temporal.md) for the `Timeline` API, the JSON shape, the
  message catalogue, and the conformance tables.
