from rpython.jit.metainterp.history import ConstInt
from rpython.jit.metainterp.optimize import InvalidLoop
from rpython.jit.metainterp.optimizeopt.intutils import IntBound, inverse_odd_word
from rpython.jit.metainterp.optimizeopt.optimizer import (Optimization, CONST_1,
    CONST_0, PASS_OP_ON, OptimizationResult)
from rpython.jit.metainterp.optimizeopt.util import (
    make_dispatcher_method, have_dispatcher_method, get_box_replacement)
from rpython.jit.metainterp.optimizeopt.info import getptrinfo
from rpython.jit.metainterp.resoperation import rop
from rpython.jit.metainterp.optimizeopt import vstring
from rpython.jit.metainterp.optimizeopt import autogenintrules
from rpython.jit.metainterp.optimizeopt import orderings
from rpython.jit.codewriter.effectinfo import EffectInfo
from rpython.rlib.rarithmetic import intmask, r_uint
from rpython.rlib.debug import debug_print
from rpython.rlib import objectmodel

def get_integer_min(is_unsigned, byte_size):
    if is_unsigned:
        return 0
    else:
        return -(1 << ((byte_size << 3) - 1))


def get_integer_max(is_unsigned, byte_size):
    if is_unsigned:
        return (1 << (byte_size << 3)) - 1
    else:
        return (1 << ((byte_size << 3) - 1)) - 1


def safe_signed_subtraction(a, b):
    return intmask(r_uint(a) - r_uint(b))


def safe_signed_negation(a):
    return safe_signed_subtraction(0, a)

TM_INT_LT = orderings.TRUE_MASKS['int_lt']
TM_INT_LE = orderings.TRUE_MASKS['int_le']
TM_INT_EQ = orderings.TRUE_MASKS['int_eq']
TM_INT_NE = orderings.TRUE_MASKS['int_ne']
TM_INT_GT = orderings.TRUE_MASKS['int_gt']
TM_INT_GE = orderings.TRUE_MASKS['int_ge']
TM_UINT_LT = orderings.TRUE_MASKS['uint_lt']
TM_UINT_LE = orderings.TRUE_MASKS['uint_le']
TM_UINT_GT = orderings.TRUE_MASKS['uint_gt']
TM_UINT_GE = orderings.TRUE_MASKS['uint_ge']


