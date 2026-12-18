from rpython.jit.backend.detect_cpu import getcpuclass
from rpython.jit.backend.aarch64 import assembler as aarch64_assembler
from rpython.jit.metainterp.history import BasicFailDescr, BasicFinalDescr
from rpython.jit.metainterp.history import JitCellToken
from rpython.jit.tool.oparser import parse

CPU = getcpuclass()
Asm = aarch64_assembler.AssemblerARM64
NGUARDS = 24


class FakeStats(object):
    pass


class TestFarCode(object):
    def setup_method(self, _):
        self.cpu = CPU(rtyper=None, stats=FakeStats())
        self.cpu.setup_once()

    def compile_loop(self, padding):
        # guard k fails when i0 == k; NOPs before every op stretch the code
        ns = {'finaldescr': BasicFinalDescr(NGUARDS)}
        lines = ['[i0]']
        for k in range(NGUARDS):
            ns['fd%d' % k] = BasicFailDescr(k)
            lines.append('i%d = int_ne(i0, %d)' % (k + 1, k))
            lines.append('guard_true(i%d, descr=fd%d) [i0]' % (k + 1, k))
        lines.append('finish(i0, descr=finaldescr)')
        loop = parse('\n'.join(lines), namespace=ns)

        orig_maybe = Asm._maybe_write_guard_stubs
        orig_write = Asm.write_pending_failure_recoveries
        nwrites = [0]

        def padded(asm):
            for i in range(padding // 4):
                asm.mc.NOP()
            orig_maybe(asm)

        def counting(asm):
            nwrites[0] += 1
            orig_write(asm)

        looptoken = JitCellToken()
        Asm._maybe_write_guard_stubs = padded
        Asm.write_pending_failure_recoveries = counting
        try:
            self.cpu.compile_loop(loop.inputargs, loop.operations, looptoken)
        finally:
            Asm._maybe_write_guard_stubs = orig_maybe
            Asm.write_pending_failure_recoveries = orig_write
        return looptoken, ns, nwrites[0]

    def check_guards(self, looptoken, ns):
        for k in [0, NGUARDS // 2, NGUARDS - 1]:
            deadframe = self.cpu.execute_token(looptoken, k)
            assert self.cpu.get_latest_descr(deadframe) is ns['fd%d' % k]
            assert self.cpu.get_int_value(deadframe, 0) == k
        deadframe = self.cpu.execute_token(looptoken, -1)
        assert self.cpu.get_latest_descr(deadframe) is ns['finaldescr']

    def check_bridge(self, looptoken, ns, k):
        bridgedescr = BasicFinalDescr(100 + k)
        bridge = parse("""
        [i0]
        i1 = int_add(i0, 1000)
        finish(i1, descr=bridgedescr)
        """, namespace={'bridgedescr': bridgedescr})
        self.cpu.compile_bridge(ns['fd%d' % k], bridge.inputargs,
                                bridge.operations, looptoken)
        deadframe = self.cpu.execute_token(looptoken, k)
        assert self.cpu.get_latest_descr(deadframe) is bridgedescr
        assert self.cpu.get_int_value(deadframe, 0) == k + 1000

    def test_guard_stubs_written_mid_trace(self):
        orig = aarch64_assembler.GUARD_STUB_FLUSH_DISTANCE
        aarch64_assembler.GUARD_STUB_FLUSH_DISTANCE = 0
        try:
            looptoken, ns, nwrites = self.compile_loop(padding=0)
        finally:
            aarch64_assembler.GUARD_STUB_FLUSH_DISTANCE = orig
        assert nwrites > NGUARDS // 2
        self.check_guards(looptoken, ns)
        self.check_bridge(looptoken, ns, NGUARDS // 2)

    def test_loop_larger_than_1mb(self):
        # 24 * 64KB: guards and gc table loads span more than B.cond's and
        # LDR (literal)'s +/-1MB
        looptoken, ns, nwrites = self.compile_loop(padding=64 * 1024)
        assert nwrites > 1
        assert self.cpu.assembler.gc_table_far_patches
        self.check_guards(looptoken, ns)
        self.check_bridge(looptoken, ns, 0)
        self.check_bridge(looptoken, ns, NGUARDS - 1)
