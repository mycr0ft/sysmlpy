"""Issue #215: inherited types through nested part redefinitions.

A redefinition nested inside another usage redefines a member of the
enclosing usage's *type*, not of a lexical definition:

    part rack : Rack {
        part :>> slot {
            part :>> board { part :>> pin; }
        }
    }

``:>> slot`` redefines ``Rack::slot``, so ``:>> board`` redefines
``Rack::slot::board : Board`` and its body must see ``Board``'s ``pin``.
0.106.32 reported ``pin`` as UNDEFINED_SYMBOL because
``_declared_scope_types_for_target`` only looked for a declaration in the
lexical definition ancestors of the redefinition, never along the chain of
enclosing redefinitions that leads back to ``Rack``.

The controls keep the other side honest: a misspelled redefinition body
member still flags, and restating the type (``part :>> board : Board``) keeps
working.

All fixtures are hand-authored inline strings; nothing here touches a
network host.
"""

import sysmlpy


def _undefined(source):
    """Sorted reference strings that still report UNDEFINED_SYMBOL."""
    model = sysmlpy.loads(source)
    return sorted(
        issue.reference
        for issue in sysmlpy.analyze(model, style_checks=False)
        if issue.code == "UNDEFINED_SYMBOL"
    )


FIXTURE = """
package P {
    part def Board { part pin; }
    part def Rack {
        part slot { part board : Board; }
    }
    part rack : Rack {
        part :>> slot {
            part :>> board { part :>> pin; }
        }
    }
}
"""


def test_issue_215_nested_redefinition_body_sees_inherited_type_member():
    """The reporter's repro: ``pin`` resolves through ``Rack::slot::board``."""
    assert _undefined(FIXTURE) == []


def test_issue_215_misspelled_redefinition_body_member_still_flags():
    """Control: a typo in the redefinition body stays UNDEFINED_SYMBOL."""
    assert _undefined("""
package P {
    part def Board { part pin; }
    part def Rack {
        part slot { part board : Board; }
    }
    part rack : Rack {
        part :>> slot {
            part :>> board { part :>> missingPin; }
        }
    }
}
""") == ["missingPin"]


def test_issue_215_restating_the_redefined_type_still_resolves():
    """Control: ``part :>> board : Board`` resolved before and still does."""
    assert _undefined("""
package P {
    part def Board { part pin; }
    part def Rack {
        part slot { part board : Board; }
    }
    part rack : Rack {
        part :>> slot {
            part :>> board : Board { part :>> pin; }
        }
    }
}
""") == []


def test_issue_215_one_redefinition_level():
    """One level of redefinition already reaches the declared type."""
    assert _undefined("""
package P {
    part def Board { part pin; }
    part def Rack { part board : Board; }
    part rack : Rack {
        part :>> board { part :>> pin; }
    }
}
""") == []


def test_issue_215_deep_nesting_chain():
    """Three levels of nested redefinitions keep the type in view."""
    assert _undefined("""
package P {
    part def Board { part pin; }
    part def Rack {
        part slot { part board : Board; }
    }
    part rack : Rack {
        part :>> slot {
            part :>> board { part :>> pin { part :>> pin; } }
        }
    }
}
""") == []


def test_issue_215_member_of_the_redefinition_body_type_is_known():
    """Members beyond the first one resolve too (``Board`` declares both)."""
    assert _undefined("""
package P {
    part def Board { part pin; part pad; }
    part def Rack {
        part slot { part board : Board; }
    }
    part rack : Rack {
        part :>> slot {
            part :>> board {
                part :>> pin;
                part :>> pad;
            }
        }
    }
}
""") == []


def test_issue_215_unrelated_name_in_redefinition_body_still_flags():
    """Control: a name on neither the type nor any import stays undefined."""
    assert _undefined("""
package P {
    part def Board { part pin; }
    part def Rack {
        part slot { part board : Board; }
    }
    part rack : Rack {
        part :>> slot {
            part :>> board { part :>> socket; }
        }
    }
}
""") == ["socket"]


def test_issue_215_plain_usage_body_is_unchanged():
    """Control: a non-redefinition nesting of usages behaves as before."""
    assert _undefined("""
package P {
    part def Board { part pin; }
    part rack : Board {
        part :>> pin;
    }
}
""") == []
