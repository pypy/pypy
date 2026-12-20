""" The purpose of this test file is to do bounded model checking of the
IntBound methods with Z3.

The approach is to generate random bounds, then perform operations on them, and
ask Z3 whether the resulting bound is a sound approximation of the result.
"""

from __future__ import print_function

import pytest
import sys
import time
import gc
import operator

from rpython.rlib.rarithmetic import LONG_BIT, r_uint, intmask, ovfcheck
from rpython.jit.metainterp.optimizeopt.intutils import (
    IntBound,
    unmask_one,
    unmask_zero,
    next_pow2_m1,
    _min_or, _max_or, _unsigned_xor_range,
    lowest_set_bit_only,
    leading_zeros_mask,
    flip_msb,
    msbonly,
    same_sign,
    tnum_add,
    tnum_join,
)
from rpython.jit.metainterp.optimize import InvalidLoop

from rpython.jit.metainterp.optimizeopt.test.test_intbound import knownbits_and_bound_with_contained_number

from rpython.jit.metainterp.optimizeopt.test.test_z3checktests import z3_pymod, z3_pydiv

try:
    import z3
    from hypothesis import given, strategies, assume, example
except ImportError:
    pytest.skip("please install z3 (z3-solver on pypi) and hypothesis",
                allow_module_level=True)

def BitVecVal(value):
    return z3.BitVecVal(value, LONG_BIT)

def BitVec(name):
    return z3.BitVec(name, LONG_BIT)

def z3_with_reduced_bitwidth(width):
    def dec(test):
        assert test.func_name.endswith("logic") # doesn't work for code in intutils.py
        def newtest(*args, **kwargs):
            global LONG_BIT, MAXINT, MININT
            old_value = LONG_BIT
            LONG_BIT = width
            MAXINT = 2 ** (LONG_BIT - 1) - 1
            MININT = -2 ** (LONG_BIT - 1)
            try:
                return test(*args, **kwargs)
            finally:
                LONG_BIT = old_value
                MAXINT = sys.maxsize
                MININT = -sys.maxsize - 1
        newtest.func_name = test.func_name + "_wrapped"
        return newtest
    return dec

MAXINT = sys.maxsize
MININT = -sys.maxsize - 1

uints = strategies.builds(
    r_uint,
    strategies.integers(min_value=0, max_value=2**LONG_BIT - 1)
)

ints = strategies.builds(
    lambda x: intmask(r_uint(x)),
    strategies.integers(min_value=0, max_value=2**LONG_BIT - 1)
)

bounds = strategies.builds(
    lambda tup: tup[0],
    knownbits_and_bound_with_contained_number
)

varname_counter = 0

def z3_tnum_condition(variable, tvalue, tmask):
    if isinstance(tvalue, r_uint):
        tvalue = BitVecVal(tvalue)
    if isinstance(tmask, r_uint):
        tmask = BitVecVal(tmask)
    return variable & ~tmask == tvalue

def z3_tvalue_tmask_are_valid(tvalue, tmask):
    return tvalue & ~tmask == tvalue

def z3_tnum_subset(a, b):
    """Every bit fixed by b must also be fixed to the same value by a."""
    av, am = a
    bv, bm = b
    return z3.And((am & ~bm) == 0, (av & ~bm) == bv)

def to_z3(bound, variable=None):
    global varname_counter
    if variable is None:
        variable = BitVec("bv%s" % (varname_counter, ))
        varname_counter += 1
    components = []
    if bound.upper < MAXINT:
        components.append(variable <= BitVecVal(bound.upper))
    if bound.lower > MININT:
        components.append(variable >= BitVecVal(bound.lower))
    if bound.tmask != r_uint(-1): # all unknown:
        components.append(z3_tnum_condition(variable, bound.tvalue, bound.tmask))
    if len(components) == 1:
        return variable, components[0]
    if len(components) == 0:
        return variable, z3.BoolVal(True)
    return variable, z3.And(*components)

class CheckError(Exception):
    pass


premise_solver = z3.Solver()
solver = z3.Solver()


def prove_implies(*args, **kwargs):
    """Prove an implication without a solver timeout; unknown is a failure."""
    if 'conclusion' not in kwargs:
        raise TypeError("prove_implies() requires an explicit conclusion= argument")
    conclusion = kwargs.pop('conclusion')
    return prove(z3.Implies(z3.And(*args), conclusion), **kwargs)

def check_implies(*args, **kwargs):
    """Model-check a generated case, allowing inconclusive solver timeouts."""
    if 'conclusion' not in kwargs:
        raise TypeError("check_implies() requires an explicit conclusion= argument")
    conclusion = kwargs.pop('conclusion')
    return _check(z3.Implies(z3.And(*args), conclusion), use_timeout=True, **kwargs)

def teardown_function(function):
    # z3 doesn't add enough memory pressure, just collect after every function
    # to counteract
    gc.collect()

def prove(cond, premise_witness=()):
    return _check(cond, use_timeout=False, premise_witness=premise_witness)

def _check(cond, use_timeout, premise_witness=()):
    if z3.is_implies(cond):
        premises = cond.arg(0)
        premise_solver.reset()
        # Generated tests can supply contained values to avoid an expensive
        # search for a witness. The main proof still uses symbolic operands.
        result = premise_solver.check(z3.substitute(premises, *premise_witness))
        assert result != z3.unsat, "Proof premises are unsatisfiable: %s" % premises
        assert result == z3.sat, "Could not establish satisfiable proof premises (%s): %s" % (
            premise_solver.reason_unknown(), premises)
    # Reset a separate solver so the main proof does not reuse the premise
    # query's incremental solving state.
    solver.reset()
    solver.set("timeout", pytest.config.option.z3timeout if use_timeout else 0)
    z3res = solver.check(z3.Not(cond))
    if z3res == z3.unsat:
        pass
    elif z3res == z3.unknown:
        assert use_timeout, "Could not prove (%s): %s" % (solver.reason_unknown(), cond)
        print("inconclusive (%s)" % solver.reason_unknown(), cond)
    elif z3res == z3.sat:
        # not possible to prove!
        global model
        model = solver.model()
        raise CheckError(cond, model)


@pytest.mark.parametrize('implies', [prove_implies, check_implies])
def test_implies_requires_explicit_conclusion(implies):
    x = BitVec('x')
    with pytest.raises(TypeError, match='explicit conclusion='):
        implies(x == 1, x > 0)
    bound = make_z3_intbounds_instance('bound')
    with pytest.raises(TypeError, match='explicit conclusion='):
        bound.prove_implies(bound.lower <= bound.upper)


def test_bound_proof_explicit_conclusion():
    bound = make_z3_intbounds_instance('bound')
    bound.prove_implies(conclusion=bound)
    bound.prove_implies(conclusion=bound.lower <= bound.upper)


@pytest.mark.parametrize('conclusion', [True, False])
@pytest.mark.parametrize('implies', [prove_implies, check_implies])
def test_prove_rejects_unsatisfiable_premises(conclusion, implies):
    x = BitVec('x')
    with pytest.raises(AssertionError):
        implies(x < 0, x >= 0, conclusion=conclusion)
    with pytest.raises(AssertionError):
        prove(z3.Implies(x < x, conclusion))


@pytest.mark.parametrize('implies', [prove_implies, check_implies])
def test_implies_satisfiable_premises(implies):
    x = BitVec('x')
    implies(x == 1, conclusion=x > 0)
    with pytest.raises(CheckError):
        implies(x == 1, conclusion=x < 0)


def test_bound_proof_rejects_unsatisfiable_premises():
    bound = make_z3_intbounds_instance('bound')
    with pytest.raises(AssertionError):
        bound.prove_implies(bound.lower < bound.lower, conclusion=True)


@pytest.mark.parametrize('implies', [prove_implies, check_implies])
def test_premise_witness(implies):
    x = BitVec('x')
    witness = [(x, BitVecVal(1))]
    implies(x > 0, conclusion=x >= 1, premise_witness=witness)
    with pytest.raises(AssertionError):
        implies(x < 0, conclusion=True, premise_witness=witness)
    # A witness establishes applicability, not the conclusion for all values.
    with pytest.raises(CheckError):
        implies(x > 0, conclusion=x == 1, premise_witness=witness)


def test_proof_and_model_check_timeout_policy(monkeypatch):
    class UnknownSolver(object):
        def reset(self):
            pass
        def set(self, name, value):
            assert name == 'timeout'
            self.timeout = value
        def check(self, condition):
            return z3.unknown
        def reason_unknown(self):
            return 'test unknown result'

    unknown_solver = UnknownSolver()
    monkeypatch.setitem(globals(), 'solver', unknown_solver)
    monkeypatch.setattr(pytest.config.option, 'z3timeout', 123)
    x = BitVec('x')
    with pytest.raises(AssertionError, match='Could not prove'):
        prove_implies(x == 1, conclusion=x > 0)
    assert unknown_solver.timeout == 0
    check_implies(x == 1, conclusion=x > 0)
    assert unknown_solver.timeout == 123

@given(bounds, bounds)
def test_add(b1, b2):
    b3 = b1.add_bound(b2)
    var1, formula1 = to_z3(b1)
    var2, formula2 = to_z3(b2)
    var3, formula3 = to_z3(b3, var1 + var2)
    check_implies(formula1, formula2, conclusion=formula3)

@given(bounds, bounds)
def test_add_bound_cannot_overflow(b1, b2):
    bound = b1.add_bound_cannot_overflow(b2)
    assume(bound)
    var1, formula1 = to_z3(b1)
    var2, formula2 = to_z3(b2)
    m = z3.SignExt(LONG_BIT, var1) + z3.SignExt(LONG_BIT, var2)
    no_ovf = m == z3.SignExt(LONG_BIT, var1 + var2)
    check_implies(formula1, formula2, conclusion=no_ovf)

@given(knownbits_and_bound_with_contained_number,
       knownbits_and_bound_with_contained_number)
def test_add_bound_no_overflow(left, right):
    b1, x = left
    b2, y = right
    # Keep a concrete witness that the no-overflow premise is satisfiable.
    assume(MININT <= x + y <= MAXINT)
    b3 = b1.add_bound_no_overflow(b2)
    var1, formula1 = to_z3(b1)
    var2, formula2 = to_z3(b2)
    var3, formula3 = to_z3(b3, var1 + var2)
    m = z3.SignExt(LONG_BIT, var1) + z3.SignExt(LONG_BIT, var2)
    no_ovf = m == z3.SignExt(LONG_BIT, var1 + var2)
    check_implies(formula1, formula2, no_ovf, conclusion=formula3,
                  premise_witness=[(var1, BitVecVal(x)), (var2, BitVecVal(y))])

@given(bounds, bounds)
def test_sub(b1, b2):
    b3 = b1.sub_bound(b2)
    var1, formula1 = to_z3(b1)
    var2, formula2 = to_z3(b2)
    var3, formula3 = to_z3(b3, var1 - var2)
    check_implies(formula1, formula2, conclusion=formula3)

@given(bounds, bounds)
def test_sub_bound_cannot_overflow(b1, b2):
    bound = b1.sub_bound_cannot_overflow(b2)
    assume(bound)
    var1, formula1 = to_z3(b1)
    var2, formula2 = to_z3(b2)
    m = z3.SignExt(LONG_BIT, var1) - z3.SignExt(LONG_BIT, var2)
    no_ovf = m == z3.SignExt(LONG_BIT, var1 - var2)
    check_implies(formula1, formula2, conclusion=no_ovf)

