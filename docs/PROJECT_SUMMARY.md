# sysmlpy — Project Work Summary

> **For:** Future agents and team members
> **Last Updated:** December 31, 2026
> **Current Version:** v0.124.0
> **Repository:** https://github.com/mycr0ft/sysmlpy
> **Roadmap:** the 10-goal Adoption Roadmap (docs/archive/DEVELOPMENT_PLAN.md,
> now archived) is **complete** as of v0.77.0 — see CHANGELOG.md

---

## Project Overview

**sysmlpy** is a pure Python library for parsing, manipulating, and validating SysML v2.0 models. It uses an ANTLR4 parser (based on the [OMG SysML v2 grammar](https://github.com/daltskin/sysml-v2-grammar)) and provides both a programmatic API for building models and a semantic analysis engine for validating them.

### Architecture

```
sysmlpy/
├── src/sysmlpy/
│   ├── __init__.py          # Public API: loads(), load(), analyze(), load_files(), load_project()
│   ├── antlr_parser.py      # ANTLR4 lexer/parser — two-stage SLL→LL (v0.56.0)
│   ├── antlr_visitor.py     # ~12.3K lines: parse tree → internal dict
│   ├── grammar/
│   │   ├── classes.py       # ~9.7K lines: grammar class hierarchy (no NotImplementedError)
│   │   └── antlr4/          # Generated ANTLR parser/lexer
│   ├── definition.py        # Model, Package, RootNamespace classes
│   ├── usage.py             # Part, Item, Attribute, Port, Action, etc.
│   ├── semantic.py          # Semantic analysis engine (~2.7K lines)
│   ├── project.py           # Multi-file project loading (load_files, load_project)
│   ├── store.py             # Storage backends + query extensions (paths/impact/Cypher)
│   ├── plantuml.py          # PlantUML diagram generation
│   ├── boxes_view.py        # Optional boxes-backed state-machine visualizer (v0.36.0)
│   ├── formatting.py        # classtree() for round-trip serialization
│   ├── navigate.py          # Searchable mixin for model traversal
│   └── library/             # Bundled SysML v2 standard library (88 files)
│       ├── kernel/          # KerML core (ScalarValues, Base, Collections, etc.)
│       ├── systems/         # SysML base (SysML.sysml)
│       └── domain/          # ISQ, SI units, base quantities
├── tests/
│   ├── grammar_test.py      # 143 round-trip tests (143 pass, 0 deferred)
│   ├── class_test.py        # 61 programmatic API tests
│   ├── main_test.py         # 7 integration tests
│   ├── plantuml_test.py     # 122 PlantUML view rendering tests
│   ├── boxes_view_test.py   # 19 boxes-backed state-machine visualizer tests (v0.36.0)
│   ├── semantic_test.py     # 153 semantic analysis tests
│   ├── project_test.py      # 17 multi-file loading tests
│   ├── navigate_test.py     # 42 model navigation tests
│   ├── import_test.py       # 21 import resolution tests
│   ├── validator_test.py    # 34 validator tests
│   ├── store_test.py        # 82 storage backend tests
│   ├── conformance_test.py  # 123 OMG XPect conformance tests
│   └── sysmlv2/             # Conformance test fixtures
└── docs/                    # Documentation
```

### Data Flow

```
SysML text → ANTLR4 Lexer/Parser → Parse Tree
    → antlr_visitor.py (parse_to_dict) → Internal dict
    → grammar/classes.py (grammar objects) → Model tree
    → usage.py / definition.py (public classes) → User-facing API
```

---

## What's Been Accomplished

### Parsing (100% Conformance)

- **ANTLR4 parser** with full SysML v2 grammar support
- **123/123 OMG XPect conformance tests pass** (100%)
- Visitor converts parse trees to internal dict representation (~12.3K lines)
- Supports all SysML v2 element types: packages, parts, items, ports, actions, states, requirements, interfaces, flows, connections, calculations, constraints, enumerations, cases, views, viewpoints, etc.

### Grammar Round-Trip

- **168/168 grammar round-trip tests pass** (100%)
- Every grammar class has `dump()` and `get_definition()` for serialization —
  v0.53.1 added `get_definition()` to the final 36 missing classes and
  verified 358/358 via reflection audit
- All 68+ `raise NotImplementedError` stubs replaced with graceful handling (v0.27.0)
- Missing classes added: `DefinitionBody`, `DefinitionBodyItem`, `FeatureSpecializationPart`, `SubclassificationPart`
- `classtree()` converts Model tree back to text
- v0.96.2: grammar upgraded to daltskin v2026.08.1 (OMG 2026-08 KEBNF,
  #11 expression cascade, #16 required import visibility); withdrawn
  non-normative forms removed; all normative gates green
- v0.96.1: `doc /* ... */` comments on packages and all usage/definition
  kinds (`.doc` attribute) and interface ends (`end p;`,
  `end p ::> part.port;` → `Interface.ends` / `Interface.iface_connections`)
  survive the round-trip; interface usages no longer dump a spurious
  `connect` keyword

### Semantic Analysis (v0.17.0 → v0.54.0)

The semantic analysis engine (`semantic.py`) provides comprehensive validation:

| Category | Status | Details |
|----------|--------|---------|
| **Symbol Resolution** | ✅ Complete | Hierarchical symbol table with parent chain lookup |
| **Import Resolution** | ✅ Complete | Namespace (`::*`), membership, recursive (`::*::**`) |
| **Import Visibility** | ✅ Complete | `private`/`public`/`protected` enforcement |
| **Library Symbol Index** | ✅ Complete | Scans 88 `.kerml`/`.sysml` files (~1,604 symbols, incl. `function` decls) |
| **Inheritance Resolution** | ✅ Complete | Supertype chain traversal for subsetting/redefinition |
| **Expression Name Resolution** | ✅ Complete (v0.54.0) | Identifiers in constraint/calc/default/guard bodies resolve against the symbol table; segment-by-segment feature-chain resolution |
| **Expression Type Checking** | ✅ Complete (v0.55.0) | Operand-category rules (`OPERAND_TYPE_MISMATCH`) + `+`/`-` unit-dimension safety via pint (`UNIT_DIMENSION_MISMATCH`); `const_fold()` static reduction |
| **OCL Constraints** | ✅ 8 of 8 | See table below |

### Multi-File Projects (v0.21.0)

Three new API functions enable cross-file import resolution:

| Function | Description |
|----------|-------------|
| `load_files(files, library=None)` | Load multiple files; merge packages with same name |
| `load_project(root, entry=None)` | Load all `.sysml`/`.kerml` files in a directory |
| `load_with_dependencies(entry, search_paths)` | Load entry file and recursively resolve imports |

- Package merging: files defining the same package namespace are combined
- Import resolution: cross-file type references resolve correctly
- Standard library validation: `ScalarValues`, `ISQ`, etc. recognized as valid
- 12 new tests in `tests/project_test.py`

### Command Line Interface (v0.61.0 — Adoption Roadmap Goal 1)

The `sysmlpy` console script exposes subcommands with CI-friendly exit
codes (0 = success/clean, 1 = findings at threshold / operational error,
2 = parse or load failure):

| Command | Purpose |
|---------|---------|
| `sysmlpy analyze FILE [FILE...]` | Semantic analysis; text or `--format json` output; `--fail-on {error,warning,never}` |
| `sysmlpy view FILE --view NAME` | Render any of the 11 views (`gv`, `pv`, `afv`, `iv`, `stv`, `sv`, `cv`, `tabular`, `datavalue`, `matrix`, `browser`) to stdout or `-o FILE`; `--focus`, `--element`, `--style`, `--direction`, `--format` |
| `sysmlpy parse FILE` | Parse and print repr / `--dump` / `--json` |
| `sysmlpy format FILE...` | Canonicalize in place (`-i`) or verify (`--check`); alias `fmt` |
| `sysmlpy trace FILE [FILE...]` | Requirement traceability & verification coverage report; `--format text\|markdown\|json`, `--fail-on uncovered`, `-o FILE` |
| `sysmlpy export FILE [FILE...]` | SysML → JSON interchange (JSON-LD-style `@graph` of `@id`/`@type` elements); `--compact`, `-o FILE` |
| `sysmlpy import FILE.json` | JSON interchange → SysML v2 text; `-o FILE` |
| `sysmlpy eval FILE [FILE...]` | Evaluate expressions / attribute values / constraints; `--expr X --set n=v --element Q --constraints`; exit 1 on failed constraint |
| `sysmlpy sim FILE` | Simulate a `state def` machine: triggers, real guard evaluation (`--set` overrides), run-to-completion, interactive TUI or `--run "T1; T2"`; needs the `sim` extra |

The legacy flat form (`sysmlpy FILE --dump`) is preserved with its
original exit codes. Example CI usage:

```bash
sysmlpy analyze model/*.sysml --format json --fail-on error
sysmlpy trace model/*.sysml --fail-on uncovered --format markdown -o coverage.md
```

### Boxes-Backed Views (v0.68.0 — Goal 6 phase 2)

Java-free rendering through the sibling `diagramboxes` package
(renamed from `boxes` — PyPI name collision; its v0.4.0 adds nested
composite nodes):
- `as_interconnection_view_boxes()` — parts as boxes with boundary
  ports, `connection` usages as port-to-port Z-routed edges,
  `focus=` filtering; braille + SVG helpers.
- `as_action_flow_view_boxes()` — actions as boxes («action» +
  typed name), declared parameters as in/left out/right ports, flow
  connections as port-to-port edges, inline nested actions as
  composite children, action defs with structure as «action def»
  composites, successions as dashed `..>` edges.
- Relationship legends are opt-in (`include_legend=False` default)
  — built-in legends restated standard notation. Monochrome `bw`
  remains the default style for color-vision accessibility.

### Official SysML v2 Notation Fidelity (v0.67.0 — Goal 6 phase 1)

Edge encodings follow the OMG pilot's PlantUML generator: connections
are thick plain lines (`-[thickness=3]-`, arrow only with metadata),
bindings are the heaviest lines (`-[thickness=5]-`, «bind»/`=`),
redefinition is distinct from specialization (`--||>` vs `--|>`),
send/accept actions use `..>>`/`<<..`. Connection endpoints now parse
(`connection clutch connect engine to drivetrain` survives into the
object tree); `as_general_view(..., auto_include_connections=True)`
emits connection edges; `as_state_transition_view` nests composite
states as PlantUML state blocks. Research corpus + edge table:
`~/research/notation_corpus/NOTATION_RESEARCH.md`.

### Spreadsheet Bridge (v0.66.0 — Adoption Roadmap Goal 7)

```bash
sysmlpy view model.sysml --view tabular --format csv        # CSV export
sysmlpy xlsx model.sysml -o model.xlsx                      # Excel workbook (needs 'sysmlpy[xlsx]')
sysmlpy eval model.sysml --constraints --set-file values.csv  # what-if from a sheet
```

```python
from sysmlpy import loads, check_constraints, import_values_csv
model = loads(sysml_text)
bindings = import_values_csv("values.csv")   # Name,Value[,Unit] rows
report = check_constraints(model, bindings=bindings)  # sheet-driven gate
```

Import headers: `Name,Value[,Unit]` or `Element,Attribute,Value[,Unit]`;
values parse as bool/int/float/pint-unit/string.

### Language Server Protocol (v0.65.0 — Adoption Roadmap Goal 5)

Editor integration: diagnostics, outline, hover, go-to-definition and
completion for SysML v2 files in VS Code / Neovim / any LSP client.

```bash
sysmlpy-lsp --version              # console script installed with sysmlpy
python -m sysmlpy.lsp --log /tmp/lsp.log   # protocol trace
poetry run pytest tests/lsp_test.py -q     # 37 protocol/feature tests
```

- VS Code: ready-to-package extension at
  `editors/vscode/sysmlpy-lsp/` (see its README for npm/vsce steps).
- Neovim 0.11+: `vim.lsp.config("sysmlpy", { cmd = { "sysmlpy-lsp" },
  filetypes = { "sysml" } })` + `vim.lsp.enable("sysmlpy")`.
- Details & capability table: [`docs/LSP.md`](LSP.md).

### Expression Evaluation (v0.64.0 — Adoption Roadmap Goal 4)

Attribute values (pint `Quantity`-aware) bind into expression
evaluation — the bridge from "is this well-formed" to trade studies:

```bash
sysmlpy eval model.sysml                                     # dump all attribute values
sysmlpy eval model.sysml --expr "mass * speed" --element P::Vehicle
sysmlpy eval model.sysml --expr "mass * speed" --element P::Vehicle --set speed=80
sysmlpy eval model.sysml --constraints                       # PASS/FAIL report; exit 1 on failure
```

```python
from sysmlpy import loads, evaluate_expression, check_constraints
model = loads("package P { part def V { attribute m : Real := 1200; "
              "constraint c { m > 1000 } } }")
evaluate_expression("m / 4", model=model, bindings={"m": 1200})  # 300.0
report = check_constraints(model)
print(report.to_text())   # [PASS] P::V::c: m > 1000
```

Supported: literals, `[unit]` values, `+ - * / % **`, comparisons,
`and or not`, functions (`sqrt abs min max floor ceil round pow`),
feature chains (`wheels.mass`). Values are lazily evaluated with
cycle detection; unknown names raise `UnknownNameError`.

#### Evaluator input path (v0.114.0 — issue #250)

The evaluator consumes the *raw parser dictionary*, which is complete and
faithful, but it no longer obtains that dictionary by serializing the
model and re-running ANTLR. Since v0.114.0 it rebuilds the dictionary from
the parse tree the model already holds
(`model.grammar.get_definition()`); `dump()` + re-parse survives as the
fallback.

- Measured 9.1x / 17.1x / 15.0x faster at 3.4 KB / 20.5 KB / 61.6 KB
  synthetic models (worst of four runs; the legacy leg's 2.2 s varies
  5-10%), verdicts identical (`poetry run python
  scripts/bench_constraints.py --gate`).
- A `dump()` the grammar cannot re-parse (a state body that loses
  `accept X then y`) used to raise `SysMLSyntaxError` from
  `check_constraints()` even though the source parsed; reading the tree
  removes that failure mode.
- `check_constraints()`, `collect_values()` and `evaluate_expression()`
  accept a `Model`, its grammar tree, a `Package`, or a raw parser dict.
- A `Package` keeps its members under `body`, so the tree adapter
  normalizes that nesting; a `Model` exposes them at the top level.
- Namespaces merged in by `library=` live only on the model's child list,
  not in the root grammar, so the adapter appends their own trees; a
  declared short name registers under its bare spelling (`<klen>` ⇒
  `klen`), keeping model-defined unit conversions on the same footing as
  the re-parsed dict.
- Programmatic models, and models whose public tree gained constraints
  after parsing, take the `dump()` + re-parse path — the count guard makes
  a stale-tree verdict impossible.

#### Calculation argument type checking (v0.118.0 — issue #309)

`analyze()` matches every positional argument of a calculation
invocation against the corresponding `in` parameter's declared type
(step 4e, `_check_calc_argument_types()`):

```python
from sysmlpy import loads, analyze
model = loads("""
package P {
    part def Device;
    part def Lamp;
    calc def CountDevices { in devices : Device[*];
        return n : ScalarValues::Natural = SequenceFunctions::size(devices); }
    part lm : Lamp;
    analysis sample { subject device : Device;
        quantityHere = CountDevices(lm); }
}""")
[issue.code for issue in analyze(model)]   # -> ['CALC_INCOMPATIBLE_ARGUMENT', ...]
```

- The message names the argument, its type, the parameter and the
  calc: `Argument 'lm' of type 'Lamp' is incompatible with parameter
  'devices' of calc 'CountDevices' (expected 'Device').`
- A collection literal is checked element by element, so
  `CountDevices((device, lm))` reports the offending element only.
- Compatibility follows specialization in both directions (a
  `Lamp :> Device` argument satisfies `in devices : Device`, and a
  parameter declared with a supertype accepts a subtype), and the check
  stays silent when either side's type is undeterminable — an untyped
  argument, a library typing it cannot see, or a parameter with no
  declared type — so it cannot manufacture a false positive.

The same release fixes three reference-resolution defects found by the
same reporter: a collection-typed link in a feature chain no longer
raises a single-occurrence diagnostic while resolving a calculation
local (#306), collected initializers are materialized in their owning
instance's scope instead of the caller's (#307), and imported members
are consulted before the model-wide ambiguity fallbacks (#308).

#### Composite features bound to a value (v0.119.2 — issue #312)

`subparts`/`subitems` were built from a composite feature's declared
multiplicity alone, so `part m : Module[0..*] = (P::lib1, P::lib2)` composed
nothing: the collection reported `0` where the model names two parts. The
bound occurrences now decide the count. A collection binding contributes one
occurrence per bound element (`= (lib1, lib2, lib3)` → three) whatever the
declared bound says; a binding that names a single occurrence contributes that
occurrence (`= spare` → one, the same occurrence under `[0..1]` and `[0..*]`,
applying the structure-in-value-position rule #294 set for collection
literals); a binding inherited from a supertype and one that reaches into
another composite's collection (`= tray.t`) are counted too; and a part reached
through a binding is still one part, so `part m[0..*] = (a, b)` beside
`part a`/`part b` reports two, not four. Features with no binding keep the
#311 rule, the declared lower bound, and a binding that is not a composite
value (`= 3 + 4`, a scalar, a cycle) falls back to that count rather than
raising. A locally declared feature still shadows the inherited one.

#### Sequence lambda type tests and empty subparts (v0.119.1 — issues
#310, #311)

`istype`/`hastype` resolved the operand of a type test through the enclosing
scopes, so `rack.subparts->select { in x : Sensor; x istype Probe }` was
unevaluable when nothing was named `x` and silently wrong when a `part x`
existed elsewhere in the model: that part answered instead of the lambda's
element. A bound name now shadows the scope and answers from the element the
lambda iterates over (`_type_name_of` → `_binding_type`), so the reproducer
counts one subpart, an outer `part x` changes nothing, and a name the lambda
does not bind still reports its unknown-name diagnostic. `select`, `reject`
and `collect` share the binding.

`subparts`/`subitems` counted each composite sub-usage as at least one
occurrence, honouring a lower bound only above one, so `Module[*]`,
`Module[0..3]` and `Module[0]` all contributed one instance and
`part modules : Module[*] default null` reported a size of 1. The lower bound
is now the count: an empty-capable collection contributes nothing while a
required subpart still contributes one and `Module[3]` still contributes
three.

#### Occurrences over time (v0.119.0 — issues #295, #287)

`Clocks::TimeOf`, `Clocks::DurationOf` and `OccurrenceFunctions::isDuring`
need data the source text does not carry: when each occurrence actually
started and ended. v0.119.0 supplies it as an explicit,
inspectable argument instead of a hidden global:

```python
import sysmlpy as sp
from sysmlpy import Timeline, check_constraints

model = sp.loads("""
package Mission {
    part def Vehicle;
    part rover : Vehicle;
    part scan : Vehicle;
    constraint roverRunning { isDuring(Mission::scan, Mission::rover) }
    constraint scanLong { DurationOf(Mission::scan) > 30.0 }
}""")

timeline = Timeline()
timeline.set_occurrence('Mission::rover', 50.0, 500.0)
timeline.set_occurrence('Mission::scan', 100.0, 160.0)
{r.qualified_name: r.value for r in check_constraints(model, timeline=timeline).results}
# {'Mission::roverRunning': True, 'Mission::scanLong': True}
```

- `sysmlpy.temporal` (new, exported from `sysmlpy`) holds `Clock`,
  `Instant`, `Extent` and `Timeline`. An `Instant` carries its clock, so
  a cross-clock subtraction without a registered conversion raises
  `MissingTemporalContext` rather than returning a number in the wrong
  unit; `Timeline.save()` / `Timeline.load()` persist a recorded run.
- `check_constraints()`, `evaluate_expression()` and `collect_values()`
  accept `timeline=`; the evaluator dispatches the temporal kernel
  functions after model-declared calcs, so a user `calc def TimeOf` still
  wins. Both spellings work (`Time::` specializes `Clocks::`), and so do
  bare names — which the reference implementations reject without an
  import.
- `DurationOf`'s declared `clock` input (`Clocks.kerml:109`,
  `Time.sysml:53`) is now honoured: both endpoints are converted, so a
  millisecond start never subtracts from a second end. The clock argument
  resolves by its trailing name, so `DurationOf(scan, Mission::seconds)`
  binds a clock registered as `seconds`.
- Every undecidable case is `ConstraintResult.MISSING_INPUT` with the
  reason in `.error` and `value is None`: no timeline, an unrecorded
  occurrence, an ambiguous name, a still-running occurrence, mixed clocks
  with no conversion, an unknown clock argument. A `False` verdict always
  means the extents really are disjoint.
- One-argument `isDuring(container)` — the declared form — resolves its
  subject to the innermost enclosing scope with a recorded extent, so a
  constraint written inside `part scan { … }` is about that scan.
- Documented deviation: two-argument `isDuring(subject, container)` is a
  convenience kept for #295, not conformance. Measured with
  `scripts/crosscheck.py` against both other implementations: the pilot
  reference (`sysml2.intercax.com`) says *Must correspond to one input
  parameter of the invoked type*, OpenSysML 0.12.1 says *isDuring takes 1
  argument(s), found 2*. Neither diagnoses the dimensionless comparison
  `DurationOf(scan) > 1.0` the way OpenSysML's dimension system does;
  `sysmlpy` has no dimension system, so durations are base-unit floats.
  Three pages record all of this: `docs/temporal.md` (the reference and
  conformance tables), `docs/temporal-tutorial.md` (a ten-step walkthrough
  from an empty model to a saved, replayed timeline), and
  `docs/temporal-howto.md` (ten task recipes). `scripts/check_temporal_docs.py`
  executes every fenced Python block on all three pages and asserts each
  `# expect:` line against that block's output (39 blocks).

### JSON Interchange (v0.63.0 — Adoption Roadmap Goal 3)

Models exchange as JSON-LD-style partition documents in the style of the
SysML v2 spec's JSON interchange: a flat `@graph` of elements, each with
a deterministic `@id` (uuid5 from tree position) and `@type` (the
abstract-syntax metaclass name), scalar properties inline, structural
properties as `{"@id": ...}` references:

```bash
sysmlpy export model.sysml -o model.json      # SysML text → interchange JSON
sysmlpy import model.json -o roundtrip.sysml  # interchange JSON → SysML text
```

```python
from sysmlpy import loads, to_interchange, from_interchange
model = loads("package P { part def V; }")
doc = to_interchange(model)          # dict; json.dumps for wire format
same = from_interchange(doc)         # live Model, losslessly rebuilt
assert same.dump() == model.dump()
```

Export is lossless: the rebuilt model's `dump()` text, grammar-object
tree, and traceability report are identical to the original, and
re-exporting a rebuilt model reproduces byte-identical JSON.

#### Element identity: parse uuid4 vs interchange uuid5

Element identity behaves differently per layer — knowing which is which
matters whenever something downstream must reference an element across
parses or tools:

| Layer | Identifier | Stable across parses? |
|---|---|---|
| Parse (`loads()`) | Model root and *anonymous* elements get a fresh **uuid4** as their `name`; named elements carry no generated identifier | ❌ new uuid4 every parse |
| Interchange (`to_interchange`) | every element gets `@id`: deterministic **uuid5** from tree position under a fixed namespace | ✅ byte-identical JSON on every export |
| Round trip (`from_interchange`) | rebuild via the `@graph`; re-export reproduces the identical `@graph` | ✅ identity preserved |

Notes for downstream tooling:

- No parsed element has a `.uuid` attribute — the only uuid4 names are
  the Model root and anonymous declarations (`part : Engine;`).
  Normalize both in round-trip comparisons.
- The interchange `@id` is **position-derived**, not content-derived:
  the same element inside a different parent (or reordered package)
  hashes differently.  For a given source text the ids are stable, which
  is what diff-friendly interchange needs; for cross-document matching,
  match on declared names / resolved qualified names.
  **`stable_ids=True` / `doc_ids=True`** (v0.96.3/v0.96.4) switch the
  exporter to
  content-addressed / explicit ids respectively; see
  [Stable Element Identities](stable-identities.md) for the guarantees
  and limitations.
- Full walkthrough: `examples/element_identity.py` — parses twice,
  shows the fresh uuid4 vs the stable `@id`s, and proves the round trip
  preserves identity.  **`reconcile_ids`** (registry sidecar, new):
  re-exports adopt ids from the previous export file — name-matched
  elements keep ids even when ancestor renames re-mint derived ids
  (L3 identity).  `to_interchange(reconcile_with="model.json")`,
  `reconcile_ids(doc, registry)`, CLI `sysmlpy export
  --reconcile-with model.json -o model.json` (idempotent fixed point).
  See [Stable Element Identities](stable-identities.md).

### Requirement Traceability (v0.62.0 — Adoption Roadmap Goal 2)

The satisfy / verify / verification relationships parse, round-trip, and
feed a traceability reporting module:

- `extract_traceability(model)` → `TraceabilityReport` with per-
  requirement traces (qualified name, doc text, subject, `satisfied_by`,
  `verified_by`, status `covered` / `partial` / `uncovered`) and coverage
  queries (`coverage()`, `uncovered()`, `unsatisfied()`, `unverified()`).
- Output as text, Markdown, JSON (`to_text()` / `to_markdown()` /
  `to_json()`) or a matrix view (`as_traceability_matrix_view`, formats:
  markdown / html / plantuml).
- Requirement constructs: `subject : T;` / `subject v : T;` extraction,
  `verify` members (reference and inline-declaration forms),
  `verification def` definitions and package-level `verification`
  usages — all with stable round-trip.

### PlantUML View Renderings (v0.25.2 → v0.27.0)

Eight view rendering functions across two releases:

| Function | SysML v2 View | Output | Release |
|----------|--------------|--------|---------|
| `as_graphical_rendering()` | `GraphicalRendering` | PlantUML | v0.25.2 |
| `as_interconnection_diagram()` / `as_interconnection_view()` | `InterconnectionView` (`iv`) | PlantUML | v0.25.2 / v0.26.0 |
| `as_action_flow_view()` | `ActionFlowView` (`afv`) | PlantUML | v0.26.0 |
| `as_state_transition_view()` | `StateTransitionView` (`stv`) | PlantUML | v0.26.0 |
| `as_tree_diagram()` | Tree/structure | PlantUML | v0.25.2 |
| `as_element_table()` | `TabularRendering` | PlantUML | v0.25.2 |
| `as_textual_notation()` | `TextualRendering` | PlantUML | v0.25.2 |
| `as_general_view()` | `GeneralView` (`gv`) | PlantUML | v0.27.0 |
| `as_package_view()` | Package View | PlantUML | v0.27.0 |
| `as_tabular_view()` | `TabularView` (GridView) | PlantUML / MD / HTML | v0.27.0 |
| `as_data_value_tabular_view()` | Data Value Tabular View | PlantUML / MD / HTML | v0.27.0 |
| `as_relationship_matrix_view()` | Relationship Matrix View | PlantUML / MD / HTML | v0.27.0 |

**v0.27.0 additions:**
- **General View** — all SysML v2 element types; full filtering by focus/elements/depth
- **Package View** — package hierarchy with contained elements and import arrows
- **Tabular View** — GridView specialization with configurable columns; PlantUML/Markdown/HTML output
- **Data Value Tabular View** — attribute values + units; PlantUML/Markdown/HTML output
- **Relationship Matrix View** — cross-element relationship matrix; PlantUML/Markdown/HTML output
- 108 PlantUML tests total (up from 101 in v0.26.0)

**v0.26.0 features:**
- **Action Flow View** — actions + flow connections; auto-discovers flow arrows from grammar bodies
- **Interconnection View** — parts, ports, connections; `auto_include_connections` discovers bindings
- **State Transition View** — states + transitions; `auto_include_transitions` expands selection
- All views support: `focus`, `elements`, `show_external`, `auto_include_*`, `custom_style`, `direction`, B&W/color toggle, and legend

### Stylistic Checks (v0.25.5)

The `analyze()` function now includes stylistic checks that warn about naming convention violations and file-package mismatches:

| Check | Code | Severity | Description |
|-------|------|----------|-------------|
| Naming conventions | `NAMING_CONVENTION` | warning | Definitions should be PascalCase, usages camelCase, packages PascalCase, attributes/ports camelCase |
| File-package match | `FILE_PACKAGE_MISMATCH` | warning | Top-level package name should match filename (minus extension) |

- New `analyze()` parameters: `filename` (for file-package matching), `style_checks` (enable/disable, default `True`)
- All stylistic issues have severity `"warning"` rather than `"error"`
- 17 new tests in `tests/semantic_test.py`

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
| `INCOMPATIBLE_FEATURE_CHAIN` | Feature.chaining_compatible | Chained features (`a.b.c`) with incompatible types |
| `INVALID_MULTIPLICITY_BOUNDS` | Multiplicity.bounds_valid | Lower bound > upper bound (e.g., `[5..2]`) |
| `UNRESOLVED_IMPORT` | — | Import target does not exist |

### Semantic Model Diff (v0.74.0 — Goal 8 batch 1)

`sysmlpy.diff` compares two models semantically: `diff_models(old, new)`
/ `diff_files(a, b)` produce added/removed/changed element reports keyed
by `(kind, qualified name)` — repurposing a name across roles surfaces
as removed+added, not a silent change. Signatures compare typing,
requirement subject, and doc. Renders text (`+/-/~`), Markdown, JSON;
backs the `sysmlpy diff` CLI. 16 tests (`tests/diff_test.py`).

### Goal 9/10 Validator Hardening (v0.69.0 → v0.77.0)

- 29 new rule codes across six batches (state machines, triggers,
  coverage, traceability, satisfies, connectors, subject types) plus
  `UNIT_DIMENSION_DERIVATION_MISMATCH` (`*`/`/` dimension algebra,
  v0.75.0) — **31 rule codes total**
- Connector-end type compatibility (`CONNECTOR_END_TYPE_MISMATCH`,
  v0.76.0): unrelated local `port def` typings on a connection flagged
- Lexer-based import extraction for dependency scanning (v0.76.0):
  bare imports, no comment/string false positives
- CayleyStore hardening + query parity (v0.77.0): true delete/clear,
  marker-free `get()`, glob query parity with NetworkX,
  label-namespaced subjects, verified against a live server

### Storage Backends

- **InMemoryStore** — dict-based, zero dependencies
- **NetworkXStore** — graph analysis (shortest paths, centrality, cycles)
- **KuzuStore** — embedded graph DB with disk persistence and Cypher queries
- **CayleyStore** — remote graph DB via HTTP API

### Test Coverage

| Suite | Count | Status |
|-------|-------|--------|
| Grammar round-trip | 168 | ✅ 168 pass (100%) |
| Semantic analysis | 180 | ✅ 180 pass |
| PlantUML rendering | 164 | ✅ 164 pass |
| Storage backends | 160 | ✅ 160 pass (Kùzu/Cayley need optional deps or a live server) |
| Programmatic API | 84 | ✅ 84 pass |
| Validator | 84 | ✅ 84 pass |
| JSON interchange | 73 | ✅ 73 pass |
| LSP server | 73 | ✅ 73 pass |
| Traceability | 46 | ✅ 46 pass |
| Expression evaluator | 44 | ✅ 44 pass |
| Model navigation | 42 | ✅ 42 pass |
| CLI | 39 | ✅ 39 pass |
| Spreadsheet bridge | 37 | ✅ 35 pass, 2 skip |
| Import resolution | 31 | ✅ 31 pass |
| Multi-file loading | 21 | ✅ 21 pass |
| Occurrences over time | 35 | ✅ 35 pass |
| Conformance | 123 | ✅ 123 pass |
| **Total** | **3619 collected** | **3496 fast + 123 conformance** |

---

## Key Design Decisions

### 1. ANTLR4 over textX

The project originally used textX but migrated to ANTLR4 for better conformance with the OMG SysML v2 grammar. The textX runtime and all related files have been removed.

### 2. Grammar Class Hierarchy

The `grammar/classes.py` file contains ~354 classes that mirror the SysML v2 metamodel. Each class has:
- `__init__()` — constructs from a dict (produced by the visitor)
- `dump()` — serializes back to SysML v2 text
- `get_definition()` — serializes back to dict (for round-trip)
- `children` property — returns child elements for tree traversal

### 3. Two-Level Model

- **Grammar objects** (`grammar/classes.py`) — low-level representation of the parse tree
- **Public classes** (`usage.py`, `definition.py`) — user-friendly API with methods like `set_value()`, `_set_child()`, `find()`

The `load_from_grammar()` method on each public class bridges the two levels.

### 4. Semantic Analysis is Opt-In

The semantic analyzer (`analyze(model)`) is non-invasive and opt-in. It does not modify the model or affect parsing/loading. This was a deliberate design choice to maintain backward compatibility.

### 5. Import Visibility is Required

Per the SysML v2 spec (section 7.5.3), imports must have an explicit visibility keyword (`private`, `public`, or `protected`). The grammar enforces this — omitting the keyword produces a syntax error. The previous version allowed omission and defaulted to `private`.

### 6. Multiplicity is Stored in FeatureSpecializationPart

Multiplicity ranges (`[N]`, `[N..M]`, `[*]`) are stored as part of the `FeatureSpecializationPart` alongside typings, subsettings, and redefinitions. This is a quirk of the SysML v2 grammar where multiplicity is parsed as part of the feature specialization.

---

## Known Issues and Technical Debt

### Resolved

| Issue | Resolution |
|-------|------------|
| **Import visibility optional in grammar** | Made `visibilityIndicator` required in `SysMLv2Parser.g4` (v0.21.0) |
| **No multi-file loading support** | Added `load_files()`, `load_project()`, `load_with_dependencies()` (v0.21.0) |
| **Standard library imports not validated** | Semantic analyzer now checks `LibrarySymbolIndex` for import targets (v0.21.0) |
| **AliasMember / Import serialization order** | v0.58.0 — `_ensure_body()` (Model + Package) now re-emits imports/aliases at their original source positions instead of appending them to the end. |
| **Typed-by not preserved in load_from_grammar** | v0.57.0 — `_extract_specialization_info()` hoisted to base `Usage` (both grammar layouts); new `Usage.typed_by_name` property populated for all usage kinds. v0.87.0 — post-pass covers the manually-wired dispatch kinds; visitor emits `specialization` for view/viewpoint/concern/allocation/rendering/connection/individual. |
| **View `filter` / `expose` members silently dropped** | v0.87.0 — visitor emits `ElementFilterMember` / `Expose` dicts; grammar classes implemented (`view v { filter @e1; expose e1; }` round-trips). |
| **Guarded entry transitions crash on load** | v0.87.0 — `_visit_guarded_target_succession` rewritten (`entry a1; if x > 0 then s2;` round-trips). |

### High Priority

| Issue | Location | Impact |
|-------|----------|--------|
| **Typing resolved to name only** | `usage.py` | v0.57.0 preserves the declared type *name* (`typed_by_name`) on usages loaded from grammar; v0.87.0 extended name capture to every dispatch kind (view/viewpoint/concern/allocation/rendering/connection/individual/metadata/satisfy/…) and made the visitor emit `specialization` so `view v : Engine` round-trips; resolving `typedby` to the definition *object* via a model pass is still open. |
| **Nested behavior-usage typings** | `antlr_visitor.py` | Nested dispatch emitters (`_visit_nested_occurrence_usage`, `_visit_nested_usage`) hardcode `specialization: None` — top-level kinds and the grammar-class dump chain are fixed (v0.87.0). |
| **Usage-body imports dropped** | `antlr_visitor.py` / `grammar/classes.py` | `part p1 : E { private import Q::*; }` — the visitor never dispatches `importRule` in `_visit_definition_body_item_dict`; `DefinitionBodyItem` has no Import branch. |
| **`satisfy` valuepart dropped on dump** | `antlr_visitor.py` ~:2521 / `grammar/classes.py` | `satisfy R = 3;` loads but the value part is ignored by the grammar class on dump. |

### Medium Priority

| Issue | Location | Impact |
|-------|----------|--------|
| ~~**Feature chain type resolution incomplete**~~ | **Resolved v0.60.0** — `ReferenceCollector` reference-kind tagging (typing refs are no longer chain-checked; fixes false `INCOMPATIBLE_FEATURE_CHAIN` on qualified type names) + full dotted-chain resolution through declared types with `:>` inheritance, and visibility of enclosing-usage type members for `::`/`.`/single-member references (`_resolve_through_context`). |
| **Connector end compatibility is a stub** | `semantic.py` `_check_connector_ends_compatible()` | Returns empty list — full implementation requires resolving types of both connector ends and checking assignability. |
| **Library symbol extraction is regex-based** | `semantic.py` `LibrarySymbolIndex` | Uses regex patterns to extract symbols from `.kerml`/`.sysml` files rather than parsing them. May miss edge cases or produce false positives. |
| **`_find_definition_by_name` walks entire model** | `semantic.py` | O(n) search through the entire model tree. Could be optimized with an index. |

### Low Priority

| Issue | Location | Impact |
|-------|----------|--------|
| **No OCL constraint on succession source/target** | `semantic.py` | SuccessionAsUsage source and target should be actions — not validated. |
| **No OCL constraint on requirement subject** | `semantic.py` | Requirements should have a subject parameter — not validated. |
| **No OCL constraint on flow payload compatibility** | `semantic.py` | Flow payload must be compatible with source/target — not validated. |

---

## Future Work

### Semantic Analysis Extensions

1. ~~**Full type resolution for feature chains**~~ — **Resolved v0.60.0.** Dotted expression chains (`a.b.c` where `a: A`, `A` has `b: B`, `B` has `c: C`) resolve through the declared type of each feature, following subsetting inheritance. Members of an enclosing usage's declared type are visible to chained references in usage bodies (`::`, `.`, and single-member forms), and inherited chain features advance to their declared type during compatibility checking.

2. **Connector end type compatibility** — Validate that connected ends have compatible types (e.g., a `Port` end can only connect to another `Port` end).

3. **Succession source/target validation** — Ensure succession source and target are actions.

4. **Requirement subject validation** — Ensure requirements have a subject parameter.

5. **Flow payload compatibility** — Ensure flow payload is compatible with source and target ends.

6. **Multiplicity bounds on expressions** — Currently only validates literal integer bounds. Variable references (e.g., `[i..j]`) and expressions are not validated.

7. **Cardinality constraint propagation** — When a feature is subsetted, the subsetting feature's multiplicity must be a subset of the subsetted feature's multiplicity.

### Parser and Grammar

8. ~~**Fix top-level attribute multiplicity**~~ — **Resolved v0.59.0.** Bounds were fixed in v0.40.0 (docs stale); the remaining `ordered`/`nonunique` flag bugs in the visitor extractors and `MultiplicityPart.dump()` were fixed in v0.59.0.

9. ~~**Typed-by preservation**~~ — **Resolved v0.57.0** (`Usage.typed_by_name`).

10. ~~**AliasMember and Import handling**~~ — **Resolved v0.58.0** (source-order preservation in `_ensure_body()`).

### Library and Standard Compliance

11. **Parse library files instead of regex extraction** — Replace `LibrarySymbolIndex._extract_from_file()` with actual parsing of `.kerml`/`.sysml` files for accurate symbol discovery.

12. **Standard library loading** — ~~Currently library symbols are indexed but not loaded as actual model objects.~~ Partially resolved in v0.21.0: `load_files()` and `load_with_dependencies()` accept a `library` parameter that validates standard library imports. Full resolution would parse library files and make them available for symbol resolution in `analyze()`.

13. **OCL constraint library** — Consider maintaining a machine-readable OCL constraint library that can be extended without code changes.

### Performance

14. **Symbol table indexing** — Add an index for `_find_definition_by_name` to avoid O(n) model traversal.

15. **Lazy semantic analysis** — Currently all constraints are checked on every `analyze()` call. Consider lazy evaluation or incremental analysis.

16. **Caching for library symbol index** — Already implemented, but consider disk caching for faster startup.

### Documentation

17. **API documentation** — Generate API docs from docstrings (Sphinx or MkDocs).

18. **Semantic analysis guide** — Dedicated documentation page for using `analyze()` and interpreting results.

19. **Multi-file project guide** — Document `load_files()`, `load_project()`, and `load_with_dependencies()` with examples for common project structures.

---

## Potential Pitfalls

### 1. Grammar Class `children` Property is Fragile

The `children` property on grammar classes uses `getattr(self, "children", [])` which returns an empty list for classes that don't have a `children` attribute. This is convenient but can mask bugs where a class should have children but doesn't.

**Mitigation:** Always verify the class has a `children` attribute before relying on it. Use `hasattr()` if uncertain.

### 2. Visitor Dict Structure is Not Typed

The internal dict produced by `antlr_visitor.py` is not typed or validated. Changes to the visitor can silently break grammar classes that expect specific keys.

**Mitigation:** Run the full test suite after any visitor changes. Consider adding a schema validator for the dict structure.

### 3. Multiplicity Structure is Deeply Nested

The multiplicity structure is 5 levels deep: `FeatureSpecializationPart → MultiplicityPart → OwnedMultiplicity → MultiplicityRange → MultiplicityExpressionMember → MultiplicityRelatedElement → LiteralInteger`. This makes it easy to get the navigation wrong.

**Mitigation:** Use the `_extract_bound_value_from_member()` helper in `semantic.py` as a reference for correct navigation.

### 4. Import Visibility Propagation is Complex

The `_propagate_public_imports()` method handles three visibility levels with different propagation rules. Adding new visibility levels or changing rules requires careful testing.

**Mitigation:** The `TestImportVisibility` test class covers the key scenarios. Add new tests when modifying visibility logic.

### 5. Symbol Table and Model Tree are Separate

The `SymbolTable` is built from the model tree but is a separate data structure. Changes to the model after `analyze()` is called will not be reflected in the symbol table.

**Mitigation:** Document that `analyze()` should be called after all model modifications are complete.

### 8. Multi-File Package Merging

When `load_files()` merges packages with the same name, children are appended without deduplication. If two files define the same element name within the same package, both will exist in the merged model and may trigger `DUPLICATE_NAME` warnings during analysis.

**Mitigation:** Use `analyze()` after loading to detect duplicate names. Ensure project files define non-overlapping elements within shared packages.

### 6. ANTLR Grammar Updates Require Visitor Updates

When the OMG releases a new SysML v2 grammar, the ANTLR parser must be regenerated and the visitor updated to handle any new rules.

**Mitigation:** The conformance test suite (123 tests) serves as a regression test. Run it after any grammar update.

### 7. Python 3.13 Compatibility

The project runs on Python 3.13.5. Some dependencies (like `antlr4-python3-runtime`) may have compatibility issues with newer Python versions.

**Mitigation:** Pin dependency versions in `pyproject.toml`. Test on multiple Python versions if expanding support.

---

## Quick Reference

### Running Tests

```bash
# All tests
pytest tests/

# Specific suites
pytest tests/grammar_test.py        # Round-trip
pytest tests/class_test.py          # Programmatic API
pytest tests/semantic_test.py       # Semantic analysis
pytest tests/project_test.py        # Multi-file loading
pytest tests/store_test.py          # Storage backends
pytest tests/conformance_test.py    # OMG conformance (slow)

# Skip conformance (fast development)
pytest -m "not conformance"
```

### Adding a New OCL Constraint

1. Add a check method to `SemanticAnalyzer` in `semantic.py`:
   ```python
   def _check_my_constraint(self, model: Any, symtab: SymbolTable) -> list[SemanticIssue]:
       issues: list[SemanticIssue] = []
       # Walk model, check constraint, append issues
       return issues
   ```

2. Call it from `analyze()`:
   ```python
   issues.extend(self._check_my_constraint(model, symtab))
   ```

3. Add tests to `tests/semantic_test.py`:
   ```python
   class TestMyConstraint:
       def test_violation(self):
           model = loads("...")
           issues = analyze(model)
           assert any(i.code == "MY_CONSTRAINT" for i in issues)
   ```

### Adding a New Storage Backend

1. Subclass `Store` in `store.py`:
    ```python
    class MyStore(Store):
        def put(self, element_id: str, data: dict) -> None: ...
        def get(self, element_id: str) -> Optional[dict]: ...
        # ... implement all abstract methods
    ```

2. Register in `create_store()`:
    ```python
    elif backend == "my":
        return MyStore(**kwargs)
    ```

3. Add tests to `tests/store_test.py` using the parameterized test patterns.

### Adding Multi-File Loading Support

The `project.py` module handles multi-file loading:

1. `load_files()` parses each file and merges packages with the same name
2. `load_project()` discovers all `.sysml`/`.kerml` files in a directory
3. `load_with_dependencies()` extracts imports via regex and recursively loads dependencies

To extend import resolution, modify `_extract_imports()` and `_find_import_file()` in `project.py`.

---

## Contact

- **Author:** Jon R. Fox (mycr0ft) — jon.fox@drfox.com
- **Repository:** https://github.com/mycr0ft/sysmlpy
- **Issues:** https://github.com/mycr0ft/sysmlpy/issues
