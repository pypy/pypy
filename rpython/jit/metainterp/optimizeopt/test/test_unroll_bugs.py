"""
Tests for known bugs (and some inefficiencies) in unrolling and retracing that
are not fixed yet. They are all strict xfails, so whoever fixes one of the
problems has to remove the marker.

Retracing only happens with retrace_limit > 0, and the default is 0. So
everything in TestRetraceBugs needs a non-default JIT parameter.
"""
import pytest
from rpython.jit.metainterp.optimizeopt.test.test_unroll import (
    BaseTestMultiTrace, opnums)
from rpython.jit.metainterp.optimizeopt.virtualstate import (
    NotVirtualStateInfo)
from rpython.jit.metainterp.resoperation import rop


class TestHarness(BaseTestMultiTrace):
    """A control for the tests below, this one passes"""

    def test_retrace_to_older_loop(self):
        token = self.compile_loop(TestRetraceBugs.loop_const_7, [None, None, 7])
        ops = self.compile_retrace(token, """
        [p0, p1, i0]
        jump(p0, p1, i0)
        """, [None, None, 8], """
        [p0, p1, i0]
        setfield_gc(p1, p0, descr=otherdescr)
        jump(p0, p1, 7)
        """)
        assert ops[-1].getdescr() is token.target_tokens[1]
        assert rop.SETFIELD_GC in opnums(ops)


class TestRetraceBugs(BaseTestMultiTrace):
    """Bugs that need retrace_limit > 0. In all of them the first loop is
    specialized, eg to i0 == 7 or to a known class. The bridge doesn't match
    that, so it is retraced."""

    loop_const_7 = """
        [p0, p1, i0]
        guard_value(i0, 7) []
        escape_n(p0, p1)
        jump(p0, p1, 7)
        """

    @pytest.mark.xfail(strict=True,
        reason="stale runtime boxes are used after retracing")
    def test_stale_runtime_box_class(self):
        # compile_retrace passes start_state.runtime_boxes, the values at the
        # end of the bridge. optimize_peeled_loop uses them as the values at
        # the end of the retraced loop, which are different. Here p0 was NULL
        # at the end of the bridge and cls_of_box dereferences it.
        token = self.compile_loop("""
        [p0]
        guard_class(p0, ConstClass(node_vtable)) []
        escape_n(p0)
        jump(p0)
        """, [self.nodeaddr])
        # must not crash
        self.compile_retrace(token, """
        [p0]
        jump(p0)
        """, [self.nullptr], """
        [p0]
        p1 = escape_r(p0)
        guard_nonnull(p1) []
        jump(p1)
        """)

    @pytest.mark.xfail(strict=True,
        reason="stale runtime boxes are used after retracing")
    def test_stale_runtime_box_virtual(self):
        # same as test_stale_runtime_box_class, this one reads a field of a
        # virtual out of NULL. If the stale value were an object of an
        # unrelated type it would read garbage.
        token = self.compile_loop("""
        [p0]
        i1 = getfield_gc_i(p0, descr=valuedescr)
        p3 = new_with_vtable(descr=nodesize)
        setfield_gc(p3, i1, descr=valuedescr)
        jump(p3)
        """)
        # must not crash
        self.compile_retrace(token, """
        [p0]
        jump(p0)
        """, [self.nullptr], """
        [p0]
        i1 = escape_i(p0)
        p3 = new_with_vtable(descr=nodesize)
        setfield_gc(p3, i1, descr=valuedescr)
        jump(p3)
        """)

    @pytest.mark.xfail(strict=True,
        reason="infos of the short inputargs are cleared too early")
    def test_missing_type_guards_in_extended_short_preamble(self):
        # finalize_short_preamble clears the infos of short_inputargs. So if
        # use_box is called later there are no guards for the inputargs any
        # more, and the short preamble reads p1.next without checking p1
        short = self._retrace_swapping_args('nextdescr', 'otherdescr')
        self.check_reads_are_guarded(short)

    @pytest.mark.xfail(strict=True,
        reason="infos of the short inputargs are cleared too early")
    def test_missing_type_guards_jump_to_older_loop(self):
        # same problem, but the retraced loop jumps to the older loop. It is
        # the short preamble of the older loop that needs p0.next, so the read
        # is added to the short preamble of the retraced loop at the very end
        token = self.compile_loop("""
        [p0, i0]
        guard_value(i0, 7) []
        p1 = getfield_gc_r(p0, descr=nextdescr)
        call_n(p1, descr=nonwritedescr)
        jump(p0, 7)
        """, [None, 7])
        self.compile_retrace(token, """
        [p0, i0]
        p1 = getfield_gc_r(p0, descr=nextdescr)
        jump(p0, i0)
        """, [None, 8], """
        [p0, i0]
        call_n(i0, descr=nonwritedescr)
        jump(p0, 7)
        """)
        self.check_reads_are_guarded(token.target_tokens[2].short_preamble)

    def check_reads_are_guarded(self, short):
        reads = [op for op in short if op.getopnum() == rop.GETFIELD_GC_R]
        assert reads
        checked = [op.getarg(0) for op in short
                   if op.getopnum() == rop.GUARD_SUBCLASS]
        for op in reads:
            assert op.getarg(0) in checked

    @pytest.mark.xfail(strict=True,
        reason="the virtual state does not contain the struct descr")
    def test_struct_descr_not_in_virtual_state(self):
        # setinfo_from_preamble imports the descr of the bridge's p0 (NODE2)
        # into the retraced loop, but the virtual state only knows that it is
        # non-null. Because of the imported descr, the guard_subclass from the
        # short preamble of the older loop is removed. Afterwards any non-null
        # object can reach the read of NODE2.other.
        token = self.compile_loop("""
        [p0, i0]
        guard_value(i0, 7) []
        p1 = getfield_gc_r(p0, descr=otherdescr)
        call_n(p1, descr=nonwritedescr)
        jump(p0, 7)
        """, [None, 7])
        ops = self.compile_retrace(token, """
        [p0, i0]
        p1 = getfield_gc_r(p0, descr=otherdescr)
        escape_n(p1)
        jump(p0, i0)
        """, [None, 8], """
        [p0, i0]
        escape_n(i0)
        jump(p0, 7)
        """)
        assert rop.GETFIELD_GC_R in opnums(ops)
        # a bridge with a NODE instead of a NODE2
        info, bridge_ops = self.compile_bridge(token, """
        [p0]
        guard_class(p0, ConstClass(node_vtable)) []
        jump(p0, 9)
        """, [self.nodeaddr, 9])
        if self.jumps_to(info, bridge_ops, token.target_tokens[2]):
            assert rop.GUARD_SUBCLASS in opnums(ops)


