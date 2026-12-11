"""
The instructions that the flow space interprets.

A decoder translates a host code object into a list of these instructions
(see bytecode.FlowCode). Operands are fully resolved and jump targets are
positions in the instruction list. Each instruction implements eval(ctx),
which runs it on a FlowContext and returns the position of the next
instruction, or None to continue with the following one.
"""
import types

from rpython.flowspace.bytecode import BytecodeCorruption
from rpython.flowspace.framestate import _Null
from rpython.flowspace.model import Constant, Variable, const
from rpython.flowspace.operation import op
from rpython.flowspace.specialcase import (
    rpython_print_item, rpython_print_newline)
from rpython.flowspace.flowcontext import (
    FlowingError, Return, Raise, Break, Continue, FlowSignal,
    LoopBlock, ExceptBlock, IterBlock, FinallyBlock, WithBlock)

w_None = const(None)


class Instr(object):
    offset = -1     # offset of the host instruction this was decoded from

    def eval(self, ctx):
        raise NotImplementedError

    def _operands(self):
        return [(k, v) for k, v in sorted(self.__dict__.items())
                if k != 'offset']

    def __eq__(self, other):
        return (type(self) is type(other) and
                self._operands() == other._operands())

    def __ne__(self, other):
        return not (self == other)

    def __repr__(self):
        return '%s(%s)' % (type(self).__name__, ', '.join(
            '%s=%r' % item for item in self._operands()))


class JumpInstr(Instr):
    """An instruction with a 'target' position."""
    def __init__(self, target):
        self.target = target


class Unsupported(Instr):
    def __init__(self, message):
        self.message = message

    def eval(self, ctx):
        raise FlowingError(self.message)


# ____________________________________________________________
# Stack manipulation

class PopTop(Instr):
    def eval(self, ctx):
        ctx.popvalue()


class Copy(Instr):
    """Push a copy of the n-th item from the top (n=1 is the top)."""
    def __init__(self, n):
        self.n = n

    def eval(self, ctx):
        ctx.pushvalue(ctx.peekvalue(self.n - 1))


class Swap(Instr):
    """Swap the top item with the n-th item from the top."""
    def __init__(self, n):
        self.n = n

    def eval(self, ctx):
        w_top = ctx.peekvalue()
        ctx.settopvalue(ctx.peekvalue(self.n - 1))
        ctx.settopvalue(w_top, self.n - 1)


class PushNull(Instr):
    def eval(self, ctx):
        ctx.pushvalue(_Null)


# ____________________________________________________________
# Variables and names

class LoadFast(Instr):
    def __init__(self, index):
        self.index = index

    def eval(self, ctx):
        w_value = ctx.locals_w[self.index]
        if w_value is None:
            raise FlowingError("Local variable referenced before assignment")
        ctx.pushvalue(w_value)


class LoadFastAndClear(Instr):
    def __init__(self, index):
        self.index = index

    def eval(self, ctx):
        w_value = ctx.locals_w[self.index]
        ctx.pushvalue(_Null if w_value is None else w_value)
        ctx.locals_w = ctx.locals_w[:]
        ctx.locals_w[self.index] = None


class StoreFast(Instr):
    def __init__(self, index):
        self.index = index

    def eval(self, ctx):
        w_newvalue = ctx.popvalue()
        assert w_newvalue is not None
        ctx.locals_w = ctx.locals_w[:]
        if w_newvalue is _Null:
            ctx.locals_w[self.index] = None
            return
        if isinstance(w_newvalue, Raise):
            w_newvalue = w_newvalue.w_exc.w_value
        ctx.locals_w[self.index] = w_newvalue
        if isinstance(w_newvalue, Variable):
            w_newvalue.rename(ctx.code.varnames[self.index])


class DeleteFast(Instr):
    def __init__(self, index):
        self.index = index

    def eval(self, ctx):
        if ctx.locals_w[self.index] is None:
            varname = ctx.code.varnames[self.index]
            message = "local variable '%s' referenced before assignment"
            raise UnboundLocalError(message, varname)
        ctx.locals_w = ctx.locals_w[:]
        ctx.locals_w[self.index] = None