@given(knownbits_and_bound_with_contained_number,
       knownbits_and_bound_with_contained_number)
def test_sub_bound_no_overflow(left, right):
    b1, x = left
    b2, y = right
    assume(MININT <= x - y <= MAXINT)
    b3 = b1.sub_bound_no_overflow(b2)
    var1, formula1 = to_z3(b1)
    var2, formula2 = to_z3(b2)
    var3, formula3 = to_z3(b3, var1 - var2)
    m = z3.SignExt(LONG_BIT, var1) - z3.SignExt(LONG_BIT, var2)
    no_ovf = m == z3.SignExt(LONG_BIT, var1 - var2)
    check_implies(formula1, formula2, no_ovf, conclusion=formula3,
                  premise_witness=[(var1, BitVecVal(x)), (var2, BitVecVal(y))])

@given(bounds, bounds)
def test_mul(b1, b2):
    b3 = b1.mul_bound(b2)
    var1, formula1 = to_z3(b1)
    var2, formula2 = to_z3(b2)
    var3, formula3 = to_z3(b3, var1 * var2)
    check_implies(formula1, formula2, conclusion=formula3)

@given(bounds, bounds)
def test_mul_bound_cannot_overflow(b1, b2):
    bound = b1.mul_bound_cannot_overflow(b2)
    if bound:
        var1, formula1 = to_z3(b1)
        var2, formula2 = to_z3(b2)
        m = z3.SignExt(LONG_BIT, var1) * z3.SignExt(LONG_BIT, var2)
        no_ovf = m == z3.SignExt(LONG_BIT, var1 * var2)
        check_implies(formula1, formula2, conclusion=no_ovf)

@given(knownbits_and_bound_with_contained_number,
       knownbits_and_bound_with_contained_number)
def test_mul_bound_no_overflow(left, right):
    b1, x = left
    b2, y = right
    assume(MININT <= x * y <= MAXINT)
    b3 = b1.mul_bound_no_overflow(b2)
    var1, formula1 = to_z3(b1)
    var2, formula2 = to_z3(b2)
    var3, formula3 = to_z3(b3, var1 * var2)
    m = z3.SignExt(LONG_BIT, var1) * z3.SignExt(LONG_BIT, var2)
    no_ovf = m == z3.SignExt(LONG_BIT, var1 * var2)
    check_implies(formula1, formula2, no_ovf, conclusion=formula3,
                  premise_witness=[(var1, BitVecVal(x)), (var2, BitVecVal(y))])

@given(bounds)
def test_neg(b1):
    b2 = b1.neg_bound()
    var1, formula1 = to_z3(b1)
    var2, formula2 = to_z3(b2, -var1)
    check_implies(formula1, conclusion=formula2)

@given(bounds, bounds)
def test_known(b1, b2):
    var1, formula1 = to_z3(b1)
    var2, formula2 = to_z3(b2)
    if b1.known_lt(b2):
        check_implies(formula1, formula2, conclusion=var1 < var2)
    if b1.known_gt(b2):
        check_implies(formula1, formula2, conclusion=var1 > var2)
    if b1.known_le(b2):
        check_implies(formula1, formula2, conclusion=var1 <= var2)
    if b1.known_ge(b2):
        check_implies(formula1, formula2, conclusion=var1 >= var2)
    if b1.known_ne(b2):
        check_implies(formula1, formula2, conclusion=var1 != var2)

@given(bounds, bounds)
def test_mod(b1, b2):
    assume(not b2.known_eq_const(0))
    b3 = b1.mod_bound(b2)
    print(b1, b2, b3)
    var1, formula1 = to_z3(b1)
    var2, formula2 = to_z3(b2)
    var3, nonzero = z3_pymod_nonzero(var1, var2)
    _, formula3 = to_z3(b3, var3)
    check_implies(formula1, formula2, nonzero, conclusion=formula3)


@pytest.mark.parametrize('method,operation', [
    ('lshift_bound', operator.lshift), ('rshift_bound', operator.rshift),
    ('urshift_bound', z3.LShR),
])
@given(b1=bounds, b2=bounds)
@example(b1=IntBound(10, 20), b2=IntBound.from_constant(1))
@example(b1=IntBound(-20, -10), b2=IntBound.from_constant(1))
@example(b1=IntBound(-10, 20), b2=IntBound.from_constant(0))
@example(b1=IntBound(-10, 20), b2=IntBound.from_constant(LONG_BIT - 1))
@example(b1=IntBound(-10, 20), b2=IntBound.from_constant(LONG_BIT))
@example(b1=IntBound(10, 20), b2=IntBound.from_constant(-1))
@example(b1=IntBound(10, 20), b2=IntBound(1, 2))
@example(b1=IntBound.from_constant(-2), b2=IntBound.from_constant(LONG_BIT))
@example(b1=IntBound.from_constant(2), b2=IntBound.from_constant(LONG_BIT))
def test_shift_bound(method, operation, b1, b2):
    b3 = getattr(b1, method)(b2)
    var1, formula1 = to_z3(b1)
    var2, formula2 = to_z3(b2)
    _, formula3 = to_z3(b3, operation(var1, var2))
    check_implies(formula1, formula2, conclusion=formula3)


# ____________________________________________________________
# boolean operations

@given(bounds, bounds)
def test_and(b1, b2):
    b3 = b1.and_bound(b2)
    var1, formula1 = to_z3(b1)
    var2, formula2 = to_z3(b2)
    var3, formula3 = to_z3(b3, var1 & var2)
    check_implies(formula1, formula2, conclusion=formula3)

@given(bounds, bounds)
def test_or(b1, b2):
    b3 = b1.or_bound(b2)
    var1, formula1 = to_z3(b1)
    var2, formula2 = to_z3(b2)
    var3, formula3 = to_z3(b3, var1 | var2)
    check_implies(formula1, formula2, conclusion=formula3)

@given(bounds, bounds)
def test_xor(b1, b2):
    b3 = b1.xor_bound(b2)
    var1, formula1 = to_z3(b1)
    var2, formula2 = to_z3(b2)
    var3, formula3 = to_z3(b3, var1 ^ var2)
    check_implies(formula1, formula2, conclusion=formula3)

@given(ints, ints, ints, ints)
def test_bitwise_range_endpoints(a, b, c, d):
    # Only interval constraints on the inputs: the signed endpoints must
    # both be attainable, including after the IntBound constructor shrinks.
    lhs = IntBound(min(a, b), max(a, b))
    rhs = IntBound(min(c, d), max(c, d))
    x, y = z3.BitVecs('x y', LONG_BIT)
    s = z3.Solver()
    s.add(lhs.lower <= x, x <= lhs.upper, rhs.lower <= y, y <= rhs.upper)
    for result, bound in [(x & y, lhs.and_bound(rhs)),
                          (x | y, lhs.or_bound(rhs)),
                          (x ^ y, lhs.xor_bound(rhs))]:
        assert s.check(result == bound.lower) == z3.sat
        assert s.check(result == bound.upper) == z3.sat
        assert s.check(z3.Or(result < bound.lower, result > bound.upper)) == z3.unsat


@given(bounds)
def test_signext(b1):
    x, premise = to_z3(b1)
    for numbytes in (1, 2, 4):
        width = numbytes * 8
        result = z3.SignExt(LONG_BIT - width, z3.Extract(width - 1, 0, x))
        _, conclusion = to_z3(b1.signext_bound(numbytes), result)
        check_implies(premise, conclusion=conclusion)

@given(bounds)
def test_invert(b1):
    b2 = b1.invert_bound()
    var1, formula1 = to_z3(b1)
    var2, formula2 = to_z3(b2, ~var1)
    check_implies(formula1, conclusion=formula2)


# ____________________________________________________________
# shrinking

@given(ints, ints)
def test_shrink_bounds_to_knownbits(x, y):
    x, y = sorted([x, y])
    b = IntBound(x, y, do_shrinking=False)
    var1, formula1 = to_z3(b)
    b.shrink()
    var1, formula2 = to_z3(b, var1)
    check_implies(formula1, conclusion=formula2)

@given(uints, uints)
def test_shrink_knownbits_to_bounds(x, y):
    b = IntBound(tvalue=x & ~y, tmask=y, do_shrinking=False)
    var1, formula1 = to_z3(b)
    b.shrink()
    var1, formula2 = to_z3(b, var1)
    check_implies(formula1, conclusion=formula2)

@given(ints, ints, uints, uints)
def test_shrink_mixed(x, y, value, tmask):
    print(x, y, value, tmask)
    x, y = sorted([x, y])
    b = IntBound(x, y, value & ~tmask, tmask, do_shrinking=False)
    var1, formula1 = to_z3(b)
    # check that b contains values before we shrink
    solver = z3.Solver()
    assume(solver.check(formula1) == z3.sat)
    b.shrink()
    var1, formula2 = to_z3(b, var1)
    check_implies(formula1, conclusion=formula2)

# ____________________________________________________________
# explicit proofs of some of the helpers

def test_prove_next_pow2_m1():
    x = BitVec('x')
    res = next_pow2_m1(x)
    # it's a power of 2 - 1
    prove(res & (res + 1) == 0)
    # it's bigger than x
    prove(
        z3.BV2Int(res) + 1 >= z3.BV2Int(x)
    )

def test_prove_lowest_set_bit_only():
    x = BitVec('x')
    res = lowest_set_bit_only(x)
    prove_implies(
        x != 0,
        conclusion=popcount64(res) == 1
    )
    prove_implies(
        x == 0,
        conclusion=res == 0,
    )
    # do it the pedestrian way: if a bit is set, then the bits with lower
    # indexes must be 0
    conditions = []
    for i in range(LONG_BIT):
        for j in range(i):
            cond = z3.Implies(z3.Extract(i, i, res) == 1, z3.Extract(j, j, res) == 0)
            conditions.append(cond)

    prove(
        z3.And(*conditions)
    )

# ____________________________________________________________
# explicit proofs of IntBound logic/code

def make_z3_bound_and_tnum(name):
    """ make a z3 knownbits number and bounds.
    return values are:
    - variable, corresponding to the concrete value
    - lower, a variable corresponding to the lower bound
    - upper, a variable corresponding to the upper bound
    - tvalue and tmask, corresponding to the abstract value
    - formula, which is the precondition that tvalue and tmask are well-formed,
      that lower <= upper, and that the four variables are a valid abstraction
      of the concrete value
    """
    variable = BitVec(name)
    tvalue = BitVec(name + "_tvalue")
    tmask = BitVec(name + "_tmask")
    upper = BitVec(name + "_upper")
    lower = BitVec(name + "_lower")
    formula = z3.And(
        z3_tnum_condition(variable, tvalue, tmask),
        lower <= variable,
        variable <= upper
    )
    return variable, lower, upper, tvalue, tmask, formula

def popcount64(w):
    w -= (w >> 1) & 0x5555555555555555
    w = (w & 0x3333333333333333) + ((w >> 2) & 0x3333333333333333)
    w = (w + (w >> 4)) & 0x0f0f0f0f0f0f0f0f
    return ((w * 0x0101010101010101) >> 56) & 0xff

