# Requirement Satisfaction

A requirement definition declares *conditions*; a requirement usage
supplies the *context* that makes those conditions checkable. SysML 2.0
§7.21 says a usage's context reaches its definition's conditions, so the
same `require constraint` evaluates once per usage, with that usage's
redefined inputs bound.

`check_constraints()` reports a verdict for each usage:

```
RequirementSatisfaction::MinReading::__anon1  MISSING_INPUT
RequirementSatisfaction::pending::__anon1     MISSING_INPUT
RequirementSatisfaction::bad::__anon1         violated
RequirementSatisfaction::good::__anon1        satisfied
```

Before this feature the report contained a single row for `MinReading`
and nothing that identified `good` or `bad`, so "does this design meet
this requirement?" could not be answered from the API at all.

## Quickstart

The runnable example lives in the repository:

- `examples/requirement_satisfaction.sysml` — the model
- `examples/requirement_satisfaction.py` — prints the table above

```bash
python examples/requirement_satisfaction.py
```

```sysml
requirement def MinReading {
    attribute actual : ScalarValues::Integer;
    attribute minimum : ScalarValues::Integer;
    require constraint { actual >= minimum }
}

requirement good : MinReading {
    attribute :>> actual = 8;
    attribute :>> minimum = 5;
}
requirement bad : MinReading {
    attribute :>> actual = 2;
    attribute :>> minimum = 5;
}
requirement pending : MinReading {
    attribute :>> minimum = 5;      // actual left unbound
}
```

```python
import sysmlpy as sp

m = sp.loads(open("examples/requirement_satisfaction.sysml").read())
for r in sp.check_constraints(m).results:
    print(r.qualified_name, r.value, r.reason)
```

```
RequirementSatisfaction::MinReading::__anon1 None MISSING_INPUT
RequirementSatisfaction::pending::__anon1 None MISSING_INPUT
RequirementSatisfaction::bad::__anon1 False None
RequirementSatisfaction::good::__anon1 True None
```

## Reading a verdict

| `value` | `reason` | Meaning |
|---|---|---|
| `True` | `None` | the usage satisfies the condition |
| `False` | `None` | the usage violates it |
| `None` | `MISSING_INPUT` | a declared input has no value in this usage |
| `None` | `EVALUATION_ERROR` | the body evaluated, but not to a boolean, or failed |
| `None` | `UNSUPPORTED_EVALUATION` | the body is outside the evaluator subset |
| `None` | `NO_RESULT_EXPRESSION` | the body has no expression to evaluate |

Unknown is a first-class outcome, not an error to be suppressed: a usage
that leaves an input unbound keeps its own `MISSING_INPUT` row and does
not stop the other usages from reporting.

## How a usage is evaluated

The usage namespace is pushed in front of the definition's chain, so

1. a feature the usage redefines (`attribute :>> actual = 8`) wins,
2. a feature the usage does not redefine is inherited from the
   definition — including an unbound one, which stays `MISSING_INPUT`
   rather than resolving to a same-named feature elsewhere in the
   model,
3. names outside both fall through to the enclosing package as usual.

The definition-level row stays in the report. It is `MISSING_INPUT`
whenever the definition leaves its own inputs unbound, which is the
normal case for a reusable requirement; it is not an error and does not
affect the per-usage rows.

## Several conditions, several usages

Each condition is reported separately and each carries the usage's
qualified name as its prefix:

```sysml
requirement also : R {
    attribute :>> actual = 9;
    require constraint { actual < 10 }   // declared in the usage
}
```

`also` produces two rows, one for the inherited condition and one for
its own; both are `True` for the values above. A requirement definition
with no usage at all produces exactly one row, so reusable definitions
cost nothing until they are used.

Usages are found wherever they appear in the tree, including inside a
part definition:

```sysml
part def System {
    requirement inner : R { attribute :>> actual = 1; }
}
part sys : System;
```

`System::inner` is reported like any other usage.

## What the report does not do

- The satisfying element (`assert satisfy good by sensor`) is not used
  as a binding context. Conditions are evaluated against the usage's
  own features, which is what §7.21 makes checkable without a subject
  mapping.
- `assume constraint` bodies remain preconditions and are not reported
  as pass/fail verdicts (unchanged from #160).
- Conditions written directly in a usage were already reported by #160;
  this feature adds the inherited ones and leaves those untouched.

## Where it lives

- Evaluator: `_inherited_requirement_constraints()` in
  `src/sysmlpy/evaluator.py`, called from `check_constraints()`;
  `_namespace_contains()` keeps a usage from inheriting into its own
  definition's subtree.
- Tests: `tests/issue_286_test.py` (per-usage verdicts, retained
  definition row, unbound usage, own plus inherited conditions, nested
  usage, definition without usages).
- Example: `examples/requirement_satisfaction.{sysml,py}`.