class LoadConst(Instr):
    def __init__(self, value):
        self.value = value

    def eval(self, ctx):
        ctx.pushvalue(const(self.value))


class LoadGlobal(Instr):
    def __init__(self, name):
        self.name = name

    def eval(self, ctx):
        ctx.pushvalue(ctx.find_global(ctx.w_globals, self.name))


class LoadDeref(Instr):
    def __init__(self, index):
        self.index = index

    def eval(self, ctx):
        cell = ctx.closure[self.index]
        try:
            content = cell.cell_contents
        except ValueError:
            name = ctx.code.freevars[self.index]
            raise FlowingError("Undefined closure variable '%s'" % name)
        ctx.pushvalue(const(content))


class LoadAttr(Instr):
    def __init__(self, name):
        self.name = name

    def eval(self, ctx):
        w_obj = ctx.popvalue()
        w_value = op.getattr(w_obj, Constant(self.name)).eval(ctx)
        ctx.pushvalue(w_value)


class StoreAttr(Instr):
    def __init__(self, name):
        self.name = name

    def eval(self, ctx):
        w_obj = ctx.popvalue()
        w_newvalue = ctx.popvalue()
        op.setattr(w_obj, Constant(self.name), w_newvalue).eval(ctx)


class LoadSuperAttr(Instr):
    def __init__(self, name, load_method):
        self.name = name
        self.load_method = load_method

    def eval(self, ctx):
        w_self = ctx.popvalue()
        w_cls = ctx.popvalue()
        w_super = ctx.popvalue()
        w_super_obj = op.simple_call(w_super, w_cls, w_self).eval(ctx)
        w_value = op.getattr(w_super_obj, Constant(self.name)).eval(ctx)
        ctx.pushvalue(w_value)
        if self.load_method:
            ctx.pushvalue(_Null)


class ImportName(Instr):
    def __init__(self, name):
        self.name = name

    def eval(self, ctx):
        glob = ctx.w_globals.value
        fromlist = ctx.popvalue().value
        level = ctx.popvalue().value
        w_obj = ctx.import_name(self.name, glob, None, fromlist, level)
        ctx.pushvalue(w_obj)


class ImportFrom(Instr):
    def __init__(self, name):
        self.name = name

    def eval(self, ctx):
        w_module = ctx.peekvalue()
        ctx.pushvalue(ctx.import_from(w_module, Constant(self.name)))


# ____________________________________________________________
# Operators

class UnaryOp(Instr):
    def __init__(self, operation):
        self.operation = operation

    def eval(self, ctx):
        w_1 = ctx.popvalue()
        ctx.pushvalue(self.operation(w_1).eval(ctx))


class UnaryNot(Instr):
    def eval(self, ctx):
        w_obj = ctx.popvalue()
        ctx.pushvalue(ctx.not_(w_obj))


class Py3UnaryNot(Instr):
    """Python 3.14 UNARY_NOT: TOS is already a bool (from TO_BOOL)."""
    def eval(self, ctx):
        w_obj = ctx.popvalue()
        ctx.pushvalue(const(not ctx.guessbool(w_obj)))


class BinaryOp(Instr):
    def __init__(self, operation):
        self.operation = operation

    def eval(self, ctx):
        w_2 = ctx.popvalue()
        w_1 = ctx.popvalue()
        ctx.pushvalue(self.operation(w_1, w_2).eval(ctx))


class Compare(Instr):
    """'kind' names one of the FlowContext.cmp_* methods"""
    def __init__(self, kind):
        self.kind = kind

    def eval(self, ctx):
        w_2 = ctx.popvalue()
        w_1 = ctx.popvalue()
        ctx.pushvalue(ctx.compare(self.kind, w_1, w_2))


# ____________________________________________________________
# Containers

class BuildTuple(Instr):
    def __init__(self, count):
        self.count = count

    def eval(self, ctx):
        items = ctx.popvalues(self.count)
        ctx.pushvalue(op.newtuple(*items).eval(ctx))


