"""
More direct tests for unrolling
"""

from rpython.jit.metainterp.optimizeopt.test.test_util import BaseTest
from rpython.jit.metainterp import compile
from rpython.jit.metainterp.optimizeopt.util import equaloplists, args_dict
from rpython.jit.metainterp.history import (
    TreeLoop, JitCellToken, TargetToken, IntFrontendOp, RefFrontendOp,
    FloatFrontendOp)
from rpython.jit.metainterp.resoperation import (
    rop, ResOperation, InputArgRef, InputArgInt)
from rpython.jit.metainterp.support import ptr2int
from rpython.jit.metainterp.optimizeopt.shortpreamble import (
    ShortPreambleBuilder, PreambleOp, ShortInputArg)
from rpython.jit.metainterp.compile import PreambleCompileData
from rpython.jit.metainterp.optimizeopt.virtualstate import (
    NotVirtualStateInfo, LEVEL_CONSTANT, LEVEL_UNKNOWN, LEVEL_KNOWNCLASS,
    VirtualStateInfo)
from rpython.jit.metainterp.optimizeopt import info, optimizer
from rpython.jit.tool import oparser
from rpython.rtyper.lltypesystem import lltype, llmemory

class FakeOptimizer(object):
    optearlyforce = None
    optimizer = optimizer.Optimizer

    class cpu:
        remove_gctypeptr = True

    def setinfo_from_preamble(self, *args):
        pass

    def get_box_replacement(self, box):
        return box

class BaseTestUnroll(BaseTest):
    enable_opts = "intbounds:rewrite:virtualize:string:earlyforce:pure:heap:unroll"

    def optimize(self, ops):
        loop = self.parse(ops)
        self.add_guard_future_condition(loop)
        operations = loop.operations
        jumpop = operations[-1]
        assert jumpop.getopnum() == rop.JUMP
        inputargs = loop.inputargs
        preamble = TreeLoop('preamble')
        trace = oparser.convert_loop_to_trace(loop, self.metainterp_sd)
        compile_data = PreambleCompileData(
            trace, inputargs, enable_opts=self.enable_opts)
        start_state, newops = compile_data.optimize_trace(
            self.metainterp_sd, self.jitdriver_sd, {})
        preamble.operations = newops
        preamble.inputargs = start_state.renamed_inputargs
        return start_state, loop, preamble

    def compare_short(self, short, expected_short):
        expected_short = self.parse(expected_short)
        remap = {}
        exp = ([ResOperation(rop.LABEL, expected_short.inputargs)] +
               expected_short.operations)
        for k, v in zip(short[0].getarglist(), expected_short.inputargs):
            remap[v] = k
        equaloplists(short, exp, remap=remap)

def producable_short_boxes(l):
    return [x for x in l if not isinstance(x.short_op, ShortInputArg)]

