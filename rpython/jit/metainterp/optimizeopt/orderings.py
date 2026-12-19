"""Pairwise ordering facts between two integers, as masks of five states.

For concrete machine words a and b, exactly one of five states holds:
equality, or one of the four combinations of signed and unsigned strict
order. Signed and unsigned equality coincide, so five states partition all
pairs. A mask is the set of states still considered possible; settling a
comparison guard intersects the mask, and a comparison folds when the
remaining states all agree on its outcome (known_result). Joint states,
rather than separate signed and unsigned bits, make this the reduced
product of the two order domains: it can express their correlation, e.g.
"the orders agree" for same-signed operands (mask_from_signs), which
separate bits cannot. The masks are width-independent; test_orderings
checks them exhaustively on 8-bit words.
"""

from rpython.rlib.rarithmetic import r_uint
from rpython.rlib.objectmodel import always_inline, compute_identity_hash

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

# flag bit above the five state bits, used by OrderingRing._intersect to
# carry the changed flag and the new mask in a single int
_CHANGED = UNKNOWN + 1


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


def _strongest(mask, lt_mask, gt_mask, suffix):
    # the strongest relation of one family (signed or unsigned) that every
    # state in mask satisfies, or '' if none does
    if mask == EQ:
        return '=='
    if mask & ~lt_mask == 0:
        return '<' + suffix
    if mask & ~gt_mask == 0:
        return '>' + suffix
    if mask & ~(lt_mask | EQ) == 0:
        return '<=' + suffix
    if mask & ~(gt_mask | EQ) == 0:
        return '>=' + suffix
    if mask & EQ == 0:
        return '!='
    return ''

def describe(a, b, mask):
    """A human-readable form of the facts in mask about the pair (a, b),
    given as strings, for logging: 'i1 < i2, i1 <u i2   [mask 2]'. Only
    the strongest relation per family is shown, unsigned ones spelled
    with a 'u' suffix like the rule DSL's '>>u'; the raw mask is kept for
    the states that the relations cannot express."""
    if mask == 0:
        return '%s, %s: contradiction   [mask 0]' % (a, b)
    signed = _strongest(mask, LT_ULT | LT_UGT, GT_ULT | GT_UGT, '')
    unsigned = _strongest(mask, LT_ULT | GT_ULT, LT_UGT | GT_UGT, 'u')
    # a strict order of the other family already implies inequality
    if signed == '!=' and (unsigned == '<u' or unsigned == '>u'):
        signed = ''
    if unsigned == '!=' and (signed == '<' or signed == '>'):
        unsigned = ''
    parts = []
    if signed:
        parts.append('%s %s %s' % (a, signed, b))
    if unsigned and unsigned != signed:
        parts.append('%s %s %s' % (a, unsigned, b))
    if not parts:
        parts.append('%s ? %s' % (a, b))
    return '%s   [mask %d]' % (', '.join(parts), mask)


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


class OrderingRing(object):
    """A small FIFO ring of settled pairs. Pairs are stored in canonical
    order, decided by identity hash: unique in PyPy's GCs, so a total
    order (an untranslated tie only splits a pair over two entries, which
    loses precision but never soundness). The ring is cleared at labels;
    sized by trace mining: 16 entries retain 99.8% of the justifying
    facts, and most segments settle none at all, so the empty check is
    the common case."""

    def __init__(self, size=16):
        self.boxes_a = [None] * size
        self.boxes_b = [None] * size
        self.masks = [0] * size
        self.size = size
        self.occupancy = 0
        self.next = 0

    def clear(self):
        for i in range(self.occupancy):
            self.boxes_a[i] = None
            self.boxes_b[i] = None
        self.occupancy = 0
        self.next = 0

    def _find(self, x, y):
        for i in range(self.occupancy):
            if self.boxes_a[i] is x and self.boxes_b[i] is y:
                return i
        return -1

    @always_inline
    def intersect(self, a, b, mask):
        """Intersect the pair's mask with a settled comparison's mask,
        given for the order (a, b). Returns (newmask, changed): the
        pair's new mask in that same order (0 means the facts contradict,
        the trace is unreachable), and whether the stored mask changed (a
        fresh insert counts as changed)."""
        # _intersect carries both values in one int, so that after inlining the
        # tuple is allocation-removed.
        encoded = self._intersect(a, b, mask)
        return encoded & UNKNOWN, (encoded & _CHANGED) != 0

    def _intersect(self, a, b, mask):
        swap = compute_identity_hash(a) > compute_identity_hash(b)
        if swap:
            a, b = b, a
            mask = mirror(mask)
        i = self._find(a, b)
        changed = _CHANGED
        if i >= 0:
            newmask = mask & self.masks[i]
            if newmask == self.masks[i]:
                changed = 0
            self.masks[i] = newmask
            mask = newmask
        else:
            if self.occupancy < self.size:
                i = self.occupancy
                self.occupancy += 1
            else:
                i = self.next
                self.next += 1
                if self.next == self.size:
                    self.next = 0
            self.boxes_a[i] = a
            self.boxes_b[i] = b
            self.masks[i] = mask
        if swap:
            mask = mirror(mask)
        return mask | changed

    def get_mask(self, a, b):
        """The pair's mask, oriented to the order (a, b); UNKNOWN when
        nothing was recorded about the pair."""
        if self.occupancy == 0:
            return UNKNOWN
        swap = compute_identity_hash(a) > compute_identity_hash(b)
        if swap:
            a, b = b, a
        i = self._find(a, b)
        if i < 0:
            return UNKNOWN
        if swap:
            return mirror(self.masks[i])
        return self.masks[i]