class BuildList(Instr):
    def __init__(self, count):
        self.count = count

    def eval(self, ctx):
        items = ctx.popvalues(self.count)
        ctx.pushvalue(op.newlist(*items).eval(ctx))


class BuildListFromArg(Instr):
    def eval(self, ctx):
        last_val = ctx.popvalue()
        ctx.pushvalue(op.newlist().eval(ctx))
        ctx.pushvalue(last_val)


class BuildMap(Instr):
    def eval(self, ctx):
        ctx.pushvalue(op.newdict().eval(ctx))


class Py3BuildMap(Instr):
    """Python 3 BUILD_MAP: pops 2*count key/value items and builds a dict."""
    def __init__(self, count):
        self.count = count

    def eval(self, ctx):
        items = ctx.popvalues(2 * self.count)
        w_dict = op.newdict().eval(ctx)
        for i in range(0, len(items), 2):
            op.setitem(w_dict, items[i], items[i + 1]).eval(ctx)
        ctx.pushvalue(w_dict)


class BuildSlice(Instr):
    def __init__(self, has_step):
        self.has_step = has_step

    def eval(self, ctx):
        w_step = ctx.popvalue() if self.has_step else w_None
        w_end = ctx.popvalue()
        w_start = ctx.popvalue()
        ctx.pushvalue(op.newslice(w_start, w_end, w_step).eval(ctx))


class _StarArgs(FlowSignal):
    """Compile-time representation of the temporary argument list built before
    CALL_INTRINSIC_1(INTRINSIC_LIST_TO_TUPLE) / CALL_FUNCTION_EX on Python 3."""
    def __init__(self, pos_w, w_star=_Null):
        self.pos_w = pos_w
        self.w_star = w_star

    @property
    def args(self):
        return self.pos_w + [self.w_star]

    @staticmethod
    def rebuild(*args):
        return _StarArgs(list(args[:-1]), args[-1])


class _KwArgs(FlowSignal):
    """Compile-time representation of keyword arguments built by BUILD_MAP
    immediately before CALL_FUNCTION_EX on Python 3."""
    def __init__(self, keys, values_w):
        self.keys = keys
        self.values_w = values_w

    @property
    def args(self):
        return self.values_w

    def rebuild(self, *values_w):
        return _KwArgs(self.keys, list(values_w))


class StartStarArgs(Instr):
    def __init__(self, count):
        self.count = count

    def eval(self, ctx):
        items = ctx.popvalues(self.count)
        ctx.pushvalue(_StarArgs(items, _Null))


class BuildKwArgs(Instr):
    def __init__(self, count):
        self.count = count

    def eval(self, ctx):
        items = ctx.popvalues(2 * self.count)
        keys = tuple(items[i].value for i in range(0, len(items), 2))
        values = [items[i + 1] for i in range(0, len(items), 2)]
        ctx.pushvalue(_KwArgs(keys, values))


class ListAppend(Instr):
    """Append the top item to the list found 'depth' items below it."""
    def __init__(self, depth):
        self.depth = depth

    def eval(self, ctx):
        w_value = ctx.popvalue()
        w_list = ctx.peekvalue(self.depth - 1)
        if isinstance(w_list, _StarArgs):
            if w_list.w_star is not _Null:
                raise FlowingError(
                    "positional arguments after *args are not RPython")
            ctx.settopvalue(
                _StarArgs(w_list.pos_w + [w_value], _Null), self.depth - 1)
            return
        w_append_meth = op.getattr(w_list, const('append')).eval(ctx)
        op.simple_call(w_append_meth, w_value).eval(ctx)