class TestInefficiencies(BaseTestMultiTrace):
    """The generated code is correct, but could be better"""

    @pytest.mark.xfail(strict=True,
        reason="guards on inputargs are emitted for every use")
    def test_duplicate_guards_in_short_preamble(self):
        # use_box emits the guards on an inputarg again for every use
        token = self.compile_loop("""
        [p0]
        i1 = getfield_gc_i(p0, descr=valuedescr)
        p1 = getfield_gc_r(p0, descr=nextdescr)
        i2 = getfield_gc_i(p0, descr=chardescr)
        call_n(i1, p1, i2, descr=nonwritedescr)
        jump(p0)
        """)
        short = token.target_tokens[1].short_preamble
        assert opnums(short).count(rop.GUARD_SUBCLASS) == 1

    @pytest.mark.xfail(strict=True,
        reason="shared virtuals are visited repeatedly")
    def test_shared_virtuals_exponential(self):
        # enum_forced_boxes visits a virtual again for every reference to it,
        # which is exponential in the nesting depth
        depth = 12
        lines = ["[p100]", "i0 = escape_i()",
                 "p0 = new_with_vtable(descr=nodesize2)",
                 "setfield_gc(p0, i0, descr=valuedescr)"]
        for i in range(1, depth):
            lines += [
                "p%d = new_with_vtable(descr=nodesize2)" % i,
                "setfield_gc(p%d, p%d, descr=nextdescr)" % (i, i - 1),
                "setfield_gc(p%d, p%d, descr=otherdescr)" % (i, i - 1)]
        lines.append("jump(p%d)" % (depth - 1))
        calls = []
        original = NotVirtualStateInfo.enum_forced_boxes.im_func
        def enum_forced_boxes(self, *args, **kwargs):
            calls.append(None)
            return original(self, *args, **kwargs)
        NotVirtualStateInfo.enum_forced_boxes = enum_forced_boxes
        try:
            self.compile_loop('\n'.join(lines))
        finally:
            NotVirtualStateInfo.enum_forced_boxes = original
        assert len(calls) < 100