class TestUnroll(BaseTestUnroll):
    def test_simple(self):
        loop = """
        [i0]
        i1 = int_add(i0, 1)
        guard_value(i1, 1) []
        jump(i1)
        """
        es, loop, preamble = self.optimize(loop)
        vs = es.virtual_state
        assert isinstance(vs.state[0], NotVirtualStateInfo)
        # the virtual state is constant, so we don't need to have it in
        # inputargs
        assert vs.make_inputargs([1], FakeOptimizer()) == []
        assert vs.state[0].level == LEVEL_CONSTANT
        # we have exported values for i1, which happens to be an inputarg
        sb = ShortPreambleBuilder([], es.short_boxes, es.short_inputargs,
                                  es.exported_infos)
        sp = sb.build_short_preamble()
        exp = """
        []
        jump()
        """
        self.compare_short(sp, exp)
        # sb = ShortPreambleBuilder(es.short_boxes, es.short_inputargs,
        #                           es.exported_infos)
        # sb.use_box(es.short_boxes[0].short_op.res)
        # assert len(es.short_boxes) == 1
        # exp = """
        # [i0]
        # i1 = int_add(i0, 1)
        # guard_value(i1, 1) []
        # jump()
        # """
        # self.compare_short(sb.build_short_preamble(), exp)

    def test_not_constant(self):
        loop = """
        [i0]
        i1 = int_add(i0, 1)
        jump(i0)
        """
        es, loop, preamble = self.optimize(loop)
        vs = es.virtual_state
        assert isinstance(vs.state[0], NotVirtualStateInfo)
        assert vs.state[0].level == LEVEL_UNKNOWN
        op = preamble.operations[0]
        short_boxes = [box for box in es.short_boxes
                       if not isinstance(box.short_op, ShortInputArg)]
        assert len(short_boxes) == 1
        assert short_boxes[0].short_op.res is op

    def test_guard_class(self):
        loop = """
        [p0]
        guard_class(p0, ConstClass(node_vtable)) []
        jump(p0)
        """
        es, loop, preamble = self.optimize(loop)
        p0 = preamble.inputargs[0]
        expected_class = ptr2int(self.node_vtable)
        assert expected_class == es.exported_infos[p0]._known_class.getint()
        vs = es.virtual_state
        assert vs.state[0].level == LEVEL_KNOWNCLASS
        assert vs.state[0].known_class.getint() == expected_class

    def test_virtual(self):
        loop = """
        [p1, p2, i3]
        p0 = new_with_vtable(descr=simpledescr)
        setfield_gc(p0, i3, descr=simplevalue)
        jump(p0, p0, i3)
        """
        es, loop, preamble = self.optimize(loop)
        vs = es.virtual_state
        assert vs.state[0] is vs.state[1]
        assert isinstance(vs.state[0], VirtualStateInfo)
        assert isinstance(vs.state[0].fieldstate[0], NotVirtualStateInfo)
        assert vs.state[0].fieldstate[0].level == LEVEL_UNKNOWN
        assert vs.numnotvirtuals == 1
        p = InputArgRef()
        i = InputArgInt()
        ptrinfo = info.StructPtrInfo(self.nodesize, is_virtual=True)
        ptrinfo._fields = [i]
        p.set_forwarded(ptrinfo)
        vs.make_inputargs([p, p, i], FakeOptimizer())

    def test_short_boxes_heapcache(self):
        loop = """
        [p0, i1]
        i0 = getfield_gc_i(p0, descr=valuedescr)
        jump(p0, i1)
        """
        es, loop, preamble = self.optimize(loop)
        op = preamble.operations[0]
        short_boxes = [box for box in es.short_boxes
                       if not isinstance(box.short_op, ShortInputArg)]
        assert len(short_boxes) == 1
        assert short_boxes[0].short_op.res is op
        sb = ShortPreambleBuilder(loop.inputargs,
                                  es.short_boxes, es.short_inputargs,
                                  es.exported_infos, FakeOptimizer())
        op = preamble.operations[0]
        short_op = sb.use_box(op, short_boxes[0].preamble_op, FakeOptimizer())
        sb.add_preamble_op(PreambleOp(op, short_op, False))
        exp_short = """
        [p0, i1]
        guard_nonnull(p0) []
        guard_subclass(p0, ConstClass(node_vtable)) []
        i0 = getfield_gc_i(p0, descr=valuedescr)
        jump(i0)
        """
        self.compare_short(sb.build_short_preamble(), exp_short)

    def test_int_is_true(self):
        loop = """
        [i0]
        i1 = int_is_true(i0)
        guard_true(i1) []
        jump(i0)
        """
        es, loop, preamble = self.optimize(loop)
        op = preamble.operations[0]
        short_boxes = [box for box in es.short_boxes
                       if not isinstance(box.short_op, ShortInputArg)]
        assert short_boxes[0].short_op.res is op
        assert es.exported_infos[op].is_constant()

    def test_only_setfield(self):
        loop = """
        [p0, p1]
        setfield_gc(p0, 5, descr=valuedescr)
        setfield_gc(p1, 5, descr=nextdescr)
        jump(p0, p1)
        """
        es, loop, preamble = self.optimize(loop)
        p0, p1 = es.short_inputargs
        short_boxes = [box for box in es.short_boxes
                       if not isinstance(box.short_op, ShortInputArg)]
        assert short_boxes[0].short_op.res.getint() == 5
        assert short_boxes[1].short_op.res.getint() == 5
        assert short_boxes[0].preamble_op.getarg(0) is p0
        assert short_boxes[1].preamble_op.getarg(0) is p1

    def test_double_getfield_plus_pure(self):
        loop = """
        [p0]
        pc = getfield_gc_r(p0, descr=nextdescr3)
        escape_n(p0) # that should flush the caches
        p1 = getfield_gc_r(pc, descr=nextdescr3)
        i0 = getfield_gc_i(p1, descr=valuedescr3)
        jump(p0)
        """
        es, loop, preamble = self.optimize(loop)
        assert len(es.short_boxes) == 4
        # both getfields are available as
        # well as getfield_gc

    def test_p123_anti_nested(self):
        loop = """
        [i1, p2, p3]
        p3sub = getfield_gc_r(p3, descr=nextdescr)
        i3 = getfield_gc_i(p3sub, descr=valuedescr)
        escape_n(i3)
        p1 = new_with_vtable(descr=nodesize)
        p2sub = new_with_vtable(descr=nodesize2)
        setfield_gc(p2sub, i1, descr=valuedescr)
        setfield_gc(p2, p2sub, descr=nextdescr)
        jump(i1, p1, p2)
        """
        es, loop, preamble = self.optimize(loop)
        assert len(producable_short_boxes(es.short_boxes)) == 1

    def test_setfield_forced_virtual(self):
        loop = """
        [p1, p2]
        i1 = getfield_gc_i(p1, descr=valuedescr)
        setfield_gc(p2, i1, descr=valuedescr)
        p3 = new_with_vtable(descr=nodesize)
        jump(p2, p3)
        """
        es, loop, preamble = self.optimize(loop)
        sb = ShortPreambleBuilder(loop.inputargs, es.short_boxes,
                                  es.short_inputargs,
                                  es.exported_infos)
        short_boxes = [box for box in es.short_boxes
                       if not isinstance(box.short_op, ShortInputArg)]
        op = short_boxes[0].short_op.res
        pop = sb.use_box(op, short_boxes[0].preamble_op, FakeOptimizer())
        sb.add_preamble_op(PreambleOp(op, pop, False))
        exp_short = """
        [p0, p1]
        guard_nonnull(p0) []
        guard_subclass(p0, ConstClass(node_vtable)) []
        i1 = getfield_gc_i(p0, descr=valuedescr)
        jump(i1)
        """
        self.compare_short(sb.build_short_preamble(), exp_short)

    def test_loopinvariant(self):
        loop = """
        [i1]
        i2 = call_loopinvariant_i(1, i1, descr=nonwritedescr)
        guard_no_exception() []
        guard_value(i2, 1) []
        jump(i1)
        """
        es, loop, preamble = self.optimize(loop)
        assert len(es.short_boxes) == 2

    def test_circular_force(self):
        ops = """
        [p0]
        p41 = getfield_gc_r(p0, descr=nextdescr)
        i0 = getfield_gc_i(p41, descr=valuedescr)
        p1 = new_with_vtable(descr=nodesize2)
        p2 = new_with_vtable(descr=nodesize2)
        setfield_gc(p2, p1, descr=nextdescr)
        setfield_gc(p1, p2, descr=nextdescr)
        i1 = int_add(i0, 1)
        setfield_gc(p2, i1, descr=valuedescr)
        setfield_gc(p0, p1, descr=nextdescr)
        jump(p1)
        """
        es, loop, preamble = self.optimize(ops)
        # assert did not crash