class ListExtend(Instr):
    """Extend the list found 'depth' items below TOS with the iterable at TOS."""
    def __init__(self, depth):
        self.depth = depth

    def eval(self, ctx):
        w_iterable = ctx.popvalue()
        w_list = ctx.peekvalue(self.depth - 1)
        if isinstance(w_list, _StarArgs):
            if w_list.w_star is not _Null:
                raise FlowingError("multiple *args are not RPython")
            if isinstance(w_iterable, Constant):
                extra = [const(x) for x in w_iterable.value]
                ctx.settopvalue(
                    _StarArgs(w_list.pos_w + extra, _Null), self.depth - 1)
            else:
                ctx.settopvalue(
                    _StarArgs(w_list.pos_w, w_iterable), self.depth - 1)
            return
        w_extend_meth = op.getattr(w_list, const('extend')).eval(ctx)
        op.simple_call(w_extend_meth, w_iterable).eval(ctx)


class ListToTuple(Instr):
    def __init__(self, for_call=False):
        self.for_call = for_call

    def eval(self, ctx):
        w_obj = ctx.popvalue()
        if isinstance(w_obj, _StarArgs):
            if self.for_call:
                ctx.pushvalue(w_obj)
            elif w_obj.w_star is _Null:
                ctx.pushvalue(op.newtuple(*w_obj.pos_w).eval(ctx))
            else:
                raise FlowingError("variable tuple unpacking is not RPython")
            return
        ctx.pushvalue(op.simple_call(const(tuple), w_obj).eval(ctx))


class StoreMap(Instr):
    def eval(self, ctx):
        w_key = ctx.popvalue()
        w_value = ctx.popvalue()
        w_dict = ctx.peekvalue()
        op.setitem(w_dict, w_key, w_value).eval(ctx)


class Py3Subscr(Instr):
    def eval(self, ctx):
        w_subscr = ctx.popvalue()
        w_obj = ctx.popvalue()
        if (isinstance(w_subscr, Constant) and
                isinstance(w_subscr.value, slice) and
                w_subscr.value.step is None):
            sl = w_subscr.value
            ctx.pushvalue(
                op.getslice(w_obj, const(sl.start), const(sl.stop)).eval(ctx))
        else:
            ctx.pushvalue(op.getitem(w_obj, w_subscr).eval(ctx))


class StoreSubscr(Instr):
    def eval(self, ctx):
        w_subscr = ctx.popvalue()
        w_obj = ctx.popvalue()
        w_newvalue = ctx.popvalue()
        if (isinstance(w_subscr, Constant) and
                isinstance(w_subscr.value, slice) and
                w_subscr.value.step is None):
            sl = w_subscr.value
            op.setslice(w_obj, const(sl.start), const(sl.stop),
                        w_newvalue).eval(ctx)
        else:
            op.setitem(w_obj, w_subscr, w_newvalue).eval(ctx)


class DeleteSubscr(Instr):
    def eval(self, ctx):
        w_subscr = ctx.popvalue()
        w_obj = ctx.popvalue()
        if (isinstance(w_subscr, Constant) and
                isinstance(w_subscr.value, slice) and
                w_subscr.value.step is None):
            sl = w_subscr.value
            op.delslice(w_obj, const(sl.start), const(sl.stop)).eval(ctx)
        else:
            op.delitem(w_obj, w_subscr).eval(ctx)


class ConvertValue(Instr):
    def __init__(self, kind):
        self.kind = kind

    def eval(self, ctx):
        w_val = ctx.popvalue()
        fmt = '%s' if self.kind == 1 else '%r'
        w_tup = op.newtuple(w_val).eval(ctx)
        ctx.pushvalue(op.mod(const(fmt), w_tup).eval(ctx))


class FormatSimple(Instr):
    def eval(self, ctx):
        w_val = ctx.popvalue()
        ctx.pushvalue(op.str(w_val).eval(ctx))


class BuildString(Instr):
    def __init__(self, count):
        self.count = count

    def eval(self, ctx):
        items = ctx.popvalues(self.count)
        if not items:
            ctx.pushvalue(const(''))
            return
        w_acc = items[0]
        for w_item in items[1:]:
            w_acc = op.add(w_acc, w_item).eval(ctx)
        ctx.pushvalue(w_acc)


