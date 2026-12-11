"""
Decoder for CPython 3.14 bytecode.
"""
import dis
import opcode as _host_opcode

from rpython.flowspace import instr as I
from rpython.flowspace.bytecode import BytecodeCorruption, LineTable
from rpython.flowspace.decoder import Decoder
from rpython.flowspace.operation import op

OPMAP = _host_opcode.opmap

COMMON_CONSTANTS = (
    AssertionError,
    NotImplementedError,
    tuple,
    all,
    any,
)

SPECIAL_METHODS = ('__enter__', '__exit__', '__aenter__', '__aexit__')

COMPARE_OPS = ('lt', 'le', 'eq', 'ne', 'gt', 'ge')

BINARY_OPS = {
    0: op.add,                # NB_ADD
    1: op.and_,               # NB_AND
    2: op.floordiv,           # NB_FLOOR_DIVIDE
    3: op.lshift,             # NB_LSHIFT
    5: op.mul,                # NB_MULTIPLY
    6: op.mod,                # NB_REMAINDER
    7: op.or_,                # NB_OR
    9: op.rshift,             # NB_RSHIFT
    10: op.sub,               # NB_SUBTRACT
    11: op.truediv,           # NB_TRUE_DIVIDE
    12: op.xor,               # NB_XOR
    13: op.inplace_add,       # NB_INPLACE_ADD
    14: op.inplace_and,       # NB_INPLACE_AND
    15: op.inplace_floordiv,  # NB_INPLACE_FLOOR_DIVIDE
    16: op.inplace_lshift,    # NB_INPLACE_LSHIFT
    18: op.inplace_mul,       # NB_INPLACE_MULTIPLY
    19: op.inplace_mod,       # NB_INPLACE_REMAINDER
    20: op.inplace_or,        # NB_INPLACE_OR
    22: op.inplace_rshift,    # NB_INPLACE_RSHIFT
    23: op.inplace_sub,       # NB_INPLACE_SUBTRACT
    24: op.inplace_truediv,   # NB_INPLACE_TRUE_DIVIDE
    25: op.inplace_xor,       # NB_INPLACE_XOR
}

UNSUPPORTED_BINARY_OPS = {
    4: 'a @ b',
    8: 'a ** b',
    17: 'a @= b',
    21: 'a **= b',
}

INTRINSIC_PRINT = 1
INTRINSIC_IMPORT_STAR = 2
INTRINSIC_STOPITERATION_ERROR = 3
INTRINSIC_UNARY_POSITIVE = 5
INTRINSIC_LIST_TO_TUPLE = 6

_UNCONDITIONAL_JUMPS = frozenset((
    'JUMP_FORWARD', 'JUMP_BACKWARD', 'JUMP_BACKWARD_NO_INTERRUPT',
    'RETURN_VALUE', 'RAISE_VARARGS', 'RERAISE',
))


def _compute_stack_depths(raw, raw_exc):
    """Compute stack depth before and after each instruction index in 'raw'."""
    n = len(raw)
    off2idx = {ins.offset: i for i, ins in enumerate(raw)}
    depth_before = [None] * n
    depth_after = [None] * n
    if not n:
        return depth_before, depth_after
    worklist = [(0, 0)]
    for entry in raw_exc:
        idx = off2idx.get(entry.target)
        if idx is not None:
            worklist.append((idx, entry.depth + (2 if entry.lasti else 1)))
    while worklist:
        idx, d = worklist.pop()
        if idx >= n or depth_before[idx] is not None:
            continue
        depth_before[idx] = d
        ins = raw[idx]
        opnum = ins.opcode
        arg = ins.arg if opnum >= _host_opcode.HAVE_ARGUMENT else None
        if ins.jump_target is not None:
            t_idx = off2idx.get(ins.jump_target)
            if t_idx is not None:
                eff_jump = dis.stack_effect(opnum, arg, jump=True)
                worklist.append((t_idx, d + eff_jump))
            if ins.opname not in _UNCONDITIONAL_JUMPS:
                eff_fall = dis.stack_effect(opnum, arg, jump=False)
                depth_after[idx] = d + eff_fall
                worklist.append((idx + 1, d + eff_fall))
        else:
            if ins.opname in ('EXTENDED_ARG', 'CACHE'):
                eff = 0
            else:
                eff = dis.stack_effect(opnum, arg, jump=False)
            depth_after[idx] = d + eff
            if ins.opname not in _UNCONDITIONAL_JUMPS:
                worklist.append((idx + 1, d + eff))
    return depth_before, depth_after