def opnums(ops):
    return [op.getopnum() for op in ops]


class BaseTestMultiTrace(BaseTest):
    """Drives the optimizer like compile_loop, compile_trace and
    compile_retrace do, with all traces sharing one JitCellToken."""

    enable_opts = ("intbounds:rewrite:virtualize:string:earlyforce:pure:"
                   "heap:unroll")

    def _prepare(self, ops, token, values):
        loop = self.parse(ops)
        self.add_guard_future_condition(loop)
        jump = loop.operations[-1]
        assert jump.getopnum() == rop.JUMP
        jump.setdescr(token)
        # 'values' are the runtime values of the arguments of the jump
        args = jump.getarglist()
        if values is None:
            values = [None] * len(args)
        assert len(values) == len(args)
        runtime_boxes = []
        for arg, value in zip(args, values):
            if arg.type == 'i':
                box = IntFrontendOp(0, value or 0)
            elif arg.type == 'f':
                box = FloatFrontendOp(0, value or 0.0)
            else:
                if value is None:
                    value = self.nodefulladdr
                box = RefFrontendOp(0, value)
            runtime_boxes.append(box)
        return oparser.convert_loop_to_trace(loop, self.metainterp_sd), runtime_boxes

    def _optimize(self, data):
        return data.optimize_trace(self.metainterp_sd, self.jitdriver_sd, {})

    def compile_loop(self, ops, values=None):
        token = JitCellToken()
        trace, runtime_boxes = self._prepare(ops, token, values)
        state, preamble_ops = self._optimize(compile.PreambleCompileData(
            trace, runtime_boxes, args_dict(), enable_opts=self.enable_opts))
        token.target_tokens = [
            TargetToken(token, original_jitcell_token=token)]
        self.compile_peeled(trace, token, state, preamble_ops)
        return token

    def compile_peeled(self, trace, token, state, preamble_ops):
        """Returns the ops of the peeled loop, after the label"""
        info, ops = self._optimize(compile.UnrolledLoopData(
            trace, token, state, args_dict(), enable_opts=self.enable_opts))
        whole = TreeLoop('whole')
        whole.inputargs = state.renamed_inputargs
        whole.operations = (preamble_ops + info.extra_same_as +
                            [info.label_op] + ops)
        print("Loop: %s" % (whole.inputargs, ))
        print('\n'.join([str(op) for op in whole.operations]))
        print("Short preamble:")
        print('\n'.join([str(op) for op in info.target_token.short_preamble]))
        whole.check_consistency(check_descr=False)
        if ops[-1].getdescr() is info.target_token:
            assert ops[-1].numargs() == info.label_op.numargs()
        return ops

    def compile_bridge(self, token, ops, values=None):
        trace, runtime_boxes = self._prepare(ops, token, values)
        info, newops = self._optimize(compile.BridgeCompileData(
            trace, runtime_boxes, None, args_dict(),
            enable_opts=self.enable_opts, inline_short_preamble=True))
        print("Bridge (%s):" % ('final' if info.final() else 'RETRACE', ))
        print('\n'.join([str(op) for op in newops]))
        return info, newops

    def compile_retrace(self, token, bridge_ops, bridge_values, loop_ops):
        state, newops = self.compile_bridge(token, bridge_ops, bridge_values)
        assert not state.final()
        trace, _ = self._prepare(loop_ops, token, None)
        return self.compile_peeled(trace, token, state, newops)

    def _retrace_swapping_args(self, descr1, descr2):
        # The retraced loop reads p0.descr1 and swaps p0 and p1. Inlining its
        # own short preamble at the end thus needs p1.descr1, which is known
        # from the bridge, but wasn't used in the loop so far.
        token = self.compile_loop("""
        [p0, p1, p2, i0]
        guard_value(i0, 7) []
        escape_n(p0, p1, p2)
        jump(p0, p1, p2, 7)
        """, [None, None, None, 7])
        self.compile_retrace(token, """
        [p0, p1, p2, i0]
        p3 = getfield_gc_r(p0, descr=%s)
        p4 = getfield_gc_r(p1, descr=%s)
        setfield_gc(p2, p4, descr=%s)
        jump(p0, p1, p2, i0)
        """ % (descr1, descr1, descr2), [None, None, None, 8], """
        [p0, p1, p2, i0]
        p3 = getfield_gc_r(p0, descr=%s)
        call_n(p3, descr=nonwritedescr)
        jump(p1, p0, p2, i0)
        """ % descr1)
        return token.target_tokens[2].short_preamble

    def jumps_to(self, info, ops, target_token):
        return info.final() and ops[-1].getdescr() is target_token