class _SliceInstr(Instr):
    def __init__(self, has_start, has_stop):
        self.has_start = has_start
        self.has_stop = has_stop

    def pop_bounds(self, ctx):
        w_end = ctx.popvalue() if self.has_stop else w_None
        w_start = ctx.popvalue() if self.has_start else w_None
        return w_start, w_end


class GetSlice(_SliceInstr):
    def eval(self, ctx):
        w_start, w_end = self.pop_bounds(ctx)
        w_obj = ctx.popvalue()
        ctx.pushvalue(op.getslice(w_obj, w_start, w_end).eval(ctx))


class StoreSlice(_SliceInstr):
    def eval(self, ctx):
        w_start, w_end = self.pop_bounds(ctx)
        w_obj = ctx.popvalue()
        w_newvalue = ctx.popvalue()
        op.setslice(w_obj, w_start, w_end, w_newvalue).eval(ctx)


class DeleteSlice(_SliceInstr):
    def eval(self, ctx):
        w_start, w_end = self.pop_bounds(ctx)
        w_obj = ctx.popvalue()
        op.delslice(w_obj, w_start, w_end).eval(ctx)


class UnpackSequence(Instr):
    def __init__(self, count):
        self.count = count

    def eval(self, ctx):
        w_iterable = ctx.popvalue()
        items = ctx.unpack_sequence(w_iterable, self.count)
        for w_item in reversed(items):
            ctx.pushvalue(w_item)


# ____________________________________________________________
# Calls and functions

class Py2Call(Instr):
    """Call with keyword arguments passed as (name, value) pairs on the
    stack, above the positional arguments."""
    def __init__(self, nargs, nkeywords, has_star, has_starstar):
        self.nargs = nargs
        self.nkeywords = nkeywords
        self.has_star = has_star
        self.has_starstar = has_starstar

    def eval(self, ctx):
        w_starstar = ctx.popvalue() if self.has_starstar else None
        w_star = ctx.popvalue() if self.has_star else None
        if w_starstar is not None:
            raise FlowingError("Dict-unpacking is not RPython")
        keywords = {}
        for _ in range(self.nkeywords):
            w_value = ctx.popvalue()
            w_key = ctx.popvalue()
            keywords[w_key.value] = w_value
        arguments = ctx.popvalues(self.nargs)
        w_function = ctx.popvalue()
        ctx.pushvalue(ctx.call_function(w_function, arguments, keywords,
                                        w_star))


class MakeFunction(Instr):
    def __init__(self, ndefaults):
        self.ndefaults = ndefaults

    def eval(self, ctx):
        w_codeobj = ctx.popvalue()
        defaults = ctx.popvalues(self.ndefaults)
        ctx.pushvalue(ctx.newfunction(w_codeobj, defaults))


class Py3Call(Instr):
    """Python 3.14 CALL: stack is [callable, self_or_NULL, arg0, ..., argN-1]."""
    def __init__(self, argc):
        self.argc = argc

    def eval(self, ctx):
        arguments = ctx.popvalues(self.argc)
        w_self_or_null = ctx.popvalue()
        w_callable = ctx.popvalue()
        if w_self_or_null is not _Null:
            arguments = [w_self_or_null] + arguments
        ctx.pushvalue(ctx.call_function(w_callable, arguments, {}))


class Py3CallKw(Instr):
    """Python 3.14 CALL_KW: stack is [callable, self_or_NULL, args..., kwnames]."""
    def __init__(self, argc):
        self.argc = argc

    def eval(self, ctx):
        w_kwnames = ctx.popvalue()
        kwnames = w_kwnames.value
        nkw = len(kwnames)
        kwvalues = ctx.popvalues(nkw)
        keywords = dict(zip(kwnames, kwvalues))
        arguments = ctx.popvalues(self.argc - nkw)
        w_self_or_null = ctx.popvalue()
        w_callable = ctx.popvalue()
        if w_self_or_null is not _Null:
            arguments = [w_self_or_null] + arguments
        ctx.pushvalue(ctx.call_function(w_callable, arguments, keywords))


