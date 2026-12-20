"""Exhaustive tests for the pairwise ordering masks in orderings.py.

The five states and every mask operation are width-independent statements
about signed and unsigned order, so checking them exhaustively over all
pairs of 8-bit words validates the constants completely.
"""
import itertools
import pytest

from rpython.rlib.rarithmetic import r_uint
from rpython.jit.metainterp.optimizeopt import orderings as o
from rpython.jit.metainterp.optimizeopt.intutils import MININT, MAXINT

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


class Box(object):
    pass


class TestOrderingRing(object):
    def make(self, size=4):
        return o.OrderingRing(size)

    def test_unseen_pair_is_unknown(self):
        ring = self.make()
        a, b = Box(), Box()
        assert ring.get_mask(a, b) == o.UNKNOWN

    def test_intersect_and_query_both_orders(self):
        ring = self.make()
        a, b = Box(), Box()
        new, changed = ring.intersect(a, b, o.TRUE_MASKS['int_lt'])
        assert new == o.TRUE_MASKS['int_lt']
        assert changed   # a fresh insert counts as a change
        assert ring.get_mask(a, b) == o.TRUE_MASKS['int_lt']
        assert ring.get_mask(b, a) == o.mirror(o.TRUE_MASKS['int_lt'])

    def test_second_intersect_narrows(self):
        # le then ne narrows to lt, whatever the order of the two guards.
        ring = self.make()
        a, b = Box(), Box()
        ring.intersect(a, b, o.TRUE_MASKS['int_le'])
        new, changed = ring.intersect(b, a, o.TRUE_MASKS['int_ne'])
        assert new == o.mirror(o.TRUE_MASKS['int_lt'])
        assert changed
        assert ring.get_mask(a, b) == o.TRUE_MASKS['int_lt']

    def test_changed_flag_false_when_nothing_new(self):
        ring = self.make()
        a, b = Box(), Box()
        ring.intersect(a, b, o.TRUE_MASKS['int_lt'])
        # the same fact again: no change
        new, changed = ring.intersect(a, b, o.TRUE_MASKS['int_lt'])
        assert new == o.TRUE_MASKS['int_lt']
        assert not changed
        # a weaker fact: no change either, whatever the operand order
        new, changed = ring.intersect(b, a, o.TRUE_MASKS['int_gt'])
        assert new == o.mirror(o.TRUE_MASKS['int_lt'])
        assert not changed

    def test_contradiction_yields_empty_mask(self):
        ring = self.make()
        a, b = Box(), Box()
        ring.intersect(a, b, o.TRUE_MASKS['int_lt'])
        assert ring.intersect(a, b, o.TRUE_MASKS['int_gt']) == (0, True)

    def test_fifo_eviction(self):
        ring = self.make(size=2)
        pairs = [(Box(), Box()) for _ in range(3)]
        for a, b in pairs:
            ring.intersect(a, b, o.TRUE_MASKS['int_lt'])
        assert ring.get_mask(*pairs[0]) == o.UNKNOWN   # evicted
        assert ring.get_mask(*pairs[1]) == o.TRUE_MASKS['int_lt']
        assert ring.get_mask(*pairs[2]) == o.TRUE_MASKS['int_lt']

    def test_reintersect_is_not_an_insert(self):
        ring = self.make(size=2)
        a, b = Box(), Box()
        c, d = Box(), Box()
        ring.intersect(a, b, o.TRUE_MASKS['int_le'])
        ring.intersect(c, d, o.TRUE_MASKS['int_lt'])
        ring.intersect(a, b, o.TRUE_MASKS['int_ne'])   # narrows in place
        assert ring.get_mask(c, d) == o.TRUE_MASKS['int_lt']
        assert ring.get_mask(a, b) == o.TRUE_MASKS['int_lt']

    def test_wraparound_keeps_working(self):
        ring = self.make(size=2)
        pairs = [(Box(), Box()) for _ in range(7)]
        for a, b in pairs:
            ring.intersect(a, b, o.TRUE_MASKS['int_ne'])
        assert ring.get_mask(*pairs[-1]) == o.TRUE_MASKS['int_ne']
        assert ring.get_mask(*pairs[-2]) == o.TRUE_MASKS['int_ne']
        assert ring.get_mask(*pairs[0]) == o.UNKNOWN

    def test_clear(self):
        ring = self.make()
        a, b = Box(), Box()
        ring.intersect(a, b, o.TRUE_MASKS['int_eq'])
        ring.clear()
        assert ring.get_mask(a, b) == o.UNKNOWN


