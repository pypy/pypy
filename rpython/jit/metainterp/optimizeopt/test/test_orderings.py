"""Exhaustive tests for the pairwise ordering masks in orderings.py.

The five states and every mask operation are width-independent statements
about signed and unsigned order, so checking them exhaustively over all
pairs of 8-bit words validates the constants completely.
"""
import itertools
import pytest

from rpython.rlib.rarithmetic import r_uint, intmask
from rpython.jit.metainterp.optimizeopt import orderings as o

MAXINT = (1 << 63) - 1 if r_uint.BITS == 64 else (1 << 31) - 1
MININT = ~MAXINT

WIDTH = 8
VALUES = range(-(1 << (WIDTH - 1)), 1 << (WIDTH - 1))
UMASK = (1 << WIDTH) - 1

ALL_STATES = [o.EQ, o.LT_ULT, o.LT_UGT, o.GT_ULT, o.GT_UGT]
ALL_MASKS = range(o.UNKNOWN + 1)


def state8(a, b):
    """Reference: the one concrete state of the pair at width 8."""
    if a == b:
        return o.EQ
    if a < b:
        return o.LT_ULT if (a & UMASK) < (b & UMASK) else o.LT_UGT
    return o.GT_ULT if (a & UMASK) < (b & UMASK) else o.GT_UGT


PREDICATES8 = {
    'int_lt': lambda a, b: a < b,
    'int_le': lambda a, b: a <= b,
    'int_eq': lambda a, b: a == b,
    'int_ne': lambda a, b: a != b,
    'int_gt': lambda a, b: a > b,
    'int_ge': lambda a, b: a >= b,
    'uint_lt': lambda a, b: (a & UMASK) < (b & UMASK),
    'uint_le': lambda a, b: (a & UMASK) <= (b & UMASK),
    'uint_gt': lambda a, b: (a & UMASK) > (b & UMASK),
    'uint_ge': lambda a, b: (a & UMASK) >= (b & UMASK),
}


def test_states_are_a_partition():
    assert sorted(ALL_STATES) == [1, 2, 4, 8, 16]
    assert o.UNKNOWN == 31


def test_true_masks_exhaustive():
    # a comparison holds for a concrete pair iff the pair's state is in
    # the comparison's true-mask.
    for a in VALUES:
        for b in VALUES:
            s = state8(a, b)
            for name, pred in PREDICATES8.items():
                hit = bool(o.TRUE_MASKS[name] & s)
                assert hit == pred(a, b), (name, a, b)


def test_every_state_reachable_at_width8():
    seen = 0
    for a in VALUES:
        for b in VALUES:
            seen |= state8(a, b)
    assert seen == o.UNKNOWN


def test_state_of_full_width():
    # state_of operates on machine words; check it against direct signed
    # and unsigned comparisons on boundary-crossing values.
    interesting = [MININT, MININT + 1, -2, -1, 0, 1, 2, MAXINT - 1, MAXINT]
    for a in interesting:
        for b in interesting:
            s = o.state_of(a, b)
            assert s in ALL_STATES
            assert (s == o.EQ) == (a == b)
            assert bool(s & (o.LT_ULT | o.LT_UGT)) == (a < b)
            assert bool(s & (o.LT_ULT | o.GT_ULT)) == (r_uint(a) < r_uint(b))


def test_mirror_singletons_exhaustive():
    for a in VALUES:
        for b in VALUES:
            assert o.mirror(state8(a, b)) == state8(b, a)


def test_mirror_is_bitwise():
    for mask in ALL_MASKS:
        assert o.mirror(o.mirror(mask)) == mask
        split = 0
        for s in ALL_STATES:
            if mask & s:
                split |= o.mirror(s)
        assert o.mirror(mask) == split


def test_known_result_semantics():
    for mask in ALL_MASKS:
        if not mask:
            continue
        states = [s for s in ALL_STATES if mask & s]
        for name in PREDICATES8:
            true_mask = o.TRUE_MASKS[name]
            res = o.known_result(mask, true_mask)
            if all(s & true_mask for s in states):
                assert res == o.KNOWN_TRUE
            elif not any(s & true_mask for s in states):
                assert res == o.KNOWN_FALSE
            else:
                assert res == o.RESULT_UNKNOWN


SIGN_KNOWLEDGE = [
    (True, True),    # sign unknown
    (True, False),   # known nonnegative
    (False, True),   # known negative
]


def consistent(value, may_nonneg, may_neg):
    return may_nonneg if value >= 0 else may_neg


def test_mask_from_signs_exact():
    # the sign-knowledge mask is exactly the set of states reachable by
    # pairs consistent with the knowledge: sound and precise.
    for a_nn, a_ng in SIGN_KNOWLEDGE:
        for b_nn, b_ng in SIGN_KNOWLEDGE:
            reachable = 0
            for a in VALUES:
                if not consistent(a, a_nn, a_ng):
                    continue
                for b in VALUES:
                    if consistent(b, b_nn, b_ng):
                        reachable |= state8(a, b)
            got = o.mask_from_signs(a_nn, a_ng, b_nn, b_ng)
            assert got == reachable, (a_nn, a_ng, b_nn, b_ng)


def test_mask_from_signs_couples_signed_and_unsigned():
    # the 116-site mined pattern: nonnegative operands make a stored
    # signed < answer an unsigned < query.
    both_nonneg = o.mask_from_signs(True, False, True, False)
    stored = o.TRUE_MASKS['int_lt'] & both_nonneg
    assert o.known_result(stored, o.TRUE_MASKS['uint_lt']) == o.KNOWN_TRUE
