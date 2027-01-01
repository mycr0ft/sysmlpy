"""Collection-aware navigation (KerML 1.0 §7.4.9.3).

Run from the repository root::

    python examples/collection_navigation.py
"""

from pathlib import Path

import sysmlpy as sp

MODEL = Path(__file__).with_suffix(".sysml")

CASES = [
    ("SensorCount", 2),
    ("SensorTotal", 10),
    ("SecondReading", 7),
    ("DeepCount", 4),
    ("DeepTotal", 20),
    ("DeepFirst", 3),
    ("HasSeven", True),
    ("CompositeCount", 4),
    ("CompositeTotal", 20),
    ("PlainValue", 2),
    ("PlainSize", 3),
]


def main():
    model = sp.loads(MODEL.read_text())
    width = max(len(name) for name, _ in CASES)
    for name, expected in CASES:
        value = sp.evaluate_calculation(model, name)
        mark = "ok" if value == expected else "MISMATCH"
        print(f"{name:<{width}}  {value!r:>6}  expected {expected!r:>6}  {mark}")


if __name__ == "__main__":
    main()