def test_popcount64():
    assert popcount64(1 << 60) == 1
    assert popcount64((1 << 60) + 5) == 3
    assert popcount64((1 << 63) + 0b11010110111) == 9

def z3_add_overflow(a, b):
    result = a + b
    result_wide = z3.SignExt(LONG_BIT, a) + z3.SignExt(LONG_BIT, b)
    no_ovf = result_wide == z3.SignExt(LONG_BIT, result)
    return result, no_ovf

def z3_sub_overflow(a, b):
    result = a - b
    result_wide = z3.SignExt(LONG_BIT, a) - z3.SignExt(LONG_BIT, b)
    no_ovf = result_wide == z3.SignExt(LONG_BIT, result)
    return result, no_ovf

def z3_mul_overflow(a, b):
    result = a * b
    result_wide = z3.SignExt(LONG_BIT, a) * z3.SignExt(LONG_BIT, b)
    no_ovf = result_wide == z3.SignExt(LONG_BIT, result)
    return result, no_ovf

# debugging functions to understand the counterexamples

def s(p):
    if p.sort() == z3.BoolSort():
        print(model.evaluate(p))
    else:
        print(hex(model.evaluate(p).as_signed_long()))

def u(p):
    print("r_uint(%s)" % bin(model.evaluate(p).as_long()))

class Z3IntBound(IntBound):
    def __init__(self, lower, upper, tvalue, tmask, concrete_variable=None):
        self.lower = lower
        self.upper = upper
        self.tvalue = tvalue
        self.tmask = tmask

        self.concrete_variable = concrete_variable

    @staticmethod
    def new(lower, upper, tvalue, tmask):
        return Z3IntBound(lower, upper, tvalue, tmask)

    @staticmethod
    def from_knownbits(tvalue, tmask):
        # compute lower and upper bound like shrinking does it
        res = Z3IntBound(None, None, tvalue, tmask)
        res.lower = res._get_minimum_signed_by_knownbits()
        res.upper = res._get_maximum_signed_by_knownbits()
        return res

    @staticmethod
    def from_constant(const):
        if isinstance(const, int):
            const = BitVecVal(const)
        res = Z3IntBound(const, const, const, 0)
        return res

    @staticmethod
    def _signext_uint(x, numbytes):
        width = numbytes * 8
        return z3.SignExt(LONG_BIT - width, z3.Extract(width - 1, 0, x))

    @staticmethod
    def intmask(x):
        # casts from unsigned to signed don't actually matter to Z3
        return x

    @staticmethod
    def r_uint(x):
        # casts from unsigned to signed don't actually matter to Z3
        return x

    @staticmethod
    def _add_check_overflow(a, b, default):
        result, no_ovf = z3_add_overflow(a, b)
        return z3.If(no_ovf, result, default)

    @staticmethod
    def _sub_check_overflow(a, b, default):
        result, no_ovf = z3_sub_overflow(a, b)
        return z3.If(no_ovf, result, default)

    @staticmethod
    def _urshift(a, b):
        return z3.LShR(a, b)

    def __repr__(self):
        more = ''
        if self.concrete_variable is not None:
            more = ', concrete_variable=%s' % (self.concrete_variable, )
        return "<Z3IntBound lower=%s, upper=%s, tvalue=%s, tmask=%s%s>" % (
            self.lower, self.upper, self.tvalue, self.tmask, more)
    __str__ = __repr__

    # ____________________________________________________________
    # reimplementations of methods with control flow that Z3 doesn't support

    def _known_same_sign(self, other):
        return z3.Or(
            z3.And(self.known_nonnegative(), other.known_nonnegative()),
            z3.And(self.known_lt_const(0), other.known_lt_const(0)))

    def known_unsigned_lt(self, other):
        return z3.Or(
            z3.And(self._known_same_sign(other), self.known_lt(other)),
            z3.ULT(self.get_maximum_unsigned_by_knownbits(),
                   other.get_minimum_unsigned_by_knownbits()))

    def known_unsigned_le(self, other):
        return z3.Or(
            z3.And(self._known_same_sign(other), self.known_le(other)),
            z3.ULE(self.get_maximum_unsigned_by_knownbits(),
                   other.get_minimum_unsigned_by_knownbits()))

    def add_bound(self, other):
        lower, no_ovf_lower = z3_add_overflow(self.lower, other.lower)
        upper, no_ovf_upper = z3_add_overflow(self.upper, other.upper)
        result_lower = z3.If(z3.And(no_ovf_lower, no_ovf_upper),
                             lower, MININT)
        result_upper = z3.If(z3.And(no_ovf_lower, no_ovf_upper),
                             upper, MAXINT)
        tvalue, tmask = self._tnum_add(other)
        return Z3IntBound(result_lower, result_upper, tvalue, tmask)

    def add_bound_cannot_overflow(self, other):
        lower, no_ovf_lower = z3_add_overflow(self.lower, other.lower)
        upper, no_ovf_upper = z3_add_overflow(self.upper, other.upper)
        return z3.And(no_ovf_lower, no_ovf_upper)

    def sub_bound_cannot_overflow(self, other):
        lower, no_ovf_lower = z3_sub_overflow(self.lower, other.upper)
        upper, no_ovf_upper = z3_sub_overflow(self.upper, other.lower)
        return z3.And(no_ovf_lower, no_ovf_upper)

    def lshift_bound_cannot_overflow(self, other):
        _, no_ovf1 = z3_lshift_overflow(self.lower, other.lower)
        _, no_ovf2 = z3_lshift_overflow(self.lower, other.upper)
        _, no_ovf3 = z3_lshift_overflow(self.upper, other.lower)
        _, no_ovf4 = z3_lshift_overflow(self.upper, other.upper)
        return z3.And(other.lower >= 0, other.upper < LONG_BIT,
                      no_ovf1, no_ovf2, no_ovf3, no_ovf4)

    def is_constant(self):
        return z3.And(self.lower == self.upper, self.tmask == 0)

    def is_bool(self):
        return z3.And(0 <= self.lower, self.upper <= 1)

    def known_eq_const(self, value):
        return z3.If(self.is_constant(), self.lower == value, False)

    def get_constant_int(self):
        unknown = z3.FreshConst(z3.BitVecSort(LONG_BIT), 'get_constant_int')
        return z3.If(self.is_constant(), self.lower, unknown)

    def signext_bound(self, numbytes):
        numbits = numbytes * 8
        if numbits == LONG_BIT:
            return self.clone()
        signbit = BitVecVal(1 << (numbits - 1))
        tvalue = self._signext_uint(self.tvalue, numbytes)
        tmask = self._signext_uint(self.tmask, numbytes)
        slower = self._signext_uint(self.lower, numbytes)
        supper = self._signext_uint(self.upper, numbytes)
        monotonic = z3.And(slower <= supper,
                           z3.ULT(self.upper - self.lower,
                                  BitVecVal(1) << numbits))
        return Z3IntBound(z3.If(monotonic, slower, -signbit),
                          z3.If(monotonic, supper, signbit - 1),
                          tvalue, tmask)
    # ____________________________________________________________

    def z3_formula(self, variable=None, must_be_minimal=False):
        """ return the Z3 condition that:
        - self is well-formed
        - variable (or self.concrete_variable) is an element of the set
          described by self
        """
        if variable is None:
            variable = self.concrete_variable
            assert variable is not None
        result = z3.And(
            # is the tnum well-formed? ie are the unknown bits in tvalue set to 0?
            self.tvalue & ~self.tmask == self.tvalue,
            # does variable fulfill the conditions imposed by tvalue and tmask?
            z3_tnum_condition(variable, self.tvalue, self.tmask),
            # does variable fulfill the conditions of the bounds?
            self.lower <= variable,
            variable <= self.upper,
        )
        if must_be_minimal:
            tvalue, tmask, valid = self._tnum_improve_knownbits_by_bounds()
            result = z3.And(
                valid,
                self.tvalue == tvalue,
                self.tmask == tmask,
                result
            )
        return result

    def convert_to_concrete(self, model):
        """ A helper function that can be used to turn a Z3 counterexample into an
        IntBound instance to understand it better. """
        v = r_uint(model.evaluate(self.tvalue).as_long())
        m = r_uint(model.evaluate(self.tmask).as_long())
        l = model.evaluate(self.lower).as_signed_long()
        u = model.evaluate(self.upper).as_signed_long()
        return IntBound(l, u, v, m, do_shrinking=False)

    def prove_implies(self, *args, **kwargs):
        if 'conclusion' not in kwargs:
            raise TypeError("prove_implies() requires an explicit conclusion= argument")
        conclusion = kwargs.pop('conclusion')
        if isinstance(conclusion, Z3IntBound):
            conclusion = conclusion.z3_formula()
        formula_args = [(arg.z3_formula() if isinstance(arg, Z3IntBound) else arg)
                        for arg in (self, ) + args]
        try:
            prove_implies(
                *formula_args,
                conclusion=conclusion,
                **kwargs
            )
        except CheckError as e:
            model = e.args[1]
            example_self = self.convert_to_concrete(model)
            print("ERROR", args)
            print("COUNTEREXAMPLE", example_self)
            assert 0

def make_z3_intbounds_instance(name, concrete_variable=None):
    if concrete_variable is None:
        variable = BitVec(name + "_concrete")
    else:
        variable = concrete_variable
    tvalue = BitVec(name + "_tvalue")
    tmask = BitVec(name + "_tmask")
    upper = BitVec(name + "_upper")
    lower = BitVec(name + "_lower")
    return Z3IntBound(lower, upper, tvalue, tmask, variable)

@pytest.mark.parametrize("numbytes", [1, 2, 4] + ([8] if LONG_BIT == 64 else []))
def test_prove_signext_bound_logic(numbytes):
    bound = make_z3_intbounds_instance('self')
    result = bound.signext_bound(numbytes)
    shift = LONG_BIT - numbytes * 8
    # Move the source sign bit to the top, then shift back arithmetically.
    concrete = (bound.concrete_variable << shift) >> shift
    bound.prove_implies(conclusion=result.z3_formula(concrete))


def test_prove_invert():
    bound = make_z3_intbounds_instance('self')
    b2 = bound.invert_bound()
    bound.prove_implies(
        conclusion=b2.z3_formula(~bound.concrete_variable),
    )

def test_prove_min_max_unsigned_by_knownbits():
    bound = make_z3_intbounds_instance('self')
    minimum = bound.get_minimum_unsigned_by_knownbits()
    bound.prove_implies(
        conclusion=z3.ULE(minimum, bound.concrete_variable),
    )
    maximum = bound.get_maximum_unsigned_by_knownbits()
    bound.prove_implies(
        conclusion=z3.ULE(bound.concrete_variable, maximum),
    )

def test_prove_min_max_signed_by_knownbits():
    bound = make_z3_intbounds_instance('self')
    minimum = bound._get_minimum_signed_by_knownbits()
    bound.prove_implies(
        conclusion=minimum <= bound.concrete_variable
    )
    bound.prove_implies(
        conclusion=z3_tnum_condition(minimum, bound.tvalue, bound.tmask),
    )

    maximum = bound._get_maximum_signed_by_knownbits()
    bound.prove_implies(
        conclusion=bound.concrete_variable <= maximum,
    )
    bound.prove_implies(
        conclusion=z3_tnum_condition(maximum, bound.tvalue, bound.tmask),
    )

