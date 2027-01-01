"""Issue #254: analyze() must check calc invocation argument counts.

``calc def`` bodies declare ``in``/``inout`` parameters that bind a call's
positional arguments (``Evaluator._bind_calc_args``); ``out`` and ``return``
members never bind, and parameters written with a default are optional.
analyze() reported nothing when a call passed the wrong number of
arguments — the defect was silent for call sites in constraint bodies,
attribute defaults, and nested part bodies alike.
"""

import pytest
import sysmlpy


def _arity_issues(model):
    return [
        i
        for i in sysmlpy.analyze(model, style_checks=False)
        if i.code in ("CALC_MISSING_ARGUMENTS", "CALC_EXCESS_ARGUMENTS")
    ]


def test_too_few_and_too_many_fire():  # issue-body snippet (probe: 2 codes)
    model = sysmlpy.loads(
        "package P {\n"
        "    calc def Add {\n"
        "        in a : Integer;\n"
        "        in b : Integer;\n"
        "        return z : Integer = a + b;\n"
        "    }\n"
        "    assert constraint Less { Add(1) > 0 }\n"
        "    assert constraint More { Add(1, 2, 3) > 0 }\n"
        "}"
    )
    issues = _arity_issues(model)
    codes = sorted(i.code for i in issues)
    assert codes == ["CALC_EXCESS_ARGUMENTS", "CALC_MISSING_ARGUMENTS"], [
        i.message for i in issues
    ]


def test_exact_arity_is_clean():  # add(1, 2) == 3 must pass silently
    model = sysmlpy.loads(
        "package P {\n"
        "    calc def Add {\n"
        "        in a : Integer;\n"
        "        in b : Integer;\n"
        "        return z : Integer = a + b;\n"
        "    }\n"
        "    assert constraint OK { Add(1, 2) == 3 }\n"
        "}"
    )
    assert _arity_issues(model) == []


def test_defaulted_parameter_is_optional():  # in b : Integer = 5, Add(1) OK
    model = sysmlpy.loads(
        "package P {\n"
        "    calc def Add5 {\n"
        "        in a : Integer;\n"
        "        in b : Integer = 5;\n"
        "        return z : Integer = a + b;\n"
        "    }\n"
        "    part p {\n"
        "        attribute y = Add5(1);\n"
        "    }\n"
        "}"
    )
    assert _arity_issues(model) == []


def test_defaulted_parameter_still_binds_up_to_max():
    # A defaulted parameter may be supplied too — Add5(1, 2) is legal.
    model = sysmlpy.loads(
        "package P {\n"
        "    calc def Add5 {\n"
        "        in a : Integer;\n"
        "        in b : Integer = 5;\n"
        "        return z : Integer = a + b;\n"
        "    }\n"
        "    assert constraint OK { Add5(1, 2) == 7 }\n"
        "}"
    )
    assert _arity_issues(model) == []


def test_return_parameter_excluded_from_max():
    # `return z` binds the RESULT, never an argument: the call site
    # must be judged against the in-parameters only.
    model = sysmlpy.loads(
        "package P {\n"
        "    calc def Three {\n"
        "        return z : Integer = 3;\n"
        "    }\n"
        "    assert constraint Over { Three(1) > 0 }\n"
        "}"
    )
    issues = _arity_issues(model)
    assert len(issues) == 1, [i.message for i in issues]
    assert issues[0].code == "CALC_EXCESS_ARGUMENTS"
    assert "0" in issues[0].message and "1" in issues[0].message


def test_out_parameter_excluded_inout_counts():
    # `inout w` binds (counts) at the call site; `out v` does not.
    model = sysmlpy.loads(
        "package P {\n"
        "    calc def InOut {\n"
        "        inout w : Integer;\n"
        "        out v : Integer;\n"
        "        w = 1;\n"
        "    }\n"
        "    part p {\n"
        "        attribute x = InOut(1);\n"
        "        attribute y = InOut(1, 2);\n"
        "    }\n"
        "}"
    )
    issues = _arity_issues(model)
    excess = [i for i in issues if i.code == "CALC_EXCESS_ARGUMENTS"]
    assert len(excess) == 1, [i.message for i in issues]
    assert "at most 1" in excess[0].message


def test_qualified_target_counts():
    # Q::g(0 args) against `calc def g { in a : Integer; }` is too few.
    model = sysmlpy.loads(
        "package P {\n"
        "    package Q {\n"
        "        calc def G {\n"
        "            in a : Integer;\n"
        "            return z : Integer = a;\n"
        "        }\n"
        "    }\n"
        "    assert constraint Wrong { Q::G() > 0 }\n"
        "}"
    )
    issues = _arity_issues(model)
    assert len(issues) == 1, [i.message for i in issues]
    assert issues[0].code == "CALC_MISSING_ARGUMENTS"
    assert issues[0].reference == "Q::G"


def test_nested_part_body_reported():
    # The default value feature `y = Add(1)` inside `part p` counts too.
    model = sysmlpy.loads(
        "package P {\n"
        "    calc def Add {\n"
        "        in a : Integer;\n"
        "        in b : Integer;\n"
        "        return z : Integer = a + b;\n"
        "    }\n"
        "    part p {\n"
        "        attribute y = Add(1);\n"
        "    }\n"
        "}"
    )
    issues = _arity_issues(model)
    assert len(issues) == 1, [i.message for i in issues]
    assert issues[0].code == "CALC_MISSING_ARGUMENTS"
    assert "2" in issues[0].message and "1" in issues[0].message
