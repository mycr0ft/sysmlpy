"""Temporal facts for occurrence evaluation (issues #287 and #295).

The kernel library declares the vocabulary — ``Clock``, ``Instant``,
``TimeOf`` in ``Clocks.kerml``; ``startShot``/``endShot`` and
``HappensDuring`` in ``Occurrences.kerml``; the ``isDuring`` family in
``OccurrenceFunctions.kerml`` — but SysML text alone does not say when a
particular occurrence runs.  Those times come from the executing
context: a simulation clock reading a start and an end for each
occurrence instance.  This module is that context, kept deliberately
free of parser and evaluator imports so both can depend on it.

Two layers:

``Clock`` / ``Instant`` / ``Extent``
    A clock reading is an :class:`Instant` (a number in the clock's
    unit); an occurrence's life is an :class:`Extent` — a start and an
    optional end.  An extent with no end is still running, which is a
    known state, not a missing one.

``Timeline``
    A name → extent table with optional clock conversions.  Entries are
    keyed by qualified name (``"Demo::Mission::scan"``) and can be
    addressed by model element, ``"A::B"`` string, ``("A", "B")`` tuple,
    or (uniquely) a qualified-name suffix.

The evaluator binds a :class:`Timeline` to a run; ``TimeOf``,
``DurationOf`` and ``isDuring`` read it.  Asking a temporal question
about an occurrence the timeline does not know raises
:class:`MissingTemporalContext`, which the constraint report records as
``MISSING_INPUT`` — the same verdict an unbound input earns — instead of
pretending the answer is false.
"""

from __future__ import annotations

import json
from dataclasses import dataclass

__all__ = [
    "Clock",
    "Extent",
    "Instant",
    "MissingTemporalContext",
    "TemporalError",
    "Timeline",
]


class TemporalError(Exception):
    """A temporal question could not be answered as asked."""


class MissingTemporalContext(TemporalError):
    """The timeline does not know the times a question needs.

    Raised for an occurrence with no recorded extent, an occurrence
    still running when a bounded interval is required, or a clock with
    no registered conversion to the one being compared against.
    """


# ---------------------------------------------------------------------------
# clocks and instants
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class Clock:
    """A time base.  ``unit`` is a label only; no conversion is implied."""

    name: str = "local"
    unit: str = "s"

    def __post_init__(self):
        if not self.name:
            raise TemporalError("a clock needs a name")

    def instant(self, value):
        """A reading of this clock (numbers only; units are the label)."""
        if isinstance(value, Instant):
            return self.convert(value)
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise TemporalError(
                f"clock '{self.name}' reads numbers, not "
                f"{type(value).__name__}: {value!r}"
            )
        return Instant(float(value), self)

    def convert(self, instant):
        """``instant`` expressed on this clock (identity or registered)."""
        if instant.clock == self:
            return instant
        raise MissingTemporalContext(
            f"no conversion from clock '{instant.clock.name}' "
            f"to clock '{self.name}'"
        )

    def __repr__(self):
        return f"Clock({self.name!r}, {self.unit!r})"


@dataclass(frozen=True)
class Instant:
    """A point in time: a value on a clock."""

    value: float
    clock: Clock = Clock()

    def __post_init__(self):
        if isinstance(self.value, bool) or not isinstance(
                self.value, (int, float)):
            raise TemporalError(
                f"an instant holds a number, not "
                f"{type(self.value).__name__}: {self.value!r}"
            )
        object.__setattr__(self, "value", float(self.value))
        if not isinstance(self.clock, Clock):
            raise TemporalError(
                f"an instant needs a Clock, not {type(self.clock).__name__}"
            )

    def _check_clock(self, other):
        if isinstance(other, (int, float)) and not isinstance(other, bool):
            # A bare number is a reading on this instant's own clock, so
            # ``TimeOf(o) > 0.0`` means what the model says it means.
            return
        if not isinstance(other, Instant):
            raise TemporalError(
                f"cannot compare an Instant with {type(other).__name__}"
            )
        if other.clock != self.clock:
            raise MissingTemporalContext(
                f"cannot compare an instant on clock '{self.clock.name}' "
                f"with one on clock '{other.clock.name}'"
            )

    def __sub__(self, other):
        if isinstance(other, Instant):
            self._check_clock(other)
            return self.value - other.value
        if isinstance(other, (int, float)) and not isinstance(other, bool):
            return Instant(self.value - other, self.clock)
        return NotImplemented

    def __add__(self, other):
        if isinstance(other, (int, float)) and not isinstance(other, bool):
            return Instant(self.value + other, self.clock)
        return NotImplemented

    __radd__ = __add__

    def _other_value(self, other):
        return other.value if isinstance(other, Instant) else float(other)

    def __lt__(self, other):
        self._check_clock(other)
        return self.value < self._other_value(other)

    def __le__(self, other):
        self._check_clock(other)
        return self.value <= self._other_value(other)

    def __gt__(self, other):
        self._check_clock(other)
        return self.value > self._other_value(other)

    def __ge__(self, other):
        self._check_clock(other)
        return self.value >= self._other_value(other)

    def __repr__(self):
        return f"Instant({self.value:g} {self.clock.unit} @{self.clock.name})"