# ____________________________________________________________
# bitwise operations

@pytest.mark.parametrize('method,operation', [
    ('_tnum_and', operator.and_), ('_tnum_or', operator.or_), ('_tnum_xor', operator.xor),
])
def test_prove_bitwise_knownbits(method, operation):
    b1 = make_z3_intbounds_instance('self')
    b2 = make_z3_intbounds_instance('other')
    value, mask = getattr(b1, method)(b2)
    result = operation(b1.concrete_variable, b2.concrete_variable)
    b1.prove_implies(b2, conclusion=z3.And(z3_tvalue_tmask_are_valid(value, mask),
                                           z3_tnum_condition(result, value, mask)))


@pytest.mark.parametrize('method', ['_tnum_or', '_tnum_xor'])
def test_prove_bitwise_bounds_implied_by_knownbits(method):
    b1 = make_z3_intbounds_instance('self')
    b2 = make_z3_intbounds_instance('other')
    result = Z3IntBound.from_knownbits(*getattr(b1, method)(b2))
    # For nonnegative operands, the known bits alone give this interval.
    upper = next_pow2_m1(b1.upper | b2.upper)
    prove_implies(b1.z3_formula(must_be_minimal=True),
                  b2.z3_formula(must_be_minimal=True),
                  b1.lower >= 0, b2.lower >= 0,
                  conclusion=z3.And(result.lower >= 0, result.upper <= upper))


def z3_crossing_interval_first(a, b, c, d):
    # Both range helpers swap operands if only the second interval crosses zero.
    return z3.Implies(z3.And(c < 0, d >= 0), z3.And(a < 0, b >= 0))


@pytest.fixture
def symbolic_or_range(monkeypatch):
    from rpython.jit.metainterp.optimizeopt import intutils
    # Run _min_or itself, replacing Python's max on symbolic signed words.
    monkeypatch.setattr(intutils, 'max', z3_max, raising=False)
    return z3_or_range


def z3_or_range(a, b, c, d):
    crossing = z3.And(a < 0, b >= 0)
    negative_rhs = z3.And(crossing, d < 0)
    last = z3.If(crossing, -1, b)
    lower = z3.If(z3.And(crossing, c < 0), z3_min(a, c), _min_or(a, last, c, d))
    a = z3.If(crossing, 0, a)
    first_rhs = z3.If(crossing, z3_max(c, 0), c)
    upper = _max_or(b, d, next_pow2_m1((a ^ b) | (first_rhs ^ d)))
    return z3.If(negative_rhs, c, lower), z3.If(negative_rhs, -1, upper)


def test_prove_unsigned_xor_range():
    a, b, c, d, x, y = z3.BitVecs('a b c d x y', LONG_BIT)
    lower, upper = _unsigned_xor_range(a, b, c, d)
    prove_implies(z3.ULE(a, x), z3.ULE(x, b), z3.ULE(c, y), z3.ULE(y, d),
                  conclusion=z3.And(z3.ULE(lower, x ^ y), z3.ULE(x ^ y, upper)))


def z3_xor_range(a, b, c, d):
    # Bias x and the result by the sign bit. Only the second interval needs splitting.
    signbit = 1 << (a.size() - 1)
    full_range = z3.Or(z3.And(a == -signbit, b == signbit - 1),
                       z3.And(c == -signbit, d == signbit - 1))
    a, b = a ^ signbit, b ^ signbit
    lo, hi = _unsigned_xor_range(a, b, c, d)
    neg_lo, neg_hi = _unsigned_xor_range(a, b, c, -1)
    pos_lo, pos_hi = _unsigned_xor_range(a, b, 0, d)
    split = z3.And(c < 0, d >= 0)
    lower = z3.If(split, z3_min(neg_lo ^ signbit, pos_lo ^ signbit), lo ^ signbit)
    upper = z3.If(split, z3_max(neg_hi ^ signbit, pos_hi ^ signbit), hi ^ signbit)
    return z3.If(full_range, -signbit, lower), z3.If(full_range, signbit - 1, upper)


def test_prove_or_range_logic(symbolic_or_range):
    a, b, c, d, x, y = z3.BitVecs('a b c d x y', LONG_BIT)
    lower, upper = symbolic_or_range(a, b, c, d)
    prove_implies(z3_crossing_interval_first(a, b, c, d), a <= x, x <= b, c <= y, y <= d,
                  conclusion=z3.And(lower <= (x | y), (x | y) <= upper))


def test_prove_xor_range_logic():
    a, b, c, d, x, y = z3.BitVecs('a b c d x y', LONG_BIT)
    lower, upper = z3_xor_range(a, b, c, d)
    prove_implies(z3_crossing_interval_first(a, b, c, d), a <= x, x <= b, c <= y, y <= d,
                  conclusion=z3.And(lower <= (x ^ y), (x ^ y) <= upper))


@z3_with_reduced_bitwidth(5)
def test_prove_xor_range_endpoints_logic():
    a, b, c, d, x, y = z3.BitVecs('a b c d x y', LONG_BIT)
    for endpoint in z3_xor_range(a, b, c, d):
        prove_implies(z3_crossing_interval_first(a, b, c, d), a <= b, c <= d, conclusion=z3.Exists(
            [x, y], z3.And(a <= x, x <= b, c <= y, y <= d, (x ^ y) == endpoint)))


def test_prove_or_range_endpoints_logic(symbolic_or_range):
    a, b, c, d = z3.BitVecs('a b c d', LONG_BIT)
    lower, upper = symbolic_or_range(a, b, c, d)
    crossing = z3.And(a < 0, b >= 0)

    def attains(endpoint, x, y):
        return z3.And(a <= x, x <= b, c <= y, y <= d, (x | y) == endpoint)

    # Raise one lower endpoint at the highest candidate bit and clear its
    # suffix. The other operand already has that bit set. When an interval
    # crosses zero, the minimum can also be the other operand ORed with zero.
    last = z3.If(crossing, -1, b)
    candidates = (~a & c & next_pow2_m1(a ^ last)) | (a & ~c & next_pow2_m1(c ^ d))
    suffix = next_pow2_m1(candidates)
    bit = suffix ^ z3.LShR(suffix, 1)
    prove_implies(a <= b, c <= d, z3_crossing_interval_first(a, b, c, d), conclusion=z3.Or(
        attains(lower, (a & ~suffix) | bit, c), attains(lower, a, (c & ~suffix) | bit),
        attains(lower, 0, c), attains(lower, a, 0)))

    # Lower one upper endpoint at a shared one and fill its suffix. If the
    # first interval contains -1, that can already attain the maximum.
    first = z3.If(crossing, 0, a)
    second = z3.If(crossing, z3_max(c, 0), c)
    suffix = next_pow2_m1(b & d & next_pow2_m1((first ^ b) | (second ^ d)))
    ones = z3.LShR(suffix, 1)
    prove_implies(a <= b, c <= d, z3_crossing_interval_first(a, b, c, d), conclusion=z3.Or(
        attains(upper, (b & ~suffix) | ones, d), attains(upper, b, (d & ~suffix) | ones),
        attains(upper, -1, d)))


def test_prove_and_range_via_or():
    x, y = z3.BitVecs('x y', LONG_BIT)
    prove((x <= y) == (~y <= ~x))
    prove((x & y) == ~(~x | ~y))


def test_prove_add_knownbits():
    b1 = make_z3_intbounds_instance('self')
    b2 = make_z3_intbounds_instance('other')
    result = b1.concrete_variable + b2.concrete_variable
    res_tvalue, res_tmask = b1._tnum_add(b2)
    b1.prove_implies(
        b2,
        conclusion=z3_tnum_condition(result, res_tvalue, res_tmask),
    )

def test_prove_add_bound_logic():
    b1 = make_z3_intbounds_instance('self')
    b2 = make_z3_intbounds_instance('other')
    result = b1.concrete_variable + b2.concrete_variable
    b3 = b1.add_bound(b2)
    b3.concrete_variable = result
    b1.prove_implies(
        b2,
        conclusion=b3
    )

def test_prove_add_bound_cannot_overflow_logic():
    b1 = make_z3_intbounds_instance('self')
    b2 = make_z3_intbounds_instance('other')
    result, no_ovf_result = z3_add_overflow(b1.concrete_variable, b2.concrete_variable)
    b1.prove_implies(
        b2,
        b1.add_bound_cannot_overflow(b2),
        conclusion=no_ovf_result,
    )

def test_prove_add_bound_no_overflow():
    b1 = make_z3_intbounds_instance('self')
    b2 = make_z3_intbounds_instance('other')
    result, no_ovf = z3_add_overflow(b1.concrete_variable, b2.concrete_variable)
    b3 = b1.add_bound_no_overflow(b2)
    b3.concrete_variable = result
    b1.prove_implies(
        b2,
        no_ovf,
        conclusion=b3
    )

def test_prove_mul2_bound_no_overflow():
    b1 = make_z3_intbounds_instance('self')
    result, no_ovf = z3_add_overflow(b1.concrete_variable, b1.concrete_variable)
    b2 = b1.mul2_bound_no_overflow()
    b2.concrete_variable = result
    b1.prove_implies(
        no_ovf,
        conclusion=b2
    )
    # check that the result is always even
    b1.prove_implies(
        no_ovf,
        conclusion=z3.And(b2.tvalue & 1 == 0, b2.tmask & 1 == 0)
    )

def test_prove_force_ge_zero_bound_logic():
    bound = make_z3_intbounds_instance('self')
    x = bound.concrete_variable
    result = z3.If(x < 0, BitVecVal(0), x)
    bound.prove_implies(bound.known_nonnegative(), conclusion=bound.z3_formula(result))
    zero = BitVecVal(0)
    value, mask = tnum_join(bound.tvalue, bound.tmask, zero, zero)
    bound.prove_implies(z3.Not(bound.known_nonnegative()),
                        conclusion=z3.And(0 <= result, result <= z3_max(zero, bound.upper),
                                          z3_tnum_condition(result, value, mask)))


def test_prove_neg_logic():
    b1 = make_z3_intbounds_instance('self')
    one = Z3IntBound(BitVecVal(1), BitVecVal(1), BitVecVal(1), BitVecVal(0))
    b2 = b1.neg_bound()
    b2.concrete_variable = -b1.concrete_variable
    b1.prove_implies(conclusion=b2)

def test_prove_sub_knownbits():
    b1 = make_z3_intbounds_instance('self')
    b2 = make_z3_intbounds_instance('other')
    result = b1.concrete_variable - b2.concrete_variable
    res_tvalue, res_tmask = b1._tnum_sub(b2)
    b1.prove_implies(
        b2,
        conclusion=z3_tnum_condition(result, res_tvalue, res_tmask),
    )

def test_prove_sub_bound_logic():
    def sub_bound(self, other):
        lower, no_ovf_lower = z3_sub_overflow(self.lower, other.upper)
        upper, no_ovf_upper = z3_sub_overflow(self.upper, other.lower)
        result_lower = z3.If(z3.And(no_ovf_lower, no_ovf_upper),
                             lower, MININT)
        result_upper = z3.If(z3.And(no_ovf_lower, no_ovf_upper),
                             upper, MAXINT)
        tvalue, tmask = self._tnum_sub(other)
        return Z3IntBound(result_lower, result_upper, tvalue, tmask)

    b1 = make_z3_intbounds_instance('self')
    b2 = make_z3_intbounds_instance('other')
    b3 = sub_bound(b1, b2)
    b3.concrete_variable = b1.concrete_variable - b2.concrete_variable
    b1.prove_implies(
        b2,
        conclusion=b3
    )

