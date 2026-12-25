"""
The instructions that the flow space interprets.

A decoder translates a host code object into a list of these instructions
(see bytecode.FlowCode). Operands are fully resolved and jump targets are
positions in the instruction list. Each instruction implements eval(ctx),
which runs it on a FlowContext and returns the position of the next
instruction, or None to continue with the following one.
"""
from rpython.flowspace.model import Constant, Variable, const
from rpython.flowspace.operation import op
from rpython.flowspace.specialcase import (
    rpython_print_item, rpython_print_newline)
from rpython.flowspace.bytecode import BytecodeCorruption
from rpython.flowspace.flowcontext import (
    FlowingError, Return, Raise, Break, Continue, FlowSignal,
    LoopBlock, ExceptBlock, IterBlock, FinallyBlock, WithBlock,
    innermost_block)

w_None = const(None)


class Instr(object):
    offset = -1     # offset of the host instruction this was decoded from

    # (number of values popped, number pushed) for instructions that always
    # continue with the next one and only manipulate the top of the stack.
    # None for the others, which override flow_static().
    effect = None

    # set by the analysis of the instruction list: the innermost FrameBlock
    # and the depth of the value stack, or None if the instruction is
    # unreachable
    frameblock = None
    stackdepth = None

    def eval(self, ctx):
        raise NotImplementedError

    def flow_static(self, analysis, pos, frameblock, stack):
        """Call analysis.flow() for each successor of the instruction, with
        the innermost FrameBlock and the abstract stack there. See
        stackanalysis.BlockStackAnalysis."""
        if self.effect is None:
            raise AssertionError("no static flow for %r" % (self,))
        npop, npush = self.effect
        analysis.flow(pos + 1, frameblock,
                      analysis.pop_push(stack, npop, npush))

    def _operands(self):
        return [(k, v) for k, v in sorted(self.__dict__.items())
                if k not in ('offset', 'frameblock', 'stackdepth',
                             '_iterblock')]

    __hash__ = None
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

    def flow_static(self, analysis, pos, frameblock, stack):
        pass


# ____________________________________________________________
# Stack manipulation

class PopTop(Instr):
    effect = (1, 0)

    def eval(self, ctx):
        ctx.popvalue()


class Copy(Instr):
    """Push a copy of the n-th item from the top (n=1 is the top)."""
    def __init__(self, n):
        self.n = n

    def eval(self, ctx):
        ctx.pushvalue(ctx.peekvalue(self.n - 1))

    def flow_static(self, analysis, pos, frameblock, stack):
        analysis.flow(pos + 1, frameblock, stack + (stack[-self.n],))


class Swap(Instr):
    """Swap the top item with the n-th item from the top."""
    def __init__(self, n):
        self.n = n

    def eval(self, ctx):
        w_top = ctx.peekvalue()
        ctx.settopvalue(ctx.peekvalue(self.n - 1))
        ctx.settopvalue(w_top, self.n - 1)

    def flow_static(self, analysis, pos, frameblock, stack):
        new = list(stack)
        new[-self.n], new[-1] = new[-1], new[-self.n]
        analysis.flow(pos + 1, frameblock, tuple(new))


# ____________________________________________________________
# Variables and names

class LoadFast(Instr):
    effect = (0, 1)

    def __init__(self, index):
        self.index = index

    def eval(self, ctx):
        w_value = ctx.locals_w[self.index]
        if w_value is None:
            raise FlowingError("Local variable referenced before assignment")
        ctx.pushvalue(w_value)


class StoreFast(Instr):
    effect = (1, 0)

    def __init__(self, index):
        self.index = index

    def eval(self, ctx):
        w_newvalue = ctx.popvalue()
        assert w_newvalue is not None
        ctx.locals_w = ctx.locals_w[:]
        ctx.locals_w[self.index] = w_newvalue
        if isinstance(w_newvalue, Variable):
            w_newvalue.rename(ctx.code.varnames[self.index])


class DeleteFast(Instr):
    effect = (0, 0)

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

    def flow_static(self, analysis, pos, frameblock, stack):
        kind = analysis.constant_kind(self.value)
        analysis.flow(pos + 1, frameblock, stack + (kind,))


class LoadGlobal(Instr):
    effect = (0, 1)

    def __init__(self, name):
        self.name = name

    def eval(self, ctx):
        ctx.pushvalue(ctx.find_global(ctx.w_globals, self.name))