class Py314Decoder(Decoder):
    """Decoder for CPython 3.14 bytecode."""

    opcodes = {}    # filled by @decodes below

    def read(self):
        """Yield (offset, opcode name, oparg) for each host instruction,
        with jump targets resolved to absolute bytecode offsets."""
        for ins in dis.get_instructions(self.code):
            oparg = ins.jump_target if ins.jump_target is not None else (ins.arg or 0)
            yield ins.offset, ins.opname, oparg

    def decode_instructions(self):
        code = self.code
        raw = list(dis.get_instructions(code))
        raw_exc = dis._parse_exception_table(code)
        protected = set()
        for ins in raw:
            if ins.jump_target is not None:
                protected.add(ins.jump_target)
        for entry in raw_exc:
            protected.add(entry.start)
            protected.add(entry.end)
            protected.add(entry.target)

        star_build_lists = set()
        call_list_to_tuples = set()
        kwarg_build_maps = set()

        has_list_to_tuple = any(
            ins.opname == 'CALL_INTRINSIC_1' and ins.arg == INTRINSIC_LIST_TO_TUPLE
            for ins in raw)
        has_call_ex = any(ins.opname == 'CALL_FUNCTION_EX' for ins in raw)

        if has_list_to_tuple or has_call_ex:
            depth_before, depth_after = _compute_stack_depths(raw, raw_exc)
            for idx, ins in enumerate(raw):
                if (ins.opname == 'CALL_INTRINSIC_1' and
                        ins.arg == INTRINSIC_LIST_TO_TUPLE and
                        depth_before[idx] is not None):
                    target_d = depth_before[idx]
                    for j in range(idx - 1, -1, -1):
                        if (raw[j].opname == 'BUILD_LIST' and
                                depth_after[j] == target_d):
                            star_build_lists.add(j)
                            break
                        if depth_before[j] is not None and depth_before[j] < target_d:
                            break
                    # Check whether this LIST_TO_TUPLE feeds CALL_FUNCTION_EX
                    for k in range(idx + 1, len(raw)):
                        dk = depth_before[k]
                        if dk is None:
                            continue
                        if (raw[k].opname == 'CALL_FUNCTION_EX' and
                                dk == target_d + 1):
                            call_list_to_tuples.add(idx)
                            break
                        if dk < target_d:
                            break
                elif ins.opname == 'CALL_FUNCTION_EX':
                    if (idx > 0 and raw[idx - 1].opname == 'BUILD_MAP' and
                            ins.offset not in protected):
                        kwarg_build_maps.add(idx - 1)

        instrs = []
        offset2pos = {}
        i = 0
        n = len(raw)
        while i < n:
            ins = raw[i]
            offset = ins.offset
            name = ins.opname
            oparg = ins.jump_target if ins.jump_target is not None else (ins.arg or 0)
            offset2pos[offset] = len(instrs)

            # Constant list literal: BUILD_LIST 0; LOAD_CONST tuple; LIST_EXTEND 1
            if (name == 'BUILD_LIST' and oparg == 0 and
                    i not in star_build_lists and i + 2 < n and
                    raw[i + 1].opname == 'LOAD_CONST' and
                    raw[i + 1].offset not in protected and
                    raw[i + 2].opname == 'LIST_EXTEND' and
                    raw[i + 2].arg == 1 and
                    raw[i + 2].offset not in protected and
                    type(code.co_consts[raw[i + 1].arg]) is tuple):
                tup = code.co_consts[raw[i + 1].arg]
                new = [I.LoadConst(x) for x in tup] + [I.BuildList(len(tup))]
                for item in new:
                    item.offset = offset
                instrs.extend(new)
                i += 3
                continue

            # del a[i:j]: BUILD_SLICE 2; DELETE_SUBSCR
            if (name == 'BUILD_SLICE' and oparg == 2 and i + 1 < n and
                    raw[i + 1].opname == 'DELETE_SUBSCR' and
                    raw[i + 1].offset not in protected):
                new = [I.DeleteSlice(True, True)]
                new[0].offset = offset
                instrs.extend(new)
                i += 2
                continue

            if i in star_build_lists:
                new = [I.StartStarArgs(oparg)]
            elif i in call_list_to_tuples:
                new = [I.ListToTuple(for_call=True)]
            elif i in kwarg_build_maps:
                new = [I.BuildKwArgs(oparg)]
            elif name in self.opcodes:
                new = self.opcodes[name](self, oparg)
            else:
                new = self.unknown_opcode(name, oparg)

            for item in new:
                item.offset = offset
            instrs.extend(new)
            i += 1

        offset2pos[len(code.co_code)] = len(instrs)
        self.offset2pos = offset2pos
        for instr in instrs:
            if isinstance(instr, I.JumpInstr):
                try:
                    instr.target = offset2pos[instr.target]
                except KeyError:
                    raise BytecodeCorruption("jump into an instruction")
        return instrs

    def exc_table(self):
        entries = []
        for entry in dis._parse_exception_table(self.code):
            entries.append((
                self.offset2pos[entry.start],
                self.offset2pos[entry.end],
                self.offset2pos[entry.target],
                entry.depth,
                entry.lasti,
            ))
        return tuple(entries)

    def linetable(self):
        first = self.code.co_firstlineno
        starts = [(0, first)]
        for start, _end, line in self.code.co_lines():
            if line is None:
                continue
            if starts[-1][0] == start:
                starts[-1] = (start, line)
            elif starts[-1][1] != line:
                starts.append((start, line))
        return LineTable(first, starts)


