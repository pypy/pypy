from rpython.jit.backend.aarch64 import registers as r
from rpython.jit.backend.aarch64.reghint import AArch64RegisterHints
from rpython.jit.backend.detect_cpu import getcpuclass
from rpython.jit.backend.llsupport.regalloc import compute_vars_longevity
from rpython.jit.codewriter.effectinfo import EffectInfo
from rpython.jit.metainterp.history import BasicFailDescr, JitCellToken
from rpython.jit.tool.oparser import parse
from rpython.rtyper.lltypesystem import lltype


CPU = getcpuclass()


def _make_cpu():
    cpu = CPU(rtyper=None, stats=None)
    cpu.setup_once()
    return cpu


def _hint(ops_str, namespace=None):
    loop = parse(ops_str, namespace=namespace or {})
    longevity = compute_vars_longevity(loop.inputargs, loop.operations)
    AArch64RegisterHints().add_hints(longevity, loop.inputargs, loop.operations)
    return loop, longevity


def test_call_int_and_float_args_and_clobbers():
    cpu = _make_cpu()
    FUNC = lltype.FuncType(
        [lltype.Signed, lltype.Float, lltype.Signed, lltype.Signed],
        lltype.Signed,
    )
    calldescr = cpu.calldescrof(FUNC, FUNC.ARGS, FUNC.RESULT,
                                EffectInfo.MOST_GENERAL)
    ops = """
    [i0, f0, i1]
    i2 = call_i(1234, i0, f0, i1, i0, descr=calldescr)
    finish(i2)
    """
    loop, longevity = _hint(ops, {'calldescr': calldescr})
    i0, f0, i1 = loop.inputargs
    # First int arg -> x0, first float arg -> d0, second int arg -> x1;
    # duplicate arg i0 is only hinted once (to x0), while x2 is still blocked.
    assert longevity[i0].fixed_positions == [(0, r.x0)]
    assert longevity[f0].fixed_positions == [(0, r.d0)]
    assert longevity[i1].fixed_positions == [(0, r.x1)]
    for reg in r.caller_resp:
        assert reg in longevity.fixed_register_use
    for reg in r.caller_vfp_resp:
        assert reg in longevity.fixed_register_use
    for reg in r.callee_saved_registers:
        assert reg not in longevity.fixed_register_use


def test_call_may_force_and_release_gil_block_all_regs():
    cpu = _make_cpu()
    FUNC = lltype.FuncType([lltype.Signed], lltype.Signed)
    calldescr = cpu.calldescrof(FUNC, FUNC.ARGS, FUNC.RESULT,
                                EffectInfo.MOST_GENERAL)
    faildescr = BasicFailDescr(1)

    ops_mf = """
    [i0]
    i1 = call_may_force_i(1234, i0, descr=calldescr)
    guard_not_forced(descr=faildescr) [i1]
    finish(i1)
    """
    loop_mf, long_mf = _hint(ops_mf, {'calldescr': calldescr,
                                      'faildescr': faildescr})
    assert long_mf[loop_mf.inputargs[0]].fixed_positions == [(0, r.x0)]
    for reg in r.all_regs:
        assert reg in long_mf.fixed_register_use
    for reg in r.all_vfp_regs:
        assert reg in long_mf.fixed_register_use

    ops_gil = """
    [i0]
    i1 = call_release_gil_i(0, 1234, i0, descr=calldescr)
    guard_not_forced(descr=faildescr) [i1]
    finish(i1)
    """
    loop_gil, long_gil = _hint(ops_gil, {'calldescr': calldescr,
                                         'faildescr': faildescr})
    # Arg 0 is save_err, arg 1 is func addr, arg 2 (i0) is the first real arg.
    assert long_gil[loop_gil.inputargs[0]].fixed_positions == [(0, r.x0)]
    for reg in r.all_regs:
        assert reg in long_gil.fixed_register_use


def test_inlined_oopspecs_do_not_block():
    cpu = _make_cpu()
    SQRT_F = lltype.FuncType([lltype.Float], lltype.Float)
    sqrt_ei = EffectInfo([], [], [], [], [], [],
                         EffectInfo.EF_ELIDABLE_CANNOT_RAISE,
                         oopspecindex=EffectInfo.OS_MATH_SQRT)
    sqrt_descr = cpu.calldescrof(SQRT_F, SQRT_F.ARGS, SQRT_F.RESULT, sqrt_ei)

    TL_F = lltype.FuncType([lltype.Signed], lltype.Signed)
    tl_ei = EffectInfo([], [], [], [], [], [],
                       EffectInfo.EF_CANNOT_RAISE,
                       oopspecindex=EffectInfo.OS_THREADLOCALREF_GET)
    tl_descr = cpu.calldescrof(TL_F, TL_F.ARGS, TL_F.RESULT, tl_ei)

    ops = """
    [f0]
    f1 = call_f(1234, f0, descr=sqrt_descr)
    i1 = call_i(5678, 16, descr=tl_descr)
    finish(i1)
    """
    _, longevity = _hint(ops, {'sqrt_descr': sqrt_descr, 'tl_descr': tl_descr})
    assert longevity.fixed_register_use == {}