class OptIntBounds(Optimization):
    """Keeps track of the bounds placed on integers by guards and remove
       redundant guards"""

    def __init__(self):
        self.orderings = orderings.OrderingRing()
        # the operation currently being optimized, only kept when
        # jit-log-intbounds is on, so that a fold the ordering decides can
        # name the operation it folded
        self._logging_current_op = None

    def setup(self):
        self.optimizer.optintbounds = self

    def optimize_LABEL(self, op):
        # ordering facts are only used within one trace segment
        logger = self.optimizer.log_operations_intbounds
        if logger and self.orderings.occupancy:
            logger.log_order_cleared(self.orderings.occupancy)
        self.orderings.clear()
        return self.emit(op)

    def import_settled_comparison(self, op):
        """Called when unrolling forces a short-preamble comparison into
        the peeled loop: if its result is already known, settle the
        ordering fact it certifies. This is the only point where the fact
        can enter the new trace segment's ordering: the guard that
        settled it in the preamble is dropped in the peeled loop,
        because its condition is already proven by the imported bound."""
        if op.is_constant() or op.is_inputarg():
            return
        opnum = op.getopnum()
        if (rop.INT_LT <= opnum <= rop.INT_GE or
                rop.UINT_LT <= opnum <= rop.UINT_GE):
            b = self.getintbound(op)
            if b.is_constant():
                # dispatch directly instead of going through
                # propagate_bounds_backward: as_operation would refuse the
                # op, which is not emitted in this trace segment; it is
                # valid here because force_op_from_preamble hands it to us
                dispatch_bounds_ops(self, op)

    def intersect_order(self, box1, box2, mask):
        """Record a settled ordering fact about the pair (box1, box2).
        The fact is stored as given: what the bounds imply about the pair
        is intersected at query time (_order_mask), so the common settle
        path does no bounds work. A fact the bounds already imply mostly
        never gets here anyway, because the rules fold its comparison to
        a constant and the guard disappears."""
        box1 = get_box_replacement(box1)
        box2 = get_box_replacement(box2)
        if box1.is_constant() or box2.is_constant() or box1 is box2:
            # facts involving a constant live in the boxes' bounds; a pair
            # of identical boxes never needs the ordering either
            return
        newmask, changed = self.orderings.intersect(box1, box2, mask)
        logger = self.optimizer.log_operations_intbounds
        if logger and changed:
            logger.log_order_recorded(box1, box2, mask, newmask,
                                      self.orderings.occupancy,
                                      self.orderings.size)
        if newmask == 0:
            raise InvalidLoop("contradictory order facts about an integer "
                              "pair: unreachable trace")
        if changed and newmask != mask:
            # the ordering combined this fact with an earlier one into
            # something stronger than either (e.g. le and ne into lt):
            # apply the interval projections of the combined fact
            self._propagate_order_to_bounds(box1, box2, newmask)

    def _propagate_order_to_bounds(self, box1, box2, mask):
        """Re-trigger the bound updates for a narrowed ordering mask, by
        dispatching back to the make_* helpers. Terminates: the helpers
        re-enter intersect_order, but the ordering already stores the narrowed
        mask, so the stored mask cannot change again and no further
        narrowing fires; the helpers' own interval updates are
        change-gated as always. A single state can imply both a signed
        and an unsigned strict order, so the two families are checked
        independently. There is no decode for a pure ne mask: an
        inequality of two non-constant boxes has no interval
        projection."""
        if mask == orderings.EQ:
            self.make_eq(box1, box2)
            return
        if orderings.known_result(mask, TM_INT_LT) == orderings.KNOWN_TRUE:
            self.make_int_lt(box1, box2)
        elif orderings.known_result(mask, TM_INT_GT) == orderings.KNOWN_TRUE:
            self.make_int_gt(box1, box2)
        elif orderings.known_result(mask, TM_INT_LE) == orderings.KNOWN_TRUE:
            self.make_int_le(box1, box2)
        elif orderings.known_result(mask, TM_INT_GE) == orderings.KNOWN_TRUE:
            self.make_int_ge(box1, box2)
        if orderings.known_result(mask, TM_UINT_LT) == orderings.KNOWN_TRUE:
            self.make_unsigned_lt(box1, box2)
        elif orderings.known_result(mask, TM_UINT_GT) == orderings.KNOWN_TRUE:
            self.make_unsigned_gt(box1, box2)
        elif orderings.known_result(mask, TM_UINT_LE) == orderings.KNOWN_TRUE:
            self.make_unsigned_le(box1, box2)
        elif orderings.known_result(mask, TM_UINT_GE) == orderings.KNOWN_TRUE:
            self.make_unsigned_ge(box1, box2)

    def _mask_from_bounds(self, bound0, bound1):
        """The pairwise order knowledge that the two bounds already imply:
        sign knowledge couples the signed and unsigned order, and the
        nonstrict orders compose with inequality to the strict ones."""
        mask = orderings.mask_from_signs(
            not bound0.known_negative(), not bound0.known_nonnegative(),
            not bound1.known_negative(), not bound1.known_nonnegative())
        if bound0.known_le(bound1):
            mask &= TM_INT_LE
        if bound0.known_ge(bound1):
            mask &= TM_INT_GE
        if bound0.known_unsigned_le(bound1):
            mask &= TM_UINT_LE
        if bound0.known_unsigned_ge(bound1):
            mask &= TM_UINT_GE
        if bound0.known_ne(bound1):
            mask &= TM_INT_NE
        return mask

    def _order_mask(self, box0, bound0, box1, bound1):
        mask = self.orderings.get_mask(box0, box1)
        if mask == orderings.UNKNOWN:
            # the ordering stores no facts about constants, but a
            # comparison of a difference with 0 is a comparison of the
            # difference's operands
            if bound1.known_eq_const(0):
                mask = self._sub_mask_vs_zero(box0)
            elif bound0.known_eq_const(0):
                mask = orderings.mirror(self._sub_mask_vs_zero(box1))
            if mask == orderings.UNKNOWN:
                return mask
        return mask & self._mask_from_bounds(bound0, bound1)

    def _sub_mask_vs_zero(self, box):
        """The mask of the pair (box, 0) that the ordering implies when
        box = int_sub(a, b), from the recorded facts about (a, b),
        sharpened like any query by what the bounds imply about the pair.
        Without a recorded fact it gives nothing: what the bounds of a
        and b alone imply about box is already in box's own bound, via
        sub_bound.
        - a != b: a - b != 0, even when the subtraction wraps.
        - a >= b and b >= 0: 0 <= a - b <= a, no overflow.
        - a <= b and a >= 0: -b <= a - b <= 0, no overflow.
        - a >=u b and a >= 0: the wrapped difference is the unsigned
          difference, in [0, a].
        - a <=u b and b >= 0: likewise, a - b is in [-b, 0].
        The strict versions follow by intersecting with the first rule."""
        if self.orderings.occupancy == 0 or box.is_constant():
            return orderings.UNKNOWN
        op = self.optimizer.as_operation(box, rop.INT_SUB)
        if op is None:
            return orderings.UNKNOWN
        a = get_box_replacement(op.getarg(0))
        b = get_box_replacement(op.getarg(1))
        m = self.orderings.get_mask(a, b)
        if m == orderings.UNKNOWN:
            return m
        ba = self.getintbound(a)
        bb = self.getintbound(b)
        m &= self._mask_from_bounds(ba, bb)
        mask = orderings.UNKNOWN
        if not m & orderings.EQ:
            mask &= TM_INT_NE
        if ((orderings.known_result(m, TM_INT_GE) == orderings.KNOWN_TRUE
                    and bb.known_nonnegative()) or
                (orderings.known_result(m, TM_UINT_GE) == orderings.KNOWN_TRUE
                    and ba.known_nonnegative())):
            mask &= TM_INT_GE
        if ((orderings.known_result(m, TM_INT_LE) == orderings.KNOWN_TRUE
                    and ba.known_nonnegative()) or
                (orderings.known_result(m, TM_UINT_LE) == orderings.KNOWN_TRUE
                    and bb.known_nonnegative())):
            mask &= TM_INT_LE
        return mask

    @objectmodel.specialize.arg(2)
    def _emit_generated(self, op, opnum):
        """Emit with a known opcode and a statically selected dispatcher."""
        if not OptIntBounds.have_postprocess_op(self, opnum):
            self.last_emitted_operation = op
            return PASS_OP_ON
        return self.emit_result(OptimizationResult(self, op))

    def propagate_forward(self, op):
        if self.optimizer.log_operations_intbounds:
            self._logging_current_op = op
        return dispatch_opt(self, op)

    def propagate_bounds_backward(self, box):
        # FIXME: This takes care of the instruction where box is the result
        #        but the bounds produced by all instructions where box is
        #        an argument might also be tighten
        b = self.getintbound(box)
        if b.is_constant():
            self.make_constant_int(box, b.get_constant_int())

        box1 = self.optimizer.as_operation(box)
        if box1 is not None:
            dispatch_bounds_ops(self, box1)

    def _postprocess_guard_true_false_value(self, op):
        if op.getarg(0).type == 'i':
            self.propagate_bounds_backward(op.getarg(0))

    postprocess_GUARD_TRUE = _postprocess_guard_true_false_value
    postprocess_GUARD_FALSE = _postprocess_guard_true_false_value
    postprocess_GUARD_VALUE = _postprocess_guard_true_false_value

    def postprocess_INT_OR(self, op):
        arg0 = get_box_replacement(op.getarg(0))
        arg1 = get_box_replacement(op.getarg(1))
        b0 = self.getintbound(arg0)
        b1 = self.getintbound(arg1)
        if b0.and_bound(b1).known_eq_const(0):
            self.pure_from_args2(rop.INT_ADD,
                                 arg0, arg1, op)
            self.pure_from_args2(rop.INT_XOR,
                                arg0, arg1, op)
        b = b0.or_bound(b1)
        self.getintbound(op).intersect(b)

    def postprocess_INT_XOR(self, op):
        arg0 = get_box_replacement(op.getarg(0))
        arg1 = get_box_replacement(op.getarg(1))
        b0 = self.getintbound(arg0)
        b1 = self.getintbound(arg1)
        if b0.and_bound(b1).known_eq_const(0):
            self.pure_from_args2(rop.INT_ADD,
                                 arg0, arg1, op)
            self.pure_from_args2(rop.INT_OR,
                                 arg0, arg1, op)
        b = b0.xor_bound(b1)
        self.getintbound(op).intersect(b)

    def postprocess_INT_AND(self, op):
        b1 = self.getintbound(op.getarg(0))
        b2 = self.getintbound(op.getarg(1))
        b = b1.and_bound(b2)
        self.getintbound(op).intersect(b)

    def postprocess_INT_SUB(self, op):
        arg0 = op.getarg(0)
        arg1 = op.getarg(1)
        # int_sub(x, C) is always canonicalized to int_add(x, -C) by
        # sub_const_normalize, so arg1 can never be a constant here
        assert not isinstance(arg1, ConstInt)
        b0 = self.getintbound(arg0)
        b1 = self.getintbound(arg1)
        b = b0.sub_bound(b1)
        self.getintbound(op).intersect(b)
        self.optimizer.pure_from_args2(rop.INT_ADD, op, arg1, arg0)
        self.optimizer.pure_from_args2(rop.INT_SUB, arg0, op, arg1)


    def postprocess_INT_ADD(self, op):
        arg0 = get_box_replacement(op.getarg(0))
        arg1 = get_box_replacement(op.getarg(1))
        b0 = self.getintbound(arg0)
        if arg0 is arg1: # x + x is even
            b = b0.lshift_bound(IntBound.from_constant(1))
        else:
            b1 = self.getintbound(arg1)
            b = b0.add_bound(b1)
        self.getintbound(op).intersect(b)
        # Synthesize the reverse op for optimize_default to reuse
        self.optimizer.pure_from_args2(rop.INT_SUB, op, arg1, arg0)
        self.optimizer.pure_from_args2(rop.INT_SUB, op, arg0, arg1)
        if isinstance(arg0, ConstInt):
            # invert the constant
            inv_arg0 = ConstInt(safe_signed_negation(arg0.getint()))
        elif isinstance(arg1, ConstInt):
            # commutative
            inv_arg0 = ConstInt(safe_signed_negation(arg1.getint()))
            arg1 = arg0
        else:
            return
        self.optimizer.pure_from_args2(rop.INT_SUB, arg1, inv_arg0, op)
        self.optimizer.pure_from_args2(rop.INT_SUB, arg1, op, inv_arg0)
        self.optimizer.pure_from_args2(rop.INT_ADD, op, inv_arg0, arg1)
        self.optimizer.pure_from_args2(rop.INT_ADD, inv_arg0, op, arg1)

    def postprocess_INT_MUL(self, op):
        b1 = self.getintbound(op.getarg(0))
        b2 = self.getintbound(op.getarg(1))
        r = self.getintbound(op)
        b = b1.mul_bound(b2)
        r.intersect(b)

    def postprocess_CALL_PURE_I(self, op):
        # dispatch based on 'oopspecindex' to a method that handles
        # specifically the given oopspec call.
        effectinfo = op.getdescr().get_extra_info()
        oopspecindex = effectinfo.oopspecindex
        if oopspecindex == EffectInfo.OS_INT_PY_DIV:
            self.post_call_INT_PY_DIV(op)
        elif oopspecindex == EffectInfo.OS_INT_PY_MOD:
            self.post_call_INT_PY_MOD(op)

    def post_call_INT_PY_DIV(self, op):
        b1 = self.getintbound(op.getarg(1))
        b2 = self.getintbound(op.getarg(2))
        r = self.getintbound(op)
        r.intersect(b1.py_div_bound(b2))

    def post_call_INT_PY_MOD(self, op):
        b1 = self.getintbound(op.getarg(1))
        b2 = self.getintbound(op.getarg(2))
        r = self.getintbound(op)
        r.intersect(b1.mod_bound(b2))

    def postprocess_INT_LSHIFT(self, op):
        arg0 = get_box_replacement(op.getarg(0))
        b1 = self.getintbound(arg0)
        arg1 = get_box_replacement(op.getarg(1))
        b2 = self.getintbound(arg1)
        r = self.getintbound(op)
        b = b1.lshift_bound(b2)
        r.intersect(b)
        if b1.lshift_bound_cannot_overflow(b2):
            # Synthesize the reverse op for optimize_default to reuse.
            # This is important because overflow checking for lshift is done
            # like this (in ll_int_lshift_ovf in rint.py):
            #  result = x << y
            #  if (result >> y) != x:
            #      raise OverflowError("x<<y loosing bits or changing sign")
            self.pure_from_args2(rop.INT_RSHIFT,
                                 op, arg1, arg0)

    def postprocess_INT_RSHIFT(self, op):
        b1 = self.getintbound(op.getarg(0))
        b2 = self.getintbound(op.getarg(1))
        b = b1.rshift_bound(b2)
        r = self.getintbound(op)
        r.intersect(b)

    def postprocess_UINT_RSHIFT(self, op):
        b1 = self.getintbound(op.getarg(0))
        b2 = self.getintbound(op.getarg(1))
        b = b1.urshift_bound(b2)
        r = self.getintbound(op)
        r.intersect(b)

    def optimize_GUARD_NO_OVERFLOW(self, op):
        lastop = self.last_emitted_operation
        if lastop is not None:
            opnum = lastop.getopnum()
            args = lastop.getarglist()
            result = lastop
            # If the INT_xxx_OVF was replaced with INT_xxx or removed
            # completely, then we can kill the GUARD_NO_OVERFLOW.
            if (opnum != rop.INT_ADD_OVF and
                opnum != rop.INT_SUB_OVF and
                opnum != rop.INT_MUL_OVF):
                return
            # Else, synthesize the non overflowing op for optimize_default to
            # reuse, as well as the reverse op
            elif opnum == rop.INT_ADD_OVF:
                # int_sub(result, C) gets canonicalized to int_add(result, -C)
                # by the rule engine, so avoid synthesizing the dead int_sub
                # form and instead synthesize the int_add form directly
                if isinstance(args[1], ConstInt):
                    self._pure_add_negated_const(result, args[1], args[0])
                else:
                    self.pure_from_args2(rop.INT_SUB, result, args[1], args[0])
                if isinstance(args[0], ConstInt):
                    self._pure_add_negated_const(result, args[0], args[1])
                else:
                    self.pure_from_args2(rop.INT_SUB, result, args[0], args[1])
            elif opnum == rop.INT_SUB_OVF:
                self.pure_from_args2(rop.INT_ADD, result, args[1], args[0])
                self.pure_from_args2(rop.INT_SUB, args[0], result, args[1])
            return self.emit(op)

    def _pure_add_negated_const(self, result, constarg, other):
        negi = safe_signed_negation(constarg.getint())
        self.pure_from_args2(rop.INT_ADD, result, ConstInt(negi), other)

    def optimize_GUARD_OVERFLOW(self, op):
        # If INT_xxx_OVF was replaced by INT_xxx, *but* we still see
        # GUARD_OVERFLOW, then the loop is invalid.
        lastop = self.last_emitted_operation
        if lastop is None:
            return # e.g. beginning of the loop
        opnum = lastop.getopnum()
        if opnum not in (rop.INT_ADD_OVF, rop.INT_SUB_OVF, rop.INT_MUL_OVF):
            raise InvalidLoop('An INT_xxx_OVF was proven not to overflow but' +
                              'guarded with GUARD_OVERFLOW')

        return self.emit(op)

    def optimize_INT_ADD_OVF(self, op):
        b1 = self.getintbound(op.getarg(0))
        b2 = self.getintbound(op.getarg(1))
        if b1.add_bound_cannot_overflow(b2):
            # Transform into INT_ADD.  The following guard will be killed
            # by optimize_GUARD_NO_OVERFLOW; if we see instead an
            # optimize_GUARD_OVERFLOW, then InvalidLoop.

            # NB: this case also takes care of int_add_ovf with 0 as one of the
            # arguments
            op = self.replace_op_with(op, rop.INT_ADD)
            return self.optimizer.send_extra_operation(op)
        return self.emit(op)

    def postprocess_INT_ADD_OVF(self, op):
        arg0 = get_box_replacement(op.getarg(0))
        arg1 = get_box_replacement(op.getarg(1))
        b0 = self.getintbound(arg0)
        b1 = self.getintbound(arg1)
        # we can always give the result a bound. if the int_add_ovf is followed
        # by a guard_no_overflow, then we know no overflow occurred, and the
        # bound is correct. Otherwise, it must be followed by a guard_overflow
        # and it is also fine to give the result a bound, because the result
        # box must never be used in the rest of the trace
        if arg0 is arg1:
            resbound = b0.mul2_bound_no_overflow()
        else:
            resbound = b0.add_bound_no_overflow(b1)
        r = self.getintbound(op)
        r.intersect(resbound)

    def optimize_INT_SUB_OVF(self, op):
        arg0 = get_box_replacement(op.getarg(0))
        arg1 = get_box_replacement(op.getarg(1))
        b0 = self.getintbound(arg0)
        b1 = self.getintbound(arg1)
        if arg0.same_box(arg1):
            self.make_constant_int(op, 0)
            return None
        if b0.sub_bound_cannot_overflow(b1):
            # this case takes care of int_sub_ovf(x, 0) as well
            op = self.replace_op_with(op, rop.INT_SUB)
            return self.optimizer.send_extra_operation(op)
        return self.emit(op)

    def postprocess_INT_SUB_OVF(self, op):
        arg0 = get_box_replacement(op.getarg(0))
        arg1 = get_box_replacement(op.getarg(1))
        b0 = self.getintbound(arg0)
        b1 = self.getintbound(arg1)
        resbound = b0.sub_bound_no_overflow(b1)
        r = self.getintbound(op)
        r.intersect(resbound)

    def optimize_INT_MUL_OVF(self, op):
        arg0 = get_box_replacement(op.getarg(0))
        arg1 = get_box_replacement(op.getarg(1))
        b0 = self.getintbound(arg0)
        b1 = self.getintbound(arg1)
        if b0.mul_bound_cannot_overflow(b1):
            # this case also takes care of multiplication with 0 and 1
            op = self.replace_op_with(op, rop.INT_MUL)
            self.optimizer.send_extra_operation(op)
            if arg0 is arg1:
                self.getintbound(op).intersect(b0.square_bound_no_overflow())
            return
        return self.emit(op)

    def postprocess_INT_MUL_OVF(self, op):
        arg0 = get_box_replacement(op.getarg(0))
        arg1 = get_box_replacement(op.getarg(1))
        b0 = self.getintbound(arg0)
        if arg0 is arg1:
            resbound = b0.square_bound_no_overflow()
        else:
            b1 = self.getintbound(arg1)
            resbound = b0.mul_bound_no_overflow(b1)
        r = self.getintbound(op)
        r.intersect(resbound)

    def propagate_bounds_UINT_LT(self, op):
        r = self.getintbound(op)
        if r.is_constant():
            if r.get_constant_int() == 1:
                self.make_unsigned_lt(op.getarg(0), op.getarg(1))
            else:
                assert r.get_constant_int() == 0
                self.make_unsigned_ge(op.getarg(0), op.getarg(1))

    def propagate_bounds_UINT_GT(self, op):
        r = self.getintbound(op)
        if r.is_constant():
            if r.get_constant_int() == 1:
                self.make_unsigned_gt(op.getarg(0), op.getarg(1))
            else:
                assert r.get_constant_int() == 0
                self.make_unsigned_le(op.getarg(0), op.getarg(1))

    def propagate_bounds_UINT_LE(self, op):
        r = self.getintbound(op)
        if r.is_constant():
            if r.get_constant_int() == 1:
                self.make_unsigned_le(op.getarg(0), op.getarg(1))
            else:
                assert r.get_constant_int() == 0
                self.make_unsigned_gt(op.getarg(0), op.getarg(1))

    def propagate_bounds_UINT_GE(self, op):
        r = self.getintbound(op)
        if r.is_constant():
            if r.get_constant_int() == 1:
                self.make_unsigned_ge(op.getarg(0), op.getarg(1))
            else:
                assert r.get_constant_int() == 0
                self.make_unsigned_lt(op.getarg(0), op.getarg(1))

    def optimize_INT_SIGNEXT(self, op):
        b = self.getintbound(op.getarg(0))
        numbits = op.getarg(1).getint() * 8
        start = -(1 << (numbits - 1))
        stop = 1 << (numbits - 1)
        if b.is_within_range(start, stop - 1):
            self.make_equal_to(op, op.getarg(0))
        else:
            return self.emit(op)

    def postprocess_INT_SIGNEXT(self, op):
        b = self.getintbound(op.getarg(0))
        numbytes = op.getarg(1).getint()
        self.getintbound(op).intersect(b.signext_bound(numbytes))

    def postprocess_INT_FORCE_GE_ZERO(self, op):
        b1 = self.getintbound(op.getarg(0))
        self.getintbound(op).intersect(b1.force_ge_zero_bound())

    def postprocess_INT_INVERT(self, op):
        b = self.getintbound(op.getarg(0))
        bounds = b.invert_bound()
        bres = self.getintbound(op)
        bres.intersect(bounds)

    def propagate_bounds_INT_INVERT(self, op):
        arg0 = get_box_replacement(op.getarg(0))
        b = self.getintbound(arg0)
        bres = self.getintbound(op)
        bounds = bres.invert_bound()
        if b.intersect(bounds):
            self.propagate_bounds_backward(arg0)

    def propagate_bounds_INT_NEG(self, op):
        arg0 = get_box_replacement(op.getarg(0))
        b = self.getintbound(arg0)
        bres = self.getintbound(op)
        bounds = bres.neg_bound()
        if b.intersect(bounds):
            self.propagate_bounds_backward(arg0)

    def postprocess_INT_NEG(self, op):
        b = self.getintbound(op.getarg(0))
        bounds = b.neg_bound()
        bres = self.getintbound(op)
        bres.intersect(bounds)

    def postprocess_ARRAYLEN_GC(self, op):
        array = self.ensure_ptr_info_arg0(op)
        self.optimizer.setintbound(op, array.getlenbound(None))

    def postprocess_STRLEN(self, op):
        self.make_nonnull_str(op.getarg(0), vstring.mode_string)
        array = getptrinfo(op.getarg(0))
        self.optimizer.setintbound(op, array.getlenbound(vstring.mode_string))

    def postprocess_UNICODELEN(self, op):
        self.make_nonnull_str(op.getarg(0), vstring.mode_unicode)
        array = getptrinfo(op.getarg(0))
        self.optimizer.setintbound(op, array.getlenbound(vstring.mode_unicode))

    def postprocess_STRGETITEM(self, op):
        v1 = self.getintbound(op)
        v2 = getptrinfo(op.getarg(0))
        intbound = self.getintbound(op.getarg(1))
        if v2 is not None:
            lenbound = v2.getlenbound(vstring.mode_string)
            if lenbound is not None:
                lenbound.make_gt_const(intbound.lower)
        v1.intersect_const(0, 255)

    def postprocess_GETFIELD_RAW_I(self, op):
        descr = op.getdescr()
        if descr.is_integer_bounded():
            b1 = self.getintbound(op)
            b1.intersect_const(descr.get_integer_min(), descr.get_integer_max())

    postprocess_GETFIELD_RAW_F = postprocess_GETFIELD_RAW_I
    postprocess_GETFIELD_RAW_R = postprocess_GETFIELD_RAW_I
    postprocess_GETFIELD_GC_I = postprocess_GETFIELD_RAW_I
    postprocess_GETFIELD_GC_R = postprocess_GETFIELD_RAW_I
    postprocess_GETFIELD_GC_F = postprocess_GETFIELD_RAW_I

    postprocess_GETINTERIORFIELD_GC_I = postprocess_GETFIELD_RAW_I
    postprocess_GETINTERIORFIELD_GC_R = postprocess_GETFIELD_RAW_I
    postprocess_GETINTERIORFIELD_GC_F = postprocess_GETFIELD_RAW_I

    def postprocess_GETARRAYITEM_RAW_I(self, op):
        descr = op.getdescr()
        if descr and descr.is_item_integer_bounded():
            intbound = self.getintbound(op)
            intbound.intersect_const(descr.get_item_integer_min(), descr.get_item_integer_max())

    postprocess_GETARRAYITEM_RAW_F = postprocess_GETARRAYITEM_RAW_I
    postprocess_GETARRAYITEM_GC_I = postprocess_GETARRAYITEM_RAW_I
    postprocess_GETARRAYITEM_GC_F = postprocess_GETARRAYITEM_RAW_I
    postprocess_GETARRAYITEM_GC_R = postprocess_GETARRAYITEM_RAW_I

    def postprocess_UNICODEGETITEM(self, op):
        b1 = self.getintbound(op)
        b1.make_ge_const(0)
        v2 = getptrinfo(op.getarg(0))
        intbound = self.getintbound(op.getarg(1))
        if v2 is not None:
            lenbound = v2.getlenbound(vstring.mode_unicode)
            if lenbound is not None:
                lenbound.make_gt_const(intbound.lower)

    def make_int_lt(self, box1, box2):
        self.intersect_order(box1, box2, TM_INT_LT)
        b1 = self.getintbound(box1)
        b2 = self.getintbound(box2)
        if b1.make_lt(b2):
            self.propagate_bounds_backward(box1)
        if b2.make_gt(b1):
            self.propagate_bounds_backward(box2)

    def make_int_le(self, box1, box2):
        self.intersect_order(box1, box2, TM_INT_LE)
        b1 = self.getintbound(box1)
        b2 = self.getintbound(box2)
        if b1.make_le(b2):
            self.propagate_bounds_backward(box1)
        if b2.make_ge(b1):
            self.propagate_bounds_backward(box2)

    def make_int_gt(self, box1, box2):
        self.make_int_lt(box2, box1)

    def make_int_ge(self, box1, box2):
        self.make_int_le(box2, box1)

    def make_unsigned_lt(self, box1, box2):
        self.intersect_order(box1, box2, TM_UINT_LT)
        b1 = self.getintbound(box1)
        b2 = self.getintbound(box2)
        if b1.make_unsigned_lt(b2):
            self.propagate_bounds_backward(box1)
        if b2.make_unsigned_gt(b1):
            self.propagate_bounds_backward(box2)

    def make_unsigned_le(self, box1, box2):
        self.intersect_order(box1, box2, TM_UINT_LE)
        b1 = self.getintbound(box1)
        b2 = self.getintbound(box2)
        if b1.make_unsigned_le(b2):
            self.propagate_bounds_backward(box1)
        if b2.make_unsigned_ge(b1):
            self.propagate_bounds_backward(box2)

    def make_unsigned_gt(self, box1, box2):
        self.make_unsigned_lt(box2, box1)

    def make_unsigned_ge(self, box1, box2):
        self.make_unsigned_le(box2, box1)

    def propagate_bounds_INT_LT(self, op):
        r = self.getintbound(op)
        if r.is_constant():
            if r.get_constant_int() == 1:
                self.make_int_lt(op.getarg(0), op.getarg(1))
            else:
                assert r.get_constant_int() == 0
                self.make_int_ge(op.getarg(0), op.getarg(1))

    def propagate_bounds_INT_GT(self, op):
        r = self.getintbound(op)
        if r.is_constant():
            if r.get_constant_int() == 1:
                self.make_int_gt(op.getarg(0), op.getarg(1))
            else:
                assert r.get_constant_int() == 0
                self.make_int_le(op.getarg(0), op.getarg(1))

    def propagate_bounds_INT_LE(self, op):
        r = self.getintbound(op)
        if r.is_constant():
            if r.get_constant_int() == 1:
                self.make_int_le(op.getarg(0), op.getarg(1))
            else:
                assert r.get_constant_int() == 0
                self.make_int_gt(op.getarg(0), op.getarg(1))

    def propagate_bounds_INT_GE(self, op):
        r = self.getintbound(op)
        if r.is_constant():
            if r.get_constant_int() == 1:
                self.make_int_ge(op.getarg(0), op.getarg(1))
            else:
                assert r.get_constant_int() == 0
                self.make_int_lt(op.getarg(0), op.getarg(1))

    def propagate_bounds_INT_EQ(self, op):
        r = self.getintbound(op)
        if r.known_eq_const(1):
            self.make_eq(op.getarg(0), op.getarg(1))
        elif r.known_eq_const(0):
            self.make_ne(op.getarg(0), op.getarg(1))

    def propagate_bounds_INT_NE(self, op):
        r = self.getintbound(op)
        if r.known_eq_const(0):
            self.make_eq(op.getarg(0), op.getarg(1))
        elif r.known_eq_const(1):
            self.make_ne(op.getarg(0), op.getarg(1))

    def make_eq(self, arg0, arg1):
        self.intersect_order(arg0, arg1, TM_INT_EQ)
        b0 = self.getintbound(arg0)
        b1 = self.getintbound(arg1)
        if b0.intersect(b1):
            self.propagate_bounds_backward(arg0)
        if b1.intersect(b0):
            self.propagate_bounds_backward(arg1)

    def make_ne(self, arg0, arg1):
        self.intersect_order(arg0, arg1, TM_INT_NE)
        b0 = self.getintbound(arg0)
        b1 = self.getintbound(arg1)
        if b1.is_constant():
            v1 = b1.get_constant_int()
            if b0.make_ne_const(v1):
                self.propagate_bounds_backward(arg0)
        elif b0.is_constant():
            v0 = b0.get_constant_int()
            if b1.make_ne_const(v0):
                self.propagate_bounds_backward(arg1)

    def _propagate_int_is_true_or_zero(self, op, valnonzero, valzero):
        if self.is_raw_ptr(op.getarg(0)):
            return
        r = self.getintbound(op)
        if r.is_constant():
            if r.get_constant_int() == valnonzero:
                b1 = self.getintbound(op.getarg(0))
                if b1.known_nonnegative():
                    b1.make_gt_const(0)
                    self.propagate_bounds_backward(op.getarg(0))
                elif b1.known_le_const(0):
                    b1.make_lt_const(0)
                    self.propagate_bounds_backward(op.getarg(0))
            elif r.get_constant_int() == valzero:
                self.make_constant_int(op.getarg(0), 0)
                self.propagate_bounds_backward(op.getarg(0))

    def propagate_bounds_INT_IS_TRUE(self, op):
        self._propagate_int_is_true_or_zero(op, 1, 0)

    def propagate_bounds_INT_IS_ZERO(self, op):
        self._propagate_int_is_true_or_zero(op, 0, 1)

    def propagate_bounds_INT_ADD(self, op):
        if self.is_raw_ptr(op.getarg(0)) or self.is_raw_ptr(op.getarg(1)):
            return
        b1 = self.getintbound(op.getarg(0))
        b2 = self.getintbound(op.getarg(1))
        r = self.getintbound(op)
        b = r.sub_bound(b2)
        if b1.intersect(b):
            self.propagate_bounds_backward(op.getarg(0))
        b = r.sub_bound(b1)
        if b2.intersect(b):
            self.propagate_bounds_backward(op.getarg(1))

    def propagate_bounds_INT_SUB(self, op):
        b1 = self.getintbound(op.getarg(0))
        b2 = self.getintbound(op.getarg(1))
        r = self.getintbound(op)
        b = r.add_bound(b2)
        if b1.intersect(b):
            self.propagate_bounds_backward(op.getarg(0))
        b = r.sub_bound(b1).neg_bound()
        if b2.intersect(b):
            self.propagate_bounds_backward(op.getarg(1))

    def propagate_bounds_INT_MUL(self, op):
        arg1, arg2 = op.getarg(0), op.getarg(1)
        b1, b2 = self.getintbound(arg1), self.getintbound(arg2)
        if b1.is_constant() and not b2.is_constant():
            arg1, arg2 = arg2, arg1
            b1, b2 = b2, b1
        r = self.getintbound(op)
        b1_changed = False
        if b2.is_constant() and not r.is_unbounded():
            c = b2.get_constant_int()
            if c & 1:
                inverse = IntBound.from_constant(inverse_odd_word(c))
                # For every concrete product p = c*x, inverse_odd_word(c)*p == x
                # in word arithmetic (see test_prove_inverse_odd_word_logic).
                # Since r contains p, soundness of mul_bound ensures that
                # r.mul_bound(inverse) contains x.
                b1_changed = b1.intersect(r.mul_bound(inverse))
        can_divide = op.opnum == rop.INT_MUL_OVF or b1.mul_bound_cannot_overflow(b2)
        if can_divide:
            b1_changed |= b1.intersect(r.py_div_bound(b2))
        if b1_changed:
            self.propagate_bounds_backward(arg1)
        if can_divide and b2.intersect(r.py_div_bound(b1)):
            self.propagate_bounds_backward(arg2)

    def propagate_bounds_INT_LSHIFT(self, op):
        b1 = self.getintbound(op.getarg(0))
        b2 = self.getintbound(op.getarg(1))
        r = self.getintbound(op)
        # The backward transfer leaves shifted-out input bits unknown.
        b = r.lshift_bound_backwards(b2)
        if b1.intersect(b):
            self.propagate_bounds_backward(op.getarg(0))

    def propagate_bounds_UINT_RSHIFT(self, op):
        b1 = self.getintbound(op.getarg(0))
        b2 = self.getintbound(op.getarg(1))
        if not b2.is_constant():
            return
        r = self.getintbound(op)
        b = r.urshift_bound_backwards(b2)
        if b1.intersect(b):
            self.propagate_bounds_backward(op.getarg(0))

    def propagate_bounds_INT_RSHIFT(self, op):
        b1 = self.getintbound(op.getarg(0))
        b2 = self.getintbound(op.getarg(1))
        if not b2.is_constant():
            return
        r = self.getintbound(op)
        b = r.rshift_bound_backwards(b2)
        if b1.intersect(b):
            self.propagate_bounds_backward(op.getarg(0))

    propagate_bounds_INT_ADD_OVF = propagate_bounds_INT_ADD
    propagate_bounds_INT_SUB_OVF = propagate_bounds_INT_SUB
    propagate_bounds_INT_MUL_OVF = propagate_bounds_INT_MUL

    def propagate_bounds_INT_AND(self, op):
        r = self.getintbound(op)
        b0 = self.getintbound(op.getarg(0))
        b1 = self.getintbound(op.getarg(1))
        b = b0.and_bound_backwards(r)
        if b1.intersect(b):
            self.propagate_bounds_backward(op.getarg(1))
        b = b1.and_bound_backwards(r)
        if b0.intersect(b):
            self.propagate_bounds_backward(op.getarg(0))

    def propagate_bounds_INT_OR(self, op):
        r = self.getintbound(op)
        b0 = self.getintbound(op.getarg(0))
        b1 = self.getintbound(op.getarg(1))
        b = b0.or_bound_backwards(r)
        if b1.intersect(b):
            self.propagate_bounds_backward(op.getarg(1))
        b = b1.or_bound_backwards(r)
        if b0.intersect(b):
            self.propagate_bounds_backward(op.getarg(0))

    def propagate_bounds_INT_XOR(self, op):
        r = self.getintbound(op)
        b0 = self.getintbound(op.getarg(0))
        b1 = self.getintbound(op.getarg(1))
        b = b0.xor_bound(r) # xor is its own inverse
        if b1.intersect(b):
            self.propagate_bounds_backward(op.getarg(1))
        b = b1.xor_bound(r)
        if b0.intersect(b):
            self.propagate_bounds_backward(op.getarg(0))

    # Oracle checks used by the generated rules. The rules spell them like
    # IntBound methods, but the generated code calls these, passing the
    # argument boxes as well as their bounds: they consult the bounds
    # first, then the recorded ordering facts about the pair, intersected
    # with the sign knowledge from the bounds. The proofs rely only on
    # the guarantee that a true result implies the comparison of the
    # operand values (see comparison_contract in ruleopt/proof.py).

    def _order_implies(self, box0, bound0, box1, bound1, true_mask):
        mask = self._order_mask(box0, bound0, box1, bound1)
        if orderings.known_result(mask, true_mask) != orderings.KNOWN_TRUE:
            return False
        logger = self.optimizer.log_operations_intbounds
        if logger and self._logging_current_op is not None:
            logger.log_order_folded(self._logging_current_op, box0, box1, mask)
        return True

    def known_lt(self, box0, bound0, box1, bound1):
        if bound0.known_lt(bound1):
            return True
        return self._order_implies(box0, bound0, box1, bound1, TM_INT_LT)

    def known_le(self, box0, bound0, box1, bound1):
        if bound0.known_le(bound1):
            return True
        return self._order_implies(box0, bound0, box1, bound1, TM_INT_LE)

    def known_gt(self, box0, bound0, box1, bound1):
        if bound0.known_gt(bound1):
            return True
        return self._order_implies(box0, bound0, box1, bound1, TM_INT_GT)

    def known_ge(self, box0, bound0, box1, bound1):
        if bound0.known_ge(bound1):
            return True
        return self._order_implies(box0, bound0, box1, bound1, TM_INT_GE)

    def known_ne(self, box0, bound0, box1, bound1):
        if bound0.known_ne(bound1):
            return True
        return self._order_implies(box0, bound0, box1, bound1, TM_INT_NE)

    def known_unsigned_lt(self, box0, bound0, box1, bound1):
        if bound0.known_unsigned_lt(bound1):
            return True
        return self._order_implies(box0, bound0, box1, bound1, TM_UINT_LT)

    def known_unsigned_le(self, box0, bound0, box1, bound1):
        if bound0.known_unsigned_le(bound1):
            return True
        return self._order_implies(box0, bound0, box1, bound1, TM_UINT_LE)

    def known_unsigned_gt(self, box0, bound0, box1, bound1):
        if bound0.known_unsigned_gt(bound1):
            return True
        return self._order_implies(box0, bound0, box1, bound1, TM_UINT_GT)

    def known_unsigned_ge(self, box0, bound0, box1, bound1):
        if bound0.known_unsigned_ge(bound1):
            return True
        return self._order_implies(box0, bound0, box1, bound1, TM_UINT_GE)

    objectmodel.import_from_mixin(autogenintrules.OptIntAutoGenerated)