class Py3CallEx(Instr):
    """Python 3.14 CALL_FUNCTION_EX: stack is [callable, self_or_NULL, args, kwargs_or_NULL]."""
    def eval(self, ctx):
        w_kwargs = ctx.popvalue()
        w_args = ctx.popvalue()
        w_self_or_null = ctx.popvalue()
        w_callable = ctx.popvalue()
        if w_kwargs is _Null:
            keywords = {}
        elif isinstance(w_kwargs, _KwArgs):
            keywords = dict(zip(w_kwargs.keys, w_kwargs.values_w))
        else:
            raise FlowingError("Dict-unpacking is not RPython")
        if isinstance(w_args, _StarArgs):
            arguments = list(w_args.pos_w)
            w_star = None if w_args.w_star is _Null else w_args.w_star
        else:
            arguments = []
            w_star = w_args
        if w_self_or_null is not _Null:
            arguments = [w_self_or_null] + arguments
        ctx.pushvalue(ctx.call_function(w_callable, arguments, keywords, w_star))


class SetFunctionAttribute(Instr):
    """Python 3.14 SET_FUNCTION_ATTRIBUTE."""
    def __init__(self, flag):
        self.flag = flag

    def eval(self, ctx):
        w_func = ctx.popvalue()
        w_attr = ctx.popvalue()
        if self.flag == 1:  # defaults
            if not isinstance(w_attr, Constant):
                raise FlowingError("Dynamically created function must"
                                   " have constant default values.")
            fn = w_func.value
            new_fn = types.FunctionType(fn.__code__, fn.__globals__,
                                        fn.__name__, w_attr.value)
            ctx.pushvalue(Constant(new_fn))
        elif self.flag == 2:
            raise FlowingError("keyword-only defaults are not RPython")
        elif self.flag == 8:
            raise FlowingError("closures are not RPython")
        elif self.flag in (4, 16):
            raise FlowingError("function annotations are not RPython")
        else:
            raise BytecodeCorruption(
                "bad SET_FUNCTION_ATTRIBUTE %d" % (self.flag,))


class IntrinsicStopIterationError(Instr):
    """Python 3.14 CALL_INTRINSIC_1(INTRINSIC_STOPITERATION_ERROR)."""
    def eval(self, ctx):
        pass


# ____________________________________________________________
# Control flow

class Jump(JumpInstr):
    def eval(self, ctx):
        return self.target


class PopJumpIf(JumpInstr):
    """Pop the top item and jump if its truth value is 'cond'."""
    def __init__(self, cond, target):
        self.cond = cond
        self.target = target

    def eval(self, ctx):
        w_value = ctx.popvalue()
        if ctx.guessbool(op.bool(w_value).eval(ctx)) == self.cond:
            return self.target


class Py3PopJumpIf(JumpInstr):
    """Python 3.14 POP_JUMP_IF_FALSE/TRUE: TOS is already a bool."""
    def __init__(self, cond, target):
        self.cond = cond
        self.target = target

    def eval(self, ctx):
        w_value = ctx.popvalue()
        if ctx.guessbool(w_value) == self.cond:
            return self.target


class PopJumpIfNone(JumpInstr):
    """Python 3.14 POP_JUMP_IF_NONE / POP_JUMP_IF_NOT_NONE."""
    def __init__(self, is_none, target):
        self.is_none = is_none
        self.target = target

    def eval(self, ctx):
        w_value = ctx.popvalue()
        w_is_none = op.is_(w_value, w_None).eval(ctx)
        if ctx.guessbool(w_is_none) == self.is_none:
            return self.target


class JumpIfOrPop(JumpInstr):
    """Jump, keeping the top item, if its truth value is 'cond'.
    Otherwise pop it."""
    def __init__(self, cond, target):
        self.cond = cond
        self.target = target

    def eval(self, ctx):
        w_value = ctx.peekvalue()
        if ctx.guessbool(op.bool(w_value).eval(ctx)) == self.cond:
            return self.target
        ctx.popvalue()