def test_prove_sub_bound_cannot_overflow_logic():
    b1 = make_z3_intbounds_instance('self')
    b2 = make_z3_intbounds_instance('other')
    result, no_ovf_result = z3_sub_overflow(b1.concrete_variable, b2.concrete_variable)
    b1.prove_implies(
        b2,
        b1.sub_bound_cannot_overflow(b2),
        conclusion=no_ovf_result,
    )

def test_prove_sub_bound_no_overflow():
    b1 = make_z3_intbounds_instance('self')
    b2 = make_z3_intbounds_instance('other')
    result, no_ovf = z3_sub_overflow(b1.concrete_variable, b2.concrete_variable)
    b3 = b1.sub_bound_no_overflow(b2)
    b1.prove_implies(
        b2,
        no_ovf,
        conclusion=b3.z3_formula(result)
    )

def test_prove_and_backwards():
    b1 = make_z3_intbounds_instance('self')
    b2 = make_z3_intbounds_instance('other')
    b3 = make_z3_intbounds_instance('result')
    res = b1.concrete_variable & b2.concrete_variable
    b3.concrete_variable = res
    better_tvalue, better_tmask, valid = b2._tnum_and_backwards(b3)
    b1.prove_implies(
        b2,
        b3,
        conclusion=z3.And(
            valid,
            z3_tnum_condition(b1.concrete_variable, better_tvalue, better_tmask)
        ),
    )

def test_prove_and_backwards_inconsistent():
    b1 = make_z3_intbounds_instance('self')
    b2 = make_z3_intbounds_instance('other')
    b3 = make_z3_intbounds_instance('result')
    res = b1.concrete_variable & b2.concrete_variable
    better_tvalue, better_tmask, valid = b2._tnum_and_backwards(b3)
    # hm, this is just the contraposition of test_prove_and_backwards, so
    # trivially true?
    b1.prove_implies(
        b2,
        b3,
        # if we aren't consistent
        z3.Not(valid),
        # then the result must be different than the result of the &
        conclusion=b3.concrete_variable != res
    )

def test_prove_or_backwards():
    b1 = make_z3_intbounds_instance('self')
    b2 = make_z3_intbounds_instance('other')
    b3 = make_z3_intbounds_instance('result')
    res = b1.concrete_variable | b2.concrete_variable
    b3.concrete_variable = res
    better_tvalue, better_tmask, valid = b2._tnum_or_backwards(b3)
    b1.prove_implies(
        b2,
        b3,
        conclusion=z3.And(
            valid,
            z3_tnum_condition(b1.concrete_variable, better_tvalue, better_tmask)
        ),
    )

@pytest.mark.parametrize('suffix, comparison', [
    ('lt', z3.ULT), ('le', z3.ULE), ('gt', z3.UGT), ('ge', z3.UGE),
])
def test_prove_known_unsigned_cmp(suffix, comparison):
    b1 = make_z3_intbounds_instance('self')
    b2 = make_z3_intbounds_instance('other')
    b1.prove_implies(
        b2,
        getattr(b1, 'known_unsigned_' + suffix)(b2),
        conclusion=comparison(b1.concrete_variable, b2.concrete_variable),
    )


@given(bounds, bounds)
@example(IntBound.from_constant(-1), IntBound.from_constant(0))
@example(IntBound.from_constant(0), IntBound.from_constant(-1))
@example(IntBound.from_constant(0), IntBound.from_constant(0))
@example(IntBound(0, 7), IntBound(8, 15))
@example(IntBound(5, 8), IntBound(9, 12))  # only the signed-bounds shortcut succeeds
def test_known_unsigned_cmp_matches_implementation(b1, b2):
    z1 = Z3IntBound(*[BitVecVal(getattr(b1, field))
                     for field in ('lower', 'upper', 'tvalue', 'tmask')])
    z2 = Z3IntBound(*[BitVecVal(getattr(b2, field))
                     for field in ('lower', 'upper', 'tvalue', 'tmask')])
    for suffix in ('lt', 'le', 'gt', 'ge'):
        name = 'known_unsigned_' + suffix
        expected = getattr(b1, name)(b2)
        result = z3.simplify(getattr(z1, name)(z2))
        assert result.eq(z3.BoolVal(expected))


def test_prove_known_eq_const_logic():
    b1 = make_z3_intbounds_instance('self')
    x = BitVec('x')
    b1.prove_implies(
        b1.known_eq_const(x),
        conclusion=b1.concrete_variable == x
    )

def test_prove_uint_less_nonnegative_implies_nonnegative():
    index = BitVec('index')
    length = BitVec('length')
    prove_implies(
        length >= 0,
        z3.ULT(index, length),
        conclusion=z3.And(index >= 0, index < length),
    )
    prove_implies(
        length >= 0,
        z3.ULT(index, length),
        conclusion=z3.And(index >= 0, index <= length - 1),
    )
    prove_implies(
        length >= 0,
        z3.ULE(index, length),
        conclusion=z3.And(index >= 0, index <= length),
    )

def test_prove_uint_greater_negative_implies_negative():
    a = BitVec('a')
    b = BitVec('b')
    prove_implies(
        b < 0,
        z3.UGE(a, b),
        conclusion=z3.And(a < 0, a >= b),
    )
    prove_implies(
        b < 0,
        z3.UGT(a, b),
        conclusion=z3.And(a < 0, a > b),
    )
    # an example
    prove_implies(
        b <= -3,
        b >= -4,
        z3.UGT(a, b),
        conclusion=z3.And(a <= -1, a >= -3),
    )


def test_prove_known_cmp():
    b1 = make_z3_intbounds_instance('self')
    b2 = make_z3_intbounds_instance('other')
    b1.prove_implies(
        b2,
        b1.known_lt(b2),
        conclusion=b1.concrete_variable < b2.concrete_variable,
    )
    b1.prove_implies(
        b2,
        b1.known_le(b2),
        conclusion=b1.concrete_variable <= b2.concrete_variable,
    )
    b1.prove_implies(
        b2,
        b1.known_gt(b2),
        conclusion=b1.concrete_variable > b2.concrete_variable,
    )
    b1.prove_implies(
        b2,
        b1.known_ge(b2),
        conclusion=b1.concrete_variable >= b2.concrete_variable,
    )

def test_prove_tnum_subset():
    a = z3.BitVecs('av am', LONG_BIT)
    b = z3.BitVecs('bv bm', LONG_BIT)
    x = BitVec('x')
    valid = z3.And(z3_tvalue_tmask_are_valid(*a), z3_tvalue_tmask_are_valid(*b))
    prove_implies(valid, z3_tnum_subset(a, b), z3_tnum_condition(x, *a),
                  conclusion=z3_tnum_condition(x, *b))

    # Conversely, if the subset check fails, exhibit a word in a outside b.
    # Choose a's unknown bits to disagree with b wherever b fixes a bit.
    av, am = a
    bv, bm = b
    witness = av | (am & ~bv)
    prove_implies(valid, z3.Not(z3_tnum_subset(a, b)),
                  conclusion=z3.And(z3_tnum_condition(witness, *a),
                                    z3.Not(z3_tnum_condition(witness, *b))))


def test_prove_tnum_subset_partial_order():
    a = z3.BitVecs('av am', LONG_BIT)
    b = z3.BitVecs('bv bm', LONG_BIT)
    c = z3.BitVecs('cv cm', LONG_BIT)
    valid = z3.And(z3_tvalue_tmask_are_valid(*a), z3_tvalue_tmask_are_valid(*b),
                   z3_tvalue_tmask_are_valid(*c))
    prove_implies(valid, conclusion=z3_tnum_subset(a, a))
    prove_implies(valid, z3_tnum_subset(a, b), z3_tnum_subset(b, a),
                  conclusion=z3.And(a[0] == b[0], a[1] == b[1]))
    prove_implies(valid, z3_tnum_subset(a, b), z3_tnum_subset(b, c),
                  conclusion=z3_tnum_subset(a, c))


def test_prove_tnum_join():
    a = z3.BitVecs('av am', LONG_BIT)
    b = z3.BitVecs('bv bm', LONG_BIT)
    inputs_valid = z3.And(z3_tvalue_tmask_are_valid(*a), z3_tvalue_tmask_are_valid(*b))
    av, am = a
    bv, bm = b
    c = tnum_join(av, am, bv, bm)
    prove_implies(inputs_valid, conclusion=z3.And(
        z3_tvalue_tmask_are_valid(*c), z3_tnum_subset(a, c), z3_tnum_subset(b, c)))

    # If z is another valid join of a and b, it must contain c.
    z = z3.BitVecs('zv zm', LONG_BIT)
    prove_implies(inputs_valid, z3_tvalue_tmask_are_valid(*z),
                  z3_tnum_subset(a, z), z3_tnum_subset(b, z),
                  conclusion=z3_tnum_subset(c, z))


def test_prove_tnum_join_algebraic_laws():
    av, am, bv, bm, cv, cm = z3.BitVecs('av am bv bm cv cm', LONG_BIT)
    abv, abm = tnum_join(av, am, bv, bm)
    bav, bam = tnum_join(bv, bm, av, am)
    aav, aam = tnum_join(av, am, av, am)
    bcv, bcm = tnum_join(bv, bm, cv, cm)
    left_v, left_m = tnum_join(abv, abm, cv, cm)
    right_v, right_m = tnum_join(av, am, bcv, bcm)
    prove_implies(z3_tvalue_tmask_are_valid(av, am),
                  z3_tvalue_tmask_are_valid(bv, bm),
                  z3_tvalue_tmask_are_valid(cv, cm),
                  conclusion=z3.And(abv == bav, abm == bam,
                                    aav == av, aam == am,
                                    left_v == right_v, left_m == right_m))


def test_prove_tnum_intersect():
    b1 = make_z3_intbounds_instance('self')
    b2 = make_z3_intbounds_instance('other')
    tvalue, tmask, valid = b1._tnum_intersect(b2.tvalue, b2.tmask)
    # Every common value is retained, and the intersection is valid.
    b1.prove_implies(
        b2.z3_formula(b1.concrete_variable),
        conclusion=z3.And(
            valid,
            z3_tnum_condition(b1.concrete_variable, tvalue, tmask)
        )
    )
    # conversely, every result value belongs to both input tnums. use a fresh
    # value without assuming that it already belongs to either input
    value = BitVec('intersection_value')
    prove_implies(
        z3_tvalue_tmask_are_valid(b1.tvalue, b1.tmask),
        z3_tvalue_tmask_are_valid(b2.tvalue, b2.tmask),
        valid,
        z3_tnum_condition(value, tvalue, tmask),
        conclusion=z3.And(
            z3_tnum_condition(value, b1.tvalue, b1.tmask),
            z3_tnum_condition(value, b2.tvalue, b2.tmask),
        ),
    )