dispatch_opt = make_dispatcher_method(OptIntBounds, 'optimize_',
                                      default=OptIntBounds.emit)
dispatch_bounds_ops = make_dispatcher_method(OptIntBounds, 'propagate_bounds_')
OptIntBounds.propagate_postprocess = make_dispatcher_method(OptIntBounds, 'postprocess_')
OptIntBounds.have_postprocess_op = have_dispatcher_method(OptIntBounds, 'postprocess_')


class IntegerAnalysisLogger(object):
    def __init__(self, optimizer):
        from rpython.jit.metainterp.logger import LogOperations

        self.optimizer = optimizer
        self.log_operations = LogOperations(
                    optimizer.metainterp_sd, False, None)
        self.last_printed_repr_memo = {}

    def log_op(self, op):
        # print the intbound of all arguments (they might have changed since
        # they were produced)
        for i in range(op.numargs()):
            arg = get_box_replacement(op.getarg(i))
            if arg.type != 'i' or arg.is_constant():
                continue
            b = arg.get_forwarded()
            if not isinstance(b, IntBound) or b.is_unbounded():
                continue
            argop = self.optimizer.as_operation(arg)
            if argop is not None and rop.returns_bool_result(arg.opnum) and b.is_bool():
                continue
            r = b.__repr__()
            if self.last_printed_repr_memo.get(arg, '') == r:
                continue
            self.last_printed_repr_memo[arg] = r
            debug_print("# %s: %s   %s" % (
                self.log_operations.repr_of_arg(arg), b.__str__(), r))
        debug_print(self.log_operations.repr_of_resop(op))

    def log_result(self, op):
        if op.type == 'i':
            b = op.get_forwarded()
            if not isinstance(b, IntBound):
                return
            if rop.returns_bool_result(op.opnum):
                return
            # print the result bound too
            r = b.__repr__()
            debug_print("# %s -> %s   %s" % (
                self.log_operations.repr_of_arg(op), b.__str__(), r))
            self.last_printed_repr_memo[op] = r

    def _describe_order(self, box1, box2, mask):
        return orderings.describe(self.log_operations.repr_of_arg(box1),
                                  self.log_operations.repr_of_arg(box2),
                                  mask)

    def log_order_recorded(self, box1, box2, mask, newmask, occupancy, size):
        # a guard recorded a fact; "combined" marks that the
        # ordering merged it with an earlier fact about the same pair into
        # something stronger than the guard alone said
        if newmask != mask:
            what = "combined"
        else:
            what = "recorded"
        debug_print("# ordering %s: %s   (%d/%d)" % (
            what, self._describe_order(box1, box2, newmask), occupancy, size))

    def log_order_folded(self, op, box0, box1, mask):
        # the ordering, not the bounds alone, decided a comparison
        debug_print("# ordering folds %s: %s" % (
            self.log_operations.repr_of_resop(op),
            self._describe_order(box0, box1, mask)))

    def log_order_cleared(self, occupancy):
        debug_print("# ordering cleared: %d facts dropped" % (occupancy,))

    def log_inputargs(self, inputargs):
        args = ", ".join([self.log_operations.repr_of_arg(arg) for arg in inputargs])
        debug_print('[' + args + ']')

def print_rewrite_rule_statistics():
    from rpython.rlib.debug import debug_start, debug_stop, have_debug_prints
    debug_start("jit-intbounds-stats")
    if have_debug_prints():
        for opname, names, counts in OptIntBounds._all_rules_fired:
            debug_print(opname)
            for index in range(len(names)):
                debug_print("    " + names[index], counts[index])
    debug_stop("jit-intbounds-stats")