class GetIter(Instr):
    def eval(self, ctx):
        w_iterable = ctx.popvalue()
        ctx.pushvalue(op.iter(w_iterable).eval(ctx))


class ForIter(JumpInstr):
    """Push the next item of the iterator on top of the stack. When it
    is exhausted, pop the iterator (Py2) or push None (Py3.14) and jump
    to 'target'."""
    def __init__(self, target, pop_on_exhaust=True):
        self.target = target
        self.pop_on_exhaust = pop_on_exhaust

    def eval(self, ctx):
        w_iterator = ctx.peekvalue()
        ctx.blockstack.append(IterBlock(ctx, self.target, self.pop_on_exhaust))
        w_nextitem = op.next(w_iterator).eval(ctx)
        ctx.blockstack.pop()
        ctx.pushvalue(w_nextitem)


class ReturnValue(Instr):
    def eval(self, ctx):
        raise Return(ctx.popvalue())


class YieldValue(Instr):
    def eval(self, ctx):
        assert ctx.code.is_generator
        w_result = ctx.popvalue()
        op.yield_(w_result).eval(ctx)
        # XXX yield expressions not supported. This will blow up if the value
        # isn't popped straightaway.
        ctx.pushvalue(None)


class Py2Raise(Instr):
    """Python 2 'raise' with 0 to 3 arguments (type, value, traceback)."""
    def __init__(self, nargs):
        self.nargs = nargs

    def eval(self, ctx):
        nargs = self.nargs
        if nargs == 0:
            if ctx.last_exception is not None:
                w_exc = ctx.last_exception
            else:
                w_exc = const(TypeError(
                    "raise: no active exception to re-raise"))
            raise Raise(w_exc)
        if nargs >= 3:
            ctx.popvalue()
        if nargs >= 2:
            w_value = ctx.popvalue()
            w_type = ctx.popvalue()
            operror = ctx.exc_from_raise(w_type, w_value)
        else:
            w_type = ctx.popvalue()
            operror = ctx.exc_from_raise(w_type, w_None)
        raise Raise(operror)


# ____________________________________________________________
# Python 3 zero-cost exception handling

class PushExcInfo(Instr):
    def eval(self, ctx):
        signal = ctx.popvalue()
        assert isinstance(signal, Raise)
        prev = (Raise(ctx.last_exception)
                if ctx.last_exception is not None else w_None)
        ctx.last_exception = signal.w_exc
        ctx.pushvalue(prev)
        ctx.pushvalue(signal)


class PopExcept(Instr):
    def eval(self, ctx):
        prev = ctx.popvalue()
        if isinstance(prev, Raise):
            ctx.last_exception = prev.w_exc
        else:
            ctx.last_exception = None


class CheckExcMatch(Instr):
    def eval(self, ctx):
        w_check_class = ctx.popvalue()
        signal = ctx.peekvalue()
        assert isinstance(signal, Raise)
        ctx.pushvalue(const(ctx.exception_match(signal.w_exc.w_type,
                                                w_check_class)))


class Reraise(Instr):
    def __init__(self, oparg):
        self.oparg = oparg

    def eval(self, ctx):
        signal = ctx.popvalue()
        assert isinstance(signal, Raise)
        raise signal


class Py3Raise(Instr):
    """Python 3 RAISE_VARARGS with 0, 1, or 2 arguments."""
    def __init__(self, nargs):
        self.nargs = nargs

    def eval(self, ctx):
        nargs = self.nargs
        if nargs == 0:
            if ctx.last_exception is not None:
                w_exc = ctx.last_exception
            else:
                w_exc = const(RuntimeError(
                    "No active exception to reraise"))
            raise Raise(w_exc)
        if nargs == 1:
            w_exc = ctx.popvalue()
            operror = ctx.exc_from_raise(w_exc, w_None)
            raise Raise(operror)
        if nargs == 2:
            raise FlowingError("raise ... from ... is not RPython")
        raise BytecodeCorruption("bad RAISE_VARARGS %d" % (nargs,))


