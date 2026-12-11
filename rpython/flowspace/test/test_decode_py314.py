import dis
import sys
import types

import pytest

if sys.version_info[:2] != (3, 14):
    pytest.skip("CPython 3.14 bytecode decoder tests", allow_module_level=True)

from rpython.flowspace import instr as I
from rpython.flowspace.bytecode import cpython_code_signature
from rpython.flowspace.decode_py314 import (
    Py314Decoder, OPMAP, BINARY_OPS, UNSUPPORTED_BINARY_OPS,
)
from rpython.flowspace.flowcontext import FlowingError
from rpython.flowspace.model import Constant, checkgraph, summary
from rpython.flowspace.objspace import build_flow
from rpython.flowspace.operation import op
from rpython.translator.simplify import simplify_graph


class FakeCode(object):
    co_consts = [None, 1, 2]
    co_names = ['x', 'y', 'z', 'w']
    co_varnames = ('a', 'b')
    co_cellvars = ()
    co_freevars = ('c',)


def decode_opcode(name, oparg, code=None):
    return Py314Decoder.opcodes[name](Py314Decoder(code or FakeCode()), oparg)


def test_all_154_opcodes_registered():
    assert len(OPMAP) == 154
    missing = set(OPMAP) - set(Py314Decoder.opcodes)
    assert missing == set()


@pytest.mark.parametrize('name', sorted(OPMAP))
def test_all_opcodes_decoded(name):
    oparg = 2
    if name == 'COMPARE_OP':
        oparg = 2   # '<'
    elif name == 'BINARY_OP':
        oparg = 0   # '+'
    elif name == 'LOAD_SUPER_ATTR':
        oparg = 4   # name index 1, load_method=False
    elif name == 'LOAD_DEREF':
        oparg = 2   # freevar index 0
    for instr in decode_opcode(name, oparg, FakeCode()):
        assert isinstance(instr, I.Instr)


def test_binary_op_division():
    assert decode_opcode('BINARY_OP', 11) == [I.BinaryOp(op.truediv)]
    assert decode_opcode('BINARY_OP', 2) == [I.BinaryOp(op.floordiv)]
    assert decode_opcode('BINARY_OP', 24) == [I.BinaryOp(op.inplace_truediv)]
    assert decode_opcode('BINARY_OP', 15) == [I.BinaryOp(op.inplace_floordiv)]
    assert decode_opcode('BINARY_OP', 26) == [I.Py3Subscr()]
    for code_num in UNSUPPORTED_BINARY_OPS:
        [instr] = decode_opcode('BINARY_OP', code_num)
        assert isinstance(instr, I.Unsupported)
    assert set(BINARY_OPS) | {26} | set(UNSUPPORTED_BINARY_OPS) == set(range(27))


def test_jump_targets_and_exc_table_positions():
    def f(x):
        try:
            while x:
                x = x.y
            return x
        except KeyError:
            return None
    fc = Py314Decoder(f.__code__).decode()
    offsets = [instr.offset for instr in fc.instrs]
    assert offsets == sorted(offsets)
    for instr in fc.instrs:
        if isinstance(instr, I.JumpInstr):
            assert 0 <= instr.target < len(fc.instrs)
    assert len(fc.exc_table) >= 1
    for start, end, target, depth, lasti in fc.exc_table:
        assert 0 <= start <= end <= len(fc.instrs)
        assert 0 <= target < len(fc.instrs)
        assert depth >= 0
        assert isinstance(lasti, bool)


def test_linetable():
    from rpython.flowspace import flowcontext, instr
    source = ('def f(x):\n    y = x\n    if x:\n%s        return 1\n'
              '%s    return y\n')
    namespace = {}
    exec(compile(source % ('\n' * 300, '\n' * 1000), '<test>', 'exec'),
         namespace)
    codes = [namespace['f'].__code__]
    for module in [flowcontext, instr]:
        for obj in vars(module).values():
            for func in vars(obj).values() if isinstance(obj, type) else [obj]:
                code = getattr(func, '__code__', None)
                if isinstance(code, types.CodeType):
                    codes.append(code)
    assert len(codes) > 50
    for code in codes:
        table = Py314Decoder(code).linetable()
        expected = {}
        cur_line = code.co_firstlineno
        for start, end, line in code.co_lines():
            if line is not None:
                cur_line = line
            for off in range(start, end):
                expected[off] = cur_line
        assert table.offset2lineno(-1) == code.co_firstlineno
        for offset in range(len(code.co_code)):
            assert table.offset2lineno(offset) == expected[offset]


def test_extended_arg():
    src = ('def f(x):\n    if x:\n' +
           ''.join('        a = %d\n' % (i + 1000) for i in range(300)) +
           '        return a\n    return x\n')
    ns = {}
    exec(src, ns)
    graph = build_flow(ns['f'])
    simplify_graph(graph)
    checkgraph(graph)


