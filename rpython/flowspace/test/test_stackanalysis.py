import types

import pytest

from rpython.flowspace import instr as I
from rpython.flowspace.bytecode import BytecodeCorruption
from rpython.flowspace.decode_py27 import Py2Decoder


def test_block_stacks():
    from rpython.flowspace.flowcontext import (
        LoopBlock, ExceptBlock, FinallyBlock, IterBlock)
    def f(lst):
        for x in lst:
            try:
                try:
                    x.a()
                except KeyError:
                    return 1
            finally:
                x.b()
        return 2
    instrs = Py2Decoder(f.__code__).decode().instrs
    def chain(instr):
        result = []
        block = instr.frameblock
        while block is not None:
            result.append(type(block))
            block = block.parent
        return result
    calls = [instr for instr in instrs if isinstance(instr, I.Py2Call)]
    assert chain(calls[0]) == [ExceptBlock, FinallyBlock, LoopBlock]
    assert calls[0].stackdepth == 2
    assert chain(calls[1]) == [LoopBlock]
    assert calls[1].stackdepth == 3
    [foriter] = [instr for instr in instrs if isinstance(instr, I.ForIter)]
    assert type(foriter.iterblock) is IterBlock
    assert foriter.iterblock.parent is foriter.frameblock
    [ret] = [instr for instr in instrs
             if isinstance(instr, I.ReturnValue) and chain(instr)]
    assert chain(ret) == [FinallyBlock, LoopBlock]


def test_continue_in_with():
    def f(lst, c):
        for x in lst:
            with c:
                if x:
                    continue
            x.foo()
        return 1
    instrs = Py2Decoder(f.__code__).decode().instrs
    [foriter] = [instr for instr in instrs if isinstance(instr, I.ForIter)]
    assert foriter.stackdepth == 1


def test_unreachable():
    def f(x):
        while 1:
            if x:
                return 1
    instrs = Py2Decoder(f.__code__).decode().instrs
    assert instrs[-1] == I.ReturnValue()
    assert instrs[-1].stackdepth is None


@pytest.mark.parametrize('co_code', [
    'P' 'd\x00\x00' 'S',            # BREAK_LOOP
    'w\x00\x00' 'd\x00\x00' 'S',    # CONTINUE_LOOP 0
])
def test_break_or_continue_outside_loop(co_code):
    def f():
        pass
    c = f.__code__
    code = types.CodeType(0, 0, 1, c.co_flags, co_code, (None,), (), (),
                          c.co_filename, 'f', c.co_firstlineno, '')
    with pytest.raises(BytecodeCorruption):
        Py2Decoder(code).decode()