def decodes(*names):
    """Register the decorated function in Py314Decoder.opcodes."""
    def register(func):
        for name in names:
            Py314Decoder.opcodes[name] = func
        return func
    return register


def no_operand(cls):
    return lambda decoder, oparg: [cls()]


def with_oparg(cls):
    return lambda decoder, oparg: [cls(oparg)]


def with_name(cls):
    return lambda decoder, oparg: [cls(decoder.code.co_names[oparg])]


def register_all(table, make_decoder):
    for name, value in table.items():
        decodes(name)(make_decoder(value))


def unsupported(what):
    return lambda decoder, oparg: [
        I.Unsupported("%s is not RPython" % (what,))]


# ____________________________________________________________
# No-ops

@decodes('CACHE', 'NOP', 'NOT_TAKEN', 'COPY_FREE_VARS', 'EXTENDED_ARG',
         'RESUME')
def decode_noop(decoder, oparg):
    return []


# ____________________________________________________________
# Stack manipulation

register_all({
    'POP_TOP': I.PopTop,
    'END_FOR': I.PopTop,
    'POP_ITER': I.PopTop,
    'PUSH_NULL': I.PushNull,
}, no_operand)

register_all({
    'COPY': I.Copy,
    'SWAP': I.Swap,
}, with_oparg)


# ____________________________________________________________
# Variables, constants, attributes, imports

register_all({
    'LOAD_FAST': I.LoadFast,
    'LOAD_FAST_CHECK': I.LoadFast,
    'LOAD_FAST_BORROW': I.LoadFast,
    'LOAD_FAST_AND_CLEAR': I.LoadFastAndClear,
    'STORE_FAST': I.StoreFast,
    'STORE_FAST_MAYBE_NULL': I.StoreFast,
    'DELETE_FAST': I.DeleteFast,
}, with_oparg)

@decodes('LOAD_FAST_LOAD_FAST', 'LOAD_FAST_BORROW_LOAD_FAST_BORROW')
def decode_load_fast_load_fast(decoder, oparg):
    return [I.LoadFast(oparg >> 4), I.LoadFast(oparg & 0xf)]

@decodes('STORE_FAST_LOAD_FAST')
def decode_store_fast_load_fast(decoder, oparg):
    return [I.StoreFast(oparg >> 4), I.LoadFast(oparg & 0xf)]

@decodes('STORE_FAST_STORE_FAST')
def decode_store_fast_store_fast(decoder, oparg):
    return [I.StoreFast(oparg >> 4), I.StoreFast(oparg & 0xf)]

