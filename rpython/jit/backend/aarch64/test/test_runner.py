import py
import pytest
from rpython.jit.backend.detect_cpu import getcpuclass
from rpython.jit.backend.test.runner_test import LLtypeBackendTest,\
     boxfloat, constfloat
from rpython.jit.metainterp.history import (BasicFailDescr, BasicFinalDescr,
                                             ConstFloat)
from rpython.jit.metainterp.resoperation import (ResOperation, rop,
                                                 InputArgInt, InputArgFloat)
from rpython.jit.metainterp.compile import ResumeGuardDescr
from rpython.jit.tool.oparser import parse
from rpython.rtyper.lltypesystem import lltype, llmemory
from rpython.rtyper import rclass
from rpython.rtyper.annlowlevel import llhelper
from rpython.jit.codewriter.effectinfo import EffectInfo
from rpython.jit.metainterp.history import JitCellToken, TargetToken
from rpython.jit.codewriter import longlong
from rpython.rlib.rarithmetic import intmask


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

    @pytest.mark.parametrize("numfloats", [1, 2, 5, 8, 12])
    def test_guard_value_float_counter_per_value(self, numfloats):
        # when the guard fails, ResumeGuardDescr.must_compile() uses the index
        # stored in the status to read the value of the float
        faildescr = ResumeGuardDescr()
        args = [InputArgFloat() for i in range(numfloats)]
        # get the values into registers
        negs = [ResOperation(rop.FLOAT_NEG, [arg]) for arg in args]
        guard = ResOperation(rop.GUARD_VALUE,
                             [negs[-1], ConstFloat.fromfloat(1000.0)],
                             descr=faildescr)
        guard.setfailargs(negs)
        finish = ResOperation(rop.FINISH, [], descr=BasicFinalDescr(2))
        looptoken = JitCellToken()
        self.cpu.compile_loop(args, negs + [guard, finish], looptoken)
        values = [longlong.getfloatstorage(i + 0.5) for i in range(numfloats)]
        deadframe = self.cpu.execute_token(looptoken, *values)
        assert self.cpu.get_latest_descr(deadframe) is faildescr
        assert faildescr.status & faildescr.ST_TYPE_MASK == faildescr.TY_FLOAT
        index = intmask(faildescr.status >> faildescr.ST_SHIFT)
        assert index >= len(self.cpu.gen_regs)
        value = self.cpu.get_value_direct(deadframe, "f", index)
        assert longlong.getrealfloat(value) == -(numfloats - 0.5)

    def test_guard_value_float_not_in_failargs(self):
        # the float registers are only saved if there are floats in the
        # failargs, so don't use a counter per value in this case
        faildescr = ResumeGuardDescr()
        f0 = InputArgFloat()
        guard = ResOperation(rop.GUARD_VALUE,
                             [f0, ConstFloat.fromfloat(1000.0)],
                             descr=faildescr)
        guard.setfailargs([])
        finish = ResOperation(rop.FINISH, [], descr=BasicFinalDescr(2))
        self.cpu.compile_loop([f0], [guard, finish], JitCellToken())
        assert faildescr.status & faildescr.ST_TYPE_MASK == faildescr.TY_NONE