class WithExceptStart(Instr):
    def eval(self, ctx):
        # Note: RPython context managers receive None in lieu of tracebacks
        # and cannot suppress the exception.
        signal = ctx.peekvalue(0)
        assert isinstance(signal, Raise)
        w_exc = signal.w_exc
        w_self_or_null = ctx.peekvalue(3)
        w_exitfunc = ctx.peekvalue(4)
        args = [w_exc.w_value, w_exc.w_value, w_None]
        if w_self_or_null is not _Null:
            args = [w_self_or_null] + args
        op.simple_call(w_exitfunc, *args).eval(ctx)
        ctx.pushvalue(const(False))


# ____________________________________________________________
# Python 2 block stack

class SetupLoop(JumpInstr):
    def eval(self, ctx):
        ctx.blockstack.append(LoopBlock(ctx, self.target))


class SetupExcept(JumpInstr):
    def eval(self, ctx):
        ctx.blockstack.append(ExceptBlock(ctx, self.target))


class SetupFinally(JumpInstr):
    def eval(self, ctx):
        ctx.blockstack.append(FinallyBlock(ctx, self.target))


class SetupWith(JumpInstr):
    def eval(self, ctx):
        # A simpler version than the 'real' 2.7 one: directly call
        # manager.__enter__(), don't use special lookup functions which
        # don't make sense on the RPython type system.
        w_manager = ctx.peekvalue()
        w_exit = op.getattr(w_manager, const("__exit__")).eval(ctx)
        ctx.settopvalue(w_exit)
        w_enter = op.getattr(w_manager, const('__enter__')).eval(ctx)
        w_result = op.simple_call(w_enter).eval(ctx)
        ctx.blockstack.append(WithBlock(ctx, self.target))
        ctx.pushvalue(w_result)


class PopBlock(Instr):
    def eval(self, ctx):
        block = ctx.blockstack.pop()
        block.cleanupstack(ctx)


class BreakLoop(Instr):
    def eval(self, ctx):
        raise Break


class ContinueLoop(JumpInstr):
    def eval(self, ctx):
        raise Continue(self.target)


class EndFinally(Instr):
    def eval(self, ctx):
        # unlike CPython, there are two statically distinct cases: the
        # END_FINALLY might be closing an 'except' block or a 'finally'
        # block. In the first case, the stack contains three items:
        #   [exception type we are now handling]
        #   [exception value we are now handling]
        #   [Raise]
        # In the case of a finally: block, the stack contains only one
        # item (unlike CPython which can have 1, 2 or 3 items):
        #   [subclass of FlowSignal]
        w_top = ctx.popvalue()
        if w_top == w_None:
            # finally: block with no unroller active
            return
        elif isinstance(w_top, FlowSignal):
            # case of a finally: block
            raise w_top
        else:
            # case of an except: block. We popped the exception type
            ctx.popvalue()        #     Now we pop the exception value
            signal = ctx.popvalue()
            raise signal


class WithCleanup(Instr):
    def eval(self, ctx):
        # Note: RPython context managers receive None in lieu of tracebacks
        # and cannot suppress the exception.
        unroller = ctx.popvalue()
        w_exitfunc = ctx.popvalue()
        ctx.pushvalue(unroller)

        if isinstance(unroller, Raise):
            w_exc = unroller.w_exc
            # The annotator won't allow to merge exception types with None.
            # Replace it with the exception value...
            op.simple_call(w_exitfunc, w_exc.w_value, w_exc.w_value, w_None
                           ).eval(ctx)
        else:
            op.simple_call(w_exitfunc, w_None, w_None, w_None).eval(ctx)


# ____________________________________________________________
# Python 2 print statement

class PrintItem(Instr):
    def eval(self, ctx):
        w_item = ctx.popvalue()
        w_s = op.str(w_item).eval(ctx)
        ctx.appcall(rpython_print_item, w_s)


class PrintNewline(Instr):
    def eval(self, ctx):
        ctx.appcall(rpython_print_newline)
