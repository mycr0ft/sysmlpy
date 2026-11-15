# SysMLPy 0.99.0: Annex A issues for upstream

This is a proposed issue report for
[`mycr0ft/sysmlpy`](https://github.com/mycr0ft/sysmlpy), based on the OMG
SysML v2 Vehicle Example:

- [Vehicle Example directory](https://github.com/Systems-Modeling/SysML-v2-Release/tree/master/sysml/src/examples/Vehicle%20Example)
- [Annex A model](https://raw.githubusercontent.com/Systems-Modeling/SysML-v2-Release/master/sysml/src/examples/Vehicle%20Example/SysML%20v2%20Spec%20Annex%20A%20SimpleVehicleModel.sysml)

## Environment and summary

Tested with:

```text
sysmlpy 0.99.0
Python 3.14
```

The complete Annex A file loads with `sysmlpy.load()` and the new
`abstract`/`variation`/`variant` markers are retained. However, the result of
`model.dump()` does not reparse successfully. This is a round-trip blocker:
valid source can be loaded, but the advertised text dump cannot be loaded
again.

Observed results:

```text
source size:       73568 characters
dump size:         51236 characters
source variation:  8
dump variation:    3
source variant:    6
dump variant:      6
dump reparse:      FAIL
```

The lower `variation` count is expected for comments and for the word used in
prose; the six `variant` members and the semantic variation/abstract markers
are retained. The remaining dump failures are independent of that recently
fixed functionality.

## Reproducer

Download the Annex A file, then run:

```bash
curl -L \
  'https://raw.githubusercontent.com/Systems-Modeling/SysML-v2-Release/master/sysml/src/examples/Vehicle%20Example/SysML%20v2%20Spec%20Annex%20A%20SimpleVehicleModel.sysml' \
  -o SimpleVehicleModel.sysml

python - <<'PY'
from pathlib import Path
import sysmlpy

source = Path("SimpleVehicleModel.sysml")
with source.open() as stream:
    model = sysmlpy.load(stream)

dumped = model.dump()
Path("SimpleVehicleModel.dump.sysml").write_text(dumped)
print(f"dumped {len(dumped)} characters")
sysmlpy.loads(dumped)
PY
```

Expected behavior: the dump reparses successfully, or the exporter reports a
structured unsupported-feature diagnostic instead of emitting invalid SysML.

Actual behavior: `sysmlpy.loads(dumped)` raises `SysMLSyntaxError` with the
failures listed below.

---

## Issue 1: `default` is concatenated with a redefinition

### Upstream source

Annex A source, around line 520 / Vehicle Configuration B:

```sysml
attribute redefines cargoMass default 0 [kg];
```

A smaller reproducer is:

```sysml
package P {
    part def Vehicle {
        attribute cargoMass : Mass;
    }

    part vehicle : Vehicle {
        attribute redefines cargoMass default 0 [kg];
    }
}
```

### SysMLPy 0.99.0 dump

```sysml
package P {
   part def Vehicle {
      attribute cargoMass: Mass;
   }
   part vehicle: Vehicle {
      attribute :>> cargoMassdefault 0[kg];
   }
}
```

### Error

```text
Syntax error at 6:37: mismatched input '0'
expecting {'default', ':=', ';', '=', '{'}
```

The exporter emits `cargoMassdefault` instead of preserving the required
separator and the `default` usage keyword. The redefinition is represented as
`attribute :>> cargoMass`, but `default` is then appended directly to the
feature name.

### Requested fix

Preserve the usage completion when a redefinition has a default value, for
example:

```sysml
attribute redefines cargoMass default 0 [kg];
```

or, if the canonical syntax requires a redefinition operator in the dump:

```sysml
attribute :>> cargoMass default 0 [kg];
```

Add a regression test covering parse -> dump -> parse.

---

## Issue 2: expression-valued defaults are concatenated with the feature name

### Upstream source

Annex A source, around line 871:

```sysml
attribute redefines massActual default vehicle.dryMass + fuelMassActual;
```

A smaller reproducer is:

```sysml
package P {
    part def Vehicle {
        attribute dryMass : Mass;
    }

    requirement Requirement {
        subject vehicle : Vehicle;
        attribute redefines massActual
            default vehicle.dryMass + fuelMassActual;
    }
}
```

### SysMLPy 0.99.0 dump

```sysml
package P {
   part def Vehicle {
      attribute dryMass: Mass;
   }
   requirement Requirement {
      subject vehicle: Vehicle;
      attribute :>> massActualdefault vehicle.dryMass + fuelMassActual;
   }
}
```

### Errors

```text
Syntax error at 7:38: mismatched input 'vehicle'
Syntax error at 7:45: mismatched input '.'
Syntax error at 7:54: mismatched input '+'
```

This is the same serialization defect as Issue 1, but the expression makes it
more consequential: the dump loses the boundary between the redefined
feature name and the `default` keyword, and therefore the expression parser
receives the wrong construct.

### Requested fix

Serialize redefinition, `default`, and the complete expression as separate
syntax nodes. Add tests for both literal and expression defaults.

---

## Issue 3: `default` is concatenated with a `subject` declaration

### Upstream source

Annex A source, around line 908:

```sysml
subject generateTorque default engine1.generateTorque;
```

A smaller reproducer is:

```sysml
package P {
    part def Engine {
        action generateTorque;
    }

    part engine1 : Engine;

    requirement TorqueRequirement {
        subject generateTorque default engine1.generateTorque;
    }
}
```

### SysMLPy 0.99.0 dump

```sysml
package P {
   part def Engine {
      action generateTorque;
   }
   requirement TorqueRequirement {
      subject generateTorquedefault engine1.generateTorque;
   }
   part engine1: Engine;
}
```

### Errors

```text
Syntax error at 6:36: mismatched input 'engine1'
Syntax error at 6:43: mismatched input '.'
```

The dump has `generateTorquedefault` instead of
`generateTorque default ...`.

### Requested fix

Preserve `default` as a separate subject-usage keyword in the serializer.
This should have a dedicated parse -> dump -> parse regression test because it
is not an attribute-only problem.

---

## Issue 4: connector/interface end multiplicities are emitted in an
unsupported position

### Upstream source

The Annex A model contains interface connections such as:

```sysml
interface wheelToleftHalAxleInterface : WheelHubInterface connect
    rearWheel1.lugNutCompositePort [1]
    to rearAxle.leftHalfAxle.shankCompositePort [1];
```

Similar examples occur around source lines 789, 803, 805, 833, and 835.

The same source form is accepted while loading the corpus, but the dump keeps
the multiplicities after the endpoint names:

```sysml
interface wheelToleftHalAxleInterface: WheelHubInterface connect
    rearWheel1.lugNutCompositePort [1]
    to rearAxle.leftHalfAxle.shankCompositePort [1];
```

The dump-reparse diagnostics include:

```text
Syntax error at 579:50: missing 'to' at '['
Syntax error at 579:54: extraneous input 'to'
Syntax error at 579:98: mismatched input '['
```

The same failure occurs for the corresponding connections at dumped lines
581, 789, 803, 805, 833, and 835.

### Requested fix

The importer and exporter should agree on one normative representation for
cross-end multiplicities. If the current grammar requires leading
multiplicities, emit the canonical form consistently, for example:

```sysml
interface wheelToleftHalAxleInterface : WheelHubInterface connect
    [1] rearWheel1.lugNutCompositePort
    to [1] rearAxle.leftHalfAxle.shankCompositePort;
```

Alternatively, if the Vehicle Example's trailing form is intended to remain
supported, the parser should accept the emitted trailing form and the dump
should preserve it consistently. Add a round-trip test using both ends with
multiplicities.

---

## Why this should be fixed in the exporter

The Annex A source is a useful conformance and integration corpus. A parser
that accepts the source but emits text that cannot be parsed again creates
several downstream problems:

- formatters and editor save operations can corrupt otherwise valid models;
- model transformations cannot safely use `dump()` as an interchange step;
- failures appear at unrelated later tokens, obscuring the original feature;
- the semantic model cannot be validated by a parse -> dump -> parse cycle.

The failures are reproducible with small models, so they should be suitable
for focused regression tests in the upstream test suite.

## STATUS: FIXED (2026-10-29, sysmlpy 0.99.3)

All four issues fixed in the grammar-class serializers on main:

| Issue | Root cause | Fix | Tests |
| --- | --- | --- | --- |
| 1 / 2 / 3 (`default` glues) | `Usage.dump` / `UsageCompletion.dump` joined declaration/valuepart/body with no separator | space-separated joins | `tests/annex_a_roundtrip_test.py` (3) |
| 4 (end multiplicities trailing) | `InterfaceEnd.dump` emitted the cross multiplicity after the chain | grammar-normative order: mult, then `name ::>`, then chain | `tests/annex_a_roundtrip_test.py` (2) |

Result on the complete Annex A file (0.99.3): parse clean (no
recovery warnings), `model.dump()` reparses successfully, no
`cargoMassdefault`/`massActualdefault`/`generateTorquedefault`
artifacts, connector-end multiplicities in the grammar's leading
form.

Correction to the report's issue 4: the quoted trailing form
(`a [1] to b [1]`) is NOT in the file — the Annex A connect lines
(640/642) use the normative leading form; the trailing form was
withdrawn upstream. The dump defect was real though: the leading
parse's multiplicities were re-emitted trailing (now fixed).

Residual (cosmetic, out of scope): doc-comment text re-wraps
internal whitespace on a dump -> reparse cycle; both texts parse.

## Suggested upstream issue title (historical; superseded by the fix)

> Annex A Vehicle Example: 0.99.0 dump does not reparse defaults, subjects, and connector-end multiplicities

## Suggested acceptance criteria

1. The complete Annex A model loads without an unreported parse-recovery
   error.
2. `model.dump()` produces syntactically valid SysML v2.
3. The dumped text reparses successfully.
4. Literal and expression-valued `default` clauses retain their keywords and
   values.
5. `subject ... default ...` retains the `default` keyword.
6. Connector/interface end multiplicities are emitted in the same form that
   the parser accepts.
7. The `abstract`, `variation`, and `variant` regression tests added in 0.99.0
   remain passing.
