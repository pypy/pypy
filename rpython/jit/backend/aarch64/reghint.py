from rpython.jit.codewriter.effectinfo import EffectInfo
from rpython.jit.metainterp.resoperation import rop
from rpython.jit.metainterp.history import FLOAT
from rpython.jit.backend.llsupport.descr import CallDescr
from rpython.jit.backend.llsupport.regalloc import (
    SAVE_DEFAULT_REGS, SAVE_GCREF_REGS, SAVE_ALL_REGS,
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
        if op in self.longevity:
            self.longevity.fixed_register(position, r.x0, op)
        else:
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
                          hinted_gpr=None, hinted_vfp=None):
        if save_all_regs == SAVE_ALL_REGS:
            gpr_regs = r.all_regs
            vfp_regs = r.all_vfp_regs
        else:
            gpr_regs = r.caller_resp
            vfp_regs = r.caller_vfp_resp
        for reg in gpr_regs:
            if hinted_gpr is None or reg not in hinted_gpr:
                self.longevity.fixed_register(position, reg)
        for reg in vfp_regs:
            if hinted_vfp is None or reg not in hinted_vfp:
                self.longevity.fixed_register(position, reg)

    def _consider_call(self, op, position, guard_not_forced=False,
                       first_arg_index=1):
        calldescr = op.getdescr()
        assert isinstance(calldescr, CallDescr)
        effectinfo = calldescr.get_extra_info()
        if guard_not_forced:
            save_all_regs = SAVE_ALL_REGS
        elif effectinfo is None or effectinfo.check_can_collect():
            save_all_regs = SAVE_GCREF_REGS
        else:
            save_all_regs = SAVE_DEFAULT_REGS

        args = op.getarglist()[first_arg_index:]
        hinted_gpr = []
        hinted_vfp = []
        hinted_args = []
        next_gpr = 0
        next_vfp = 0
        for i in range(len(args)):
            arg = args[i]
            if arg.type == FLOAT:
                if next_vfp < len(r.vfp_argument_regs):
                    tgt = r.vfp_argument_regs[next_vfp]
                    if not arg.is_constant() and arg not in hinted_args:
                        self.longevity.fixed_register(position, tgt, arg)
                        hinted_vfp.append(tgt)
                        hinted_args.append(arg)
                    next_vfp += 1
            else:
                if next_gpr < len(r.argument_regs):
                    tgt = r.argument_regs[next_gpr]
                    if not arg.is_constant() and arg not in hinted_args:
                        self.longevity.fixed_register(position, tgt, arg)
                        hinted_gpr.append(tgt)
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


oplist = [AArch64RegisterHints.not_implemented_op] * rop._LAST

for _name, _value in AArch64RegisterHints.__dict__.items():
    if _name.startswith('consider_'):
        _opname = _name[len('consider_'):]
        _num = getattr(rop, _opname.upper())
        oplist[_num] = _value
