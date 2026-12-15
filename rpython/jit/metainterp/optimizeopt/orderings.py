"""Pairwise ordering facts between two integers, as masks of five states.

For concrete machine words a and b, exactly one of five states holds:
equality, or one of the four combinations of signed and unsigned strict
order. Signed and unsigned equality coincide, so five states partition all
pairs. A mask is the set of states still considered possible; settling a
comparison guard intersects the mask, and a comparison folds when the
remaining states all agree on its outcome (known_result). The masks are
width-independent; test_orderings checks them exhaustively on 8-bit words.
"""

from rpython.rlib.rarithmetic import r_uint
from rpython.rlib.objectmodel import always_inline

EQ     = 1   # a == b
LT_ULT = 2   # a <s b and a <u b
LT_UGT = 4   # a <s b and a >u b (a negative, b nonnegative)
GT_ULT = 8   # a >s b and a <u b (a nonnegative, b negative)
GT_UGT = 16  # a >s b and a >u b
UNKNOWN = EQ | LT_ULT | LT_UGT | GT_ULT | GT_UGT

# the set of states in which each comparison returns true. A settled
# guard_true intersects the pair's mask with the comparison's true-mask;
# guard_false intersects with its complement within UNKNOWN.
TRUE_MASKS = {
    'int_lt':  LT_ULT | LT_UGT,
    'int_le':  LT_ULT | LT_UGT | EQ,
    'int_eq':  EQ,
    'int_ne':  UNKNOWN ^ EQ,
    'int_gt':  GT_ULT | GT_UGT,
    'int_ge':  GT_ULT | GT_UGT | EQ,
    'uint_lt': LT_ULT | GT_ULT,
    'uint_le': LT_ULT | GT_ULT | EQ,
    'uint_gt': LT_UGT | GT_UGT,
    'uint_ge': LT_UGT | GT_UGT | EQ,
}

KNOWN_FALSE = 0
KNOWN_TRUE = 1
RESULT_UNKNOWN = -1


@always_inline
def state_of(a, b):
    """The one state of the concrete machine words a and b."""
    if a == b:
        return EQ
    if a < b:
        if r_uint(a) < r_uint(b):
            return LT_ULT
        return LT_UGT
    if r_uint(a) < r_uint(b):
        return GT_ULT
    return GT_UGT


@always_inline
def mirror(mask):
    """The mask of the swapped pair: mirror(mask of (a, b)) is the mask
    of (b, a). An involution; equality is symmetric, the strict states
    swap both their signed and their unsigned direction."""
    swapped = mask & EQ
    if mask & LT_ULT:
        swapped |= GT_UGT
    if mask & GT_UGT:
        swapped |= LT_ULT
    if mask & LT_UGT:
        swapped |= GT_ULT
    if mask & GT_ULT:
        swapped |= LT_UGT
    return swapped


@always_inline
def known_result(mask, true_mask):
    """Fold a comparison against the pair's mask: KNOWN_TRUE if every
    possible state satisfies it, KNOWN_FALSE if none does."""
    if mask & (true_mask ^ UNKNOWN) == 0:
        return KNOWN_TRUE
    if mask & true_mask == 0:
        return KNOWN_FALSE
    return RESULT_UNKNOWN


def mask_from_signs(a_may_nonneg, a_may_neg, b_may_nonneg, b_may_neg):
    """The states compatible with sign knowledge about a and b. The
    cross-sign states pin both orders (a negative, b nonnegative means
    a <s b and a >u b), so excluding signs couples signed and unsigned
    order. Exact: test_mask_from_signs_exact."""
    mask = 0
    if (a_may_nonneg and b_may_nonneg) or (a_may_neg and b_may_neg):
        # a sign both values may share: any same-sign state is reachable.
        mask |= EQ | LT_ULT | GT_UGT
    if a_may_neg and b_may_nonneg:
        mask |= LT_UGT
    if a_may_nonneg and b_may_neg:
        mask |= GT_ULT
    return mask
