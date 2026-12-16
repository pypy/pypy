import py
from rpython.jit.backend.detect_cpu import getcpuclass
from rpython.jit.backend.test.runner_test import LLtypeBackendTest,\
     boxfloat, constfloat
from rpython.jit.metainterp.history import BasicFailDescr, BasicFinalDescr
from rpython.jit.metainterp.resoperation import (ResOperation, rop,
                                                 InputArgInt)
from rpython.jit.tool.oparser import parse
from rpython.rtyper.lltypesystem import lltype, llmemory
from rpython.rtyper import rclass
from rpython.rtyper.annlowlevel import llhelper
from rpython.jit.codewriter.effectinfo import EffectInfo
from rpython.jit.metainterp.history import JitCellToken, TargetToken
from rpython.jit.codewriter import longlong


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

    def test_register_hints_jump_alignment_and_calls(self):
        from rpython.rtyper.lltypesystem import rffi

        # 1. Loop-closing JUMP register hinting aligns loop-carried variables
        #    into the LABEL's registers even when another op frees a different
        #    register right beforehand (without hints, i2 pops t's register
        #    and JUMP has to emit a MOV shuffle).
        target = TargetToken()
        faildescr = BasicFailDescr(1)
        ops = """
        [i0, i1]
        i0b = int_add(i0, 0)
        i1b = int_add(i1, 0)
        label(i0b, i1b, descr=target)
        t = int_mul(i0b, 3)
        i2 = int_add(i1b, t)
        i3 = int_add(i0b, 1)
        i4 = int_lt(i3, 10)
        guard_true(i4, descr=faildescr) [i3, i2]
        jump(i3, i2, descr=target)
        """
        loop = parse(ops, namespace=locals())
        tok = JitCellToken()
        asminfo = self.cpu.compile_loop(loop.inputargs, loop.operations, tok)
        df = self.cpu.execute_token(tok, 0, 0)
        assert self.cpu.get_latest_descr(df) is faildescr
        assert self.cpu.get_int_value(df, 0) == 10
        assert self.cpu.get_int_value(df, 1) == sum(k * 3 for k in range(10))

        # Check that LABEL args are in registers and JUMP emitted only the
        # single back-edge B (+ debug BRK), with zero MOV shuffles.
        assert target._arm_arglocs[0].is_core_reg()
        assert target._arm_arglocs[1].is_core_reg()
        ops_offset = asminfo.ops_offset
        jump_ops = [op for op in ops_offset
                    if op is not None and op.getopnum() == rop.JUMP]
        assert len(jump_ops) == 1
        assert ops_offset[None] - ops_offset[jump_ops[0]] == 8  # B + debug BRK

        # 2. Call argument hinting + callee-saved placement for live vars:
        #    without hints, i3 is placed in a caller-saved register and has to
        #    be moved to a callee-saved register before the call.
        def helper(a, b):
            return a * 3 + int(b)
        FPTR = lltype.Ptr(lltype.FuncType([lltype.Signed, lltype.Float], lltype.Signed))
        fptr = llhelper(FPTR, helper)
        faddr = rffi.cast(lltype.Signed, fptr)
        calldescr = self.cpu.calldescrof(FPTR.TO, FPTR.TO.ARGS, FPTR.TO.RESULT,
                                         EffectInfo.MOST_GENERAL)
        ops_call = """
        [i0, i1, f0]
        i2 = int_add(i0, 7)
        i3 = int_add(i1, 1)
        i4 = call_i(%d, i2, f0, descr=calldescr)
        i5 = int_add(i4, i3)
        finish(i5)
        """ % faddr
        loop_c = parse(ops_call, namespace=locals())
        tok_c = JitCellToken()
        moves_before = self.cpu.assembler.num_moves_calls
        spills_before = self.cpu.assembler.num_spills
        self.cpu.compile_loop(loop_c.inputargs, loop_c.operations, tok_c)
        assert self.cpu.assembler.num_moves_calls == moves_before
        assert self.cpu.assembler.num_spills == spills_before
        df_c = self.cpu.execute_token(tok_c, 5, 100, longlong.getfloatstorage(2.0))
        assert self.cpu.get_int_value(df_c, 0) == (5 + 7) * 3 + 2 + 101