def test_signature_posonly_and_kwonly():
    ns = {}
    exec('def f(a, /, b, *args, **kw): return a\n'
         'def g(a, *, b): return a + b\n', ns)
    sig = cpython_code_signature(ns['f'].__code__)
    assert sig.argnames == ['a', 'b']
    assert sig.varargname == 'args'
    assert sig.kwargname == 'kw'
    with pytest.raises(ValueError):
        cpython_code_signature(ns['g'].__code__)


def test_exceptions_and_finally():
    def f(x, g):
        try:
            try:
                return x[0]
            except KeyError as e:
                return e
            except (IndexError, ValueError):
                return -1
        finally:
            g()
    graph = build_flow(f)
    simplify_graph(graph)
    checkgraph(graph)
    ops = summary(graph)
    assert 'getitem_idx' in ops
    assert ops['simple_call'] >= 2


def test_nested_except_reraise():
    def f(a, b):
        try:
            try:
                a()
            except ValueError:
                b()
                raise
        except ValueError:
            return 1
        return 0
    graph = build_flow(f)
    simplify_graph(graph)
    checkgraph(graph)


def test_with_statement():
    def f(cm, g):
        with cm as y:
            return g(y)
    graph = build_flow(f)
    ops = summary(graph)
    assert ops['getattr'] == 2
    assert ops['simple_call'] == 4
    simplify_graph(graph)
    checkgraph(graph)


def test_inline_comprehensions():
    def f_bound(xs):
        x = 10
        res = [x + 1 for x in xs]
        return x, res

    def f_unbound(xs):
        res = [x + 1 for x in xs]
        return res

    def f_exc(xs):
        x = 5
        try:
            res = [x[0] for x in xs]
        except IndexError:
            return x
        return len(res)

    for fn in [f_bound, f_unbound, f_exc]:
        graph = build_flow(fn)
        simplify_graph(graph)
        checkgraph(graph)


def test_closures_and_freevars():
    def make_adder(x, y):
        def adder(z):
            return x + y + z
        return adder
    graph = build_flow(make_adder(3, 4))
    checkgraph(graph)
    simplify_graph(graph)
    ops = summary(graph)
    assert ops == {'add': 1}


def test_calls_and_super():
    class Base(object):
        def m(self, x):
            return x + 1

    class Sub(Base):
        def m(self, x):
            return super(Sub, self).m(x)

    def g(a, b, c=0):
        return a + b + c

    def f(x, xs):
        r1 = g(x, 1)
        r2 = g(x, b=1)
        r3 = g(1, *(2, 3))
        r4 = g(x, *xs)
        r5 = g(x, *xs, c=2)
        return r1, r2, r3, r4, r5

    for fn in [Sub.m, f]:
        graph = build_flow(fn)
        simplify_graph(graph)
        checkgraph(graph)


def test_slices():
    def f(a, i, j):
        x = a[i:j]
        a[i:j] = x
        del a[i:j]
        return x
    graph = build_flow(f)
    checkgraph(graph)
    ops = summary(graph)
    assert ops == {'getslice': 1, 'setslice': 1, 'delslice': 1}


def test_division_ops():
    def f(a, b):
        x = a / b
        y = a // b
        a /= b
        a //= b
        return x, y, a
    graph = build_flow(f)
    checkgraph(graph)
    ops = summary(graph)
    assert ops == {
        'truediv': 1, 'floordiv': 1,
        'inplace_truediv': 1, 'inplace_floordiv': 1,
        'newtuple': 1,
    }


def test_generators():
    def gen(lst):
        for x in lst:
            yield x + 1
    graph = build_flow(gen)
    checkgraph(graph)
    body_graph = build_flow(graph._tweaked_func)
    checkgraph(body_graph)


def test_raise_from_unsupported():
    ns = {}
    exec('def f(e1, e2):\n    raise e1 from e2\n', ns)
    with pytest.raises(FlowingError):
        build_flow(ns['f'])


def test_constant_slices():
    def f(a):
        x = a[:10]
        a[1:2] = x
        del a[1:2]
        del a[:]
        return x
    graph = build_flow(f)
    checkgraph(graph)
    ops = summary(graph)
    assert ops == {'getslice': 1, 'setslice': 1, 'delslice': 2}


def test_percent_formatting_peephole():
    def f(x, y):
        a = '%s' % (x,)
        b = '%r' % (x,)
        c = '%s: %s' % (x, y)
        return a, b, c
    graph = build_flow(f)
    simplify_graph(graph)
    checkgraph(graph)
    ops = summary(graph)
    assert 'mod' in ops
    assert 'add' in ops