@decodes('LOAD_CONST')
def decode_load_const(decoder, oparg):
    return [I.LoadConst(decoder.code.co_consts[oparg])]

@decodes('LOAD_SMALL_INT')
def decode_load_small_int(decoder, oparg):
    return [I.LoadConst(oparg)]

@decodes('LOAD_COMMON_CONSTANT')
def decode_load_common_constant(decoder, oparg):
    if not 0 <= oparg < len(COMMON_CONSTANTS):
        raise BytecodeCorruption("bad LOAD_COMMON_CONSTANT %d" % (oparg,))
    return [I.LoadConst(COMMON_CONSTANTS[oparg])]

@decodes('LOAD_GLOBAL')
def decode_load_global(decoder, oparg):
    name = decoder.code.co_names[oparg >> 1]
    if oparg & 1:
        return [I.LoadGlobal(name), I.PushNull()]
    return [I.LoadGlobal(name)]

@decodes('LOAD_ATTR')
def decode_load_attr(decoder, oparg):
    name = decoder.code.co_names[oparg >> 1]
    if oparg & 1:
        return [I.LoadAttr(name), I.PushNull()]
    return [I.LoadAttr(name)]

@decodes('LOAD_SUPER_ATTR')
def decode_load_super_attr(decoder, oparg):
    name = decoder.code.co_names[oparg >> 2]
    return [I.LoadSuperAttr(name, bool(oparg & 1))]

@decodes('LOAD_SPECIAL')
def decode_load_special(decoder, oparg):
    if oparg in (0, 1):
        return [I.LoadAttr(SPECIAL_METHODS[oparg]), I.PushNull()]
    if oparg in (2, 3):
        return [I.Unsupported("async with is not RPython")]
    raise BytecodeCorruption("bad LOAD_SPECIAL %d" % (oparg,))

@decodes('LOAD_DEREF')
def decode_load_deref(decoder, oparg):
    code = decoder.code
    idx = oparg - (len(code.co_varnames) + len(code.co_cellvars))
    if idx < 0:
        return [I.Unsupported("cell variables are not RPython")]
    return [I.LoadDeref(idx)]

register_all({
    'LOAD_NAME': I.LoadGlobal,
    'STORE_ATTR': I.StoreAttr,
    'IMPORT_NAME': I.ImportName,
    'IMPORT_FROM': I.ImportFrom,
}, with_name)

@decodes('STORE_GLOBAL')
def decode_store_global(decoder, oparg):
    return [I.Unsupported("Attempting to modify global variable  %r."
                          % (decoder.code.co_names[oparg],))]


# ____________________________________________________________
# Operators and comparisons

@decodes('BINARY_OP')
def decode_binary_op(decoder, oparg):
    if oparg == 26:
        return [I.Py3Subscr()]
    if oparg in BINARY_OPS:
        return [I.BinaryOp(BINARY_OPS[oparg])]
    if oparg in UNSUPPORTED_BINARY_OPS:
        return [I.Unsupported("%s is not RPython" % UNSUPPORTED_BINARY_OPS[oparg])]
    raise BytecodeCorruption("bad BINARY_OP %d" % (oparg,))

decodes('UNARY_NEGATIVE')(lambda decoder, oparg: [I.UnaryOp(op.neg)])
decodes('UNARY_INVERT')(lambda decoder, oparg: [I.UnaryOp(op.invert)])
decodes('UNARY_NOT')(no_operand(I.Py3UnaryNot))
decodes('TO_BOOL')(lambda decoder, oparg: [I.UnaryOp(op.bool)])

@decodes('COMPARE_OP')
def decode_compare_op(decoder, oparg):
    idx = oparg >> 5
    if not 0 <= idx < len(COMPARE_OPS):
        raise BytecodeCorruption("bad COMPARE_OP %d" % (oparg,))
    instrs = [I.Compare(COMPARE_OPS[idx])]
    if oparg & 16:
        instrs.append(I.UnaryOp(op.bool))
    return instrs

@decodes('IS_OP')
def decode_is_op(decoder, oparg):
    return [I.Compare('is_not' if oparg else 'is')]

