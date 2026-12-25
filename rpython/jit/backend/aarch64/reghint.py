from rpython.jit.codewriter.effectinfo import EffectInfo
from rpython.jit.metainterp.resoperation import rop
from rpython.jit.metainterp.history import ConstInt, FLOAT
from rpython.jit.backend.llsupport.descr import CallDescr, unpack_arraydescr
from rpython.jit.backend.llsupport.regalloc import (
    SAVE_DEFAULT_REGS, SAVE_ALL_REGS,
)
from rpython.jit.backend.aarch64 import registers as r


# Tell the register allocator hints about which variables should be placed in
# what registers (those are just hints; the register allocator will try its
# best to satisfy them).


class AArch64RegisterHints(object):
    def add_hints(self, longevity, inputargs, operations):
        self.longevity = longevity
        for i in range(len(operations)):
            op = operations[i]
            if rop.has_no_side_effect(op.opnum) and op not in self.longevity:
                continue
            oplist[op.getopnum()](self, op, i)

    def not_implemented_op(self, op, position):
        pass

    def _consider_same_as(self, op, position):
        arg = op.getarg(0)
        if not arg.is_constant():
            self.longevity.try_use_same_register(arg, op)

    consider_same_as_i = _consider_same_as
    consider_same_as_r = _consider_same_as
    consider_same_as_f = _consider_same_as
    consider_cast_ptr_to_int = _consider_same_as
    consider_cast_int_to_ptr = _consider_same_as

    def consider_call_malloc_nursery(self, op, position):
        self.longevity.fixed_register(position, r.x0)
        self.longevity.fixed_register(position, r.x1)

    consider_call_malloc_nursery_varsize = consider_call_malloc_nursery
    consider_call_malloc_nursery_varsize_frame = consider_call_malloc_nursery

    def _consider_cond_call(self, op, position):
        hinted_args = []
        for i in range(2, op.numargs()):
            reg = r.argument_regs[i - 2]
            arg = op.getarg(i)
            if not arg.is_constant() and arg not in hinted_args:
                self.longevity.fixed_register(position, reg, arg)
                hinted_args.append(arg)
            else:
                self.longevity.fixed_register(position, reg)
        if op.type != 'v':
            arg0 = op.getarg(0)
            if not arg0.is_constant():
                self.longevity.try_use_same_register(arg0, op)

    consider_cond_call = _consider_cond_call
    consider_cond_call_value_i = _consider_cond_call
    consider_cond_call_value_r = _consider_cond_call

    def _block_after_call(self, position, save_all_regs,
                          hinted_gpr=0, hinted_vfp=0):
        if save_all_regs == SAVE_ALL_REGS:
            gpr_regs = r.all_regs
            vfp_regs = r.all_vfp_regs
        else:
            gpr_regs = r.caller_resp
            vfp_regs = r.caller_vfp_resp
        for reg in gpr_regs:
            if not (hinted_gpr & (1 << reg.value)):
                self.longevity.fixed_register(position, reg)
        for reg in vfp_regs:
            if not (hinted_vfp & (1 << reg.value)):
                self.longevity.fixed_register(position, reg)

    def _consider_call(self, op, position, guard_not_forced=False,
                       first_arg_index=1):
        # XXX LifetimeManager cannot express SAVE_GCREF_REGS (blocking
        # callee-saved regs for GC refs only), so collecting calls block
        # caller-saved regs just like non-collecting calls.
        if guard_not_forced:
            save_all_regs = SAVE_ALL_REGS
        else:
            save_all_regs = SAVE_DEFAULT_REGS

        hinted_gpr = 0
        hinted_vfp = 0
        hinted_args = []
        next_gpr = 0
        next_vfp = 0
        for i in range(first_arg_index, op.numargs()):
            arg = op.getarg(i)
            if arg.type == FLOAT:
                if next_vfp < len(r.vfp_argument_regs):
                    tgt = r.vfp_argument_regs[next_vfp]
                    if not arg.is_constant() and arg not in hinted_args:
                        self.longevity.fixed_register(position, tgt, arg)
                        hinted_vfp |= 1 << tgt.value
                        hinted_args.append(arg)
                    next_vfp += 1
            else:
                if next_gpr < len(r.argument_regs):
                    tgt = r.argument_regs[next_gpr]
                    if not arg.is_constant() and arg not in hinted_args:
                        self.longevity.fixed_register(position, tgt, arg)
                        hinted_gpr |= 1 << tgt.value
                        hinted_args.append(arg)
                    next_gpr += 1
        self._block_after_call(position, save_all_regs, hinted_gpr, hinted_vfp)

    def _consider_real_call(self, op, position):
        calldescr = op.getdescr()
        assert isinstance(calldescr, CallDescr)
        effectinfo = calldescr.get_extra_info()
        if effectinfo is not None:
            oopspecindex = effectinfo.oopspecindex
            if (oopspecindex == EffectInfo.OS_MATH_SQRT or
                    oopspecindex == EffectInfo.OS_THREADLOCALREF_GET):
                return
        self._consider_call(op, position)

    consider_call_i = _consider_real_call
    consider_call_r = _consider_real_call
    consider_call_f = _consider_real_call
    consider_call_n = _consider_real_call

    def _consider_call_may_force(self, op, position):
        self._consider_call(op, position, guard_not_forced=True)

    consider_call_may_force_i = _consider_call_may_force
    consider_call_may_force_r = _consider_call_may_force
    consider_call_may_force_f = _consider_call_may_force
    consider_call_may_force_n = _consider_call_may_force

    def _consider_call_release_gil(self, op, position):
        self._consider_call(op, position, guard_not_forced=True,
                            first_arg_index=2)

    consider_call_release_gil_i = _consider_call_release_gil
    consider_call_release_gil_f = _consider_call_release_gil
    consider_call_release_gil_n = _consider_call_release_gil

    def _consider_call_assembler(self, op, position):
        # Do not hint arg0 to x0: prepare_guard_op_guard_not_forced allocates
        # tmploc in x0 before _call(), which would force a redundant spill of
        # arg0 if it were already bound to x0.
        self._block_after_call(position, SAVE_ALL_REGS)

    consider_call_assembler_i = _consider_call_assembler
    consider_call_assembler_r = _consider_call_assembler
    consider_call_assembler_f = _consider_call_assembler
    consider_call_assembler_n = _consider_call_assembler

    def consider_zero_array(self, op, position):
        size_box = op.getarg(2)
        scale_len = op.getarg(4).getint()
        if isinstance(size_box, ConstInt):
            total_size = size_box.getint() * scale_len
            if total_size == 0:
                return
            itemsize, _, _ = unpack_arraydescr(op.getdescr())
            if itemsize & 1:
                limit = 1
            elif itemsize & 2:
                limit = 2
            elif itemsize & 4:
                limit = 4
            else:
                limit = 8
            if isinstance(op.getarg(1), ConstInt):
                limit = 8
            if total_size <= 14 * limit:
                return
            self._block_after_call(position, SAVE_DEFAULT_REGS)
        else:
            hinted_gpr = 0
            if scale_len == 1:
                self.longevity.fixed_register(position, r.x2, size_box)
                hinted_gpr = 1 << r.x2.value
            self._block_after_call(position, SAVE_DEFAULT_REGS, hinted_gpr)


oplist = [AArch64RegisterHints.not_implemented_op] * rop._LAST

for _name, _value in AArch64RegisterHints.__dict__.items():
    if _name.startswith('consider_'):
        _opname = _name[len('consider_'):]
        _num = getattr(rop, _opname.upper())
        oplist[_num] = _value