def test_call_malloc_nursery_hints():
    ops = """
    []
    p0 = call_malloc_nursery(32)
    finish(p0)
    """
    loop, longevity = _hint(ops)
    p0 = loop.operations[0]
    assert longevity[p0].fixed_positions is None
    assert r.x0 in longevity.fixed_register_use
    assert r.x1 in longevity.fixed_register_use
    assert r.x2 not in longevity.fixed_register_use


def test_cond_call_and_cond_call_value_hints():
    cpu = _make_cpu()
    FUNC_V = lltype.FuncType([lltype.Signed, lltype.Signed, lltype.Signed],
                             lltype.Void)
    descr_v = cpu.calldescrof(FUNC_V, FUNC_V.ARGS, FUNC_V.RESULT,
                              EffectInfo.MOST_GENERAL)
    ops_v = """
    [i0, i1]
    cond_call(i0, 1234, i1, 42, i1, descr=descr_v)
    finish(i1)
    """
    loop_v, long_v = _hint(ops_v, {'descr_v': descr_v})
    _, i1 = loop_v.inputargs
    assert long_v[i1].fixed_positions == [(0, r.x0)]
    # Const arg 42 (x1) and duplicate arg i1 (x2) are still blocked.
    assert r.x0 in long_v.fixed_register_use
    assert r.x1 in long_v.fixed_register_use
    assert r.x2 in long_v.fixed_register_use
    assert r.x3 not in long_v.fixed_register_use

    FUNC_I = lltype.FuncType([lltype.Signed], lltype.Signed)
    descr_i = cpu.calldescrof(FUNC_I, FUNC_I.ARGS, FUNC_I.RESULT,
                              EffectInfo.MOST_GENERAL)
    ops_i = """
    [i0, i1]
    i2 = cond_call_value_i(i0, 1234, i1, descr=descr_i)
    finish(i2)
    """
    loop_i, long_i = _hint(ops_i, {'descr_i': descr_i})
    i0, i1 = loop_i.inputargs
    i2 = loop_i.operations[0]
    assert long_i[i1].fixed_positions == [(0, r.x0)]
    assert long_i[i0].share_with is long_i[i2]


def test_same_as_and_cast_share_register():
    ops = """
    [i0, i1]
    p0 = cast_int_to_ptr(i0)
    i2 = same_as_i(i1)
    i3 = int_add(i1, i2)
    finish(p0)
    """
    loop, longevity = _hint(ops)
    i0, i1 = loop.inputargs
    p0 = loop.operations[0]
    i2 = loop.operations[1]
    # i0 dies at p0 -> shares register with p0
    assert longevity[i0].share_with is longevity[p0]
    # i1 is still used after i2 -> does not share register with i2
    assert longevity[i1].share_with is None


def test_call_assembler_hints():
    tok = JitCellToken()
    faildescr = BasicFailDescr(1)
    ops = """
    [p0]
    i0 = call_assembler_i(p0, descr=tok)
    guard_not_forced(descr=faildescr) [i0]
    finish(i0)
    """
    loop, longevity = _hint(ops, {'tok': tok, 'faildescr': faildescr})
    p0 = loop.inputargs[0]
    assert longevity[p0].fixed_positions is None
    for reg in r.all_regs:
        assert reg in longevity.fixed_register_use
    for reg in r.all_vfp_regs:
        assert reg in longevity.fixed_register_use


def test_zero_array_hints():
    cpu = _make_cpu()
    ARRAY_BYTE = lltype.GcArray(lltype.Char)
    byte_descr = cpu.arraydescrof(ARRAY_BYTE)

    # Small const size with const start is inlined -> no regs blocked.
    ops_inline = """
    [p0]
    zero_array(p0, 0, 64, 1, 1, descr=byte_descr)
    finish()
    """
    _, long_inline = _hint(ops_inline, {'byte_descr': byte_descr})
    assert long_inline.fixed_register_use == {}

    # Const size > 14 * itemsize with dynamic start calls memset -> blocks
    # caller-saved regs even though 32 <= 14 * 8.
    ops_dyn_start = """
    [p0, i0]
    zero_array(p0, i0, 32, 1, 1, descr=byte_descr)
    finish()
    """
    _, long_dyn_start = _hint(ops_dyn_start, {'byte_descr': byte_descr})
    for reg in r.caller_resp:
        assert reg in long_dyn_start.fixed_register_use
    for reg in r.callee_saved_registers:
        assert reg not in long_dyn_start.fixed_register_use

    # Dynamic size with scale_len == 1 hints size to x2 and blocks caller-saved.
    ops_dyn_size = """
    [p0, i0]
    zero_array(p0, 0, i0, 1, 1, descr=byte_descr)
    finish()
    """
    loop_ds, long_ds = _hint(ops_dyn_size, {'byte_descr': byte_descr})
    _, i0 = loop_ds.inputargs
    assert long_ds[i0].fixed_positions == [(0, r.x2)]
    for reg in r.caller_resp:
        assert reg in long_ds.fixed_register_use
    for reg in r.caller_vfp_resp:
        assert reg in long_ds.fixed_register_use
    for reg in r.callee_saved_registers:
        assert reg not in long_ds.fixed_register_use