@dataclass
class Extent:
    """When one occurrence starts and (if it has) ends.

    ``end=None`` means the occurrence is still running — an open
    interval ``[start, +inf)``, which is information, not a gap.
    """

    start: Instant
    end: Instant = None

    def __post_init__(self):
        if self.start is None:
            raise TemporalError("an occurrence extent needs a start instant")
        if self.end is not None:
            if self.end.clock != self.start.clock:
                raise TemporalError(
                    "start and end of one occurrence must share a clock"
                )
            if self.end < self.start:
                raise TemporalError(
                    f"occurrence ends ({self.end.value:g}) before it "
                    f"starts ({self.start.value:g})"
                )

    @property
    def ongoing(self):
        """True while the occurrence has no recorded end."""
        return self.end is None

    @property
    def duration(self):
        """Elapsed time so far, or ``None`` while ongoing."""
        if self.end is None:
            return None
        return self.end.value - self.start.value

    def __repr__(self):
        end = "ongoing" if self.end is None else f"{self.end.value:g}"
        return f"Extent({self.start.value:g}..{end} {self.start.clock.unit})"


# ---------------------------------------------------------------------------
# name handling
# ---------------------------------------------------------------------------

def _qualified_name(target):
    """``"A::B"`` for a string, tuple, or model element; else ``TypeError``."""
    if isinstance(target, str):
        name = target
    elif isinstance(target, (tuple, list)):
        name = "::".join(str(part) for part in target)
    else:
        name = None
        for attr in ("qualified_name", "qualifiedName", "qname"):
            value = getattr(target, attr, None)
            if isinstance(value, str) and value:
                name = value
                break
            if isinstance(value, (tuple, list)) and value:
                name = "::".join(str(part) for part in value)
                break
        if name is None:
            raise TypeError(
                "an occurrence must be named by a qualified name, a model "
                f"element, or a name tuple; got {type(target).__name__}"
            )
    name = name.strip(":").strip()
    if not name:
        raise TemporalError("an occurrence needs a non-empty qualified name")
    return name


def _suffix_match(name, candidates):
    """The single candidate ending in ``::name`` (or the name itself)."""
    tail = name.rsplit("::", 1)[-1]
    matches = [c for c in candidates
               if c == name or c.rsplit("::", 1)[-1] == tail]
    if len(matches) == 1:
        return matches[0]
    return None


# ---------------------------------------------------------------------------
# the timeline
# ---------------------------------------------------------------------------

