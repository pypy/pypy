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

        # 3. same_as / cast_int_to_ptr coalesces with zero instructions even
        #    when a later call populates fixed_register_use (which otherwise
        #    switches free_reg_whole_lifetime from LIFO to FIFO).
        ops_same = """
        [i0, i1, f0]
        i2 = int_add(i0, 3)
        i3 = same_as_i(i2)
        i4 = int_add(i3, 1)
        i5 = call_i(%d, i1, f0, descr=calldescr)
        i6 = int_add(i4, i5)
        finish(i6)
        """ % faddr
        loop_s = parse(ops_same, namespace=locals())
        tok_s = JitCellToken()
        asminfo_s = self.cpu.compile_loop(loop_s.inputargs, loop_s.operations, tok_s)
        ops_off_s = asminfo_s.ops_offset
        same_op = loop_s.operations[1]
        next_op = loop_s.operations[2]
        assert ops_off_s[next_op] - ops_off_s[same_op] == 0
        df_s = self.cpu.execute_token(tok_s, 10, 5, longlong.getfloatstorage(2.0))
        assert self.cpu.get_int_value(df_s, 0) == (10 + 3 + 1) + (5 * 3 + 2)

        # 4. Bridge jumping back into an already-compiled LABEL aligns its
        #    JUMP args directly into target._arm_arglocs (descr._ll_loop_code != 0)
        #    and handles duplicate jump boxes cleanly.
        target_b = TargetToken()
        fail_b = BasicFailDescr(2)
        fail_b2 = BasicFailDescr(3)
        ops_loop_b = """
        [i0, i1]
        i0b = int_add(i0, 0)
        i1b = int_add(i1, 0)
        label(i0b, i1b, descr=target_b)
        i2 = int_lt(i0b, 10)
        guard_true(i2, descr=fail_b) [i0b, i1b]
        i3 = int_add(i0b, 1)
        i4 = int_add(i1b, i0b)
        jump(i3, i4, descr=target_b)
        """
        loop_b = parse(ops_loop_b, namespace=locals())
        tok_b = JitCellToken()
        self.cpu.compile_loop(loop_b.inputargs, loop_b.operations, tok_b)
        assert target_b._arm_arglocs[0].is_core_reg()
        assert target_b._arm_arglocs[1].is_core_reg()
        ops_bridge = """
        [i0, i1]
        i2 = int_lt(i0, 12)
        guard_true(i2, descr=fail_b2) [i0, i1]
        t = int_mul(i0, 2)
        i3 = int_add(i1, t)
        i4 = int_add(i0, 1)
        jump(i4, i3, descr=target_b)
        """
        bridge = parse(ops_bridge, namespace=locals())
        asminfo_b = self.cpu.compile_bridge(fail_b, bridge.inputargs,
                                            bridge.operations, tok_b)
        ops_off_b = asminfo_b.ops_offset
        b_jump = [op for op in ops_off_b
                  if op is not None and op.getopnum() == rop.JUMP]
        assert len(b_jump) == 1
        # Zero MOV shuffles before the bridge jump: only B(target) + debug BRK.
        from rpython.jit.backend.aarch64.codebuilder import InstrBuilder
        mc = InstrBuilder()
        mc.B(target_b._ll_loop_code)
        assert ops_off_b[None] - ops_off_b[b_jump[0]] == mc.currpos() + 4
        df_b = self.cpu.execute_token(tok_b, 0, 0)
        assert self.cpu.get_latest_descr(df_b) is fail_b2
        assert self.cpu.get_int_value(df_b, 0) == 12
        assert self.cpu.get_int_value(df_b, 1) == sum(range(10)) + 20 + 22

        # Duplicate box in JUMP into two distinct register arglocs must not assert.
        target_d = TargetToken()
        fail_d = BasicFailDescr(4)
        ops_dup = """
        [i0, i1]
        i0b = int_add(i0, 0)
        i1b = int_add(i1, 0)
        label(i0b, i1b, descr=target_d)
        i2 = int_lt(i0b, 3)
        guard_true(i2, descr=fail_d) [i0b, i1b]
        i3 = int_add(i0b, 1)
        jump(i3, i3, descr=target_d)
        """
        loop_d = parse(ops_dup, namespace=locals())
        tok_d = JitCellToken()
        self.cpu.compile_loop(loop_d.inputargs, loop_d.operations, tok_d)
        df_d = self.cpu.execute_token(tok_d, 0, 99)
        assert self.cpu.get_latest_descr(df_d) is fail_d
        assert self.cpu.get_int_value(df_d, 0) == 3
        assert self.cpu.get_int_value(df_d, 1) == 3
