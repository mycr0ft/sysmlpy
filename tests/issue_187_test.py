"""Issue #187: ``Attribute.get_value()`` returned the referenced *name*
for ``attribute :>> x = otherAttribute`` instead of the referenced
attribute's value.

The reference is now resolved against the model with the existing
unambiguous-only name resolution: exactly one matching attribute yields
its value (recursively, with a cycle guard); zero, several, or cyclic
references keep the historical behavior of returning the name text.
Booleans (``LiteralBoolean``) are also typed as Python bools instead of
``'true'``/``'false'`` strings.
"""

import sysmlpy

KATALOG = """package Katalog {
    private import ScalarValues::*;
    attribute priceA : Real = 640;
}"""

USE = """package Use {
    private import ScalarValues::*;
    private import Katalog::*;
    part def P {
        attribute price : Real = priceA;
    }
}"""


def _use_package(model):
    return next(p for p in model.packages if p.name == "Use")


def test_referenced_attribute_resolves_to_its_value():
    """The reporter's reproducer: concatenated sources must give 640."""
    model = sysmlpy.loads(KATALOG + "\n" + USE)
    pkg = _use_package(model)
    values = [(a.name, a.get_value()) for p in pkg.parts for a in p.attributes]
    assert values == [("price", 640)]


def test_unresolvable_reference_keeps_name_text():
    model = sysmlpy.loads("""package U {
        private import ScalarValues::*;
        part def P {
            attribute price : Real = nope;
            attribute plain : Real = 5;
        }
    }""")
    values = [(a.name, a.get_value()) for p in model.packages[0].parts
              for a in p.attributes]
    assert values == [("price", "nope"), ("plain", 5)]


def test_chained_reference_resolves():
    model = sysmlpy.loads("""package D {
        private import ScalarValues::*;
        attribute x : Real = 42;
        attribute y : Real = x;
    }""")
    assert [a.get_value() for a in model.packages[0].attributes] == [42, 42]


def test_circular_reference_stays_unresolved():
    model = sysmlpy.loads("""package C {
        private import ScalarValues::*;
        attribute a : Real = b;
        attribute b : Real = a;
    }""")
    assert [a.get_value() for a in model.packages[0].attributes] == ["b", "a"]


def test_boolean_literal_is_typed():
    model = sysmlpy.loads("""package B {
        private import ScalarValues::*;
        attribute on : Boolean = true;
        attribute off : Boolean = false;
    }""")
    assert [a.get_value() for a in model.packages[0].attributes] == [True, False]
