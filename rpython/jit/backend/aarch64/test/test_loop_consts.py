from rpython.jit.backend.detect_cpu import getcpuclass
from rpython.jit.codewriter import longlong
from rpython.jit.codewriter.effectinfo import EffectInfo
from rpython.jit.metainterp.history import BasicFailDescr
from rpython.jit.metainterp.history import JitCellToken, TargetToken
from rpython.jit.tool.oparser import parse
from rpython.rlib.rarithmetic import intmask
from rpython.rtyper.annlowlevel import llhelper
from rpython.rtyper.lltypesystem import lltype, rffi


CPU = getcpuclass()
K = 0x123456789ABC


def mix_ops(first, src, count):
    """Operations with 'count' values alive at the same time, and the name
    of their combined result."""
    ops = []
    for i in range(count):
        ops.append("i%d = int_mul(%s, 3)" % (first + i, src))
        src = "i%d" % (first + i)
    res = src
    for i in range(count - 1):
        new = "i%d" % (first + count + i)
        ops.append("%s = int_xor(%s, i%d)" % (new, res, first + i))
        res = new
    return ops, res

def mix(value, count):
    values = []
    for i in range(count):
        value = intmask(value * 3)
        values.append(value)
    res = values[-1]
    for i in range(count - 1):
        res ^= values[i]
    return res


class TestLoopConsts(object):
    def setup_method(self, meth):
        self.cpu = CPU(rtyper=None, stats=None)
        self.cpu.setup_once()

    def compile_loop(self, count):
        self.target = TargetToken()
        self.faildescr = BasicFailDescr(1)
        ops, res = mix_ops(1000, "i2", count)
        loop = parse("\n".join([
            "[i0, i1]",
            "label(i0, i1, descr=target)",
            "i2 = int_xor(i1, %d)" % K] + ops + [
            "i3 = int_sub(i0, 1)",
            "i4 = int_gt(i3, 0)",
            "guard_true(i4, descr=faildescr) [i3, %s]" % res,
            "jump(i3, %s, descr=target)" % res,
            ]), namespace={'target': self.target,
                           'faildescr': self.faildescr})
        self.looptoken = JitCellToken()
        self.cpu.compile_loop(loop.inputargs, loop.operations, self.looptoken)

    def check_loop(self, count):
        self.compile_loop(count)
        # the address of the debug counter may be there as well
        assert K in [immloc.getint()
                     for _, immloc in self.target._arm_loop_consts]
        deadframe = self.cpu.execute_token(self.looptoken, 5, 7)
        assert self.cpu.get_latest_descr(deadframe) is self.faildescr
        expected = 7
        for i in range(5):
            expected = mix(expected ^ K, count)
        assert self.cpu.get_int_value(deadframe, 1) == expected

    def test_int(self):
        self.check_loop(3)

    def test_more_values_than_registers(self):
        self.check_loop(18)
        self.check_loop(30)

    def test_bridge_reloads(self):
        self.compile_loop(3)
        bridgefail = BasicFailDescr(2)
        ops, res = mix_ops(1000, "i1", 30)
        bridge = parse("\n".join([
            "[i0, i1]",
            "i2 = int_lt(i0, -2)",
            "guard_false(i2, descr=bridgefail) [i1]"] + ops + [
            "jump(i0, %s, descr=target)" % res,
            ]), namespace={'target': self.target,
                           'bridgefail': bridgefail})
        self.cpu.compile_bridge(self.faildescr, bridge.inputargs,
                                bridge.operations, self.looptoken)
        deadframe = self.cpu.execute_token(self.looptoken, 2, 7)
        assert self.cpu.get_latest_descr(deadframe) is bridgefail
        n, expected = 2, 7
        while True:
            expected = mix(expected ^ K, 3)
            n -= 1
            if n <= 0:
                if n < -2:
                    break
                expected = mix(expected, 30)
        assert self.cpu.get_int_value(deadframe, 0) == expected

    def test_float(self):
        target = TargetToken()
        faildescr = BasicFailDescr(1)
        loop = parse("""
        [i0, f0]
        label(i0, f0, descr=target)
        f1 = float_mul(f0, 1.0)
        f2 = float_add(f1, 0.1)
        i1 = int_sub(i0, 1)
        i2 = int_gt(i1, 0)
        guard_true(i2, descr=faildescr) [f2]
        jump(i1, f2, descr=target)
        """, namespace=locals())
        looptoken = JitCellToken()
        self.cpu.compile_loop(loop.inputargs, loop.operations, looptoken)
        assert len([loc for loc, _ in target._arm_loop_consts
                    if loc.is_vfp_reg()]) == 1
        deadframe = self.cpu.execute_token(looptoken, 10,
                                           longlong.getfloatstorage(0.5))
        expected = 0.5
        for i in range(10):
            expected += 0.1
        res = longlong.getrealfloat(self.cpu.get_float_value(deadframe, 0))
        assert res == expected

    def test_not_in_a_loop_with_a_call(self):
        FUNC = lltype.FuncType([lltype.Signed], lltype.Signed)
        fptr = llhelper(lltype.Ptr(FUNC), lambda x: x + 1)
        calldescr = self.cpu.calldescrof(FUNC, FUNC.ARGS, FUNC.RESULT,
                                         EffectInfo.MOST_GENERAL)
        target = TargetToken()
        faildescr = BasicFailDescr(1)
        loop = parse("""
        [i0, i1]
        label(i0, i1, descr=target)
        i2 = int_xor(i1, %d)
        i3 = call_i(%d, i2, descr=calldescr)
        i4 = int_sub(i0, 1)
        i5 = int_gt(i4, 0)
        guard_true(i5, descr=faildescr) [i3]
        jump(i4, i3, descr=target)
        """ % (K, rffi.cast(lltype.Signed, fptr)), namespace=locals())
        looptoken = JitCellToken()
        self.cpu.compile_loop(loop.inputargs, loop.operations, looptoken)
        assert target._arm_loop_consts == []
        deadframe = self.cpu.execute_token(looptoken, 3, 7)
        expected = 7
        for i in range(3):
            expected = (expected ^ K) + 1
        assert self.cpu.get_int_value(deadframe, 0) == expected