class Timeline:
    """Occurrence extents plus the clocks they are measured on.

    Parameters
    ----------
    clock : Clock or str, optional
        Clock every extent is recorded on unless another is named.
        A string creates a clock with that name and unit ``"s"``.
    occurrences : dict, optional
        ``{name: (start, end)}`` seed; ``end`` may be ``None``.
    """

    def __init__(self, clock=None, occurrences=None):
        self._clock = self._make_clock(clock) if clock is not None else Clock()
        self._clocks = {self._clock.name: self._clock}
        self._conversions = {}
        self._extents = {}
        if occurrences:
            for name, span in occurrences.items():
                start, end = span
                self.set_occurrence(name, start, end)

    # -- clocks ---------------------------------------------------------

    @staticmethod
    def _make_clock(spec):
        if isinstance(spec, Clock):
            return spec
        if isinstance(spec, str):
            return Clock(spec)
        raise TemporalError(
            f"a clock is a Clock or a name, not {type(spec).__name__}"
        )

    @property
    def clock(self):
        """The clock extents default to."""
        return self._clock

    def add_clock(self, name, unit="s"):
        """Register another clock name (for models with several)."""
        clock = Clock(name, unit)
        self._clocks[name] = clock
        return clock

    def clock_named(self, name):
        """The registered clock called ``name``.

        A clock argument may arrive as a bare name (``"mission"``), a
        qualified name from the model (``"Demo::mission"``), a model
        element, or a :class:`Clock`; the last two are folded to a name
        and matched by their unique trailing segment, the same way
        occurrence names are.
        """
        if isinstance(name, Clock):
            if name.name in self._clocks:
                return self._clocks[name.name]
            raise MissingTemporalContext(
                f"clock '{name.name}' is not registered on this timeline "
                f"(known: {sorted(self._clocks)})"
            )
        label = name
        if not isinstance(name, str):
            # Structural references arrive wrapped (``_Occurrence`` and
            # friends), so peel wrappers down to something nameable.
            seen = 0
            probe = name
            while not isinstance(probe, str) and hasattr(probe, "node") \
                    and seen < 8:
                probe = probe.node
                seen += 1
            label = None
            for attr in ("qualified_name", "qualifiedName", "qname", "name"):
                value = getattr(probe, attr, None)
                if isinstance(value, str) and value:
                    label = value
                    break
                if isinstance(value, (tuple, list)) and value:
                    label = "::".join(str(part) for part in value)
                    break
            if label is None and isinstance(probe, str):
                label = probe
            if label is None:
                raise MissingTemporalContext(
                    "a clock must be a name or a Clock, not "
                    f"{type(name).__name__}"
                )
        clock = self._clocks.get(label)
        if clock is not None:
            return clock
        tail = label.rsplit("::", 1)[-1]
        matches = [c for c in self._clocks.values() if c.name == tail]
        if len(matches) == 1:
            return matches[0]
        raise MissingTemporalContext(
            f"unknown clock '{label}' (known: {sorted(self._clocks)})"
        )

    def add_conversion(self, source, destination, convert):
        """Register ``value_on(source) -> value_on(destination)``."""
        if not callable(convert):
            raise TemporalError("a conversion must be callable")
        self.clock_named(source)
        self.clock_named(destination)
        self._conversions[(source, destination)] = convert
        return self

    def convert(self, instant, clock):
        """``instant`` expressed on ``clock`` (a name or a :class:`Clock`)."""
        target = (clock if isinstance(clock, Clock) else self.clock_named(clock))
        if instant.clock == target:
            return instant
        convert = self._conversions.get(
            (instant.clock.name, target.name))
        if convert is None:
            raise MissingTemporalContext(
                f"no conversion from clock '{instant.clock.name}' "
                f"to clock '{target.name}'"
            )
        return Instant(convert(instant.value), target)

    # -- occurrences ----------------------------------------------------

    def set_occurrence(self, target, start, end=None, clock=None):
        """Record when an occurrence runs; returns its :class:`Extent`."""
        name = _qualified_name(target)
        base = self.clock if clock is None else (
            clock if isinstance(clock, Clock) else self.clock_named(clock))
        begin = base.instant(start)
        finish = None if end is None else base.instant(end)
        extent = Extent(begin, finish)
        self._extents[name] = extent
        return extent

    def end_occurrence(self, target, end, clock=None):
        """Give a running occurrence its end instant."""
        name = self._resolve(target)
        if name is None:
            raise MissingTemporalContext(
                f"no temporal facts for '{_qualified_name(target)}'"
            )
        extent = self._extents[name]
        base = extent.start.clock if clock is None else (
            clock if isinstance(clock, Clock) else self.clock_named(clock))
        self._extents[name] = Extent(extent.start, base.instant(end))
        return self._extents[name]

    def remove_occurrence(self, target):
        name = _qualified_name(target)
        if name in self._extents:
            del self._extents[name]
            return True
        return False

    def clear(self):
        self._extents.clear()

    def _resolve(self, target):
        """Stored key for ``target`` — exact first, then a unique suffix."""
        name = _qualified_name(target)
        if name in self._extents:
            return name
        return _suffix_match(name, self._extents)

    def extent(self, target):
        """The recorded :class:`Extent`, or ``None`` when unknown."""
        name = self._resolve(target)
        return None if name is None else self._extents[name]

    def names(self):
        """The qualified names the timeline knows, sorted."""
        return sorted(self._extents)

    def __contains__(self, target):
        return self._resolve(target) is not None

    def __len__(self):
        return len(self._extents)

    def __iter__(self):
        return iter(self.names())

    # -- questions the evaluator asks -----------------------------------

    def _require(self, target):
        extent = self.extent(target)
        if extent is None:
            name = _qualified_name(target)
            tail = name.rsplit("::", 1)[-1]
            rivals = [c for c in self._extents
                      if c.rsplit("::", 1)[-1] == tail]
            if rivals:
                raise MissingTemporalContext(
                    f"'{name}' matches more than one recorded occurrence "
                    f"({', '.join(sorted(rivals))}) — use a qualified name"
                )
            raise MissingTemporalContext(
                f"no temporal facts for '{name}' — "
                "its start and end times are not known"
            )
        return extent

    def time_of(self, target, clock=None):
        """Start instant of an occurrence (``TimeOf``, issue #287)."""
        start = self._require(target).start
        if clock is None:
            return start
        return self.convert(start, clock)

    def duration_of(self, target, clock=None):
        """Elapsed time of a completed occurrence (``DurationOf``).

        ``Time::DurationOf`` declares the same optional ``clock`` input as
        ``TimeOf``, so the reading is converted onto it before subtracting.
        """
        extent = self._require(target)
        if extent.end is None:
            raise MissingTemporalContext(
                f"'{_qualified_name(target)}' is still running — its end "
                "time is not known, so its duration is unknown"
            )
        if clock is None:
            begin, finish = extent.start, extent.end
        else:
            begin, finish = self.convert(extent.start, clock), \
                self.convert(extent.end, clock)
        return finish.value - begin.value

    def is_during(self, inner, outer):
        """True when *inner* happens entirely within *outer* (#295).

        Closed-interval containment: touching boundaries count as
        contained.  An inner occurrence with no end cannot be decided
        against a bounded outer occurrence and raises
        :class:`MissingTemporalContext` rather than guessing ``False``.
        """
        inner_extent = self._require(inner)
        outer_extent = self._require(outer)
        inner_start = self._align(inner_extent.start, outer_extent.start.clock)
        inner_end = (None if inner_extent.end is None
                     else self._align(inner_extent.end,
                                      outer_extent.start.clock))
        if inner_start < outer_extent.start:
            return False
        if outer_extent.end is None:
            return True
        if inner_end is None:
            raise MissingTemporalContext(
                f"'{_qualified_name(inner)}' is still running — whether it "
                f"is during '{_qualified_name(outer)}' is not yet decidable"
            )
        return inner_end <= outer_extent.end

    def contains(self, outer, inner):
        """Inverse spelling of :meth:`is_during`."""
        return self.is_during(inner, outer)

    def _align(self, instant, clock):
        return self.convert(instant, clock)

    def first_known(self, names):
        """The first name in *names* with a recorded extent, or ``None``.

        The evaluator passes its scope chain here: ``isDuring(o)`` asks
        about the occurrence that owns the constraint, which is the
        innermost scoped name the timeline knows.
        """
        for candidate in names:
            try:
                name = _qualified_name(candidate)
            except TypeError:
                # A scope node that no qualified name reaches (the
                # anonymous root, say) cannot key the timeline.
                continue
            if self.extent(name) is not None:
                return name
        return None

    # -- persistence ----------------------------------------------------

    def to_dict(self):
        """JSON-friendly form: clock names and numbers only.

        Clocks and extents survive the round trip; *conversions* are
        callables and cannot, so their names are recorded and
        :meth:`from_dict` insists on being handed the functions back
        rather than silently answering cross-clock questions differently
        after a load.
        """
        return {
            "clock": {"name": self._clock.name, "unit": self._clock.unit},
            "clocks": {name: clock.unit
                       for name, clock in sorted(self._clocks.items())},
            "conversions": [list(pair) for pair in sorted(self._conversions)],
            "occurrences": {
                name: {
                    "start": extent.start.value,
                    "end": None if extent.end is None else extent.end.value,
                    "clock": extent.start.clock.name,
                }
                for name, extent in sorted(self._extents.items())
            },
        }

    @classmethod
    def from_dict(cls, data, conversions=None):
        """Rebuild a timeline from :meth:`to_dict` output.

        ``conversions`` maps ``(source, destination)`` to the function
        that was registered; when the saved timeline had conversions and
        none are supplied this raises instead of loading a timeline that
        answers differently from the one that was saved.
        """
        if not isinstance(data, dict):
            raise TemporalError("a timeline mapping needs a dict")
        clock_data = data.get("clock") or {}
        timeline = cls(Clock(clock_data.get("name", "local"),
                             clock_data.get("unit", "s")))
        for name, unit in (data.get("clocks") or {}).items():
            if name not in timeline._clocks:
                timeline.add_clock(name, unit)
        needed = {tuple(pair) for pair in data.get("conversions") or []}
        if needed:
            if conversions is None:
                raise TemporalError(
                    "this timeline was saved with clock conversions "
                    f"({', '.join(f'{a}->{b}' for a, b in sorted(needed))}); "
                    "pass conversions={(source, destination): function} so "
                    "cross-clock questions answer as they did before saving"
                )
            for pair in needed:
                if pair not in conversions:
                    raise TemporalError(
                        f"no conversion supplied for {pair[0]}->{pair[1]}")
                timeline.add_conversion(pair[0], pair[1], conversions[pair])
        for name, span in (data.get("occurrences") or {}).items():
            clock = timeline.clock_named(span.get("clock", "local"))
            timeline.set_occurrence(name, span["start"], span.get("end"),
                                    clock=clock)
        return timeline

    def save(self, path):
        """Write the timeline as JSON (see :meth:`to_dict` for what is lost)."""
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(self.to_dict(), handle, indent=2, sort_keys=True)
            handle.write("\n")
        return path

    @classmethod
    def load(cls, path, conversions=None):
        """Read a timeline written by :meth:`save`."""
        with open(path, encoding="utf-8") as handle:
            return cls.from_dict(json.load(handle), conversions=conversions)

    def __repr__(self):
        return (f"Timeline(clock={self._clock.name!r}, "
                f"occurrences={len(self._extents)})")