@decodes('CONTAINS_OP')
def decode_contains_op(decoder, oparg):
    return [I.Compare('not_in' if oparg else 'in')]


# ____________________________________________________________
# Containers and slices

register_all({
    'BUILD_TUPLE': I.BuildTuple,
    'BUILD_LIST': I.BuildList,
    'BUILD_MAP': I.Py3BuildMap,
    'LIST_APPEND': I.ListAppend,
    'LIST_EXTEND': I.ListExtend,
    'UNPACK_SEQUENCE': I.UnpackSequence,
}, with_oparg)

register_all({
    'STORE_SUBSCR': I.StoreSubscr,
    'DELETE_SUBSCR': I.DeleteSubscr,
}, no_operand)

decodes('BINARY_SLICE')(lambda decoder, oparg: [I.GetSlice(True, True)])
decodes('STORE_SLICE')(lambda decoder, oparg: [I.StoreSlice(True, True)])

@decodes('BUILD_SLICE')
def decode_build_slice(decoder, oparg):
    if oparg not in (2, 3):
        raise BytecodeCorruption("bad BUILD_SLICE %d" % (oparg,))
    return [I.BuildSlice(oparg == 3)]


# ____________________________________________________________
# Calls, functions, intrinsics

register_all({
    'CALL': I.Py3Call,
    'CALL_KW': I.Py3CallKw,
    'SET_FUNCTION_ATTRIBUTE': I.SetFunctionAttribute,
}, with_oparg)

decodes('CALL_FUNCTION_EX')(no_operand(I.Py3CallEx))
decodes('MAKE_FUNCTION')(lambda decoder, oparg: [I.MakeFunction(0)])

@decodes('CALL_INTRINSIC_1')
def decode_call_intrinsic_1(decoder, oparg):
    if oparg == INTRINSIC_UNARY_POSITIVE:
        return [I.UnaryOp(op.pos)]
    if oparg == INTRINSIC_LIST_TO_TUPLE:
        return [I.ListToTuple(for_call=False)]
    if oparg == INTRINSIC_STOPITERATION_ERROR:
        return [I.IntrinsicStopIterationError()]
    if oparg == INTRINSIC_IMPORT_STAR:
        return [I.Unsupported("import * is not RPython")]
    if oparg == INTRINSIC_PRINT:
        return [I.Unsupported("interactive print is not RPython")]
    return [I.Unsupported("CALL_INTRINSIC_1(%d) is not RPython" % (oparg,))]


# ____________________________________________________________
# Control flow, loops, generators, exceptions

register_all({
    'JUMP_FORWARD': I.Jump,
    'JUMP_BACKWARD': I.Jump,
    'JUMP_BACKWARD_NO_INTERRUPT': I.Jump,
    'RERAISE': I.Reraise,
    'RAISE_VARARGS': I.Py3Raise,
}, with_oparg)

decodes('FOR_ITER')(lambda decoder, oparg: [I.ForIter(oparg, pop_on_exhaust=False)])
decodes('POP_JUMP_IF_FALSE')(lambda decoder, oparg: [I.Py3PopJumpIf(False, oparg)])
decodes('POP_JUMP_IF_TRUE')(lambda decoder, oparg: [I.Py3PopJumpIf(True, oparg)])
decodes('POP_JUMP_IF_NONE')(lambda decoder, oparg: [I.PopJumpIfNone(True, oparg)])
decodes('POP_JUMP_IF_NOT_NONE')(lambda decoder, oparg: [I.PopJumpIfNone(False, oparg)])

register_all({
    'GET_ITER': I.GetIter,
    'RETURN_VALUE': I.ReturnValue,
    'YIELD_VALUE': I.YieldValue,
    'PUSH_EXC_INFO': I.PushExcInfo,
    'POP_EXCEPT': I.PopExcept,
    'CHECK_EXC_MATCH': I.CheckExcMatch,
    'WITH_EXCEPT_START': I.WithExceptStart,
}, no_operand)

decodes('RETURN_GENERATOR')(lambda decoder, oparg: [I.LoadConst(None)])


decodes('FORMAT_SIMPLE')(no_operand(I.FormatSimple))
decodes('BUILD_STRING')(with_oparg(I.BuildString))

