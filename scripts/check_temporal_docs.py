"""Every runnable block in docs/temporal.md, executed as written."""
import os
import tempfile

import sysmlpy as sp
from sysmlpy import Clock, Timeline, check_constraints

failures = []


def check(label, got, want):
    if got != want:
        failures.append(f"{label}: got {got!r}, want {want!r}")
    print(f"  {label}: {got!r}")


# -- block 1: the worked example ---------------------------------------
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
timeline.set_occurrence('Mission::rover', 50.0, 500.0)
timeline.set_occurrence('Mission::scan', 100.0, 160.0)

report = check_constraints(model, timeline=timeline)
got = {r.qualified_name: r.value for r in report.results}
print("block 1:", got)
check("roverRunning", got['Mission::roverRunning'], True)
check("scanStarted", got['Mission::scanStarted'], True)
check("scanLong", got['Mission::scanLong'], True)

# -- block 2: recording extents ----------------------------------------
tl = Timeline()
tl.set_occurrence('Mission::scan', 100.0)
check("ongoing", tl.extent('Mission::scan').ongoing, True)
tl.end_occurrence('Mission::scan', 160.0)
check("duration", tl.extent('Mission::scan').duration, 60.0)
check("contains", 'Mission::scan' in tl, True)
check("len", len(tl), 1)
tl.remove_occurrence('Mission::scan')
check("removed", 'Mission::scan' in tl, False)
check("names", Timeline.names(tl), [])

path = os.path.join(tempfile.mkdtemp(), 'timeline.json')
tl.set_occurrence('Mission::scan', 1.0, 2.0)
tl.save(path)
check("reloaded", Timeline.load(path).names(), ['Mission::scan'])

# -- block 3: clocks ---------------------------------------------------
tl = Timeline(clock=Clock('millis', 'ms'))
tl.add_clock('seconds', 's')
tl.add_conversion('millis', 'seconds', lambda value: value / 1000.0)
tl.set_occurrence('Mission::scan', 1000.0, 5000.0)
check("duration ms", tl.duration_of('Mission::scan'), 4000.0)
check("duration s", tl.duration_of('Mission::scan', clock='seconds'), 4.0)
check("time s", tl.time_of('Mission::scan', clock='seconds').value, 1.0)

# -- block 3b: conversions do not survive a save ------------------------
clocked = os.path.join(tempfile.mkdtemp(), 'clocked.json')
tl.save(clocked)
try:
    Timeline.load(clocked)
except sp.TemporalError as exc:
    print("  refused:", str(exc)[:60], "...")
    check("mentions the pair", 'millis->seconds' in str(exc), True)
else:
    failures.append("load() accepted a timeline with unregistered conversions")

tl2 = Timeline.load(clocked,
                    conversions={('millis', 'seconds'): lambda v: v / 1000.0})
check("reloaded duration s", tl2.duration_of('Mission::scan', clock='seconds'), 4.0)

# -- block 4: missing input --------------------------------------------
check("no timeline", check_constraints(model).results[0].reason, 'MISSING_INPUT')

# -- block 5: touching boundaries and open-ended outer -----------------
tl = Timeline()
tl.set_occurrence('Mission::rover', 10.0, 20.0)
tl.set_occurrence('Mission::scan', 10.0, 20.0)
check("touching", tl.is_during('Mission::scan', 'Mission::rover'), True)
tl.remove_occurrence('Mission::rover')
tl.set_occurrence('Mission::rover', 0.0)
check("open-ended outer", tl.is_during('Mission::scan', 'Mission::rover'), True)

# -- block 6: the clock argument in a constraint -----------------------
clocks = sp.loads('''package Mission {
  part def Vehicle;
  part scan : Vehicle;
  part seconds;
  constraint lasted { DurationOf(Mission::scan, Mission::seconds) > 1.0 }
}''')
tl = Timeline(clock=Clock('millis', 'ms'))
tl.add_clock('seconds', 's')
tl.add_conversion('millis', 'seconds', lambda value: value / 1000.0)
tl.set_occurrence('Mission::scan', 1000.0, 5000.0)
check("clocked constraint", check_constraints(clocks, timeline=tl).results[0].value,
      True)

# -- block 7: one-argument isDuring inside a part ----------------------
scoped = sp.loads('''package Mission {
  part def Vehicle;
  part rover : Vehicle {
    part scan : Vehicle {
      constraint inside { isDuring(Mission::rover) }
    }
  }
}''')
tl = Timeline()
tl.set_occurrence('Mission::rover', 0.0, 100.0)
tl.set_occurrence('Mission::rover::scan', 10.0, 20.0)
check("scoped isDuring", check_constraints(scoped, timeline=tl).results[0].value,
      True)

print()
if failures:
    print("FAILURES")
    for line in failures:
        print(" -", line)
    raise SystemExit(1)
print("docs/temporal.md: every block behaved as documented")
