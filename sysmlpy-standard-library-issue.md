# sysmlpy Standard Library Loading Issue

**Version:** sysmlpy 0.34.0  
**Date:** 2026-06-23  
**Issue:** Standard library types (Real, String, Integer, Boolean) are not resolved even when library path is provided

---

## Problem Summary

When validating SysML v2 models that use standard library types like `Real`, `String`, `Integer`, and `Boolean`, sysmlpy reports `UNDEFINED_SYMBOL` errors even though:

1. The standard library exists at the expected location
2. The library path is provided to `load_with_dependencies()` and `load_project()`
3. The types are defined in the sysmlpy library at `library/kernel/ScalarValues.kerml`

Additionally, the `import` statement syntax is not recognized by the parser.

---

## Environment

```bash
Python: 3.14.6
sysmlpy: 0.34.0 (latest as of 2026-06-23)
Standard Library Location: .venv/lib/python3.14/site-packages/sysmlpy/library/
```

Key library files:
- `sysmlpy/library/kernel/ScalarValues.kerml` (contains Real, String, Integer, Boolean, etc.)
- `sysmlpy/library/kernel/ScalarFunctions.kerml`

---

## Example Model (batmobile.sysml)

```sysml
package Batmobile {
    
    part def Vehicle {
        attribute mass : Real;
        attribute maxSpeed : Real;
        attribute length : Real;
        attribute width : Real;
    }
    
    part def PowerSystem {
        attribute powerOutput : Real;
        attribute fuelType : String;
    }
    
    part def WeaponSystem {
        attribute weaponType : String;
        attribute ammunition : Integer;
    }
    
    part def DefenseSystem {
        attribute armorThickness : Real;
        attribute shieldActive : Boolean;
    }
    
    part batmobile : Vehicle {
        attribute mass = 2500.0;
        attribute maxSpeed = 330.0;
        attribute length = 6.2;
        attribute width = 2.8;
        
        part powerSystem : PowerSystem {
            attribute powerOutput = 1500.0;
            attribute fuelType = "Jet Fuel";
        }
        
        part defense : DefenseSystem {
            attribute armorThickness = 50.0;
            attribute shieldActive = false;
        }
    }
}
```

---

## Validation Code

```python
from sysmlpy import load_with_dependencies, analyze
from pathlib import Path

# Get standard library path
import sysmlpy
import inspect
sysmlpy_path = Path(inspect.getfile(sysmlpy)).parent
library_path = sysmlpy_path / "library"

print(f"Library path: {library_path}")
print(f"Library exists: {library_path.exists()}")

# Try to load and validate the model
model = load_with_dependencies(
    "batmobile.sysml",
    library=[str(library_path)]
)

result = analyze(model)

# Show errors
for issue in result.errors:
    print(f"{issue.code}: {issue.message}")
```

---

## Error Output

```
UNDEFINED_SYMBOL: Undefined symbol 'Real' referenced in Attribute 'mass'
UNDEFINED_SYMBOL: Undefined symbol 'Real' referenced in Attribute 'maxSpeed'
UNDEFINED_SYMBOL: Undefined symbol 'Real' referenced in Attribute 'length'
UNDEFINED_SYMBOL: Undefined symbol 'Real' referenced in Attribute 'width'
UNDEFINED_SYMBOL: Undefined symbol 'Real' referenced in Attribute 'powerOutput'
UNDEFINED_SYMBOL: Undefined symbol 'String' referenced in Attribute 'fuelType'
UNDEFINED_SYMBOL: Undefined symbol 'String' referenced in Attribute 'weaponType'
UNDEFINED_SYMBOL: Undefined symbol 'Integer' referenced in Attribute 'ammunition'
UNDEFINED_SYMBOL: Undefined symbol 'Real' referenced in Attribute 'armorThickness'
UNDEFINED_SYMBOL: Undefined symbol 'Boolean' referenced in Attribute 'shieldActive'
```

---

## Attempted Solutions

### Attempt 1: Import Statement (Failed - Syntax Error)

```sysml
import ScalarValues::*;

package Batmobile {
    part def Vehicle {
        attribute mass : Real;
    }
}
```