class TestMultiTrace(BaseTestMultiTrace):
    def test_raw_pointer_passed_as_int(self):
        # NotVirtualStateInfoInt.intbound is None for a box with a
        # RawBufferPtrInfo, this used to crash
        token = self.compile_loop("""
        [i0, i1]
        i2 = int_add(i1, 1)
        i3 = int_add(i0, 1)
        escape_n(i0)
        jump(i2, i3)
        """)
        info, ops = self.compile_bridge(token, """
        [i0]
        i1 = call_i(123, 10, descr=raw_malloc_descr)
        guard_no_exception() []
        escape_n(i1)
        jump(i1, i0)
        """)
        assert self.jumps_to(info, ops, token.target_tokens[1])

    def test_raw_pointer_does_not_match_bounded_int(self):
        token = self.compile_loop("""
        [i0]
        escape_n(i0)
        i1 = escape_i()
        i2 = int_and(i1, 127)
        jump(i2)
        """)
        info, ops = self.compile_bridge(token, """
        []
        i1 = call_i(123, 10, descr=raw_malloc_descr)
        guard_no_exception() []
        escape_n(i1)
        jump(i1)
        """)
        assert not self.jumps_to(info, ops, token.target_tokens[1])

    def test_arraystruct_extra_field_initialized(self):
        # the uninitialized field in the loop doesn't match the initialized one
        # in the bridge, this used to crash with an AssertionError
        array = lltype.cast_opaque_ptr(
            llmemory.GCREF, lltype.malloc(self.complexarray, 1, zero=True))
        token = self.compile_loop("""
        [p1, f0]
        p3 = new_array_clear(1, descr=complexarraydescr)
        setinteriorfield_gc(p3, 0, f0, descr=complexrealdescr)
        jump(p3, f0)
        """, [array, None])
        info, ops = self.compile_bridge(token, """
        [f0]
        p3 = new_array_clear(1, descr=complexarraydescr)
        setinteriorfield_gc(p3, 0, f0, descr=complexrealdescr)
        setinteriorfield_gc(p3, 0, f0, descr=compleximagdescr)
        jump(p3, f0)
        """, [array, None])
        assert not self.jumps_to(info, ops, token.target_tokens[1])

    def test_speculative_error_in_bridge(self):
        # The array read is moved to the short preamble, before the guard that
        # protects it. Inlining that into the bridge constant-folds an
        # out-of-bounds read.
        token = self.compile_loop("""
        [p0, i1, i3]
        p1 = getfield_gc_r(p0, descr=nextdescr)
        i4 = int_is_true(i3)
        guard_true(i4) []
        i2 = getarrayitem_gc_pure_i(p1, i1, descr=arrayimmutdescr)
        call_n(i2, descr=nonwritedescr)
        i5 = call_i(1, descr=nonwritedescr)
        jump(p0, i1, i5)
        """)
        info, ops = self.compile_bridge(token, """
        [p0, i3]
        setfield_gc(p0, ConstPtr(immutarray), descr=nextdescr)
        jump(p0, 100, i3)
        """)
        assert self.jumps_to(info, ops, token.target_tokens[0])

    def test_strgetitem_out_of_bounds_in_bridge(self):
        # same as above, with a string
        token = self.compile_loop("""
        [p1, i1, i3]
        i4 = int_is_true(i3)
        guard_true(i4) []
        i2 = strgetitem(p1, i1)
        escape_n(i2)
        i5 = escape_i()
        jump(p1, i1, i5)
        """)
        info, ops = self.compile_bridge(token, """
        [i3]
        jump(s"abc", 100, i3)
        """)
        assert self.jumps_to(info, ops, token.target_tokens[0])

    def test_short_preamble_checks_index_of_pointer_read(self):
        # The read of p0[i0] is loop-invariant, so it is moved to the short
        # preamble. Its bounds check i3 was pushed out of the recent pure ops by
        # the checks against i10, i11, ..., so it doesn't get there by itself.
        # Without a check, entering the loop with i0 == len(p0) reads something
        # that isn't an object, and the guards on p1 dereference that.
        n = self.jitdriver_sd.warmstate.pureop_historylength + 1
        others = ['i%d' % (i + 10) for i in range(n)]
        checks = [' ' * 8 + line for i in range(n) for line in [
            'i%d = uint_ge(i0, i%d)' % (i + 100, i + 10),
            'guard_false(i%d) []' % (i + 100)]]
        token = self.compile_loop('\n'.join(["""
        [p0, i0, i1, %s]
        i4 = int_is_true(i1)
        guard_true(i4) []
        i2 = arraylen_gc(p0, descr=gcarraydescr)
        i3 = uint_ge(i0, i2)
        guard_false(i3) []
        p1 = getarrayitem_gc_pure_r(p0, i0, descr=gcarraydescr)
        guard_nonnull_class(p1, ConstClass(node_vtable)) []
        """ % ', '.join(others)] + checks + ["""
        call_n(p1, descr=nonwritedescr)
        i5 = escape_i()
        jump(p0, i0, i5, %s)
        """ % ', '.join(others)]))
        short = token.target_tokens[1].short_preamble
        read = opnums(short).index(rop.GETARRAYITEM_GC_PURE_R)
        array, index = short[read].getarglist()
        length, check, guard = short[read - 3:read]
        assert length.getopnum() == rop.ARRAYLEN_GC
        assert length.getarglist() == [array]
        assert check.getopnum() == rop.UINT_GE
        assert check.getarglist() == [index, length]
        assert guard.getopnum() == rop.GUARD_FALSE
        assert guard.getarglist() == [check]

    def test_array_length_known_bits_not_in_virtual_state(self):
        # The virtual state doesn't contain the known bits of the length, so
        # the loop must not rely on them. Usually the short preamble has guards
        # for them. Here there are more arraylen_gc than pureop_historylength,
        # so they don't come from the short preamble.
        n = self.jitdriver_sd.warmstate.pureop_historylength + 1
        args = ', '.join(['p%d' % i for i in range(n)])
        lengths = ['i%d = arraylen_gc(p%d, descr=arraydescr)' % (i, i)
                   for i in range(n)]
        checks = ['i%d = int_and(i%d, 1)\nguard_value(i%d, 0) []' %
                  (i + 100, i, i + 100) for i in range(n)]
        token = self.compile_loop('\n'.join(
            ['[%s]' % args] + lengths + checks + ['jump(%s)' % args]))
        loop_ops = self.last_peeled_ops
        # self.arrayref has 15 items, an odd length
        info, ops = self.compile_bridge(token, '\n'.join(
            ['[%s]' % args] + lengths + ['jump(%s)' % args]),
            [self.arrayref] * n)
        if self.jumps_to(info, ops, token.target_tokens[1]):
            # somebody has to check that the lengths are even
            assert rop.INT_AND in opnums(ops) + opnums(loop_ops)

    def compile_peeled(self, *args):
        self.last_peeled_ops = BaseTestMultiTrace.compile_peeled(self, *args)
        return self.last_peeled_ops

    two_virtuals = """
        [p1, p2]
        i1 = getfield_gc_i(p1, descr=valuedescr)
        i2 = getfield_gc_i(p2, descr=valuedescr)
        escape_n(i1, i2)
        p3 = new_with_vtable(descr=nodesize)
        setfield_gc(p3, i1, descr=valuedescr)
        p4 = new_with_vtable(descr=nodesize)
        setfield_gc(p4, i2, descr=valuedescr)
        jump(p3, p4)
        """

    def test_distinct_virtuals_jump_to_loop(self):
        token = self.compile_loop(self.two_virtuals)
        info, ops = self.compile_bridge(token, """
        [i1]
        p3 = new_with_vtable(descr=nodesize)
        setfield_gc(p3, i1, descr=valuedescr)
        p4 = new_with_vtable(descr=nodesize)
        setfield_gc(p4, i1, descr=valuedescr)
        jump(p3, p4)
        """)
        assert self.jumps_to(info, ops, token.target_tokens[1])

    def test_aliased_virtuals_dont_match_distinct_virtuals(self):
        # the loop has two different virtuals, so it assumes that they don't
        # alias. The bridge passes the same virtual twice.
        token = self.compile_loop(self.two_virtuals)
        info, ops = self.compile_bridge(token, """
        [i1]
        p3 = new_with_vtable(descr=nodesize)
        setfield_gc(p3, i1, descr=valuedescr)
        jump(p3, p3)
        """)
        assert not self.jumps_to(info, ops, token.target_tokens[1])

    def test_aliased_virtuals_nested(self):
        # the aliased virtuals are only reachable via another virtual
        node = lltype.malloc(self.NODE2, zero=True)
        node.parent.next = node.other = lltype.malloc(self.NODE, zero=True)
        nodeaddr = lltype.cast_opaque_ptr(llmemory.GCREF, node)
        token = self.compile_loop("""
        [p0]
        i1 = escape_i()
        i2 = escape_i()
        p1 = new_with_vtable(descr=nodesize)
        setfield_gc(p1, i1, descr=valuedescr)
        p2 = new_with_vtable(descr=nodesize)
        setfield_gc(p2, i2, descr=valuedescr)
        p3 = new_with_vtable(descr=nodesize2)
        setfield_gc(p3, p1, descr=nextdescr)
        setfield_gc(p3, p2, descr=otherdescr)
        jump(p3)
        """, [nodeaddr])
        info, ops = self.compile_bridge(token, """
        [i1]
        p1 = new_with_vtable(descr=nodesize)
        setfield_gc(p1, i1, descr=valuedescr)
        p3 = new_with_vtable(descr=nodesize2)
        setfield_gc(p3, p1, descr=nextdescr)
        setfield_gc(p3, p1, descr=otherdescr)
        jump(p3)
        """, [nodeaddr])
        assert not self.jumps_to(info, ops, token.target_tokens[1])

    def test_same_nonvirtual_twice_matches(self):
        token = self.compile_loop("""
        [p1, p2]
        escape_n(p1, p2)
        p3 = escape_r()
        p4 = escape_r()
        jump(p3, p4)
        """)
        info, ops = self.compile_bridge(token, """
        [p1]
        jump(p1, p1)
        """)
        assert self.jumps_to(info, ops, token.target_tokens[1])

    def test_retrace_same_as_added_while_generating_jump(self):
        # inlining the short preamble at the end of the loop adds a label arg
        # with an invented name. the same_as that defines it was missing,
        # check_consistency failed
        self._retrace_swapping_args('otherdescr', 'nextdescr')

    # specialized to i0 == 7
    loop_const_7 = """
        [p0, p1, i0]
        guard_value(i0, 7) []
        escape_n(p0, p1)
        jump(p0, p1, 7)
        """

    def test_retrace_pending_setfield_of_preamble_value(self):
        # The retraced loop ends with a jump to the older loop. Emitting the
        # pending setfield while generating that jump needs p2 from the
        # preamble for the first time. This used to raise InvalidLoop after
        # the setfield was removed from the heap cache, so it was lost.
        token = self.compile_loop(self.loop_const_7, [None, None, 7])
        ops = self.compile_retrace(token, """
        [p0, p1, i0]
        p2 = getfield_gc_r(p0, descr=nextdescr)
        jump(p0, p1, i0)
        """, [None, None, 8], """
        [p0, p1, i0]
        p2 = getfield_gc_r(p0, descr=nextdescr)
        setfield_gc(p1, p2, descr=otherdescr)
        jump(p0, p1, 7)
        """)
        assert rop.SETFIELD_GC in opnums(ops)
        assert ops[-1].getdescr() is token.target_tokens[1]

    def test_retrace_older_short_preamble_uses_preamble_value(self):
        # like the previous test, but it is the short preamble of the older
        # loop that needs a value from the preamble. this used to crash
        token = self.compile_loop("""
        [p0, i0]
        guard_value(i0, 7) []
        p1 = getfield_gc_r(p0, descr=nextdescr)
        call_n(p1, descr=nonwritedescr)
        jump(p0, 7)
        """, [None, 7])
        ops = self.compile_retrace(token, """
        [p0, i0]
        p1 = getfield_gc_r(p0, descr=nextdescr)
        jump(p0, i0)
        """, [None, 8], """
        [p0, i0]
        call_n(i0, descr=nonwritedescr)
        jump(p0, 7)
        """)
        assert ops[-1].getdescr() is token.target_tokens[1]

    def test_max_array_length_does_not_prevent_jump(self):
        # the length of the array has the bound [0, max_length], which is true
        # for every array. So a bridge that knows nothing about the array must
        # match
        token = self.compile_loop("""
        [p0]
        i1 = arraylen_gc(p0, descr=arraydescr)
        escape_n(i1)
        jump(p0)
        """, [self.arrayref])
        info, ops = self.compile_bridge(token, """
        [p0]
        jump(p0)
        """, [self.arrayref])
        assert self.jumps_to(info, ops, token.target_tokens[1])

    def test_max_array_length_without_arraylen(self):
        # the virtual state asks every array for its length bound
        token = self.compile_loop("""
        [p0]
        i0 = escape_i()
        i1 = getarrayitem_gc_i(p0, i0, descr=arraydescr)
        escape_n(i1)
        jump(p0)
        """, [self.arrayref])
        info, ops = self.compile_bridge(token, """
        [p0]
        jump(p0)
        """, [self.arrayref])
        assert self.jumps_to(info, ops, token.target_tokens[1])

    def test_real_array_length_bound_is_checked(self):
        # reading index 1 means that the length is at least 2
        token = self.compile_loop("""
        [p0]
        i1 = getarrayitem_gc_i(p0, 1, descr=arraydescr)
        escape_n(i1)
        jump(p0)
        """, [self.arrayref])
        info, ops = self.compile_bridge(token, """
        [p0]
        jump(p0)
        """, [self.arrayref])
        assert not self.jumps_to(info, ops, token.target_tokens[1])

    def test_loopinvariant_call(self):
        self.compile_loop("""
        [i1]
        i2 = call_loopinvariant_i(1, 5, descr=nonwritedescr)
        guard_no_exception() []
        escape_n(i2)
        jump(i1)
        """)
        assert rop.CALL_I not in opnums(self.last_peeled_ops)

    def test_loopinvariant_result_is_also_label_arg(self):
        # the result of the call is available as the label arg and as the
        # loopinvariant call, so the latter gets an invented name. this used to
        # crash
        self.compile_loop("""
        [i1]
        i2 = call_loopinvariant_i(1, 5, descr=nonwritedescr)
        guard_no_exception() []
        escape_n(i2)
        jump(i2)
        """)
        assert rop.CALL_I not in opnums(self.last_peeled_ops)