def test_prove_tnum_intersect_idempotent():
    b1 = make_z3_intbounds_instance('self')
    b2 = make_z3_intbounds_instance('other')
    b2.concrete_variable = b1.concrete_variable
    tvalue1, tmask1, valid1 = b1._tnum_intersect(b2.tvalue, b2.tmask)
    tvalue2, tmask2, valid2 = b1._tnum_intersect(tvalue1, tmask1)
    b1.prove_implies(
        b2,
        conclusion=z3.And(
            tvalue1 == tvalue2,
            tmask1 == tmask2,
            valid1,
            valid2,
        )
    )


# ____________________________________________________________
# prove things about _shrink_knownbits_by_bounds

def test_prove_tnum_implied_by_bounds():
    self = make_z3_intbounds_instance('self')
    bounds_tvalue, bounds_tmask = self._tnum_implied_by_bounds()
    val = BitVec('val')
    self.prove_implies(
        val >= self.lower,
        val <= self.upper,
        conclusion=z3_tnum_condition(val, bounds_tvalue, bounds_tmask)
    )

def test_prove_shrink_knownbits_by_bounds():
    self = make_z3_intbounds_instance('self')
    tvalue, tmask, valid = self._tnum_improve_knownbits_by_bounds()
    self.prove_implies(
        conclusion=z3.And(valid, z3_tnum_condition(self.concrete_variable, tvalue, tmask)),
    )

# ____________________________________________________________
# prove things about _shrink_bounds_by_knownbits

def test_prove_shrink_bounds_by_knownbits_min_case1():
    # case 1, cl2set > set2cl
    b1 = make_z3_intbounds_instance('self')

    threshold = b1.lower
    working_min, cl2set, set2cl = b1._helper_min_max_prepare(threshold)
    new_threshold = b1._helper_min_case1(working_min, cl2set)

    # show that the new_threshold is larger than threshold
    b1.prove_implies(
        b1._get_minimum_signed_by_knownbits() < threshold,
        working_min != threshold,
        z3.UGT(cl2set, set2cl),
        conclusion=new_threshold > threshold,
    )
    # correctness: show that there are no elements x in b1 with
    # threshold <= x < new_threshold
    b1.prove_implies(
        b1._get_minimum_signed_by_knownbits() < threshold,
        working_min != threshold,
        z3.UGT(cl2set, set2cl),
        conclusion=z3.Not(b1.concrete_variable < new_threshold),
    )
    # precision: new_threshold is an element in the set, ie we
    # couldn't have increased the bound further
    b1.prove_implies(
        b1._get_minimum_signed_by_knownbits() < threshold,
        working_min != threshold,
        z3.UGT(cl2set, set2cl),
        conclusion=z3_tnum_condition(new_threshold, b1.tvalue, b1.tmask),
    )


def test_prove_shrink_bounds_by_knownbits_correctness_min_case2():
    # case 2) cl2set <= set2cl
    b1 = make_z3_intbounds_instance('self')

    threshold = b1.lower
    working_min, cl2set, set2cl = b1._helper_min_max_prepare(threshold)
    working_min_ne_threshold = working_min != threshold

    new_threshold = b1._helper_min_case2(working_min, set2cl)

    # check that the bound is not getting worse
    b1.prove_implies(
        b1._get_minimum_signed_by_knownbits() < threshold,
        working_min_ne_threshold,
        z3.ULE(cl2set, set2cl),
        conclusion=new_threshold > threshold
    )

    # correctness: show that there are no elements x in b1 with
    # threshold <= x < new_threshold
    b1.prove_implies(
        b1._get_minimum_signed_by_knownbits() < threshold,
        working_min_ne_threshold,
        z3.ULE(cl2set, set2cl),
        conclusion=z3.Not(b1.concrete_variable < new_threshold),
    )

    # precision: new_threshold is an element in the set, ie we
    # couldn't have increased the bound further
    b1.prove_implies(
        b1._get_minimum_signed_by_knownbits() < threshold,
        working_min_ne_threshold,
        z3.ULE(cl2set, set2cl),
        conclusion=z3_tnum_condition(new_threshold, b1.tvalue, b1.tmask),
    )

def test_prove_shrink_bounds_by_knownbits_max_case1():
    # case 1, cl2set < set2cl
    b1 = make_z3_intbounds_instance('self')

    threshold = b1.upper
    working_min, cl2set, set2cl = b1._helper_min_max_prepare(threshold)
    new_threshold = b1._helper_max_case1(working_min, set2cl)

    # show that the new_threshold is smaller than threshold
    b1.prove_implies(
        b1._get_maximum_signed_by_knownbits() > threshold,
        working_min != threshold,
        z3.ULT(cl2set, set2cl),
        conclusion=new_threshold < threshold,
    )
    # correctness: show that there are no elements x in b1 with
    # new_threshold <= x < threshold
    b1.prove_implies(
        b1._get_maximum_signed_by_knownbits() > threshold,
        working_min != threshold,
        z3.ULT(cl2set, set2cl),
        conclusion=z3.Not(b1.concrete_variable > new_threshold),
    )
    # precision: new_threshold is an element in the set, ie we
    # couldn't have increased the bound further
    b1.prove_implies(
        b1._get_maximum_signed_by_knownbits() > threshold,
        working_min != threshold,
        z3.ULT(cl2set, set2cl),
        conclusion=z3_tnum_condition(new_threshold, b1.tvalue, b1.tmask),
    )


def test_prove_shrink_bounds_by_knownbits_correctness_max_case2():
    # case 2) cl2set >= set2cl
    b1 = make_z3_intbounds_instance('self')

    threshold = b1.upper
    working_max, cl2set, set2cl = b1._helper_min_max_prepare(threshold)
    working_max_ne_threshold = working_max != threshold

    new_threshold = b1._helper_max_case2(working_max, cl2set)

    # check that the bound is not getting worse
    b1.prove_implies(
        b1._get_maximum_signed_by_knownbits() > threshold,
        working_max_ne_threshold,
        z3.UGE(cl2set, set2cl),
        conclusion=new_threshold < threshold
    )

    # correctness: show that there are no elements x in b1 with
    # threshold <= x < new_threshold
    b1.prove_implies(
        b1._get_maximum_signed_by_knownbits() > threshold,
        working_max_ne_threshold,
        z3.UGE(cl2set, set2cl),
        conclusion=z3.Not(b1.concrete_variable > new_threshold),
    )

    # precision: new_threshold is an element in the set, ie we
    # couldn't have increased the bound further
    b1.prove_implies(
        b1._get_maximum_signed_by_knownbits() > threshold,
        working_max_ne_threshold,
        z3.UGE(cl2set, set2cl),
        conclusion=z3_tnum_condition(new_threshold, b1.tvalue, b1.tmask),
    )

def z3_shrink_endpoints(bound):
    # Encode the Python branches in the two threshold searches. A contained
    # concrete word rules out their InvalidLoop exits.
    minimum = bound._get_minimum_signed_by_knownbits()
    lower = bound.lower
    working, cl2set, set2cl = bound._helper_min_max_prepare(lower)
    lower = z3.If(minimum >= lower, minimum,
                  z3.If(working == lower, lower,
                        z3.If(z3.UGT(cl2set, set2cl),
                              bound._helper_min_case1(working, cl2set),
                              bound._helper_min_case2(working, set2cl))))

    maximum = bound._get_maximum_signed_by_knownbits()
    upper = bound.upper
    working, cl2set, set2cl = bound._helper_min_max_prepare(upper)
    upper = z3.If(maximum <= upper, maximum,
                  z3.If(working == upper, upper,
                        z3.If(z3.ULT(cl2set, set2cl),
                              bound._helper_max_case1(working, set2cl),
                              bound._helper_max_case2(working, cl2set))))
    return lower, upper


def test_prove_shrink_endpoints_logic():
    bound = make_z3_intbounds_instance('bound')
    lower, upper = z3_shrink_endpoints(bound)
    x = bound.concrete_variable
    # Both endpoints are feasible and bracket every feasible x.
    bound.prove_implies(conclusion=z3.And(
        bound.z3_formula(lower), lower <= x,
        bound.z3_formula(upper), x <= upper))


def test_prove_shrink_rejects_exactly_empty_intersections_logic():
    bound = make_z3_intbounds_instance('bound')
    lower, upper = z3_shrink_endpoints(bound)
    endpoints = Z3IntBound(lower, upper, bound.tvalue, bound.tmask)
    _, _, valid = endpoints._tnum_improve_knownbits_by_bounds()
    # InvalidLoop guards in the threshold searches and the two shrink steps.
    rejected = z3.Or(bound._get_maximum_signed_by_knownbits() < bound.lower,
                     bound._get_minimum_signed_by_knownbits() > bound.upper,
                     lower > upper, z3.Not(valid))

    # Any contained word rules out rejection.
    bound.prove_implies(conclusion=z3.Not(rejected))
    # Conversely, an accepted search supplies a witness. Do not assume
    # a contained word here: that would exclude every empty intersection.
    prove_implies(z3_tvalue_tmask_are_valid(bound.tvalue, bound.tmask),
                  z3.Not(rejected), conclusion=bound.z3_formula(lower))


def test_prove_shrink_one_pass_is_stable_logic():
    bound = make_z3_intbounds_instance('bound')
    lower1, upper1 = z3_shrink_endpoints(bound)
    endpoints1 = Z3IntBound(lower1, upper1, bound.tvalue, bound.tmask)
    value1, mask1, valid1 = endpoints1._tnum_improve_knownbits_by_bounds()

    first = Z3IntBound(lower1, upper1, value1, mask1)
    lower2, upper2 = z3_shrink_endpoints(first)
    endpoints2 = Z3IntBound(lower2, upper2, value1, mask1)
    value2, mask2, valid2 = endpoints2._tnum_improve_knownbits_by_bounds()

    bound.prove_implies(conclusion=z3.And(
        valid1, valid2, lower2 == lower1, upper2 == upper1,
        value2 == value1, mask2 == mask1))


def test_prove_shrink_zero_mask_is_constant_logic():
    bound = make_z3_intbounds_instance('bound')
    lower, upper = z3_shrink_endpoints(bound)
    endpoints = Z3IntBound(lower, upper, bound.tvalue, bound.tmask)
    value, mask, valid = endpoints._tnum_improve_knownbits_by_bounds()

    bound.prove_implies(
        bound.tmask == 0,
        conclusion=z3.And(valid, mask == 0, value == bound.tvalue,
                          lower == value, upper == value))
    # Shrinking can also resolve the last unknown bit.
    bound.prove_implies(
        mask == 0, conclusion=z3.And(valid, lower == value, upper == value))


def test_prove_shrink_unknown_bit_has_both_values_logic():
    bound = make_z3_intbounds_instance('bound')
    lower, upper = z3_shrink_endpoints(bound)
    endpoints = Z3IntBound(lower, upper, bound.tvalue, bound.tmask)
    value, mask, valid = endpoints._tnum_improve_knownbits_by_bounds()
    result = Z3IntBound(lower, upper, value, mask)
    bit = BitVec('bit')
    # If the endpoints agree on an unknown bit, it lies below their
    # highest difference. Setting it in lower or clearing it in upper
    # stays inside the signed interval. Otherwise use the endpoints.
    zero = z3.If(lower & bit == 0, lower, upper & ~bit)
    one = z3.If(upper & bit != 0, upper, lower | bit)
    # Select one bit that is still unknown in the result.
    bound.prove_implies(
        bit != 0, (bit & (bit - 1)) == 0, (mask & bit) != 0,
        conclusion=z3.And(valid, bound.z3_formula(zero), bound.z3_formula(one),
                          result.z3_formula(zero), result.z3_formula(one),
                          zero & bit == 0, one & bit != 0))