class TestRingBoundsInteraction(object):
    """White-box tests for how OptIntBounds combines the ordering
    with the interval bounds: facts are stored as given; what the bounds
    imply about a pair is intersected at query time (_order_mask); and a
    narrowing intersect re-triggers the interval updates of the combined
    fact (_propagate_order_to_bounds)."""

    def make_optimizer(self, range0, range1):
        from rpython.jit.metainterp.resoperation import InputArgInt
        from rpython.jit.metainterp.optimizeopt import intbounds

        class FakeOptimizer(object):
            log_operations_intbounds = None

            def as_operation(self, box, required_opnum=-1):
                return None  # input arguments are not operations

        opt = intbounds.OptIntBounds()
        opt.optimizer = FakeOptimizer()
        i0, i1 = InputArgInt(), InputArgInt()
        opt.getintbound(i0).intersect_const(*range0)
        opt.getintbound(i1).intersect_const(*range1)
        return opt, i0, i1

    def query_order_mask(self, opt, i0, i1):
        return opt._order_mask(
            i0, opt.getintbound(i0), i1, opt.getintbound(i1))

    def test_order_fact_narrowed_by_bounds_at_query_time(self):
        from rpython.jit.metainterp.optimizeopt import intbounds
        opt, i0, i1 = self.make_optimizer((0, 10), (0, 10))
        # a settled int_le is stored as given...
        opt.intersect_order(i0, i1, intbounds.TM_INT_LE)
        assert opt.orderings.get_mask(i0, i1) == intbounds.TM_INT_LE
        # ...but both operands are nonnegative, so a query sees only EQ
        # and LT_ULT
        assert self.query_order_mask(opt, i0, i1) == o.EQ | o.LT_ULT

    def test_order_fact_combines_with_implied_le_to_lt(self):
        from rpython.jit.metainterp.optimizeopt import intbounds
        opt, i0, i1 = self.make_optimizer((0, 10), (10, 20))
        # the bounds imply i0 <= i1, which never reaches the ordering (the
        # rules fold such a comparison before its guard settles); a
        # settled int_ne combines with it at query time to strict signed
        # and unsigned less-than
        opt.intersect_order(i0, i1, intbounds.TM_INT_NE)
        assert self.query_order_mask(opt, i0, i1) == o.LT_ULT
        b0 = opt.getintbound(i0)
        b1 = opt.getintbound(i1)
        assert opt.known_lt(i0, b0, i1, b1)
        assert opt.known_unsigned_lt(i0, b0, i1, b1)

    def test_order_narrowing_propagates_to_bounds(self):
        from rpython.jit.metainterp.optimizeopt import intbounds
        opt, i0, i1 = self.make_optimizer((0, 10), (0, 10))
        opt.intersect_order(i0, i1, intbounds.TM_INT_LE)
        # le alone changes no interval here
        assert opt.getintbound(i0).upper == 10
        # ne narrows the ordering's mask to strict lt, which must re-trigger
        # the interval updates of make_int_lt
        opt.intersect_order(i0, i1, intbounds.TM_INT_NE)
        assert opt.orderings.get_mask(i0, i1) == o.LT_ULT | o.LT_UGT
        assert opt.getintbound(i0).upper == 9
        assert opt.getintbound(i1).lower == 1

    def test_order_narrowing_to_eq_intersects_bounds(self):
        from rpython.jit.metainterp.optimizeopt import intbounds
        opt, i0, i1 = self.make_optimizer((0, 10), (5, 30))
        opt.intersect_order(i0, i1, intbounds.TM_INT_LE)
        opt.intersect_order(i0, i1, intbounds.TM_INT_GE)
        assert opt.orderings.get_mask(i0, i1) == o.EQ
        # equality intersects the two bounds
        assert opt.getintbound(i0).lower == 5
        assert opt.getintbound(i1).upper == 10

    def test_order_narrowing_single_state_updates_both_families(self):
        from rpython.jit.metainterp.optimizeopt import intbounds
        opt, i0, i1 = self.make_optimizer((MININT, MAXINT), (MININT, MAXINT))
        opt.intersect_order(i0, i1, intbounds.TM_INT_LT)
        opt.intersect_order(i0, i1, intbounds.TM_UINT_GT)
        # signed less but unsigned greater: i0 negative, i1 nonnegative
        assert opt.orderings.get_mask(i0, i1) == o.LT_UGT
        # the signed strict projection must have been applied
        assert opt.getintbound(i0).upper == MAXINT - 1
        assert opt.getintbound(i1).lower == MININT + 1


def test_describe():
    assert o.describe('a', 'b', o.EQ) == 'a == b   [mask 1]'
    assert o.describe('a', 'b', o.LT_ULT) == 'a < b, a <u b   [mask 2]'
    # same-sign lt: signed and unsigned order agree
    assert o.describe('a', 'b', o.LT_ULT | o.EQ) == (
        'a <= b, a <=u b   [mask 3]')
    # a negative, b nonnegative
    assert o.describe('a', 'b', o.LT_UGT) == 'a < b, a >u b   [mask 4]'
    # unsigned only
    assert o.describe('a', 'b', o.LT_ULT | o.GT_ULT) == 'a <u b   [mask 10]'
    assert o.describe('a', 'b', o.UNKNOWN ^ o.EQ) == 'a != b   [mask 30]'
    assert o.describe('a', 'b', o.UNKNOWN) == 'a ? b   [mask 31]'
    assert o.describe('a', 'b', 0) == 'a, b: contradiction   [mask 0]'