class LoadDeref(Instr):
    effect = (0, 1)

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
    effect = (1, 1)

    def __init__(self, name):
        self.name = name

    def eval(self, ctx):
        w_obj = ctx.popvalue()
        w_value = op.getattr(w_obj, Constant(self.name)).eval(ctx)
        ctx.pushvalue(w_value)


class StoreAttr(Instr):
    effect = (2, 0)

    def __init__(self, name):
        self.name = name

    def eval(self, ctx):
        w_obj = ctx.popvalue()
        w_newvalue = ctx.popvalue()
        op.setattr(w_obj, Constant(self.name), w_newvalue).eval(ctx)


class ImportName(Instr):
    effect = (2, 1)

    def __init__(self, name):
        self.name = name

    def eval(self, ctx):
        glob = ctx.w_globals.value
        fromlist = ctx.popvalue().value
        level = ctx.popvalue().value
        w_obj = ctx.import_name(self.name, glob, None, fromlist, level)
        ctx.pushvalue(w_obj)


class ImportFrom(Instr):
    effect = (0, 1)

    def __init__(self, name):
        self.name = name

    def eval(self, ctx):
        w_module = ctx.peekvalue()
        ctx.pushvalue(ctx.import_from(w_module, Constant(self.name)))


# ____________________________________________________________
# Operators

class UnaryOp(Instr):
    effect = (1, 1)

    def __init__(self, operation):
        self.operation = operation

    def eval(self, ctx):
        w_1 = ctx.popvalue()
        ctx.pushvalue(self.operation(w_1).eval(ctx))


class UnaryNot(Instr):
    effect = (1, 1)

    def eval(self, ctx):
        w_obj = ctx.popvalue()
        ctx.pushvalue(ctx.not_(w_obj))


class BinaryOp(Instr):
    effect = (2, 1)

    def __init__(self, operation):
        self.operation = operation

    def eval(self, ctx):
        w_2 = ctx.popvalue()
        w_1 = ctx.popvalue()
        ctx.pushvalue(self.operation(w_1, w_2).eval(ctx))


class Compare(Instr):
    """'kind' names one of the FlowContext.cmp_* methods"""
    effect = (2, 1)

    def __init__(self, kind):
        self.kind = kind

    def eval(self, ctx):
        w_2 = ctx.popvalue()
        w_1 = ctx.popvalue()
        ctx.pushvalue(ctx.compare(self.kind, w_1, w_2))


# ____________________________________________________________
# Containers

class BuildTuple(Instr):
    @property
    def effect(self):
        return (self.count, 1)

    def __init__(self, count):
        self.count = count

    def eval(self, ctx):
        items = ctx.popvalues(self.count)
        ctx.pushvalue(op.newtuple(*items).eval(ctx))


class BuildList(Instr):
    @property
    def effect(self):
        return (self.count, 1)

    def __init__(self, count):
        self.count = count

    def eval(self, ctx):
        items = ctx.popvalues(self.count)
        ctx.pushvalue(op.newlist(*items).eval(ctx))


class BuildListFromArg(Instr):
    effect = (1, 2)

    def eval(self, ctx):
        last_val = ctx.popvalue()
        ctx.pushvalue(op.newlist().eval(ctx))
        ctx.pushvalue(last_val)


class BuildMap(Instr):
    effect = (0, 1)

    def eval(self, ctx):
        ctx.pushvalue(op.newdict().eval(ctx))


class BuildSlice(Instr):
    @property
    def effect(self):
        return (2 + self.has_step, 1)

    def __init__(self, has_step):
        self.has_step = has_step

    def eval(self, ctx):
        w_step = ctx.popvalue() if self.has_step else w_None
        w_end = ctx.popvalue()
        w_start = ctx.popvalue()
        ctx.pushvalue(op.newslice(w_start, w_end, w_step).eval(ctx))


class ListAppend(Instr):
    """Append the top item to the list found 'depth' items below it."""
    effect = (1, 0)

    def __init__(self, depth):
        self.depth = depth

    def eval(self, ctx):
        w_value = ctx.popvalue()
        w_list = ctx.peekvalue(self.depth - 1)
        w_append_meth = op.getattr(w_list, const('append')).eval(ctx)
        op.simple_call(w_append_meth, w_value).eval(ctx)