# ____________________________________________________________

def z3_lshift_overflow(a, b):
    res = a << b
    return res, (res >> b) == a

def z3_min(*args):
    res = args[0]
    for x in args[1:]:
        res = z3.If(res < x, res, x)
    return res

def z3_max(*args):
    res = args[0]
    for x in args[1:]:
        res = z3.If(res > x, res, x)
    return res

def z3_saturating_mul(a, b):
    result, no_ovf = z3_mul_overflow(a, b)
    default = z3.If(same_sign(a, b), BitVecVal(MAXINT), BitVecVal(MININT))
    return z3.If(no_ovf, result, default)

@z3_with_reduced_bitwidth(16)
def test_prove_lshift_bound_logic():
    b1 = make_z3_intbounds_instance('self')
    b2 = make_z3_intbounds_instance('other')
    # bounds logic
    result, no_ovf = z3_lshift_overflow(b1.concrete_variable, b2.concrete_variable)
    result1, no_ovf1 = z3_lshift_overflow(b1.lower, b2.lower)
    result2, no_ovf2 = z3_lshift_overflow(b1.lower, b2.upper)
    result3, no_ovf3 = z3_lshift_overflow(b1.upper, b2.lower)
    result4, no_ovf4 = z3_lshift_overflow(b1.upper, b2.upper)
    min1 = z3_min(result1, result2, result3, result4)
    max1 = z3_max(result1, result2, result3, result4)
    b1.prove_implies(
        b2,
        z3.And(no_ovf1, no_ovf2, no_ovf3, no_ovf4),
        conclusion=z3.And(min1 <= result, result <= max1, no_ovf),
    )

def test_prove_lshift_knownbits():
    b1 = make_z3_intbounds_instance('self')
    c = BitVec('const')
    result = b1.concrete_variable << c
    tvalue, tmask = b1._tnum_lshift(c)
    b1.prove_implies(
        c >= 0,
        c < LONG_BIT,
        conclusion=z3_tnum_condition(result, tvalue, tmask)
    )

def test_prove_variable_shift_seed_logic():
    counts = make_z3_intbounds_instance('counts')
    count = counts.concrete_variable
    _, largest = z3_shrink_endpoints(counts)
    oversized = counts.upper >= LONG_BIT
    stop = z3.If(oversized, BitVecVal(LONG_BIT), largest)
    # The seed covers the largest in-range count or all oversized counts.
    # Every other feasible count must be visited by range(lower, stop).
    seeded = z3.If(oversized, count >= LONG_BIT, count == stop)
    visited = z3.And(counts.lower <= count, count < stop, counts.z3_formula(count))
    counts.prove_implies(counts.known_nonnegative(), conclusion=z3.And(
        z3.Implies(z3.Not(oversized), counts.z3_formula(stop)),
        z3.Xor(seeded, visited)))


def test_prove_tnum_join_definite_possible():
    av, am, bv, bm = z3.BitVecs('av am bv bm', LONG_BIT)
    value, mask = tnum_join(av, am, bv, bm)
    # Joining one more candidate gives exactly the unrolled proof's update.
    prove_implies(z3_tvalue_tmask_are_valid(av, am), z3_tvalue_tmask_are_valid(bv, bm),
                  conclusion=z3.And(value == (av & bv),
                                    (value | mask) == ((av | am) | (bv | bm))))


@pytest.mark.parametrize('method,operation', [
    ('_tnum_lshift', operator.lshift), ('_tnum_rshift', operator.rshift),
    ('_tnum_urshift', z3.LShR),
])
def test_prove_variable_shift_knownbits_logic(method, operation):
    operand = make_z3_intbounds_instance('operand')
    counts = make_z3_intbounds_instance('counts')
    shift = getattr(operand, method)
    zero, ones = BitVecVal(0), BitVecVal(-1)
    value, mask = shift(LONG_BIT - 1) if method == '_tnum_rshift' else (zero, zero)
    definite = z3.If(counts.upper >= LONG_BIT, value, ones)
    possible = z3.If(counts.upper >= LONG_BIT, value | mask, zero)

    # The seed proof accounts for all candidates, and the join proof above
    # lets us flatten the loop into bitwise ANDs and ORs. Once all bits
    # are unknown these accumulators stay at (zero, ones), as at early exit.
    for i in range(LONG_BIT):
        included = counts.z3_formula(BitVecVal(i))
        value, mask = shift(i)
        definite &= z3.If(included, value, ones)
        possible |= z3.If(included, value | mask, zero)
    value = z3.If(counts.lower < 0, zero, definite)
    mask = z3.If(counts.lower < 0, ones, possible & ~definite)

    # Split only the concrete count. Its interval and known bits remain
    # symbolic in every query, so each proof checks the entire join.
    for i in range(LONG_BIT + 1):
        if i == LONG_BIT:
            count = counts.concrete_variable
            # Unsigned comparison includes negative counts as well.
            case = z3.UGE(count, LONG_BIT)
        else:
            count = BitVecVal(i)
            case = True
        result = operation(operand.concrete_variable, count)
        operand.prove_implies(
            counts.z3_formula(count), case,
            conclusion=z3.And(z3_tvalue_tmask_are_valid(value, mask),
                              z3_tnum_condition(result, value, mask)))


def test_prove_lshift_constant_knownbits_logic():
    def lshift_knownbits(self, other):
        c = other.lower
        shifted_value, shifted_mask = self._tnum_lshift(c)
        large_shift = z3.And(other.is_constant(), c >= LONG_BIT)
        valid_shift = z3.And(other.is_constant(), c >= 0, c < LONG_BIT)
        tvalue = z3.If(large_shift, 0, z3.If(valid_shift, shifted_value, 0))
        tmask = z3.If(large_shift, 0, z3.If(valid_shift, shifted_mask, -1))
        return tvalue, tmask

    b1 = make_z3_intbounds_instance('self')
    b2 = make_z3_intbounds_instance('other')
    tvalue, tmask = lshift_knownbits(b1, b2)
    result = b1.concrete_variable << b2.concrete_variable
    b1.prove_implies(
        b2, b2.is_constant(),
        conclusion=z3.And(z3_tvalue_tmask_are_valid(tvalue, tmask),
                          z3_tnum_condition(result, tvalue, tmask)),
    )

def test_prove_lshift_bound_cannot_overflow_logic():
    b1 = make_z3_intbounds_instance('self')
    b2 = make_z3_intbounds_instance('other')
    res = b1.lshift_bound_cannot_overflow(b2)
    result, no_ovf = z3_lshift_overflow(b1.concrete_variable, b2.concrete_variable)
    b1.prove_implies(
        b2,
        res,
        conclusion=z3.And(b2.concrete_variable >= 0,
                          b2.concrete_variable < LONG_BIT, no_ovf)
    )

@given(bounds, bounds)
@example(IntBound.from_constant(0), IntBound.from_constant(-1))
@example(IntBound.from_constant(0), IntBound.from_constant(0))
@example(IntBound.from_constant(0), IntBound.from_constant(LONG_BIT - 1))
@example(IntBound.from_constant(0), IntBound.from_constant(LONG_BIT))
@example(IntBound.from_constant(0), IntBound(-1, 0))
@example(IntBound.from_constant(0), IntBound(LONG_BIT - 1, LONG_BIT))
@example(IntBound(-8, 7), IntBound(0, 2))
@example(IntBound(-1, 0), IntBound(0, LONG_BIT - 1))
@example(IntBound(0, 1), IntBound(0, LONG_BIT - 1))
@example(IntBound.from_constant(MININT), IntBound.from_constant(0))
@example(IntBound.from_constant(MININT), IntBound.from_constant(1))
@example(IntBound.from_constant(MAXINT), IntBound.from_constant(1))
def test_lshift_bound_cannot_overflow_matches_implementation(b1, b2):
    z1 = Z3IntBound(*[BitVecVal(getattr(b1, field))
                     for field in ('lower', 'upper', 'tvalue', 'tmask')])
    z2 = Z3IntBound(*[BitVecVal(getattr(b2, field))
                     for field in ('lower', 'upper', 'tvalue', 'tmask')])
    expected = b1.lshift_bound_cannot_overflow(b2)
    result = z3.simplify(z1.lshift_bound_cannot_overflow(z2))
    assert result.eq(z3.BoolVal(expected))


def test_prove_rshift_knownbits():
    b1 = make_z3_intbounds_instance('self')
    c = BitVec('const')
    result = b1.concrete_variable >> c
    tvalue, tmask = b1._tnum_rshift(c)
    b1.prove_implies(
        c >= 0,
        conclusion=z3_tnum_condition(result, tvalue, tmask),
    )

@z3_with_reduced_bitwidth(32)
def test_prove_rshift_bound_logic():
    def rshift_bounds(self, other):
        result1 = self.lower >> other.lower
        result2 = self.lower >> other.upper
        result3 = self.upper >> other.lower
        result4 = self.upper >> other.upper
        valid_shift = z3.And(other.lower >= 0, other.upper < LONG_BIT)
        lower = z3.If(valid_shift, z3_min(result1, result2, result3, result4), MININT)
        upper = z3.If(valid_shift, z3_max(result1, result2, result3, result4), MAXINT)
        return lower, upper

    b1 = make_z3_intbounds_instance('self')
    b2 = make_z3_intbounds_instance('other')
    lower, upper = rshift_bounds(b1, b2)
    result = b1.concrete_variable >> b2.concrete_variable
    b1.prove_implies(
        b2,
        conclusion=z3.And(lower <= result, result <= upper),
    )

def test_prove_rshift_constant_knownbits_logic():
    def rshift_knownbits(self, other):
        c = other.lower
        shifted_value, shifted_mask = self._tnum_rshift(c)
        sign_unknown = msbonly(self.tmask) != 0
        sign_negative = msbonly(self.tvalue) != 0
        large_value = z3.If(sign_unknown, BitVecVal(0),
                            z3.If(sign_negative, BitVecVal(-1), BitVecVal(0)))
        large_mask = z3.If(sign_unknown, BitVecVal(-1), BitVecVal(0))
        large_shift = z3.And(other.is_constant(), c >= LONG_BIT)
        valid_shift = z3.And(other.is_constant(), c >= 0, c < LONG_BIT)
        tvalue = z3.If(large_shift, large_value,
                      z3.If(valid_shift, shifted_value, 0))
        tmask = z3.If(large_shift, large_mask,
                     z3.If(valid_shift, shifted_mask, -1))
        return tvalue, tmask

    b1 = make_z3_intbounds_instance('self')
    b2 = make_z3_intbounds_instance('other')
    tvalue, tmask = rshift_knownbits(b1, b2)
    result = b1.concrete_variable >> b2.concrete_variable
    b1.prove_implies(
        b2, b2.is_constant(),
        conclusion=z3.And(z3_tvalue_tmask_are_valid(tvalue, tmask),
                          z3_tnum_condition(result, tvalue, tmask)),
    )

