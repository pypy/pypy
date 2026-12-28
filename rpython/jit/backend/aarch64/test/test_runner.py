import py
from rpython.jit.backend.detect_cpu import getcpuclass
from rpython.jit.backend.test.runner_test import LLtypeBackendTest,\
     boxfloat, constfloat
from rpython.jit.metainterp.history import (BasicFailDescr, BasicFinalDescr,
                                            ConstInt)
from rpython.jit.metainterp.resoperation import (ResOperation, rop,
                                                 InputArgInt)
from rpython.jit.tool.oparser import parse
from rpython.rtyper.lltypesystem import lltype, llmemory
from rpython.rtyper import rclass
from rpython.rtyper.annlowlevel import llhelper
from rpython.jit.codewriter.effectinfo import EffectInfo
from rpython.jit.metainterp.history import JitCellToken, TargetToken
from rpython.jit.codewriter import longlong
from rpython.rlib.rarithmetic import intmask, r_uint


CPU = getcpuclass()

class FakeStats(object):
    pass


class TestARM64(LLtypeBackendTest):

    # for the individual tests see
    # ====> ../../test/runner_test.py

    add_loop_instructions = 'ldr; add; cmp; b.eq; b; brk;'
    bridge_loop_instructions = ('ldr; mov; nop; nop; nop; '
                                'cmp; b.ge; sub; str; mov; (movk; )*'
                                'str; mov; (movk; )*blr; '
                                'mov; (movk; )*br; brk;')

    def get_cpu(self):
        cpu = CPU(rtyper=None, stats=FakeStats())
        cpu.setup_once()
        return cpu

    # around the limits of the 12-bit immediates
    IMMEDIATES = [0, 1, 4095, 4096, (1 << 63) - 1]
    IMMEDIATES += [-n for n in IMMEDIATES[1:]] + [-(1 << 63)]

    def test_int_operations_with_immediates(self):
        operations = [
            (rop.INT_ADD, lambda x, y: intmask(x + y)),
            (rop.INT_SUB, lambda x, y: intmask(x - y)),
            (rop.INT_LT, lambda x, y: x < y),
            (rop.INT_LE, lambda x, y: x <= y),
            (rop.INT_EQ, lambda x, y: x == y),
            (rop.INT_NE, lambda x, y: x != y),
            (rop.INT_GT, lambda x, y: x > y),
            (rop.INT_GE, lambda x, y: x >= y),
            (rop.UINT_LT, lambda x, y: r_uint(x) < r_uint(y)),
            (rop.UINT_LE, lambda x, y: r_uint(x) <= r_uint(y)),
            (rop.UINT_GT, lambda x, y: r_uint(x) > r_uint(y)),
            (rop.UINT_GE, lambda x, y: r_uint(x) >= r_uint(y)),
        ]
        for const in self.IMMEDIATES:
            for swap in (False, True):
                v = InputArgInt(0)
                args = [v, ConstInt(const)]
                if swap:
                    args.reverse()
                ops = [ResOperation(opnum, args) for opnum, _ in operations]
                is_true = ResOperation(rop.INT_IS_TRUE, [v])
                guard = ResOperation(rop.GUARD_FALSE, [is_true],
                                     descr=BasicFailDescr(1))
                # keep the number of live values below the number of registers
                for start in range(0, len(operations), 5):
                    chosen = ops[start:start + 5]
                    guard.setfailargs(chosen)
                    trace = chosen + [is_true, guard, ResOperation(
                        rop.FINISH, [], descr=BasicFinalDescr(2))]
                    self._prepare_reuse([v], trace)
                    looptoken = JitCellToken()
                    self.cpu.compile_loop([v], trace, looptoken)
                    for x in [1, -1, -(1 << 63), const, const - 1, const + 1]:
                        x = intmask(x)
                        if x == 0:
                            continue      # the guard does not fail
                        deadframe = self.cpu.execute_token(looptoken, x)
                        assert self.cpu.get_latest_descr(
                            deadframe).identifier == 1
                        for i in range(len(chosen)):
                            fn = operations[start + i][1]
                            expected = fn(const, x) if swap else fn(x, const)
                            assert self.cpu.get_int_value(
                                deadframe, i) == int(expected)

    def test_ovf_operations_with_immediates(self):
        for opnum, fn in [(rop.INT_ADD_OVF, lambda x, y: x + y),
                          (rop.INT_SUB_OVF, lambda x, y: x - y)]:
            for const in self.IMMEDIATES:
                v = InputArgInt(0)
                op0 = ResOperation(opnum, [v, ConstInt(const)])
                op1 = ResOperation(rop.GUARD_NO_OVERFLOW, [],
                                   descr=BasicFailDescr(1))
                op1.setfailargs([])
                op2 = ResOperation(rop.FINISH, [op0], descr=BasicFinalDescr(2))
                looptoken = JitCellToken()
                self.cpu.compile_loop([v], [op0, op1, op2], looptoken)
                for x in [0, 1, -1, const, -const, (1 << 63) - 1, -(1 << 63)]:
                    x = intmask(x)
                    expected = fn(x, const)
                    deadframe = self.cpu.execute_token(looptoken, x)
                    fail = self.cpu.get_latest_descr(deadframe).identifier
                    if expected != intmask(expected):
                        assert fail == 1
                    else:
                        assert fail == 2
                        assert self.cpu.get_int_value(deadframe, 0) == expected

    def test_guard_value_with_immediates(self):
        for const in self.IMMEDIATES:
            v = InputArgInt(0)
            op0 = ResOperation(rop.GUARD_VALUE, [v, ConstInt(const)],
                               descr=BasicFailDescr(1))
            op0.setfailargs([])
            op1 = ResOperation(rop.FINISH, [], descr=BasicFinalDescr(2))
            looptoken = JitCellToken()
            self.cpu.compile_loop([v], [op0, op1], looptoken)
            for x in [const, -const, const + 1, const ^ 4096]:
                x = intmask(x)
                deadframe = self.cpu.execute_token(looptoken, x)
                fail = self.cpu.get_latest_descr(deadframe).identifier
                assert fail == (2 if x == const else 1)