class StoreMap(Instr):
    effect = (2, 0)

    def eval(self, ctx):
        w_key = ctx.popvalue()
        w_value = ctx.popvalue()
        w_dict = ctx.peekvalue()
        op.setitem(w_dict, w_key, w_value).eval(ctx)


class StoreSubscr(Instr):
    effect = (3, 0)

    def eval(self, ctx):
        w_subscr = ctx.popvalue()
        w_obj = ctx.popvalue()
        w_newvalue = ctx.popvalue()
        op.setitem(w_obj, w_subscr, w_newvalue).eval(ctx)


class DeleteSubscr(Instr):
    effect = (2, 0)

    def eval(self, ctx):
        w_subscr = ctx.popvalue()
        w_obj = ctx.popvalue()
        op.delitem(w_obj, w_subscr).eval(ctx)


class _SliceInstr(Instr):
    def __init__(self, has_start, has_stop):
        self.has_start = has_start
        self.has_stop = has_stop

    def pop_bounds(self, ctx):
        w_end = ctx.popvalue() if self.has_stop else w_None
        w_start = ctx.popvalue() if self.has_start else w_None
        return w_start, w_end


class GetSlice(_SliceInstr):
    @property
    def effect(self):
        return (1 + self.has_start + self.has_stop, 1)

    def eval(self, ctx):
        w_start, w_end = self.pop_bounds(ctx)
        w_obj = ctx.popvalue()
        ctx.pushvalue(op.getslice(w_obj, w_start, w_end).eval(ctx))


class StoreSlice(_SliceInstr):
    @property
    def effect(self):
        return (2 + self.has_start + self.has_stop, 0)

    def eval(self, ctx):
        w_start, w_end = self.pop_bounds(ctx)
        w_obj = ctx.popvalue()
        w_newvalue = ctx.popvalue()
        op.setslice(w_obj, w_start, w_end, w_newvalue).eval(ctx)


class DeleteSlice(_SliceInstr):
    @property
    def effect(self):
        return (1 + self.has_start + self.has_stop, 0)

    def eval(self, ctx):
        w_start, w_end = self.pop_bounds(ctx)
        w_obj = ctx.popvalue()
        op.delslice(w_obj, w_start, w_end).eval(ctx)


class UnpackSequence(Instr):
    @property
    def effect(self):
        return (1, self.count)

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
    @property
    def effect(self):
        return (1 + self.nargs + 2 * self.nkeywords + self.has_star +
                self.has_starstar, 1)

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
    @property
    def effect(self):
        return (1 + self.ndefaults, 1)

    def __init__(self, ndefaults):
        self.ndefaults = ndefaults

    def eval(self, ctx):
        w_codeobj = ctx.popvalue()
        defaults = ctx.popvalues(self.ndefaults)
        ctx.pushvalue(ctx.newfunction(w_codeobj, defaults))


# ____________________________________________________________
# Control flow

class Jump(JumpInstr):
    def eval(self, ctx):
        return self.target

    def flow_static(self, analysis, pos, frameblock, stack):
        analysis.flow(self.target, frameblock, stack)


class PopJumpIf(JumpInstr):
    """Pop the top item and jump if its truth value is 'cond'."""
    def __init__(self, cond, target):
        self.cond = cond
        self.target = target

    def eval(self, ctx):
        w_value = ctx.popvalue()
        if ctx.guessbool(op.bool(w_value).eval(ctx)) == self.cond:
            return self.target

    def flow_static(self, analysis, pos, frameblock, stack):
        analysis.flow(self.target, frameblock, stack[:-1])
        analysis.flow(pos + 1, frameblock, stack[:-1])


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

    def flow_static(self, analysis, pos, frameblock, stack):
        analysis.flow(self.target, frameblock, stack)
        analysis.flow(pos + 1, frameblock, stack[:-1])


class GetIter(Instr):
    effect = (1, 1)

    def eval(self, ctx):
        w_iterable = ctx.popvalue()
        ctx.pushvalue(op.iter(w_iterable).eval(ctx))