def test_prove_urshift_knownbits():
    b1 = make_z3_intbounds_instance('self')
    c = BitVec('const')
    result = z3.LShR(b1.concrete_variable, c)
    tvalue, tmask = b1._tnum_urshift(c)
    b1.prove_implies(
        c >= 0,
        conclusion=z3_tnum_condition(result, tvalue, tmask),
    )

def test_prove_urshift_constant_knownbits_logic():
    b1 = make_z3_intbounds_instance('self')
    b2 = make_z3_intbounds_instance('other')
    result = z3.LShR(b1.concrete_variable, b2.concrete_variable)
    c = b2.lower
    shifted_value, shifted_mask = b1._tnum_urshift(c)
    large_shift = z3.And(b2.is_constant(), c >= LONG_BIT)
    valid_shift = z3.And(b2.is_constant(), c >= 0, c < LONG_BIT)
    tvalue = z3.If(large_shift, 0, z3.If(valid_shift, shifted_value, 0))
    tmask = z3.If(large_shift, 0, z3.If(valid_shift, shifted_mask, -1))
    b1.prove_implies(
        b2, b2.is_constant(),
        conclusion=z3.And(z3_tvalue_tmask_are_valid(tvalue, tmask),
                          z3_tnum_condition(result, tvalue, tmask)),
    )

def test_prove_urshift_bound_logic():
    b1 = make_z3_intbounds_instance('self')
    b2 = make_z3_intbounds_instance('other')
    result = z3.LShR(b1.concrete_variable, b2.concrete_variable)
    c = b2.lower
    use_bounds = z3.And(b2.is_constant(), c >= 0, c < LONG_BIT,
                        b1.lower >= 0)
    lower = z3.If(use_bounds, z3.LShR(b1.lower, c), MININT)
    upper = z3.If(use_bounds, z3.LShR(b1.upper, c), MAXINT)
    # These are the bounds before construction calls shrink(). Shrinking's
    # separate proofs establish that it preserves membership.
    b1.prove_implies(
        b2,
        conclusion=z3.And(lower <= result, result <= upper),
    )

def test_prove_lshift_bound_backwards_logic():
    b1 = make_z3_intbounds_instance('self')
    c_other = BitVec('const')
    res = b1.concrete_variable << c_other
    bresult = make_z3_intbounds_instance('result', res)
    tvalue = z3.LShR(bresult.tvalue, c_other)
    tmask = z3.LShR(bresult.tmask, c_other)
    s_tmask = ~z3.LShR(-1, c_other)
    valid = (bresult.tvalue & ((1 << c_other) - 1)) == 0
    tmask |= s_tmask
    b1.prove_implies(
        bresult,
        0 <= c_other,
        c_other <= LONG_BIT,
        conclusion=z3.And(
            valid,
            z3_tnum_condition(b1.concrete_variable, tvalue, tmask)
        ),
    )

@pytest.mark.parametrize("rshift", [operator.rshift, z3.LShR])
def test_prove_rshift_bound_backwards_knownbits(rshift):
    b1 = make_z3_intbounds_instance('self')
    c_other = BitVec('const')
    res = rshift(b1.concrete_variable, c_other)
    bresult = make_z3_intbounds_instance('result', res)
    tvalue, tmask = bresult._tnum_rshift_backwards(c_other)
    b1.prove_implies(
        bresult,
        0 <= c_other,
        c_other < LONG_BIT,
        conclusion=z3_tnum_condition(b1.concrete_variable, tvalue, tmask)
    )


def test_prove_rshift_bound_backwards_range_logic():
    x, lower, upper = z3.BitVecs("x lower upper", LONG_BIT)
    for shift in range(LONG_BIT):
        result = x >> shift
        min_result = BitVecVal(MININT >> shift)
        max_result = BitVecVal(MAXINT >> shift)
        lo = z3.If(lower > min_result, lower, min_result)
        hi = z3.If(upper < max_result, upper, max_result)
        input_lower = lo << shift
        input_upper = (hi << shift) | ((1 << shift) - 1)
        prove(z3.And(lower <= result, result <= upper) ==
              z3.And(lo <= hi, input_lower <= x, x <= input_upper))


def test_prove_inverse_odd_word_logic():
    c, inv, x = z3.BitVecs('c inv x', LONG_BIT)
    # Starting with inv = 1 gives one correct bit.
    prove_implies((c & 1) == 1, conclusion=((1 - c) & 1) == 0)
    error = 1 - c * inv
    updated = inv * (2 - c * inv)
    prove(z3.simplify(1 - c * updated == error * error, som=True))
    # Each Newton step doubles the number of low zero bits in the error.
    e = BitVec('e')
    bits = 1
    while bits < LONG_BIT:
        low = (1 << bits) - 1
        bits *= 2
        prove_implies((e & low) == 0, conclusion=((e * e) & ((1 << bits) - 1)) == 0)
    # Now c*inv == 1, so the inverse recovers x even when c*x wraps.
    prove(z3.simplify(inv * (c * x) - x == (inv * c - 1) * x, som=True))


@z3_with_reduced_bitwidth(6)
def test_prove_mul_knownbits_logic():
    a = make_z3_intbounds_instance('a')
    b = make_z3_intbounds_instance('b')
    value = mask = BitVecVal(0)
    # Unroll the scan in _tnum_mul. Either operand can be the multiplier.
    for i in range(LONG_BIT):
        added_value, added_mask = tnum_add(value, mask, b.tvalue << i, b.tmask << i)
        joined_value, joined_mask = tnum_join(value, mask, added_value, added_mask)
        known_one = (a.tvalue & (1 << i)) != 0
        unknown = (a.tmask & (1 << i)) != 0
        value = z3.If(known_one, added_value, z3.If(unknown, joined_value, value))
        mask = z3.If(known_one, added_mask, z3.If(unknown, joined_mask, mask))
    product = a.concrete_variable * b.concrete_variable
    a.prove_implies(b, conclusion=z3.And(z3_tvalue_tmask_are_valid(value, mask),
                                         z3_tnum_condition(product, value, mask)))

@z3_with_reduced_bitwidth(8)
def test_prove_mul_bound_logic():
    b1 = make_z3_intbounds_instance('self')
    b2 = make_z3_intbounds_instance('other')
    result, no_ovf = z3_mul_overflow(b1.concrete_variable, b2.concrete_variable)
    result1, no_ovf1 = z3_mul_overflow(b1.lower, b2.lower)
    result2, no_ovf2 = z3_mul_overflow(b1.lower, b2.upper)
    result3, no_ovf3 = z3_mul_overflow(b1.upper, b2.lower)
    result4, no_ovf4 = z3_mul_overflow(b1.upper, b2.upper)
    min1 = z3_min(result1, result2, result3, result4)
    max1 = z3_max(result1, result2, result3, result4)
    b1.prove_implies(
        b2,
        z3.And(no_ovf1, no_ovf2, no_ovf3, no_ovf4),
        conclusion=z3.And(min1 <= result, result <= max1, no_ovf),
    )

@z3_with_reduced_bitwidth(5)
def test_prove_mul_bound_no_overflow_logic():
    a = make_z3_intbounds_instance('a')
    b = make_z3_intbounds_instance('b')
    result, no_ovf = z3_mul_overflow(a.concrete_variable, b.concrete_variable)
    corners = [z3_saturating_mul(x, y) for x in (a.lower, a.upper)
                                       for y in (b.lower, b.upper)]
    a.prove_implies(b, no_ovf, conclusion=z3.And(
        z3_min(*corners) <= result, result <= z3_max(*corners)))

@z3_with_reduced_bitwidth(8)
def test_prove_mul_bound_cannot_overflow_logic():
    b1 = make_z3_intbounds_instance('self')
    b2 = make_z3_intbounds_instance('other')
    result, no_ovf_result = z3_mul_overflow(b1.concrete_variable, b2.concrete_variable)
    result1, no_ovf1 = z3_mul_overflow(b1.lower, b2.lower)
    result2, no_ovf2 = z3_mul_overflow(b1.lower, b2.upper)
    result3, no_ovf3 = z3_mul_overflow(b1.upper, b2.lower)
    result4, no_ovf4 = z3_mul_overflow(b1.upper, b2.upper)
    b1.prove_implies(
        b2,
        z3.And(no_ovf1, no_ovf2, no_ovf3, no_ovf4),
        conclusion=no_ovf_result,
    )

@z3_with_reduced_bitwidth(12)
def test_prove_square_known_zero_bits_logic():
    a = make_z3_intbounds_instance('a')
    p = lowest_set_bit_only(a.tvalue | a.tmask)
    square_bit = p * p
    zeros = (square_bit << 1) | z3.If((a.tvalue & p) != 0, square_bit << 2, 0)
    product = a.concrete_variable * a.concrete_variable
    a.prove_implies(conclusion=(product & zeros) == 0)

@z3_with_reduced_bitwidth(12)
def test_prove_square_bound_no_overflow_logic():
    b1 = make_z3_intbounds_instance('self')
    result, no_ovf_result = z3_mul_overflow(b1.concrete_variable, b1.concrete_variable)
    val0 = z3_saturating_mul(b1.lower, b1.lower)
    val1 = z3_saturating_mul(b1.upper, b1.upper)
    lower = z3_min(val0, val1)
    upper = z3_max(val0, val1)
    lower = z3.If(same_sign(b1.lower, b1.upper), lower, BitVecVal(0))
    b1.prove_implies(
        no_ovf_result,
        conclusion=z3.And(
            lower <= result,
            result <= upper))

def z3_pymod_nonzero(x, y):
    r = x % y
    res = r + (y & z3.If(y < 0, -r, r) >> (LONG_BIT - 1))
    return res, y != 0

@z3_with_reduced_bitwidth(16)
def test_prove_mod_is_dividend_logic():
    dividend = make_z3_intbounds_instance('dividend')
    divisor = make_z3_intbounds_instance('divisor')
    x = dividend.concrete_variable
    result, nonzero = z3_pymod_nonzero(x, divisor.concrete_variable)
    # Prove each branch of mod_is_dividend separately. Removing the call
    # also removes its exception guard, so nonzero is a conclusion.
    for condition in (z3.And(dividend.known_nonnegative(), dividend.known_lt(divisor)),
                      z3.And(dividend.known_le_const(0), dividend.known_gt(divisor))):
        dividend.prove_implies(divisor, condition,
                               conclusion=z3.And(nonzero, result == x))

@z3_with_reduced_bitwidth(16)
def test_prove_mod_bound_logic():
    b1 = make_z3_intbounds_instance('self')
    b2 = make_z3_intbounds_instance('other')
    result, nonzero = z3_pymod_nonzero(b1.concrete_variable, b2.concrete_variable)
    tvalue, tmask = b1._tnum_mod(b2)
    b1.prove_implies(
        b2, nonzero,
        conclusion=z3.And(z3_tvalue_tmask_are_valid(tvalue, tmask),
                          z3_tnum_condition(result, tvalue, tmask)))
    b1.prove_implies(
        b2,
        nonzero,
        conclusion=z3.And(result <= z3_max(b2.upper - 1, 0), z3_min(b2.lower + 1, 0) <= result)
    )
    b1.prove_implies(b2, nonzero, b1.known_nonnegative(),
                     conclusion=result <= b1.upper)
    b1.prove_implies(b2, nonzero, b1.known_le_const(0),
                     conclusion=result >= b1.lower)
