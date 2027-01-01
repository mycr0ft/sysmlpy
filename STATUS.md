# sysmlpy — Project Status

Current version: **v0.125.0** (2026-12-31 — safe, faster parallel parsing. Each
thread gets its own `decisionsToDFA` and `sharedContextCache` with the immutable
`atn` shared, `_PARSE_SOURCE` became a `threading.local()`, the DFA cache no
longer publishes its loaded flag before installing, and the new
`src/sysmlpy/parallel.py` parses independent files over a warm-fork process pool
at 7.7x on 12 workers. Measurements and sizing rules: `docs/concurrency.md`.
Previous:
v0.124.0 (2026-12-31 — all five defects from the seventh
external report, #364–#368. A positional redefinition of an untyped parameter
is compared against the direction it inherits; a redefined parameter's old name
leaves the redefining body's scope while the `:>>` target still resolves; both
ends of a `bind` are references, and a dotted endpoint resolves segment by
segment; a case body that declares input parameters must declare its subject
first; and every directed parameter, bare or `item`- or `attribute`-typed,
reaches `action_parameters` in declaration order. Previous:
v0.123.0 (2026-12-31 — all fourteen defects from the sixth
external report, #350–#363. Prefix metadata is emitted after `ref`, so a dump
re-parses; a package-level perform action survives `loads()`; a named accept
payload resolves in its transition guard; anonymous interface endpoints no
longer depend on package order; a shorthand performed action gets its implicit
name from the reference's last segment; a qualified include enters the included
case's scope; a use case subject loads without a stray actor, and subject and
actor bodies survive the load; specialization resolves an inherited actor; a
performed action can redefine an inherited output through reference subsetting,
and a feature chain through it resolves; one undefined identifier yields one
diagnostic; and a shorthand include keeps its `:>>` redefinition. State bodies
also dump without a space before the semicolon. Previous:
v0.122.0 (2026-12-30 — all seven defects from the fifth
external report, #343–#349. A derived collection such as `subactions` resolves
bare and not only behind `this.`, and `analyze()` now agrees with the evaluator
on the `this.`-qualified spelling; a renamed redefinition reports the redefining
attribute's own missing input instead of complaining that the alias is a
structure; the declared type path, and an explicit `import B::R` or `B::*`,
decides which definition answers, so load order no longer changes a verdict;
`bind a = b` and `first a then b` written directly in a package survive
`dump()`, and so do root-level comments before and after a package. Previous:
v0.121.0 (2026-12-29 — all nine defects from the fourth
external report, #334–#342. A definition body no longer sees a sibling's
members, so an imported name wins and `analyze()` returns the same diagnostics
on every pass; an arithmetic expression is no longer typed as its first
operand; features and calc returns typed by `:>` inherit the subsetted type; a
dotted `:>> rack.sensor` target keeps every segment; `bind y = x` carries a
value; a collection default on an action is collected; and `:> readings`
gives a feature a type instead of making it a structure. Previous:
v0.120.0 (2026-12-28 — all 21 defects from the third
external report, #313–#333. While-loop dumps round-trip again, including an
empty body and the loop's own `action <name>`; calculation-argument diagnostics
type the expression rather than the operand written first and are stable across
repeated calls; subpart enumeration refuses to answer for an unbound subject
and counts a redefinition once; and the evaluator now resolves `istype` through
a reference binding, quoted and angle-bracket name segments, per-package
requirement inheritance with deterministic row order, do-action result paths,
qualified and imported `select`/`forAll`, inherited `Actions::Action::subactions`,
and a metadata application's `annotatedElement` target. Previous:
v0.119.2 (2026-12-28 — the third defect from the second
external report. `subparts`/`subitems` now take a composite feature's value
binding into account: `part m : Module[0..*] = (P::lib1, P::lib2)` composes
two parts instead of none, a binding that names a single occurrence (`= spare`)
composes that occurrence, an inherited binding and a binding that reaches into
another composite's collection are counted too, and a part reached through a
binding is counted once. A feature with no binding keeps the #311 rule, the
declared lower bound (#312). Previous:
v0.119.1 (2026-12-28 — two evaluator defects from the
second external report. `istype`/`hastype` now test the element a sequence
lambda is iterating over instead of looking the parameter's name up in the
enclosing scopes, so `rack.subparts->select { in x : Sensor; x istype Probe }`
is decidable and an unrelated `part x` can no longer answer for the parameter
(#310). `subparts`/`subitems` count a composite usage's multiplicity lower
bound, so `Module[*] default null`, `Module[0..3]` and `Module[0]` contribute
nothing while a required subpart still contributes one (#311). Previous:
v0.119.0 — the temporal model that #295
(`isDuring`) and #287 (`Time::TimeOf`) need. A new `sysmlpy.temporal`
module records when an occurrence started and ended, on named clocks with
registered conversions, and `check_constraints()`, `evaluate_expression()`
and `collect_values()` take `timeline=`; the evaluator dispatches
`Clocks::TimeOf`/`DurationOf`, `Time::TimeOf`/`DurationOf` and
`OccurrenceFunctions::isDuring` against it. Undecidable cases (no
timeline, an unrecorded or still-running occurrence, an ambiguous name,
mixed clocks without a conversion, an unknown clock argument) are
`MISSING_INPUT` with the reason in `.error`, never a verdict. `DurationOf`
now honours its declared `clock` input and converts **both** endpoints;
the two-argument `isDuring` is kept for #295 but is documented as an
extension because both the pilot reference implementation and OpenSysML
0.12.1 reject it. Arity now comes before the timeline, so an over-arity call
names the declaring package (`OccurrenceFunctions`) and its declared count
(#256), and with no timeline bound `isDuring` reports `MISSING_INPUT` naming
the kernel function rather than `UNSUPPORTED_EVALUATION` (#255). Ships with
`docs/temporal.md` (reference), `docs/temporal-tutorial.md`,
`docs/temporal-howto.md`, a script that executes every documented block on
all three pages and checks each `# expect:` line against its output, and 35
tests. Previous: v0.118.0 — wave 4 of the December
report: a calculation local now resolves through a collection-typed
link in a feature chain instead of demanding a single occurrence
(#306); a collection initializer is evaluated in its declaring
instance's scope, so a same-named sibling at the call site can no
longer make it ambiguous (#307); an imported value is consulted before
the model-wide fallbacks, so an unrelated nested feature no longer
makes it ambiguous (#308); and `analyze()` type-checks calculation
arguments against the `in` parameters and reports
`CALC_INCOMPATIBLE_ARGUMENT`, staying silent whenever either type is
undeterminable (#309). Previous: v0.117.0 — two enhancements from the
December report: a feature chain that meets a collection now applies
the rest of the chain to every element and collects the results in
declaration order (KerML 1.0 §7.4.9.3), so `size(rack.sensors.reading)`,
`rack.sensors.reading->sum()` and `...#(2)` evaluate over `ref part
sensors[2] = (a, b)`, over composite `subparts` collections and over
nested collections (#294); and a `require constraint` declared in a
requirement definition is now reported for every usage of that
definition with the usage's redefined inputs bound (SysML 2.0 §7.21),
so one `good` usage of `actual >= 5` reports `True` and one `bad`
reports `False`, while the definition's own row stays the honest
unknown (#286). Both ship with a documentation page and a runnable
example pair. Previous: v0.116.0 — wave 3, four evaluator and
reference defects: a calculation body is a
sequence of actions, so its statements now run in source order before
the result expression is evaluated, which stops a calc that updates a
local from returning the stale initializer (#300) and stops a local
assignment from being reported as the calculation result (#301); the
postfix sequence index `xs#(1)` is split off the base expression and
resolved one-based instead of being read as an unknown name (#302);
and single-quoted identifiers are unrestricted names rather than string
literals, so `'my box'.readingQ7` keeps its owner and `box.'absentQ7'`
keeps the missing member it must flag (#303). Previous: v0.115.2 — #305:
binding connectors
inside action, calculation and state bodies now load into the model, so
`find()` and `children` finally see the `bind` statements the source
declares; the connector had been parsed and round-tripped by `dump()` but
never became a model child, because the shared body loader re-unwrapped a
`BindingConnector` into a list before its own arm could run and the action
loader routed the member only to the parameter/plain-attribute extractors.
Previous: v0.115.1 — #304: a programmatic edit
(`set_value()`, `set_name()`, `_set_child()`, …) now bumps an edit
revision that the evaluator checks against the model's last synchronized
revision, so `check_constraints()` can no longer silently evaluate a
pre-edit parse tree and pass a constraint the edit violated; the fast
tree path is unchanged for unedited models. Previous: v0.115.0 —
seventeen defects: fifteen from Valmor
de Almeida's December report plus two serializer bugs found while
triaging them: `dump()` keeps the `then` target of an accept transition
(#296), package-less sources get one anonymous namespace (#297), the
evaluator/analyzer gained imported-calc resolution (#280/#289, #298),
scientific notation with units (#281/#282), inherited subparts (#290),
transparent grouping (#292), occurrence arguments `this` and bound
aliases (#284/#291), conformance-based `istype` over the library closure
(#288), conjoined redefinition typing (#293), lexical redefinition
targets (#279), structural type reading (#283/#285), and a report that
survives diagnostic recovery (#278); see 0.114.0 for #250: constraint
evaluation straight from the parse tree the model already holds,
measured 9.1x/17.1x/15.0x faster with identical verdicts; see 0.113.1 for
#256: the kernel `OccurrenceFunctions` package in the constraint
evaluator; see 0.113.0 for
#263: sequence and collection evaluation in the constraint evaluator;
see 0.111.2 for #273/#274: per-case scopes
for body-less analysis subjects, #275: a visible model calc shadows
the same-named built-in, #276: redefinition identity, #277: unbounded
multiplicity is multivalued; see 0.111.1 for
#271: package-level action binding/default preservation, and #272: the
regenerated bundled library-facts snapshot; see 0.111.0 for #254: static
calc argument-count checking, and the view-semantics
catalog + declared-view rendering #265-#269; see 0.110.0 for #249:
package-level extended usage round trip; see 0.109.x for
the #238–#248 defect waves: units, conversion members, occurrence
navigation, structured constraint reasons, dependency body survival,
multiplicity flag recovery, prefix metadata)

---

## Shipped in 0.106.17 (published 2026-12-20)

Thirteen defect reports from Valmor F. de Almeida against 0.106.16, all fixed
with a regression test per report (`tests/issue_102_114_backlog_test.py`):

- **#102 imported-type member access** — `e.ownedElement` through a
  `KerML::Root::Element`-typed parameter resolves.
- **#103 cast receivers in chains** — `(b.tag as Tag).code` analyses like
  `(b.tag).code`.
- **#104 inheritance through a declared short name** — `view def B :> bv`
  reaches the base's members.
- **#105 use-case actors** — `actor engineer : Person;` reaches `children`
  as an `Actor`.
- **#106 redefined flow names** — `flow :>> f` keeps `name == "f"`.
- **#107 plain `end` in flow and connection bodies** — the end feature is
  checked for undefined references and surfaces as a child.
- **#108 flow body loading**, **#112 succession-flow fidelity**, **#113 flows
  in action bodies**, **#114 `Action.dump()`** — bodies survive save.
- **#109 qualified supertypes** — `:> StandardViewDefinitions::gv` is no
  longer read as a self-inheritance cycle.
- **#110 null comparisons on parenthesised chains**, **#111 metadata
  definition values** — the resolver no longer loses either.

## Recent Highlights (0.106.14)

- **Library-typed and parenthesized receivers (#82, #83).**  `_fingerprint_for`
  cached an empty name-to-file index whenever `get_symbols()` had answered from
  the persisted facts, which left `model_for_name` unable to load any library
  model and made every member access on a library-typed feature unresolvable.
  Library-typed receivers now take their members from the library model rather
  than from the model under analysis, and a parenthesized or cast receiver keeps
  its navigation chain so `(t as Tag).code` walks a `Tag`.

## Recent Highlights (0.106.13)

- **`render` members of a view body (#81).**  The explicit form
  `render rendering tableX : GridX :>> Views::View::viewRendering { view
  panelX : ColumnX { ... } }` was dropped whole on load: the member, its
  name and its nested view never reached the model, so the view body came
  back as `render;`.  `RenderMember` now models the member and the body
  loader unwraps the wrapper chain the explicit form does not have; the
  rendering usage serializes with one terminator, and the reference form
  dumps as `render gridX;` rather than `render gridX ;`.

## Recent Highlights (0.106.12)

- **`perform action` declaration round-trip (#79).**  The visitor rebuilt the
  declaration from a bare typing in both branches of
  `_visit_perform_action_usage_declaration`, so everything after the type in
  `FeatureSpecializationPart` was discarded, and an unnamed declaration was
  never built at all: `perform action runX : JobX [0..*] :>> slotX, otherX;`
  came back as `perform action runX : JobX;`.  The whole specialization part is
  now taken from the parse tree, and the declaration is built whether or not a
  name is present.

## Recent Highlights (0.106.11)

- **Portioning and value serialization (#75, #77, #78).**  A bare `timeslice`
  or `snapshot` is the SysML 2.0 7.9.3 shorthand of the `occurrence` form; the
  grammar carried the portion kind but the model builder made it a `Part`, so
  legal portions drew `INCOMPATIBLE_PART_DEFINITION`.  It now loads as an
  `Occurrence` and still serializes with the keyword as written.  A
  package-level `item`/`part`/`port` keeps its `= value` / `:= value` binding
  instead of losing it in the completion slot, and `FeatureValue.dump()`
  distinguishes an initial value (`:=`) from a binding (`=`) on the next save.

## Recent Highlights (0.106.10)

- **Typing and feature scope (#70, #71, #72, #73).**  Multiple typing keeps
  every declared type; a `port def` nested in a usage body survives parsing
  and reloading; conjugated port typing (`~BusX`) is read, flagged and
  reported as written; and feature-scope resolution follows `:>` inheritance,
  picking the nearest redefinition and including members declared in a
  redefinition body.  The reporter's negative controls are part of the test
  suite, and the OMG corpus shows no new diagnostics.

## Recent Highlights (0.106.9)

- **Interface end paths are validated (#67 follow-up).**  A `connection` end that
  names a missing feature was reported; the same path forms on an `interface`
  (`interface leftX.zzz to rightX.bX;`, `interface linkX connect nosuchX.aX to
  ...;`, `end pX ::> leftX.bX;`) resolved silently.  The new
  `UNRESOLVED_INTERFACE_END` (error, CI-blocking) covers all three declaration
  forms, distinguishes an undeclared part from a missing member and from a
  member belonging to another part, and follows nested paths through part and
  port typings.  Library-typed containers, untyped intermediate members and
  specializations are skipped rather than guessed at.

## Recent Highlights (0.106.0)

- **Issues #43 and #44 closed (bug report, 2026-11-09).**  Allocation
  endpoints are diagnosed (`ALLOCATION_ENDPOINT_UNRESOLVED` for every form:
  binary/n-ary/chained/qualified/imported) and resolve through
  `source_elements`/`target_elements`; allocation-definition ends are typed
  (`ALLOCATION_END_TYPE_UNRESOLVED`) and a nested `allocate source to
  target;` resolves through them.  Concrete interfaces with fewer than two
  related elements are errors, message verbatim from OpenSysML's w10b pass
  (`Must have at least two related elements`), so cross-tool runs diff
  cleanly.  Portability pins: `tests/portability_test.py` runs the four
  repro files through both sysmlpy and OpenSysML (develop) when
  available — the two tools now agree on all four.

## Recent Highlights (0.105.0)

- **Issue #42 closed.** Metadata applications with a body survive `dump()` again
  (they lived only on `element.annotations`), the author's notation is preserved
  (`@M`, `#M`, `metadata app : M`), and body values are structured: captured
  through the expression path as `value_expressions` and emitted in the graph as
  `ReferenceUsage` + `FeatureValue` + expression nodes.  22 pins in
  `tests/issue42_test.py`.

## Recent Highlights (0.104.2)

- **Cold analyze 190 s → 10.9 s** (0.103.3: 43.5 s).  The snapshot now applies
  whenever its digest matches the roots given, not only when `lib_roots` is None
  — `analyze(model, library=[bundled])` passes explicit roots and was paying a
  276 s rebuild.  Custom libraries fail the digest check and build as before.

## Recent Highlights (0.104.1)

- **Shipped facts snapshot** (`src/sysmlpy/library_facts.json`, 1133 KiB):
  first-run library index **276 s → 0.02 s**, validated against build id +
  library digest (stale ⇒ miss, custom roots ⇒ never used), regenerated with
  `scripts/gen_library_facts.py` and guarded by a failing test when it drifts.
- Pool workers keep out of the persistent DFA cache (8 workers re-saving a
  tens-of-MB pickle was serialising the parallel extract).

## Recent Highlights (0.104.0)

- **Issue #34 closed.** A library-wide facts index (`library_facts.py`) expands
  public star-imports to a fixpoint, so facade packages resolve their
  re-exports: `ISQ::mass`, `ISQ::speed`, `ISQ::time`, `SI::time`, `SI::kg`, `ft`,
  `Btu_IT`.  Private imports stay private (`ISQ::Real` is False).  KerML names
  come from the visitor dict (quoting stripped) plus lexical imports.
- Persisted facts cache (content + set + build + format key) — cold 24.6 s on 8
  cores, warm 0.02 s.  `get_symbols()` went from 29.6 s warm / 53.5 s cold to
  0.02 s cached; `exists_in_loaded_model()` no longer loads a library model.
  Namespace tables stay model-backed so feature access through typed attributes
  still resolves.
- Gate: 2794 findings (1116 errors / 1678 warnings) from 2853 (1146/1707), every
  class down, 0 parse failures.

## Recent Highlights (0.103.4)

- **Benchmark suite added** (`benchmarks/bench.py` + `docs/benchmarks.md`):
  per-phase timings on real corpora, JSON results per release, and a `--cold`
  mode for first-run cost. Baseline on 0.103.3: library parse 17.8 s, element
  build 18.3 s, dump 7.2 s, analyze 1.8 s, interchange export 0.54 s, and
  `library.index` **29.6 s warm / 53.5 s cold** — the library index dominates,
  not the parser. That is the #34 target.

## Recent Highlights (0.103.3)

- **Issue #41 shipped**: a `first a then b;` succession is a first-class element
  now (`Succession`, modelled like `Binding`), so it survives a body that has
  other members — previously it vanished from the tree and the dump whenever a
  sibling came first, because no child was built and `_ensure_body` rebuilds the
  body from children. `source`/`target`/`ends` are readable, chains included,
  and the `succession` keyword is preserved. Pins: `tests/issue41_test.py` (11);
  library sweep still 58/58 clean.

## Recent Highlights (0.103.2)

- **Issue #40 shipped — the library now round-trips end to end.** All 58
  `.sysml` files in `src/sysmlpy/library` load, dump, re-parse to identical
  text, contain no raw dicts and print nothing (pinned as one sweep test).
  Four defects: `then perform body;` lost its target (no `performActionUsage`
  dispatch) and emitted a parse-failing `then ;`; preserved text collapsed
  newlines so a `//` comment swallowed the next operand; ternary re-spacing
  added a space per round trip; and `case`/`analysis` usages were dropped as
  "Unknown class" with a stdout message, their names never read from the
  `constraintUsageDeclaration`. Pins: `tests/issue40_test.py` (9).

## Recent Highlights (0.103.1)

- **Issue #36 shipped**: metadata applications state themselves in the
  `@graph` — annotation nodes are typed `MetadataUsage` (the SysML metaclass,
  per the OMG metamodel in SysML-v2-API-Services) and carry
  `annotatedElement` (the element they annotate) plus `declaredKeyword`
  (`@`/`#`). Both choices follow OpenSysML's RDF mapping and sysml-toolkit's
  interop notes rather than an invented shape; `about` clauses keep their
  `Annotation` nodes and get no derived edge. Element ids byte-identical to
  0.103.0, old documents still import, `explicit_terms` covers the new terms.
  Pins: `tests/issue36_test.py` (11).

## Recent Highlights (0.103.0)

- **Issue #39 shipped**: binding connectors keep their `binding` keyword and
  multiplicity (`binding [1] bind [0..*] a = b;` round-trips verbatim), a bare
  `bind` no longer acquires the keyword, and connector body members load.
  `Succession` had the same two defects and is fixed with it — `first a then b;`
  stays keyword-less, `succession first a then b;` keeps its keyword, and the
  double space is gone. Library sweep (58 files): 0 raw dicts, ShapeItems
  round-trips. Filed #40 for the three remaining stragglers (Actions succession
  `perform` target, SampledFunctions `#(i)`, VerificationCases whitespace) plus
  the case-usage skips. Pins: `tests/issue39_test.py` (21).

## Recent Highlights (0.102.9)

- **Issue #38 shipped**: `Redefinitions.dump()` joined redefinition targets with
  a space instead of a comma, so `attribute :>> A::x, B::x` emitted
  `:>> A::x B::x` — unparseable, which is why SI/USCustomaryUnits/ShapeItems
  never round-tripped. `References` (`::>`) needed the opposite fix (repeat the
  operator, the grammar rejects a comma there). SI.sysml, SIPrefixes.sysml and
  USCustomaryUnits.sysml are now clean fixed points. Pins:
  `tests/issue38_test.py` (16). Filed #39 for the binding-connector dump
  (`binding [1] bind ...`), the last blocker for ShapeItems.

## Recent Highlights (0.102.8)

- **Issues #33 and #32 shipped.** Groups are now a real node in the expression
  chain (PrimaryExpression with a SequenceExpression base, which the dumper
  already renders in parens), so `(x^(1/2)+0)` evaluates (9 -> 3.0), calc
  results stay pint-aware, and `tp / (tm * v)` / `-(2 - 5)` / `(a or b) and c`
  are structured instead of captured text. The `#31` binding-power guards are
  gone with them. Dumper fixes: exponentiation's right operand is a
  UnaryExpression, multiplicative operands are space-joined — together these
  clear the raw-dict leak in SI/USCustomaryUnits/SIPrefixes/ShapeItems
  (1085/325/35/104 -> 0). Variant bodies load: shared
  `Usage._load_body_members` is used by the VariantReference branch, and action
  bodies now dispatch `VariantUsageMember` (restoring the four corpus
  generateTorque/amplifyTorque variants). Pins: issue33 (27), issue32 (9).
  Filed #38: multiple redefinitions dump without repeating `:>>`.

## Recent Highlights (0.102.7)

- **Issue #31 shipped**: assert-constraint bodies no longer glue operators.
  Three defects: `_unwrap_to_layer` gave OR/XOR/IMPLIES the wrong operand class
  (raw chain dicts in the dump), parenthesized groups never entered the chain
  (whole expression collapsed to one name), and the text fallback used token
  glue (`(a or b) and c` -> `(aorb)andc`) instead of source text. Groups keep
  their parens unless the inner operator binds strictly tighter
  (`tp / (tm * v)`, `-(2 - 5)` preserved). VehicleVariabilityModel reaches a
  fixed point with the source's exact operator sequence. `valid_definition` no
  longer prints; dumps are stdout-silent. Gate 1180/1706 PASS (was 1183/1706).
  Pins: `tests/issue31_test.py` (11). Unit-expression exponents still leak a
  dict -> issue #33.

## Recent Highlights (0.102.6)

- **Issue #34 step 7 shipped**: the `.kerml` half of the library answers on
  truth — symbol tables built from the KerML visitor dict (`VectorFunctions`,
  `VectorValues`, `ScalarValues`, `Collections` …), `exists_in_loaded_model`
  True for KerML names, and `.kerml` leaves are fingerprinted lexically so the
  path works in a cold process. Gate unchanged by design (1183 / 1706, PASS,
  identical histogram — the scraped fallback already resolved these on the
  corpus). Pins: `tests/issue34_step7_test.py` (7). #34 stays open for step 6
  (persisted tables) and the facade re-export residual.

## Recent Highlights (0.102.5)

- **Issue #34 step 5 shipped**: imports resolve against the loaded library
  model (shallow table — direct members plus declared SHORT names), so
  `private import SI::*` brings in `<kg> kilogram`. Gate errors 3369 → 1183,
  warnings 2961 → 1706, every other code unchanged; cold analyze +10 s, warm
  unchanged. Pins: `tests/issue34_step5_test.py` (7). Remaining on #34:
  step 7 (`.kerml` semantic loads) and the facade re-export residual.

## Recent Highlights (0.102.4)

- **Issue #29 fixed**: interface ends are first-class `InterfaceEnd` children
  carrying `typed_by_name`, `multiplicity` and the `::>` `reference`, with
  `typed_elements`/`reference_elements` resolution. The body rebuild emitted
  the name only, so `end e1 : PD;` dumped as `end e1;`; it now serializes in
  the visitor's own shape and `dump → parse → dump` is a fixed point. Dump
  glue fixed for `interface ib connect a to b;`; programmatic `Interface`
  dumps no longer raise AttributeError. Pins: `tests/issue29_test.py` (7).
  Gate unchanged (3369/2961, PASS); full suite 1822 passed / 79 skipped.

## Recent Highlights (0.102.3)

- **Issue #35 fixed**: the KerML parser now uses the persistent DFA cache, per
  grammar family (`dfa-<key>.pkl` SysML — historical name kept — and
  `dfa-kerml-<key>.pkl`). A target is only loaded/saved when its parser ran,
  and an `atexit` hook re-saves when the run warmed more states than the file,
  so a multi-file library walk converges instead of half-caching.
  Measured: index 51 s → 26 s, post-index analysis 59 s → 1.7 s,
  `Occurrences.kerml` 13.7 s → 3.3 s, full suite 34m44s → 23m04s.
  Pins: `tests/issue35_test.py` (7). Gate unchanged (3369/2961, PASS).

## Recent Highlights (0.102.2)

- **Issue #30 fixed**: allocation usages/definitions keep their body members.
  `allocate p to q { attribute note : String; }` built the element with zero
  children (consumer-visible data loss); the visitor hardcoded an empty body
  and all three loaders bypassed `load_from_grammar`. Parsed allocations keep
  their parsed body authoritative on dump so redefined ends (`end :>> source :
  Wheel;`) and inner `allocate` statements survive. Pins:
  `tests/issue30_test.py` (6). Gate unchanged (3369/2961, PASS); full suite
  1808 passed / 79 skipped.
- LSP subprocess test budget 120 s → 300 s with the cold-cost cause documented
  (index + first `SI.sysml` load; the DFA cache is version-keyed, so the first
  run after a release is cold). The old 120 s passed at 119.9 s — a flake.

## Recent Highlights (0.102.1)

- **Issue #37 fixed** (reporter: failys): `InterfaceType::required` — a
  qualified reference whose head is visible only through an import — was
  reported as `UNRESOLVED_EXPRESSION_IDENTIFIER`. The descent asked where
  the NAME is visible instead of where the ELEMENT's members live;
  `SymbolTable` now records element → member-table at build time and all
  three qualified-name descents use it. Pins: `tests/issue37_test.py` (5).
  Gate unchanged (3369/2961, PASS); full suite 1802 passed / 79 skipped.

## Recent Highlights (0.102.0)

- **Issue #34 phase 1+2**: the library fallback resolves through loaded
  library models (facades, star-import visibility, SHORT names); gate
  UNDEFINED_SYMBOL 2079 → 58 with the moved findings re-classified as
  import warnings (advisory); fresh gate 0 parse failures, 3369 errors /
  2961 warnings, PASS. The leaf fingerprint is lexical (0.3 s, shared
  harvester) so a cold resolver need no longer pays the .kerml index
  pass — facade-model `analyze` 56 s → 4 s cold. Plan record:
  `docs/v0.102-library-model-resolution.md`.

## Recent Highlights (0.101.0)

- **Issue #27 identity decision shipped**: anonymous members keep
  `name=None`; durable identity via `stable_ids(model)`/`element.stable_id`
  (UUIDv5, exact agreement with stable interchange exports); the
  `#qn_registry` duplicate-name placeholder defect fixed.

## Recent Highlights (0.100.1)

- **Issue #25 closed** — kind-less variant members, enumeration values,
  `is_reference`, kind-less prefixed usages (`private ref #M z1;`), and
  `refPrefix` flag round-trips (`abstract`/`constant`) all reach the
  model and re-serialize; the OMG VehicleVariability corpus variant forms
  pinned.

## Recent Highlights (0.100.0)

- **Relationship endpoints + metadata applications** (issues #23/#24): the
  object model now carries dependency/allocation/satisfy/verify endpoints and
  `element.annotations` for `@M { … }`, `#M` prefix, `metadata … about` —
  downstream traceability scanners are no longer needed. Plan record:
  `docs/v0.100-endpoints-and-metadata-plan.md`. Acceptance example:
  `examples/metadata_and_endpoints.py`.

## Recent Highlights (0.99.7)

- **Flows reach the model** (issue #26): package-level `flow` usages are built,
  named, carry their ends and body members, dump un-glued and round-trip
  through interchange; `SYSMLPY_DFA_CACHE` is accepted (the old three-S
  spelling stays as an alias); `traceability.satisfied_by` is qualified.

## Recent Highlights (0.99.6)

- **Namespaces are namespaces** (issue #22): usage-body members are scoped to
  their owning usage, not the enclosing package — `DUPLICATE_NAME` false
  positives gone from the reporter's model and 1018 findings on the bundled
  standard library drop to zero. Cross-checked against Open-MBEE's OpenSysML
  validator.

## Recent Highlights (0.99.5)

- **Connection-usage bodies, subsets and multiplicities survive** (issues
  #20/#21, Shamal Faily): nested connection builders lost specialization
  and multiplicity, both connection builders hardcoded an empty body, and
  `ref x = value;` members lost their value; the semantic tree now carries
  the body members too.
- **Private imports are visible inside the importing namespace** (KerML
  7.2.5.4) while staying invisible to siblings; semantic feature harvesting
  walks the member wrapper chain and understands declaration-carrying
  usages.

## Recent Highlights (0.99.4)

- **`part def`-body feature-value members kept** (issue #19): a
  `:>> feature = value;` member sharing its body with a sibling no longer
  drops from the model (shared body flatten gained the
  `DefaultReferenceUsage` dispatch).

## Recent Highlights (0.98.x)

- **Interaction/message semantics fixed in-repo** (0.98.0): `interaction def`
  bodies, messages with `from`/`to`/`of`; interchange keeps `:>>`
  redefinitions on unnamed end features (0.98.1).

## Recent Highlights (0.97.1)

- **Boxes action-flow view: v2-native glyphs** — chamfered octagons +
  the solid start diamond; named succession statements bind their
  keyword control ends; flow/succession edge dedupe.

## Recent Highlights (v0.97.0)

- **CI integrations** (GitHub Actions / GitLab / pre-commit, new
  `sysmlpy ci` subcommand): parse gate blocking, semantics advisory
  (`--semantic strict` opt-in) — see `docs/ci-integration.md`. Dogfooded
  on this repo: the gate on the bundled library found and fixed two
  visitor crashes on named multiplicity bounds (`[nCauses]`,
  `[wallNumber]`).

## Recent Highlights (v0.96.4)

- **`doc_ids=True` — source-carried explicit ids**: `doc /* @id: … */`
  inside an element's braces fixes its interchange `@id` (L3
  identity, survives any edit); duplicate claims raise at export.
  Placement contract pinned by tests.

## Recent Highlights (v0.96.3)

- **Stable element identities (L2 + L3)**: content-addressed
  interchange `@id`s (`to_interchange(stable_ids=True)`, CLI
  `--stable-ids`) survive insertion/reordering elsewhere; a registry
  sidecar (`reconcile_ids` / `--reconcile-with model.json`) keeps ids
  across ancestor renames and re-nesting — re-export with the previous
  file as registry and name-matched elements never lose identity.
- Documented in full: `docs/stable-identities.md` (L0-L3 levels,
  options, decisions); runnable demo `examples/element_identity.py`;
  README "Element Identity: Stable Interchange IDs".
- Gates: interchange 59/59, fast suite 654 passed / 1 skipped.

## Recent Highlights (v0.96.2)

- **Grammar upgraded to OMG release 2026-08**: vendored grammar is now
  daltskin/sysml-v2-grammar v2026.08.1 (upstream #11 expression cascade
  + #16 required import visibility). Bare `import X;` is a
  `SysMLSyntaxError`.
- **Non-normative forms removed** per the upstream review: bare
  qualified identification and connector-end trailing multiplicity.
  Normative forms (`connect [1] a to b;`, `subject : Q::N;`) round-trip.
- OMG XPect conformance: 123 passed / 3 skipped; grammar round-trip
  168/168; fast suite 595 passed; KerML batteries 5/5.

## Recent Highlights (v0.96.1)

- **doc comments survive everywhere**: `doc /* ... */` on packages and
  on any usage/definition kind (previously dropped when shared with
  sibling body items; only Requirement kept it) is captured as `.doc`
  on the API object and re-emitted by `dump()`/`classtree()`.
- **interface ends captured**: `end <name>;` and
  `end <name> ::> part.port;` in interface bodies parse into
  `Interface.ends` / `Interface.iface_connections` (previously
  grammar-layer only), and `::>` targets survive the dump round-trip.
- **Round-trip fix**: interface usages no longer dump a spurious
  `connect` keyword (syntax error on re-parse).
- Flows verified end-to-end: `flow a to b;` → `Flow` child → dump →
  Interconnection View edge.

## Recent Highlights (v0.96.0)

- **KerML parser**: OMG-KEBNF-generated ANTLR4 grammar + visitor-dict
  layer (`sysmlpy.kerml`); 130/130 `.kerml` corpus files parse.
- **LibrarySymbolIndex** now parses `.kerml` library files (2,986
  symbols, was 1,604 regex-scraped).
- **Zero correctness failures** on the OMG release-repo corpus sweep
  (404 files); Annex A SimpleVehicleModel and all interface-connect
  forms parse.
- **Community PRs merged**: port-def rendering fix (#10), boundary
  ports (#13), interface-usage connection edges (#12), binding
  connector rendering (#11) in the Interconnection View.

## Completed

### Public API Classes

These classes are fully implemented, have programmatic construction, `dump()` serialization, and test coverage.

| Class | SysML Keyword(s) | Notes |
|---|---|---|
| `Package` | `package` | Name, shortname, children, `load_from_grammar` |
| `Model` | *(root)* | Wraps packages; load from string |
| `Part` | `part` / `part def` | Typed by, children, `load_from_grammar` |
| `Item` | `item` / `item def` | Typed by, children |
| `Attribute` | `attribute` / `attribute def` | `set_value`/`get_value` with `pint` units |
| `Port` | `port` / `port def` | In/out/inout directed features, add attribute |
| `Action` | `action` / `action def` | Add in/out parameters, typed by, specializes |
| `Reference` | `ref` | Simple, typed, and redefinition (`ref :>> name : Type;`) |
| `Requirement` | `requirement def` / `requirement` | Subject, actor, doc, constraint, assume constraint |
| `UseCase` | `use case def` / `use case` | Subject, actor, include |
| `Interface` | `interface def` / `interface` | Add end, add connection |
| `Message` | `message` | From, to, of-type |
| `State` | `state def` / `state` | Transitions, entry/do/exit actions, `.parent` property |
| `Transition` | `transition` | Source, target, guard, trigger, effect |
| `Constraint` | `constraint def` / `constraint` | Assert constraint, derivation forms |
| `AnalysisCase` | `analysis def` / `analysis` | Subject, objective, result expression |
| `VerificationCase` | `verification def` / `verification` | Parse and load from grammar |
| `Concern` | `concern def` / `concern` | Parse and load from grammar |
| `View` | `view def` / `view` | Parse and load from grammar |
| `Viewpoint` | `viewpoint def` / `viewpoint` | Parse and load from grammar |
| `Individual` | `individual def` / `individual` | Parse and load from grammar |
| `Metadata` | `metadata def` / `metadata` | Parse and load from grammar |
| `Rendering` | `rendering def` / `rendering` | Parse and load from grammar |
| `Allocation` | `allocation def` / `allocation` | Parse and load from grammar |
| `Flow` | `flow def` / `flow` | Parse and load from grammar |
| `Connection` | `connection def` / `connection` | Parse and load from grammar |
| `Calculation` | `calc def` / `calc` | Parse and load from grammar |
| `Enumeration` | `enum def` / `enum` | Parse and load from grammar |

### Relationship Methods (on all Usage/Definition classes)

| Method | Syntax |
|---|---|
| `set_typed_by()` | `: TypeName` |
| `set_specializes()` | `:> SuperDef` (definitions) |
| `set_subsets()` | `:> superset` (usages) |
| `set_redefines()` | `:>> original` |
| `add_child()` | fluent child builder |

### Parser

- **CLI** — `sysmlpy` console script with subcommands (v0.61.0):
  `parse` (repr/dump/grammar-JSON), `analyze` (semantic analysis with
  CI exit codes: 0 clean, 1 findings at `--fail-on` threshold, 2 parse
  error; text or `--format json`), `view --view NAME` (all 11 views,
  `--focus`, `--element`, `--style`, `--direction`, `--format`, `-o`),
  `format` (alias `fmt`, multiple files), `trace` (requirement
  traceability & verification coverage: `--format text|markdown|json`,
  `--fail-on uncovered`, `-o`; exit 0 clean, 1 uncovered, 2 parse error).
  `repl` (v0.93.x — interactive session: declarations accumulate with
  member-granularity merge; `%eval`/`%set`/`%calc`/`%check`/`%values`
  over the evaluator, `%sim`/`%send`/`%step` over the simulator,
  `%view`, `%list`/`%show`/`%dump`/`%load`/`%save`/`%reset`).
  Legacy flat invocation (`sysmlpy FILE --dump`) preserved with original
  exit codes.
- **Requirement traceability** — `sysmlpy.traceability`
  (`extract_traceability()` → `TraceabilityReport` with per-requirement
  traces, coverage queries, text/markdown/JSON output;
  `as_traceability_matrix_view()` in markdown/html/plantuml). Satisfy /
  verify / verification / subject relationships parse and round-trip
  (v0.62.0).
- **JSON interchange** — `sysmlpy.interchange` (`to_interchange()` /
  `from_interchange()`): JSON-LD-style partition documents (flat
  ``@graph``, ``@id``/``@type`` elements, deterministic uuid5 ids) with
  lossless import back to a live model (v0.63.0).
- **Expression evaluator** — `sysmlpy.evaluator`
  (`collect_values()` / `evaluate_expression()` /
  `evaluate_calculation()` / `check_constraints()`): pint-bound
  evaluation of attribute defaults, calc results and constraint bodies,
  with what-if bindings; `sysmlpy eval` CLI (v0.64.0).
- **LSP server** — `sysmlpy.lsp`: dependency-free LSP 3.17 subset
  (diagnostics, documentSymbol, hover, definition, completion; FULL
  text sync) over stdio; `sysmlpy-lsp` console script + `python -m
  sysmlpy.lsp`; VS Code extension scaffold in `editors/vscode/`;
  Neovim recipes in `docs/LSP.md` (v0.65.0).
- **Spreadsheet bridge** — `sysmlpy.spreadsheet`: CSV export of the
  tabular views (`--format csv`), XLSX workbook export (`sysmlpy xlsx`,
  optional openpyxl extra), and spreadsheet value import into
  evaluator bindings (`eval --set-file`, `import_values_csv()`)
  (v0.66.0).
- **Official SysML v2 notation fidelity** — edge encodings aligned to
  the OMG pilot's PlantUML generator (thick plain connection lines,
  heaviest binding lines, distinct redefinition arrow, send/accept
  action edges, variant/objective/metadata edges); connection
  endpoints now parse (was a parse stub); stv renders composite
  states as nested blocks; gv renders connector edges (v0.67.0).
- **Boxes-backed interconnection + action flow views** —
  `as_interconnection_view_boxes()` (parts as boxes with boundary
  ports, `connection` usages as port-to-port Z-routed edges) and
  `as_action_flow_view_boxes()` (actions as boxes, parameters as
  in/out ports, flows as port-to-port edges, nested actions as
  composite children, successions as dashed `..>` edges) against
  `diagramboxes` (renamed from `boxes`, its v0.4.0); braille + SVG
  render helpers for both (v0.68.0). Control nodes render in both:
  PlantUML afv uses hexagons (deployment syntax has no diamond), boxes
  afv uses true decision diamonds + start/done dots via diagramboxes
  0.5.0, whose sugiyama port routing is obstacle-aware (v0.68.0+).
  The PlantUML interconnection view follows official iv notation
  (enclosure nesting, typed labels, flows/connections as the only
  edges — flows port-to-port; v0.68.0+), and the package view follows
  official package notation: `package "Name" { members }` enclosure,
  leaf definition boxes, typed member labels (v0.68.0+).
  **State-machine simulation** (v0.69.0): `sysmlpy sim FILE` runs a
  `state def` machine Cameo-style — triggers fire transitions, guards
  evaluate against model attribute values (pint-aware) with
  `--set`/`set_value` what-if overrides, completion transitions run to
  completion, effects are logged, and an interactive TUI shows the live
  state with the transitions available from it (`--run "T1; T2"`
  scripts sessions).  Guards also appear in boxes-view edge labels
  (the shorthand-`when` extraction fix); transition `do` effects parse
  through to the simulator — references round-trip, send/assignment
  declarations surface as text (`send Alert to logger`, `x := 5`) —
  and composite regions simulate with qualified names: entering a
  composite lands in its initial substate, region transitions run
  inside it, and composite-level transitions apply from every
  substate.  For color-vision accessibility,
  `set_stereotype_palette("okabe-ito")` switches the `style="color"`
  views to the Okabe-Ito palette (`bw` remains the default).
  **Validator depth (Goal 9)** starts with state-machine
  well-formedness: `UNRESOLVED_TRANSITION_ENDPOINT` (error),
  `NO_INITIAL_STATE` and `UNREACHABLE_STATE` (warnings) run inside
  `analyze()` on the simulator's expanded machine descriptor.  Batch 2
  (v0.69.1) adds `UNRESOLVED_TRIGGER_PAYLOAD` (bare and guarded `accept`
  payloads resolve or error) and `REQUIREMENT_UNCOVERED` (requirement
  usages with no satisfy/verify traces; defs exempt).  Batch 3
  (v0.70.0) adds `UNRESOLVED_TRACE_TARGET` / `TRACE_TARGET_NOT_REQUIREMENT`
  on `satisfy` targets — dangling edges no longer materialize phantom
  requirements in coverage reports un-flagged.  Batch 4 (v0.71.0)
  adds `UNRESOLVED_VERIFY_TARGET` and `CONNECTOR_DIRECTION_MISMATCH`;
  batch 5 (v0.72.0) adds `UNRESOLVED_SATISFY_PART` and fixes nested
  satisfies silently reading as uncovered; batch 6 (v0.73.0) adds
  `UNRESOLVED_CONNECTOR_END` and `SATISFY_SUBJECT_TYPE_MISMATCH` and
  completes Goal 9 at 29 rule codes.  Goal 8 (semantic model diff)
  starts at v0.74.0: `sysmlpy.diff` element-level diff with text /
  Markdown / JSON rendering and a CI-friendly `sysmlpy diff` CLI.
  Goal 10 opens at v0.75.0: `*`/`/` unit-dimension derivation
  (`UNIT_DIMENSION_DERIVATION_MISMATCH`, 30 rule codes) and SLL
  error parity (`sll_only` stays in SLL prediction).  v0.76.0 adds
  connector-end type compatibility (`CONNECTOR_END_TYPE_MISMATCH`,
  31 rule codes) and lexer-based import extraction for dependency
  scanning (bare imports fixed, comment/string false positives
  gone).  v0.77.0 closes Goal 10 with CayleyStore hardening +
  query parity, verified against a live podman Cayley v0.7 server
  (delete/clear/get/put/len/query fixes, label-namespaced
  subjects, NetworkX-identical glob query results).
- **Relationship legends opt-in** — `include_legend=False` by
  default everywhere; the built-in legends restated standard
  notation and are noise. Monochrome `bw` remains the default style
  for color-vision accessibility (v0.68.0).
- **ANTLR4 parser** — default parser, using OMG grammar v2026.03.0
  - `load()`, `loads()`, `parse()`, `load_grammar()` (public API)
  - `load_antlr()`, `load_grammar_antlr()` (explicit ANTLR4 path)
  - Full ANTLR4 visitor (`antlr_visitor.py`, ~11K lines) converting parse tree to internal dict representation
  - Supports comments, documentation blocks, and annotating elements
  - Supports Case, AnalysisCase, VerificationCase, and TradeStudy definitions
  - State machine support: entry/do/exit actions, accept/send/perform/assign nodes, transitions with guards
  - Non-raising `parse(text)` variant: returns `(Model, [])` on success, `(None, [errors])` on syntax error

### Grammar Round-Trip Coverage (parse → dump)

**168 / 168 tests passing (100%)** as of v0.90.0.

The suite grew from 96 to 165 cases (full-model round-trips drawn from the
OMG spec corpus, including ActionTest / ControlNodeTest / DecisionTest
action-body successions; v0.87.0 added view filter/expose members, guarded
entry transitions, typed-nameless connections, and typed prefixed-usage
round-trips; v0.88.0 added usage-body imports, satisfy valueparts, and
accept-member name/typing/multiplicity round-trips; v0.88.1 added
nested-definition and typed-transition round-trips). Earlier corpus-level
fixes: implicit-package wrap vs trailing
line comments, MetadataFeature /
TextualRepresentation annotating elements, missing succession-member
classes, WHEN triggers, and malformed interface ends.

All categories pass, including the 14 control flow node tests (IfNode,
WhileLoopNode, ForLoopNode, ControlNode, SendNode, AcceptNode, TerminateNode).

| Category | Pass | Total |
|---|---|---|
| Packages | 3 | 3 |
| Part definitions | 1 | 1 |
| Generalization / Subsetting / Redefinition | 3 | 3 |
| Enumerations | 2 | 2 |
| Parts | 2 | 2 |
| Items | 1 | 1 |
| Connections | 1 | 1 |
| Ports | 2 | 2 |
| Interfaces | 2 | 2 |
| Binding connectors | 2 | 2 |
| Flow connections | 3 | 3 |
| Actions | 5 | 5 |
| States | 6 | 6 |
| Expressions | 4 | 4 |
| Calculations | 3 | 3 |
| Constraints | 7 | 7 |
| Requirements | 4 | 4 |
| Analysis | 3 | 3 |
| Control flow | 14 | 14 |
| Lifecycle metadata | 9 | 9 |
| Corpus-driven full models | +17 | +17 |
| **Total** | **96** | **96** | |

### Grammar Resilience (v0.27.0)

All 68+ `raise NotImplementedError` stubs in `grammar/classes.py` replaced with
graceful handling. The parser no longer crashes on any edge-case input.

**Stubs fully implemented** (`__init__`, `dump()`, `get_definition()`):
- `PortionKind` — stores `kind` field (snapshot/timeslice/individual)
- `PrefixMetadataMember` — stores `memberElement`, dumps as `@<name>`
- `LifeClassMembership` — stores `memberElement`, dumps as `lifeClass <name>`

**Missing classes added:**
- `DefinitionBody`, `DefinitionBodyItem`
- `FeatureSpecializationPart`, `SubclassificationPart`

**Catch-all unknown branches** → print warning instead of crashing (68 sites):
- `DefinitionElement`, `InterfaceBodyItem`, `OccurrenceUsageElement`,
  `NonOccurrenceUsageElement`, `PrimaryExpression`, `PackageBody`,
  `RelationshipBody`, `ConnectorPart`, `FeatureSpecialization`, and more.

**Expression chain classes** — gracefully handle `None` child / non-empty operands:
- `ConditionalExpression`, `NullCoalescingExpression`, `ImpliesExpression`,
  `OrExpression`, `XorExpression`, `ClassificationExpression`,
  `ExponentiationExpression`, `UnaryExpression`, `ExtentExpression`

### Semantic Analysis Engine (v0.17.0 → v0.20.0)

| Feature | Status | Details |
|---|---|---|
| Symbol table | ✅ Complete | Hierarchical scopes with parent chain lookup |
| Import resolution | ✅ Complete | Namespace (`::*`), membership, recursive (`::*::**`) |
| Import visibility | ✅ Complete | `private`/`public`/`protected` enforcement |
| Library symbol index | ✅ Complete | 88 `.kerml`/`.sysml` files, ~1,417 symbols |
| Inheritance resolution | ✅ Complete | Supertype chain traversal for subsetting/redefinition |
| OCL constraints | ✅ 8 checks | See table below |

#### Implemented OCL Well-Formness Checks

| Code | Rule | Description |
|------|------|-------------|
| `UNDEFINED_SYMBOL` | — | Reference to non-existent type or feature |
| `DUPLICATE_NAME` | Namespace.duplicate_names | Two members with same name in a scope |
| `CYCLIC_SPECIALIZATION` | Type.no_cyclic_specialization | Type specializing itself (directly or indirectly) |
| `INCOMPATIBLE_SUBSETTING` | Feature.subsetting_compatible | Subsetting ref to undefined feature |
| `INCOMPATIBLE_REDEFINITION` | Feature.redefinition_compatible | Redefinition ref to undefined feature, or redefining type does not conform to the redefined type |
| `INCOMPATIBLE_PART_DEFINITION` | Part.definition_compatible | Part typed by non-PartDefinition |
| `INCOMPATIBLE_PORT_DEFINITION` | Port.definition_compatible | Port typed by non-PortDefinition |
| `INCOMPATIBLE_FEATURE_CHAIN` | Feature.chaining_compatible | Chained features with incompatible types |
| `INVALID_MULTIPLICITY_BOUNDS` | Multiplicity.bounds_valid | Lower bound > upper bound |
| `UNRESOLVED_IMPORT` | — | Import target does not exist |

### PlantUML View Generation (v0.25.2 → v0.27.0)

| Function | SysML v2 View | Output | Notes |
|---|---|---|---|
| `as_general_view()` | General View (GV) | PlantUML | All element types, full filtering |
| `as_package_view()` | Package View | PlantUML | Package structure + import arrows |
| `as_action_flow_view()` | ActionFlowView (AFV) | PlantUML | Actions + flow connections |
| `as_interconnection_view()` | InterconnectionView (IV) | PlantUML | Parts, ports, connections |
| `as_state_transition_view()` | StateTransitionView (STV) | PlantUML | States + transitions |
| `as_tabular_view()` | Tabular View (GridView) | PlantUML / MD / HTML | Configurable columns |
| `as_data_value_tabular_view()` | Data Value Tabular View | PlantUML / MD / HTML | Attribute values + units |
| `as_relationship_matrix_view()` | Relationship Matrix View | PlantUML / MD / HTML | Cross-element relationship matrix |

All views support: `focus`, `elements`, `show_external`, `direction`, B&W/color toggle, `custom_style`, and legend.

### Nested Requirement Children (v0.36.1)

`Requirement.load_from_grammar` now populates `self.children` with nested `requirement` usages and `requirement def` definitions encountered in the body. Previously the body walk stubbed out `DefinitionBodyItem` with `pass`, so nested requirements were parsed by the grammar but dropped from the public object tree. Deep nesting recurses; `.parent` links are set on each child. Non-requirement nested elements are skipped for now. Grammar-object round-trip is unaffected.

### Boxes-backed State-Machine Visualizer (v0.36.0)

Optional renderer that produces a [`boxes`](https://github.com/mycr0ft/boxes) Diagram with native UML state shapes (rounded `«state»` boxes, filled-circle initial pseudostate, bullseye final state, orthogonal port-to-port routing). Alternative to `as_state_transition_view()` when you don't want a PlantUML/Java runtime.

| Function | Returns | Notes |
|---|---|---|
| `as_state_transition_view_boxes(model, focus=None)` | `boxes.Diagram` | Build an in-memory diagram you can introspect / extend |
| `render_state_transition_view(model, focus=None, routing=...)` | braille terminal string | Quick terminal preview |
| `render_state_transition_view_svg(model, focus=..., routing=..., scale=...)` | SVG string | Vector output for embedding in docs |

Handles `entry; then X;`, `do`/`exit` actions as state attributes, guarded transitions (`if guard`), shorthand `accept X then Y;`, the reserved `done` final-state target, dotted feature-chain targets (`S2.S3`), nested composite states, and `parallel` region composition. Lazy-loaded so `import sysmlpy` works without `boxes` installed. See [`docs/boxes_view.md`](boxes_view.md) for the full pseudostate landscape and worked examples.

### Storage Backends

| Backend | Dependencies | Persistence | Use Case |
|---------|-------------|-------------|----------|
| `InMemoryStore` | None | Volatile | Testing, small models |
| `NetworkXStore` | networkx | Volatile | Graph analysis, centrality, cycles |
| `KuzuStore` | kuzu | Disk (optional) | Embedded graph DB, Cypher queries |
| `CayleyStore` | requests | Server-managed | Remote graph DB, multi-tenant |

### Test Coverage

Counts from `pytest --collect-only` at v0.90.0 (1635 total).

| Test file | Tests | Status |
|---|---|---|
| `tests/grammar_test.py` | 165 | ✅ All pass (100%) |
| `tests/semantic_test.py` | 179 | ✅ All pass |
| `tests/plantuml_test.py` | 151 | ✅ All pass (incl. official-notation tests) |
| `tests/store_test.py` | 121 | Pass (optional deps skipped if not installed) |
| `tests/class_test.py` | 84 | ✅ All pass |
| `tests/traceability_test.py` | 46 | ✅ All pass |
| `tests/interchange_test.py` | 38 | ✅ All pass |
| `tests/evaluator_test.py` | 44 | ✅ All pass |
| `tests/lsp_test.py` | 37 | ✅ All pass (batch 4: 36 more in `tests/lsp_batch4_test.py`) |
| `tests/spreadsheet_test.py` | 37 | ✅ 35 pass, 2 skip (no openpyxl) |
| `tests/navigate_test.py` | 42 | ✅ All pass |
| `tests/cli_test.py` | 39 | ✅ All pass |
| `tests/repl_test.py` | 28 | ✅ Interactive REPL: session merge, %commands, loop, CLI |
| `tests/validator_test.py` | 84 | ✅ All pass |
| `tests/repr_test.py` | 34 | ✅ All pass |
| `tests/kuzu_store_test.py` | 32 | Pass (skipped if kuzu not installed) |
| `tests/import_test.py` | 31 | ✅ All pass |
| `tests/cayley_store_test.py` | 39 | Pass (skipped if cayley not installed) |
| `tests/boxes_view_test.py` | 54 | Pass (skipped if diagramboxes not installed) |
| `tests/project_test.py` | 21 | ✅ All pass |
| `tests/redefined_name_test.py` | 14 | ✅ All pass (100%) |
| `tests/dfa_cache_test.py` | 14 | ✅ All pass |
| `tests/resolve_test.py` | 12 | ✅ All pass |
| `tests/reference_parse_test.py` | 12 | ✅ All pass |
| `tests/constraint_text_test.py` | 12 | ✅ All pass |
| `tests/two_stage_parse_test.py` | 12 | ✅ All pass |
| `tests/main_test.py` | 7 | ✅ All pass |
| `tests/partial_test.py` | 7 | ✅ All pass |
| `tests/palette_test.py` | 6 | ✅ All pass |
| `tests/conformance_test.py` | 123 | ✅ All pass (100%) |
| **Total** | **1635** | **1510 fast + 123 conformance pass (2 skipped: optional deps)** |

### Documentation

- `README.md` — installation, usage examples, view rendering docs
- `AGENTS.md` — AI agent onboarding guide
- `docs/index.md` — project overview
- `docs/quickstart.md` — step-by-step usage guide
- `TUTORIAL.md` — comprehensive guide with class mapping tables
- `docs/PROJECT_SUMMARY.md` — work summary for future agents/team members
- `docs/plantuml-reference-analysis.md` — PlantUML generator assessment
- `docs/plantuml-examples/` — rendered diagram examples

---

## Completed Since v0.27.0

### Dead-Code Removal + Lint Hygiene (v0.90.1)

- **~120 dead lines deleted** — silently-shadowed duplicate methods
  (`Action._get_definition`, `_evaluate_glued`, two `_get_child`
  stubs), unused imports across 10 modules, the never-read
  `sll_errors` local, dead locals in `Action.dump`/`_descend`/
  `to_networkx_store`.
- Bare `except:` → `except Exception:` in the example scripts;
  stale `requirements.txt` rewritten in sync with `pyproject.toml`.
- No behavior change: fast suite 1510 passed / 2 skipped and
  conformance 123/123 before and after; functional smoke over every
  touched module.

### View Rendering Member Specializations (v0.90.0)

- `render eng : Engine;` / `render eng2 : Engine :>> eng;` /
  `render eng3[2];` inside a view body no longer drop typing,
  redefinition and multiplicity on dump (the last live
  `antlr_visitor.py` TODO); `_build_fsp_from_ctx()` builds the
  `FeatureSpecializationPart` dict with proper group ordering.

### Parallel Regions in the Simulator (v0.89.0)

- `state def C parallel { ... }` simulates: entering the composite
  activates all regions at their defaults, regions fire their own
  transitions independently (events dispatched per region in
  declaration order), run-to-completion applies per region, and
  transitions out of the composite exit all regions.  `sim.state` is
  a tuple of active leaves while regions are co-active.
- Nested parallel composites (a `parallel` region inside a `parallel`
  region) activate and cascade on exit.
- Fixed: composites whose children were all composites were demoted to
  plain leaves (preventing these shapes from expanding at all).

### Dead-Code Removal + Nested-Definition Fidelity (v0.88.1)

- **410 dead lines deleted** — `_visit_nested_usage` and 11 more
  zero-reference visitor helpers; the remaining `specialization: None`
  node-declaration slots verified unreachable (grammar rejects typed
  declarations there).
- **Nested definitions round-trip** — `part p { state def X; }` and 16
  sibling kinds were silently dropped even at the grammar-dump level;
  the nested dispatcher now covers all package-level kinds.
- **Nested usages in state bodies surface** — `state s1 { action a1 : A; }`
  now yields an Action child with name + typed_by_name; nested states
  keep their children.
- **Typed transitions** — `transition t1 : T first e1;` keeps `: T`
  (round-trips, typed_by_name on the Transition object).
- **Satisfy typing** — members carry typed_by_name; semantic finding:
  ors is the requirement reference, not the member name (anonymous by
  design).

### Control-Flow Member Fidelity + Usage-Body Imports (v0.88.0)

- **Usage-body imports** — `part p1 { private import Q::*; }` (and
  public/protected/recursive forms) round-trip; the visitor now
  dispatches `importRule` in every body and `DefinitionBodyItem`
  handles the Import relationship.
- **`satisfy` valueparts** — `satisfy s1 : R = 3;` keeps `= 3` (the
  emitter now uses the shared `_visit_value_part` helper; the
  expression sat one level below where it probed).
- **`accept` members** — `accept msg : M;` keeps name + typing
  (was `accept ;`); multiplicities render in re-parsable source
  order (`: M[1]`).
- **Metadata usages navigable** — `metadata m1 : MD;` / `@m1 : MD;`
  / `about` forms surface as Metadata children with name +
  typed_by_name (`find('m1')` works).
- **Nested rendering usages** — `part w { rendering r2 : E; }`
  creates a Rendering child with name + typed_by_name.

### Round-Trip Fidelity Close-Out + View Body Members (v0.87.0)

- **View `filter` / `expose` members** — the last known silent-drop
  TODOs in the visitor: `view v { filter @e1; expose e1; }` now
  parses into grammar classes and dumps back losslessly (was
  `view v ;`).  Grammar classes `ElementFilterMember` / `Expose` /
  `MembershipExpose` / `NamespaceExpose` implemented.
- **Guarded entry transitions** — `entry a1; if x > 0 then s2;`
  round-trips (the visitor handler probed nonexistent ctx attributes
  and the dict shape crashed the grammar class).
- **Typing round-trip on prefixed usages** — `view v : Engine`,
  `viewpoint`, `concern`, `allocation`, `rendering`, `connection`,
  `individual` usages keep their typing on dump (visitor emitters
  previously hardcoded `specialization: None`).
- **`typed_by_name` for all dispatch kinds** — viewpoint, concern,
  allocation, rendering, metadata, individual, constraint,
  calculation, connection, flow, satisfy, dependency now populate
  typing names (post-pass over `Package.load_from_grammar`
  children; extraction made idempotent).
- **`ConnectionUsage.dump()` canonicalization** — bare `connect a to
  b;` no longer renders `connection  connect\n…`; typed-nameless
  connections keep the `connection` keyword + typing.
- **`RootNamespace`** — KerML roots load members; root-level
  `ElementFilterMember` warns + skips (no `UnboundLocalError`).

### Storage Query Parity Across Backends (v0.86.0)

- NetworkXStore gains `siblings` / `hub_elements` /
  `shortest_path_between_named`; KuzuStore gains `all_paths` /
  in-out degree centrality / `descendants_depth_limited` /
  `neighborhood` / `impact_analysis` (client-side, mirroring Cayley)
  plus hub direction validation and deterministic tie-breaking.
- `TestBackendParity`: 14 analytics queries must return identical
  results on NetworkX, Kùzu and a live Cayley server — the three
  graph stores now expose the same query surface.  Goal 10 fully
  closed.

### Interchange & Evaluator: Conditional Expressions, Calc Parameters, JSON-LD Context (v0.85.0)

- **Conditional expressions**: ``if <cond> ? <then> else <else>``
  evaluate in attribute defaults, constraints, and calc bodies;
  boolean condition enforced, nested else-chains, embedded ternaries
  via fragment substitution, unit suffixes on branches; dump respaces
  glued ternary text so models round-trip.
- **Calc invocation**: positional ``in`` parameter binding with
  declared defaults, recursion supported (depth 32), constraints can
  call calcs with what-if bindings.
- **JSON-LD context**: :func:`build_jsonld_context` produces explicit
  term definitions (``<vocab>#<name>``); vocabulary IRI configurable
  (no normative OMG context file exists to bundle); import normalizes
  IRI-keyed properties.

### Performance: Persistent DFA Cache + Profiling Harness (v0.84.0)

- `sysmlpy.dfa_cache` — warmed parser/lexer ATN+DFA graphs pickled to
  `~/.cache/sysmlpy/`, reinstated on cold start (3.7x faster first
  parse on the benchmark model); `SYSSMLPY_DFA_CACHE` env +
  `set_dfa_cache()` control; cache failures never break parsing.
- `benchmarks/bench_parse.py` (cold/cached/warm timing) and
  `benchmarks/profile_parse.py` (cProfile harness; parse dominates
  ~80 %, no visitor hotspot).

### LSP: Incremental Sync, Position Tracking, Workspace Symbols, `.`-Completion (v0.83.0)

- Incremental text sync (ranged `didChange` edits; full-text changes
  still accepted); UTF-16 position math with clamping.
- Position-tracked semantic diagnostics via source-order pairing
  (duplicate names map to their own declaration).
- `workspace/symbol` over open documents + workspace root `*.sysml`
  scan (cached, capped).
- `.`-member completion resolved through type names, surviving
  transiently unparsable documents via the last good parse.

### Semantic Diff: Renames, Grammar Fields, State Machines, Trace Gate (v0.82.0)

- Rename detection: removed+added pairs with equal kind and structural
  signature match as `renamed` (unique candidate only; ambiguous stays
  removed+added); `ElementChange.old_name`/`old_qualified_name`.
- Grammar-level signature fields: `value`, `multiplicity`, `direction`,
  `abstract` (canonical-dump heuristics); requirement `traces` edges.
- `diff_state_machines()` — state-machine diff via the simulator's
  `MachineDescriptor`.
- `sysmlpy diff --threshold FRAC` change-rate CI gate;
  `ModelDiff.change_rate` / `elements_old` / `elements_new`.

### State-Machine Simulation: Assignment Effects & History (v0.81.0)

- `do x := <expr>` effects are evaluated (`evaluate_expression`) and
  applied via `StateSimulator.set_value`, so later guards see the new
  value; applied pairs surface on `StepRecord.assignments`.
- History pseudostates (`state h : HistoryUsage;`, `h : HistoryUsage;`,
  or bare `h;`/`history;` references) are recognized by
  `boxes_view._collect_state_machine` (new per-region `pseudostates`),
  excluded from the state list, and transitions targeting them resume
  the region's last active substate (default entry when unvisited).
  Deep history via `deep_history=True` / `sysmlpy sim --deep-history`.

### Action Control-Flow Node Classes (v0.28.0–v0.29.0)

All 14 control flow grammar classes are now ported to `grammar/classes.py`:

- `IfNode`, `WhileLoopNode`, `ForLoopNode`, `ControlNode`, `InitialNode`,
  `InitialNodeMember`, `SendNode`, `AcceptNode`, `TerminateNode`,
  `ActionTargetSuccession`, `ActionTargetSuccessionMember`,
  `GuardedSuccession`, `GuardedSuccessionMember`,
  `SourceSuccession`, `SourceSuccessionMember`

### Mutation API Stabilization (v0.30.2)

All private underscore-prefixed mutation methods given public aliases:
- `_set_child()` → `add_child()`; `_set_name()` → `set_name()`; `_set_typed_by()` → `set_typed_by()`
- `_set_specializes()` → `set_specializes()`; `_set_subsets()` → `set_subsets()`
- `_set_redefines()` → `set_redefines()`; `_get_child()` → `get_child()`
- Private names kept as backward-compatible aliases.

### Model Navigation Enhancements (v0.30.2–v0.31.0)

- `find_one()` — single-match find with `LookupError` on ambiguity
- `__iter__`, `__len__`, `__contains__` — container protocol on all model elements
- `__str__` — returns SysML text (delegates to `dump()`)
- `find()` uses `sysml_type=` keyword (legacy `type=` still works with deprecation)
- Typed property accessors (`model.parts`, `model.actions`, etc.)

### Semantic Analysis Enhancements (v0.30.2)

- `AnalysisResult` class with `.errors`, `.warnings`, `.raise_on_errors()`, `bool()`
- `analyze(model, strict=True)` raises immediately on errors
- `SysMLSyntaxError` exported from package root
- Non-raising `parse()` variant: `model, errors = parse(text)`

### Jupyter Integration (v0.30.2)

- `_repr_html_()` on all model elements — collapsible HTML tree in notebooks

### Grammar Round-Trip (v0.31.0)

- All 97 grammar tests pass (100%) — control flow, successions, lifecycle metadata complete. New tests/redefined_name_test.py (8 tests) for re-declaration name resolution and `References` (`:>`, `references`) handling.
- No deferred tests remaining

---

## Known Issues

| Location | Description |
|---|---|
| `antlr_visitor.py` | ~~Top-level attribute multiplicity not captured~~ **Resolved** — bounds since v0.40.0, `ordered`/`nonunique` flags since v0.59.0 (note: `nonunique ordered` canonicalizes to `ordered nonunique` on dump; grammatically identical). |
| `definition.py` (`RootNamespace`) | ~~`load_package_body()` raises `NotImplementedError` for `AliasMember` and `Import` nodes~~ **Resolved in v0.58.0** — node types were already dispatched; the real gap (imports/aliases moved to the end of the package body on public-API dump) is fixed. KerML `NamespaceBodyElement` roots load their members since v0.87.0. |
| `usage.py` | ~~Type relationships (`: TypeName`) not preserved in `load_from_grammar()`~~ **Fixed in v0.57.0** — `_extract_specialization_info()` hoisted to base `Usage`; `typed_by_name` now populates on all usage kinds, including the prefixed kinds (`view`, `viewpoint`, `concern`, `allocation`, `rendering`, `constraint`, `connection`) whose dispatch branches skipped it — wired via a post-pass in v0.87.0. `typedby` object resolution ships as `Model.resolve_types()` (v0.79.0, opt-in pass: indexes definitions by simple name and `::`-qualified path, links `usage.typedby`, returns the number of usages resolved; library typings stay name-only until the library model is loaded). |
| `semantic.py` | `*`/`/` dimension derivation (`mass * speed → ForceValue` inference) not yet implemented (future); `+`/`-` dimension equality and operand-category checks are complete (v0.55.0). |
| `antlr_parser.py` | SLL error *wording* may differ from LL wording (`missing '}' at '<EOF>'` vs `extraneous input '<EOF>' ...`); source position always matches (v0.56.0). |

---

## Remaining Work

### High Priority

| Feature | Description |
|---|---|
| ~Typed-by preservation~ | **Done in v0.57.0, extended in v0.87.0** — `_typed_by_name` / `typed_by_name` preserved for all usage kinds loaded from grammar. v0.57.0 covered `Part`, `Attribute`, `Item`, `Port`, `Action`, `Interface`, `UseCase`, `Requirement`, `State`, behavior children; v0.87.0 wired the prefixed kinds (`view`, `viewpoint`, `concern`, `allocation`, `rendering`, `constraint`, `connection`, `individual`, `metadata`, `satisfy`) whose dispatch branches assigned grammar manually, and made the *visitor* emit `specialization` for view/viewpoint/concern/allocation/rendering/connection/individual so `view v : Engine` round-trips its typing. Resolving `typedby` to the definition *object* is available as the opt-in `Model.resolve_types()` pass (v0.79.0). |
| ~Fix top-level attribute multiplicity~ | **Verified fixed (v0.40.0) + flags bug fixed in v0.59.0** — bounds (`[N]`, `[N..M]`, `[*]`) already survived since v0.40.0 (docs were stale); the real remaining bug was `ordered`/`nonunique` hardcoded `False` in the visitor extractors plus a `MultiplicityPart.dump()` XOR-guard that dropped `ordered`. All fixed. |
| ~AliasMember / Import handling~ | **Done in v0.58.0** — nodes were already parsed and held on `Package.imports` (definition.py); the gap was `_ensure_body()` reordering imports/aliases to the end of the body on dump. Source-order interleaving now preserved in both Model and Package rebuild paths. |

### Medium Priority

| Feature | Description |
|---|---|
| ~Feature chain type resolution~ | **Done in v0.60.0** — `ReferenceCollector` tags reference kind (`typing`/`subsetting`/`redefinition`/`subclassification`); chain check applies only to genuine feature chains (fixes false `INCOMPATIBLE_FEATURE_CHAIN` on every qualified type name like `ScalarValues::Real`). Dotted expression chains (`wheels.hub.mass`) resolve through the declared *type* of each feature, following `:>` inheritance; members of an enclosing usage's declared type (`part myCar : Car { attribute x :> engine::power; }`) resolve for `::`, `.`, and single-member references (`_resolve_through_context`); inherited chain features advance to their declared type in the compatibility check. 17 tests. |
| ~Connection multiplicity ends~ | **Verified fixed (v0.87.0)** — `connect c1[0..1] to c2[1];` parses and the multiplicity ends survive the round-trip (round-trip test `test_bare_connect_dump_canonical`). |
| ~Nested `:>>` redefines in return~ | **Verified working (v0.87.0)** — `return attribute X : Type { :>> feature = expr; }` parses and round-trips. |
| ~Connector end compatibility~ | **Done in v0.76.0** — full type-assignability check in `_check_connector_ends_compatible()` flags `CONNECTOR_END_TYPE_MISMATCH` (warning). |

### Low Priority

| Feature | Description |
|---|---|
| Grammar auto-update pipeline | Automated refresh from the OMG KEBNF spec when new releases drop |
| Full OCL constraint library | Machine-readable OCL constraints extendable without code changes |
| Parse library files (not regex) | Replace `LibrarySymbolIndex._extract_from_file()` with actual parsing |

---

## Conformance Test Suite

Source: **SysML-v2-Pilot-Implementation-2026-03** (`org.omg.sysml.xpect.tests`)
Library: **88 files** bundled at `src/sysmlpy/library/` (kernel/ systems/ domain/)
Test files: **123 `.sysml` files** under `tests/sysmlv2/`, each with a `.error` sidecar

Run with: `poetry run pytest -m conformance`

### Current results (2026-05-27)

**123 / 123 passing (100%)**

| Category | Files | Pass | Fail | Pass % |
|---|---|---|---|---|
| `simpletests/` | 37 | 37 | 0 | 100% |
| `validation/valid/` | 34 | 34 | 0 | 100% |
| `validation/invalid/` | 47 | 47 | 0 | 100% |
| `expression/` | 4 | 4 | 0 | 100% |
| `linking/` | 1 | 1 | 0 | 100% |
| **Total** | **123** | **123** | **0** | **100%** |

---

## Summary Counts

| Category | Count |
|---|---|
| Public API classes (complete) | 28 |
| Grammar classes with `get_definition()` | **358 of 358 (100%, reflection-audited)** |
| Grammar classes with graceful fallback | All 358 (no more NotImplementedError crashes) |
| Unit + grammar + integration tests | 809 passing |
| Grammar round-trip tests passing | **143 / 143 (100%)** |
| Helper-property tests | 8 / 8 |
| Grammar-side References dispatch | ✅ | | |
| PlantUML rendering tests | **108 passing** |
| Conformance tests (2026-03 XPect suite) | **123 / 123 (100%)** |
| Semantic analysis tests | **153 passing** |
| Storage backend tests | **97 passing** (optional deps skipped if missing) |
| Bundled standard library files | 88 (kernel `.kerml` + systems `.sysml` + domain `.sysml`) |
| Library symbols indexed | ~1,604 (incl. library `function` declarations, v0.54.0) |
| PlantUML view functions | 10 (GV, PV, AFV, IV, STV, SV, CV, Tabular, DataValue, RelMatrix) |