@decodes('CONVERT_VALUE')
def decode_convert_value(decoder, oparg):
    if oparg in (1, 2):
        return [I.ConvertValue(oparg)]
    return [I.Unsupported("CONVERT_VALUE(%d) is not RPython" % (oparg,))]


# ____________________________________________________________
# Unsupported opcodes (all remaining opcodes in CPython 3.14)

register_all({
    'BUILD_SET': 'building sets',
    'SET_ADD': 'set comprehensions',
    'SET_UPDATE': 'building sets',
    'MAP_ADD': 'dict comprehensions',
    'DICT_MERGE': 'Dict-unpacking',
    'DICT_UPDATE': 'dict unpacking',
    'LOAD_BUILD_CLASS': 'defining classes inside functions',
    'LOAD_LOCALS': 'locals()',
    'STORE_NAME': 'modifying globals',
    'DELETE_GLOBAL': 'modifying globals',
    'DELETE_NAME': 'modifying globals',
    'DELETE_ATTR': 'deleting attributes',
    'MAKE_CELL': 'closures',
    'STORE_DEREF': 'closures',
    'DELETE_DEREF': 'closures',
    'LOAD_CLOSURE': 'closures',
    'UNPACK_EX': 'starred unpacking',
    'FORMAT_WITH_SPEC': 'f-strings',
    'BUILD_TEMPLATE': 'template strings',
    'BUILD_INTERPOLATION': 'template strings',
    'GET_AITER': 'async/await',
    'GET_ANEXT': 'async/await',
    'GET_AWAITABLE': 'async/await',
    'END_ASYNC_FOR': 'async/await',
    'GET_YIELD_FROM_ITER': 'yield from',
    'SEND': 'yield from',
    'END_SEND': 'yield from',
    'CLEANUP_THROW': 'yield from',
    'CHECK_EG_MATCH': 'except*',
    'MATCH_KEYS': 'match statement',
    'MATCH_MAPPING': 'match statement',
    'MATCH_SEQUENCE': 'match statement',
    'MATCH_CLASS': 'match statement',
    'GET_LEN': 'match statement',
    'SETUP_ANNOTATIONS': 'annotations',
    'ANNOTATIONS_PLACEHOLDER': 'annotations',
}, unsupported)

@decodes(
    'CALL_INTRINSIC_2',
    'LOAD_FROM_DICT_OR_DEREF',
    'LOAD_FROM_DICT_OR_GLOBALS',
    'EXIT_INIT_CHECK',
    'INTERPRETER_EXIT',
    'RESERVED',
    'ENTER_EXECUTOR',
    'INSTRUMENTED_END_FOR',
    'INSTRUMENTED_POP_ITER',
    'INSTRUMENTED_END_SEND',
    'INSTRUMENTED_FOR_ITER',
    'INSTRUMENTED_INSTRUCTION',
    'INSTRUMENTED_JUMP_FORWARD',
    'INSTRUMENTED_NOT_TAKEN',
    'INSTRUMENTED_POP_JUMP_IF_TRUE',
    'INSTRUMENTED_POP_JUMP_IF_FALSE',
    'INSTRUMENTED_POP_JUMP_IF_NONE',
    'INSTRUMENTED_POP_JUMP_IF_NOT_NONE',
    'INSTRUMENTED_RESUME',
    'INSTRUMENTED_RETURN_VALUE',
    'INSTRUMENTED_YIELD_VALUE',
    'INSTRUMENTED_END_ASYNC_FOR',
    'INSTRUMENTED_LOAD_SUPER_ATTR',
    'INSTRUMENTED_CALL',
    'INSTRUMENTED_CALL_KW',
    'INSTRUMENTED_CALL_FUNCTION_EX',
    'INSTRUMENTED_JUMP_BACKWARD',
    'INSTRUMENTED_LINE',
    'JUMP',
    'JUMP_IF_FALSE',
    'JUMP_IF_TRUE',
    'JUMP_NO_INTERRUPT',
    'POP_BLOCK',
    'SETUP_CLEANUP',
    'SETUP_FINALLY',
    'SETUP_WITH',
)
def decode_unsupported_operation(decoder, oparg):
    return [I.Unsupported("This operation is not RPython")]