class ForIter(JumpInstr):
    """Push the next item of the iterator on top of the stack. When it
    is exhausted, pop the iterator and jump to 'target'."""
    def eval(self, ctx):
        w_iterator = ctx.peekvalue()
        ctx.frameblock = self.iterblock
        w_nextitem = op.next(w_iterator).eval(ctx)
        ctx.frameblock = self.iterblock.parent
        ctx.pushvalue(w_nextitem)

    _iterblock = None

    @property
    def iterblock(self):
        """The IterBlock that handles StopIteration, created again if the
        frame block or the stack depth of the instruction changed."""
        block = self._iterblock
        if (block is None or block.parent is not self.frameblock or
                block.stackdepth != self.stackdepth):
            block = IterBlock(self.target, self.stackdepth, self.frameblock)
            self._iterblock = block
        return block

    def flow_static(self, analysis, pos, frameblock, stack):
        analysis.flow(self.target, frameblock, stack[:-1])
        analysis.flow(pos + 1, frameblock, stack + (analysis.VALUE,))


class ReturnValue(Instr):
    def eval(self, ctx):
        raise Return(ctx.popvalue())

    def flow_static(self, analysis, pos, frameblock, stack):
        pass


class YieldValue(Instr):
    effect = (1, 1)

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

    def flow_static(self, analysis, pos, frameblock, stack):
        pass


# ____________________________________________________________
# Python 2 block stack
#
# The frame blocks are computed by stackanalysis.compute_block_stacks(), which
# makes the SETUP_* instructions no-ops (except for the stack manipulation
# of SETUP_WITH).

class SetupInstr(JumpInstr):
    """Enter a block of class 'block_class'."""
    def eval(self, ctx):
        pass

    def flow_static(self, analysis, pos, frameblock, stack):
        block = analysis.frame(self.block_class, self.target, len(stack),
                               frameblock)
        analysis.flow(pos + 1, block, stack)


class SetupLoop(SetupInstr):
    block_class = LoopBlock


class SetupExcept(SetupInstr):
    block_class = ExceptBlock


class SetupFinally(SetupInstr):
    block_class = FinallyBlock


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
        ctx.pushvalue(w_result)

    def flow_static(self, analysis, pos, frameblock, stack):
        stack = stack[:-1] + (analysis.VALUE,)
        block = analysis.frame(WithBlock, self.target, len(stack),
                               frameblock)
        analysis.flow(pos + 1, block, stack + (analysis.VALUE,))


class PopBlock(Instr):
    def eval(self, ctx):
        self.frameblock.cleanupstack(ctx)

    def flow_static(self, analysis, pos, frameblock, stack):
        if frameblock is None:
            raise BytecodeCorruption("POP_BLOCK without a block")
        analysis.flow(pos + 1, frameblock.parent,
                      stack[:frameblock.stackdepth])


class BreakLoop(Instr):
    def eval(self, ctx):
        raise Break

    def flow_static(self, analysis, pos, frameblock, stack):
        loop = innermost_block(frameblock, LoopBlock)
        if loop is None:
            raise BytecodeCorruption("break outside a loop")
        analysis.flow(loop.handlerposition, loop.parent,
                      stack[:loop.stackdepth])


class ContinueLoop(JumpInstr):
    def eval(self, ctx):
        raise Continue(self.target)

    def flow_static(self, analysis, pos, frameblock, stack):
        block = frameblock
        while not isinstance(block, LoopBlock):
            if block is None:
                raise BytecodeCorruption("continue outside a loop")
            stack = stack[:block.stackdepth]
            if isinstance(block, WithBlock):
                # leaving it also pops __exit__
                stack = stack[:-1]
            block = block.parent
        analysis.flow(self.target, block, stack)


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

    def flow_static(self, analysis, pos, frameblock, stack):
        if analysis.may_be_none(stack[-1]):
            analysis.flow(pos + 1, frameblock, stack[:-1])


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

    def flow_static(self, analysis, pos, frameblock, stack):
        analysis.flow(pos + 1, frameblock, stack[:-2] + stack[-1:])


# ____________________________________________________________
# Python 2 print statement

class PrintItem(Instr):
    effect = (1, 0)

    def eval(self, ctx):
        w_item = ctx.popvalue()
        w_s = op.str(w_item).eval(ctx)
        ctx.appcall(rpython_print_item, w_s)


class PrintNewline(Instr):
    effect = (0, 0)

    def eval(self, ctx):
        ctx.appcall(rpython_print_newline)