**Error:**
```
SYNTAX_ERROR: Syntax error at 1:0: extraneous input 'import' expecting {<EOF>, 'abstract', 'action', 'alias', ...}
SYNTAX_ERROR: Syntax error at 1:21: mismatched input '*' expecting {'behavior', 'crosses', ...}
```

The parser does not recognize the `import` keyword at the top level.

---

### Attempt 2: Import Inside Package (Failed - Syntax Error)

```sysml
package Batmobile {
    import ScalarValues::*;
    
    part def Vehicle {
        attribute mass : Real;
    }
}
```

**Error:**
```
SYNTAX_ERROR: Syntax error at 2:4: extraneous input 'import' expecting {'abstract', 'action', ...}
```

The parser does not recognize `import` inside packages either.

---

### Attempt 3: Provide Library Path to load_with_dependencies (Failed - Types Not Resolved)

```python
library_path = "/opt/homebrew/lib/python3.14/site-packages/sysmlpy/library"
model = load_with_dependencies("batmobile.sysml", library=[library_path])
result = analyze(model)
```

**Result:** Same `UNDEFINED_SYMBOL` errors for all standard types.

---

### Attempt 4: Provide Library Path to load_project (Failed - Types Not Resolved)

```python
library_path = "/opt/homebrew/lib/python3.14/site-packages/sysmlpy/library"
model = load_project(".", library=library_path)
result = analyze(model)
```

**Result:** Same `UNDEFINED_SYMBOL` errors for all standard types.

---

## Working Example from sysmlpy

Interestingly, the example file `vehicle-model.sysml` included in sysmlpy uses `Real` and `Boolean` without imports:

**File:** `/opt/homebrew/lib/python3.14/site-packages/sysmlpy/grammar/antlr4/examples/vehicle-model.sysml`

```sysml
package VehicleModel {
    part def Vehicle {
        part engine : Engine;
        part transmission : Transmission;
        part wheels : Wheel[4];
        port powerOut : PowerPort;

        attribute mass : Real;
        attribute maxSpeed : Real;
    }

    part def Engine {
        attribute power : Real;
        attribute mass : Real;
        attribute displacement : Real;
    }

    part def Driver {
        attribute experience : Real;
        attribute licenseValid : Boolean;
    }
}
```

**Question:** How does this example model use `Real` and `Boolean` without imports? Is there a special validation mode or configuration needed?

---

## Questions for sysmlpy Team

1. **How should standard library types be imported?**
   - Is the `import` statement supposed to work? If so, what's the correct syntax?
   - Should types be automatically available without imports?

2. **How should the library path be provided?**
   - Is the `library` parameter in `load_with_dependencies()` and `load_project()` working correctly?
   - What format should the library parameter take (string, list of strings, Path objects)?

3. **Is there a validation mode or flag that enables standard library resolution?**
   - Do we need to call a different API or set a flag?

4. **How does the included example `vehicle-model.sysml` work?**
   - It uses `Real` and `Boolean` without imports
   - Is there special handling for the examples directory?

5. **What's the recommended approach for user models that need standard types?**
   - Should users copy library files into their projects?
   - Should types be fully qualified (e.g., `ScalarValues::Real`)?

---

## Expected Behavior

When providing the standard library path to sysmlpy, standard types like `Real`, `String`, `Integer`, and `Boolean` should be automatically resolved without requiring explicit imports (or imports should work if that's the intended approach).

---

## Additional Context

This issue is blocking validation of SysML v2 models in a custom quality toolchain. The validator is implemented as:

```python
def validate_file(path: str, library: Optional[str] = None) -> Dict[str, Any]:
    if library is None:
        # Auto-detect standard library
        sysmlpy_path = Path(inspect.getfile(sysmlpy)).parent
        library = str(sysmlpy_path / "library")
    
    lib_list = [library] if library else []
    model = load_with_dependencies(path, library=lib_list)
    result = analyze(model)
    
    return {
        "success": len(result.errors) == 0,
        "diagnostics": [issue_to_diagnostic(issue) for issue in result]
    }
```

Any guidance on the correct approach would be greatly appreciated!
