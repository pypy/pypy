""" PyFrame class implementation with the interpreter main loop.
"""

import sys
from rpython.rlib import jit, rvmprof, rweakref
from rpython.rlib.debug import make_sure_not_resized, check_nonneg
from rpython.rlib.debug import ll_assert_not_none
from rpython.rlib.jit import hint
from rpython.rlib.objectmodel import instantiate, specialize, we_are_translated
from rpython.rlib.objectmodel import not_rpython, always_inline
from rpython.rlib.rarithmetic import intmask, r_uint, LONG_BIT
from rpython.tool.pairtype import extendabletype

from pypy.interpreter import pycode, pytraceback
from pypy.interpreter.argument import Arguments
from pypy.interpreter.astcompiler import consts
from pypy.interpreter.baseobjspace import W_Root
from pypy.interpreter.error import (
    OperationError, oefmt)
from pypy.interpreter.executioncontext import ExecutionContext
from pypy.interpreter.nestedscope import Cell
from pypy.interpreter.pymonitoring import (
    dispatch_global_event, PY_START, PY_RESUME, PY_THROW,
    FRAME_ENTRY_EVENTS, should_fire_local, should_fire_local_any,
    dispatch_code_event, dispatch_line_event,
    LINE, INSTRUCTION)
from pypy.tool import stdlib_opcode

# Define some opcodes used
# XXX 3.12 migration dropped DUP_TOP, CALL_FUNCTION
for op in '''POP_TOP BEFORE_WITH
BEFORE_ASYNC_WITH YIELD_VALUE
NOP FOR_ITER EXTENDED_ARG END_ASYNC_FOR LOAD_CONST 
JUMP_IF_FALSE_OR_POP JUMP_IF_TRUE_OR_POP POP_JUMP_IF_FALSE POP_JUMP_IF_TRUE
JUMP_IF_NOT_EXC_MATCH JUMP_ABSOLUTE JUMP_FORWARD GET_ITER GET_AITER
POP_JUMP_FORWARD_IF_NONE POP_JUMP_FORWARD_IF_NOT_NONE
RETURN_VALUE RETURN_CONST RERAISE RAISE_VARARGS POP_EXCEPT PUSH_EXC_INFO
'''.split():
    globals()[op] = stdlib_opcode.opmap[op]

class FrameDebugData(object):
    """ A small object that holds debug data for tracing
    """
    w_f_trace                = None
    instr_prev_plus_one      = 0
    f_lineno                 = 0      # current lineno for tracing
    is_being_profiled        = False
    is_in_line_tracing       = False
    f_trace_lines            = True
    f_trace_opcodes          = False
    w_locals                 = None
    hidden_operationerr      = None
    monitor_last_line        = -1     # separate from f_lineno: sys.monitoring's
    monitor_instr_prev_plus_one = 0   # LINE tracking is independent of settrace's

    def __init__(self, pycode, init_lineno=-1):
        self.f_lineno = init_lineno
        self.w_globals = pycode.w_globals

class PyFrame(W_Root):
    """Represents a frame for a regular Python function
    that needs to be interpreted.

    Public fields:
     * 'space' is the object space this frame is running in
     * 'code' is the PyCode object this frame runs
     * 'w_locals' is the locals dictionary to use, if needed, stored on a
       debug object
     * 'w_globals' is the attached globals dictionary
     * 'builtin' is the attached built-in module
     * 'valuestack_w', 'blockstack', control the interpretation

    Cell Vars:
        my local variables that are exposed to my inner functions
    Free Vars:
        variables coming from a parent function in which i'm nested
    'closure' is a list of Cell instances: the received free vars.
    """

    __metaclass__ = extendabletype

    frame_finished_execution = False
    f_generator_wref         = rweakref.dead_ref  # for generators/coroutines
    f_generator_nowref       = None               # (only one of the two attrs)
    w_yielding_from = None
    last_instr               = -1
    f_backref                = jit.vref_None

    escaped                  = False  # see mark_as_escaped()
    debugdata                = None

    pycode = None # code object executed by that frame
    locals_cells_stack_w = None # the list of all locals, cells and the valuestack
    valuestackdepth = 0 # number of items on valuestack

    # other fields:

    # builtin - builtin cache, only if honor__builtins__ is True
    # defaults to False

    # there is also self.space which is removed by the annotator

    # additionally JIT uses vable_token field that is representing
    # frame current virtualizable state as seen by the JIT

    def __init__(self, space, code, w_globals, outer_func):
        self = hint(self, access_directly=True, fresh_virtualizable=True)
        assert isinstance(code, pycode.PyCode)
        self.space = space
        self.pycode = code
        if code.frame_stores_global(w_globals):
            self.getorcreatedebug().w_globals = w_globals
        stackstart = self._stack_start()
        size = stackstart + code.co_stacksize
        # the layout of this list is as follows:
        # | local vars | cells | stack |
        self.locals_cells_stack_w = [None] * size
        self.valuestackdepth = stackstart
        make_sure_not_resized(self.locals_cells_stack_w)
        check_nonneg(self.valuestackdepth)
        #
        if space.config.objspace.honor__builtins__:
            self.builtin = space.builtin.pick_builtin(w_globals)
        # regular functions always have CO_OPTIMIZED and CO_NEWLOCALS.
        # class bodies only have CO_NEWLOCALS.
        self.initialize_frame_scopes(outer_func, code)
    __init__._always_inline_ = True

    def getdebug(self):
        return self.debugdata

    def getorcreatedebug(self, init_lineno=-1):
        if self.debugdata is None:
            self.debugdata = FrameDebugData(self.pycode, init_lineno)
        return self.debugdata

    def get_w_globals(self):
        debugdata = self.getdebug()
        if debugdata is not None:
            return debugdata.w_globals
        return jit.promote(self.pycode).w_globals

    def get_w_f_trace(self):
        d = self.getdebug()
        if d is None:
            return None
        return d.w_f_trace

    def get_is_being_profiled(self):
        d = self.getdebug()
        if d is None:
            return False
        return d.is_being_profiled

    def get_w_locals(self):
        d = self.getdebug()
        if d is None:
            return None
        return d.w_locals

    def get_f_trace_lines(self):
        d = self.getdebug()
        if d is None:
            return True
        return d.f_trace_lines

    def get_f_trace_opcodes(self):
        d = self.getdebug()
        if d is None:
            return False
        return d.f_trace_opcodes

    @not_rpython
    def __repr__(self):
        # useful in tracebacks
        return "<%s.%s executing %s at line %s" % (
            self.__class__.__module__, self.__class__.__name__,
            self.pycode, self.get_last_lineno())

    def _getcell(self, varindex):
        cell = self.locals_cells_stack_w[varindex + self.pycode.co_nlocals]
        assert isinstance(cell, Cell)
        return cell

    def mark_as_escaped(self):
        """
        Must be called on frames that are exposed to applevel, e.g. by
        sys._getframe().  This ensures that the virtualref holding the frame
        is properly forced by ec.leave(), and thus the frame will be still
        accessible even after the corresponding C stack died.
        """
        self.escaped = True

    def _restore_exc_info(self, w_prev):
        """Restore sys.exc_info from w_prev (the value saved by PUSH_EXC_INFO)."""
        space = self.space
        if not self.hide():
            space.getexecutioncontext().set_sys_exc_info3(w_prev)
        else:
            if space.is_none(w_prev):
                self.getorcreatedebug().hidden_operationerr = None
            else:
                from pypy.module.exceptions.interp_exceptions import W_BaseException
                w_val = space.interp_w(W_BaseException, w_prev)
                operr = OperationError(space.type(w_prev), w_prev, w_val.w_traceback)
                self.getorcreatedebug().hidden_operationerr = operr

    def get_builtin(self):
        if self.space.config.objspace.honor__builtins__:
            return self.builtin
        else:
            return self.space.builtin

    @always_inline
    def initialize_frame_scopes(self, outer_func, code):
        # inlined fast path: no locals dict and no cells
        if (code.co_flags & pycode.CO_OPTIMIZED and not code.co_cellvars
                and not code.co_freevars):
            return
        self._initialize_frame_scopes(outer_func, code)

    @jit.unroll_safe
    def _initialize_frame_scopes(self, outer_func, code):
        # regular functions always have CO_OPTIMIZED and CO_NEWLOCALS.
        # class bodies only have CO_NEWLOCALS.
        # CO_NEWLOCALS: make a locals dict unless optimized is also set
        # CO_OPTIMIZED: no locals dict needed at all
        flags = code.co_flags
        if not (flags & pycode.CO_OPTIMIZED):
            if flags & pycode.CO_NEWLOCALS:
                self.getorcreatedebug().w_locals = self.space.newdict(module=True)
            else:
                w_globals = self.get_w_globals()
                assert w_globals is not None
                self.getorcreatedebug().w_locals = w_globals

        ncellvars = len(code.co_cellvars)
        nfreevars = len(code.co_freevars)
        if not nfreevars:
            if not ncellvars:
                return            # no cells needed - fast path
        elif outer_func is None:
            space = self.space
            raise oefmt(space.w_TypeError,
                        "directly executed code object may not contain free "
                        "variables")
        if outer_func and outer_func.closure:
            closure_size = len(outer_func.closure)
        else:
            closure_size = 0
        if closure_size != nfreevars:
            raise oefmt(self.space.w_ValueError,
                        "code object received a closure with an unexpected "
                        "number of free variables")
        index = code.co_nlocals
        for i in range(ncellvars):
            self.locals_cells_stack_w[index] = Cell(
                    None, self.pycode.cell_families[i])
            index += 1
        for i in range(nfreevars):
            self.locals_cells_stack_w[index] = outer_func.closure[i]
            index += 1

    def _is_generator_or_coroutine(self):
        return (self.getcode().co_flags & (pycode.CO_COROUTINE |
                                           pycode.CO_GENERATOR |
                                           pycode.CO_ASYNC_GENERATOR)) != 0

    def run(self, name=None, qualname=None):
        """Start this frame's execution."""
        if self._is_generator_or_coroutine():
            return self.initialize_as_generator(name, qualname)
        else:
            return self.execute_frame(None)
    run._always_inline_ = True

    def initialize_as_generator(self, name, qualname):
        space = self.space
        flags = self.getcode().co_flags
        if flags & pycode.CO_COROUTINE:
            from pypy.interpreter.generator import Coroutine
            gen = Coroutine(self, name, qualname)
            ec = space.getexecutioncontext()
            gen.capture_origin(ec)
        elif flags & pycode.CO_ASYNC_GENERATOR:
            from pypy.interpreter.generator import AsyncGenerator
            gen = AsyncGenerator(self, name, qualname)
        elif flags & pycode.CO_GENERATOR:
            from pypy.interpreter.generator import GeneratorIterator
            gen = GeneratorIterator(self, name, qualname)
        else:
            raise AssertionError("bad co_flags")

        if space.config.translation.rweakref:
            self.f_generator_wref = rweakref.ref(gen)
        else:
            self.f_generator_nowref = gen
        w_gen = gen
        return w_gen

    def resume_execute_frame(self, w_arg_or_err):
        # Called from execute_frame() just before resuming the bytecode
        # interpretation.
        from pypy.interpreter.pyopcode import SApplicationException
        space = self.space
        w_yf = self.w_yielding_from
        if w_yf is not None:
            self.w_yielding_from = None
            from pypy.interpreter.pyopcode import EXIT_YIELD
            try:
                if self.next_yield_from(w_yf, w_arg_or_err):
                    return EXIT_YIELD
            except OperationError as operr:
                operr.record_context(space, space.getexecutioncontext())
                return self.handle_generator_error(operr)
            # the iterable is exhausted
            last_instr = jit.promote(self.last_instr)
            assert last_instr & 1 == 0
            assert last_instr >= 0
            return r_uint(last_instr + 2)

        if isinstance(w_arg_or_err, SApplicationException):
            operr = w_arg_or_err.operr
            operr.record_context(space, space.getexecutioncontext())
            return self.handle_generator_error(operr)

        last_instr = jit.promote(self.last_instr)
        if last_instr != -1:
            assert last_instr & 1 == 0
            self.pushvalue(w_arg_or_err)
            return r_uint(last_instr + 2)
        else:
            return r_uint(0)

    def _monitor_frame_entry(self, w_arg_or_err):
        from pypy.interpreter.pyopcode import SApplicationException
        w_code = self.pycode
        if w_arg_or_err is None:
            dispatch_code_event(self.space, PY_START, w_code, 0)
        elif isinstance(w_arg_or_err, SApplicationException):
            w_exc = w_arg_or_err.operr.normalize_exception(self.space)
            dispatch_global_event(
                self.space, PY_THROW, w_code, intmask(self.last_instr) + 2,
                w_exc)
        elif self.last_instr == -1:
            dispatch_code_event(self.space, PY_START, w_code, 0)
        else:
            dispatch_code_event(self.space, PY_RESUME, w_code,
                                intmask(self.last_instr) + 2)

    def _monitor_line_and_instruction(self, pycode):
        # Only called once should_fire_local_any(LINE|INSTRUCTION) already
        # said something's watching this code; deliberately independent
        # of settrace's own d.f_lineno/instr_prev_plus_one (see
        # sys.monitoring.md section 5: keep the two mechanisms separate).
        space = self.space
        last_instr = intmask(self.last_instr)
        if should_fire_local(space, pycode, LINE):
            lineno = pycode._get_lineno_for_pc_tracing(last_instr)
            if lineno != -1:
                d = self.getorcreatedebug()
                if (lineno != d.monitor_last_line or
                        last_instr < d.monitor_instr_prev_plus_one):
                    dispatch_line_event(space, pycode, last_instr, lineno)
                d.monitor_last_line = lineno
                d.monitor_instr_prev_plus_one = last_instr + 1
        if should_fire_local(space, pycode, INSTRUCTION):
            dispatch_code_event(space, INSTRUCTION, pycode, last_instr)

    def execute_frame(self, w_arg_or_err=None):
        """Execute this frame.  Main entry point to the interpreter.
        'w_arg_or_err' is non-None iff we are starting or resuming
        a generator or coroutine frame; in that case, w_arg_or_err
        is the input argument -or- an SApplicationException instance.
        """
        from pypy.interpreter import pyopcode as pyopcode
        # the following 'assert' is an annotation hint: it hides from
        # the annotator all methods that are defined in PyFrame but
        # overridden in the {,Host}FrameClass subclasses of PyFrame.
        assert (isinstance(self, self.space.FrameClass) or
                not self.space.config.translating)
        executioncontext = self.space.getexecutioncontext()
        executioncontext.enter(self)
        got_exception = True
        w_exitvalue = self.space.w_None
        try:
            if executioncontext.wants_call_trace():
                executioncontext.call_trace(self)
            if should_fire_local_any(self.space, self.getcode(), FRAME_ENTRY_EVENTS):
                self._monitor_frame_entry(w_arg_or_err)
            #
            # Execution starts just after the last_instr.  Initially,
            # last_instr is -1.  After a generator suspends it points to
            # the YIELD_VALUE/YIELD_FROM instruction.
            try:
                if w_arg_or_err is None:
                    assert self.last_instr == -1
                    next_instr = r_uint(0)
                else:
                    next_instr = self.resume_execute_frame(w_arg_or_err)
                if next_instr == pyopcode.EXIT_YIELD:
                    w_exitvalue = self.popvalue()
                else:
                    w_exitvalue = self.dispatch(self.pycode, next_instr,
                                                executioncontext)
            except OperationError:
                raise
            except Exception as e:      # general fall-back
                raise self._convert_unexpected_exception(e)
            finally:
                if executioncontext.wants_return_trace():
                    executioncontext.return_trace(self, w_exitvalue)
            got_exception = False
        finally:
            executioncontext.leave(self, w_exitvalue, got_exception)
        return w_exitvalue
    execute_frame.insert_stack_check_here = True

    # stack manipulation helpers
    def pushvalue(self, w_object):
        depth = self.valuestackdepth
        self.locals_cells_stack_w[depth] = ll_assert_not_none(w_object)
        self.valuestackdepth = depth + 1

    def pushvalue_none(self):
        depth = self.valuestackdepth
        # the entry is already None, and remains None
        assert self.locals_cells_stack_w[depth] is None
        self.valuestackdepth = depth + 1

    def pushvalue_maybe_none(self, w_object):
        depth = self.valuestackdepth
        self.locals_cells_stack_w[depth] = w_object
        self.valuestackdepth = depth + 1

    def assert_stack_index(self, index):
        if we_are_translated():
            return
        if not self._check_stack_index(index):
            #import pdb; pdb.set_trace()
            assert 0

    def _stack_start(self):
        code = self.pycode
        return code.co_nlocals + len(code.co_cellvars) + len(code.co_freevars)

    def _check_stack_index(self, index):
        return index >= self._stack_start()

    def popvalue(self):
        return ll_assert_not_none(self.popvalue_maybe_none())

    def popvalue_maybe_none(self):
        depth = self.valuestackdepth - 1
        self.assert_stack_index(depth)
        assert depth >= 0
        w_object = self.locals_cells_stack_w[depth]
        self.locals_cells_stack_w[depth] = None
        self.valuestackdepth = depth
        return w_object


    # we need two popvalues that return different data types:
    # one in case we want list another in case of tuple
    def _new_popvalues():
        @jit.unroll_safe
        def popvalues(self, n):
            values_w = [None] * n
            while True:
                n -= 1
                if n < 0:
                    break
                values_w[n] = self.popvalue()
            return values_w
        return popvalues
    popvalues = _new_popvalues()
    popvalues_mutable = _new_popvalues()
    del _new_popvalues

    @jit.unroll_safe
    def peekvalues(self, n):
        values_w = [None] * n
        base = self.valuestackdepth - n
        self.assert_stack_index(base)
        assert base >= 0
        while True:
            n -= 1
            if n < 0:
                break
            values_w[n] = self.locals_cells_stack_w[base+n]
        return values_w

    @jit.unroll_safe
    def dropvalues(self, n):
        n = hint(n, promote=True)
        finaldepth = self.valuestackdepth - n
        self.assert_stack_index(finaldepth)
        assert finaldepth >= 0
        while True:
            n -= 1
            if n < 0:
                break
            self.locals_cells_stack_w[finaldepth+n] = None
        self.valuestackdepth = finaldepth

    @jit.unroll_safe
    def pushrevvalues(self, n, values_w): # n should be len(values_w)
        make_sure_not_resized(values_w)
        while True:
            n -= 1
            if n < 0:
                break
            self.pushvalue(values_w[n])

    @jit.unroll_safe
    def dupvalues(self, n):
        delta = n-1
        while True:
            n -= 1
            if n < 0:
                break
            w_value = self.peekvalue(delta)
            self.pushvalue(w_value)

    def peekvalue(self, index_from_top=0):
        # NOTE: top of the stack is peekvalue(0).
        # Contrast this with CPython where it's PEEK(-1).
        return ll_assert_not_none(self.peekvalue_maybe_none(index_from_top))

    def peekvalue_maybe_none(self, index_from_top=0):
        index_from_top = hint(index_from_top, promote=True)
        index = self.valuestackdepth + ~index_from_top
        self.assert_stack_index(index)
        assert index >= 0
        return self.locals_cells_stack_w[index]

    def settopvalue(self, w_object, index_from_top=0):
        index_from_top = hint(index_from_top, promote=True)
        index = self.valuestackdepth + ~index_from_top
        self.assert_stack_index(index)
        assert index >= 0
        self.locals_cells_stack_w[index] = ll_assert_not_none(w_object)

    def settopvalue_maybe_none(self, w_object, index_from_top=0):
        index_from_top = hint(index_from_top, promote=True)
        index = self.valuestackdepth + ~index_from_top
        self.assert_stack_index(index)
        assert index >= 0
        self.locals_cells_stack_w[index] = w_object

    @jit.unroll_safe
    def dropvaluesuntil(self, finaldepth):
        depth = self.valuestackdepth - 1
        finaldepth = hint(finaldepth, promote=True)
        assert finaldepth >= 0
        while depth >= finaldepth:
            self.locals_cells_stack_w[depth] = None
            depth -= 1
        self.valuestackdepth = finaldepth

    def make_arguments(self, nargs, methodcall=False, w_function=None):
        return Arguments(
                self.space, self.peekvalues(nargs), methodcall=methodcall, w_function=w_function)

    def argument_factory(self, arguments, keyword_names_w, keywords_w, w_star, w_starstar, methodcall=False, w_function=None):
        return Arguments(
                self.space, arguments, keyword_names_w, keywords_w, w_star,
                w_starstar, methodcall=methodcall, w_function=w_function)

    def hide(self):
        return self.pycode.hidden_applevel

    def getcode(self):
        return hint(self.pycode, promote=True)

    @jit.look_inside_iff(lambda self, scope_w: jit.isvirtual(scope_w))
    def setfastscope(self, scope_w):
        """Initialize the fast locals from a list of values,
        where the order is according to self.pycode.signature()."""
        scope_len = len(scope_w)
        if scope_len > self.pycode.co_nlocals:
            raise ValueError("new fastscope is longer than the allocated area")
        # don't assign directly to 'locals_cells_stack_w[:scope_len]' to be
        # virtualizable-friendly
        for i in range(scope_len):
            self.locals_cells_stack_w[i] = scope_w[i]
        self.init_cells()

    def getdictscope(self):
        """
        Get the locals as a dictionary
        """
        self.fast2locals()
        w_locals = self.debugdata.w_locals
        if not (self.getcode().co_flags & consts.CO_OPTIMIZED):
            w_merged = self._merge_fast_hidden(w_locals)
            if w_merged is not None:
                return w_merged
        return w_locals

    @jit.unroll_safe
    def _merge_fast_hidden(self, w_locals):
        # A non-optimized (module) frame with a bound fast local is executing
        # a PEP 709 inlined comprehension: locals()/f_locals must show the
        # comprehension's variables, in a snapshot copy so that writes (e.g.
        # by exec) do not touch the real namespace and nothing lingers after
        # the comprehension.
        code = self.getcode()
        space = self.space
        w_merged = None
        varnames = code.getvarnames()
        for i in range(min(len(varnames), code.co_nlocals)):
            w_value = self.locals_cells_stack_w[i]
            if w_value is not None:
                if w_merged is None:
                    w_merged = space.call_method(w_locals, 'copy')
                space.setitem_str(w_merged, varnames[i], w_value)
        for i in range(len(code.co_cellvars)):
            if not self._skip_cell_sync(i):
                continue
            cell = self._getcell(i)
            if not cell.empty():
                if w_merged is None:
                    w_merged = space.call_method(w_locals, 'copy')
                space.setitem_str(w_merged, code.co_cellvars[i], cell.get())
        return w_merged

    def _skip_cell_sync(self, i):
        # 'i' indexes co_cellvars + co_freevars.  PEP 709: the cells of
        # comprehensions inlined in a class or module body are hidden from
        # the namespace dict; a free variable is hidden while an inlined
        # comprehension binds the same name.
        code = self.pycode
        if not code.co_flags & consts.CO_OPTIMIZED:
            return not code.co_cellvars[i].startswith('__class')
        shadow = code._freevar_shadow
        ncellvars = len(code.co_cellvars)
        if shadow is not None and i >= ncellvars:
            index = shadow[i - ncellvars]
            if index >= 0:
                w_value = self.locals_cells_stack_w[index]
                if index >= code.co_nlocals:
                    assert isinstance(w_value, Cell)
                    return not w_value.empty()
                return w_value is not None
        return False

    def setdictscope(self, w_locals, skip_free_vars=False):
        """
        Initialize the locals from a dictionary.
        """
        self.getorcreatedebug().w_locals = w_locals
        self.locals2fast(skip_free_vars=skip_free_vars)

    @jit.unroll_safe
    def fast2locals(self):
        # Copy values from the fastlocals to self.w_locals
        d = self.getorcreatedebug()
        w_locals = d.w_locals
        write = False
        if w_locals is None:
            w_locals = self.space.newdict(instance=True)
            write = True
        if self.getcode().co_flags & consts.CO_OPTIMIZED:
            varnames = self.getcode().getvarnames()
            for i in range(min(len(varnames), self.getcode().co_nlocals)):
                name = varnames[i]
                w_value = self.locals_cells_stack_w[i]
                if w_value is not None:
                    self.space.setitem_str(w_locals, name, w_value)
                else:
                    w_name = self.space.newtext(name)
                    try:
                        self.space.delitem(w_locals, w_name)
                    except OperationError as e:
                        if not e.match(self.space, self.space.w_KeyError):
                            raise
        # else: the only fast locals in a non-optimized (module) code object
        # are PEP 709 inlined-comprehension names; they are hidden from the
        # locals dict (CPython's CO_FAST_HIDDEN) and must not be synced

        # cellvars are values exported to inner scopes
        # freevars are values coming from outer scopes
        # (see locals2fast for why CO_OPTIMIZED)
        freevarnames = self.pycode.co_cellvars
        if self.pycode.co_flags & consts.CO_OPTIMIZED:
            freevarnames = freevarnames + self.pycode.co_freevars
        for i in range(len(freevarnames)):
            if self._skip_cell_sync(i):
                continue
            name = freevarnames[i]
            cell = self._getcell(i)
            try:
                w_value = cell.get()
            except ValueError:
                w_name = self.space.newtext(name)
                try:
                    self.space.delitem(w_locals, w_name)
                except OperationError as e:
                    if not e.match(self.space, self.space.w_KeyError):
                        raise
            else:
                self.space.setitem_str(w_locals, name, w_value)
        if write:
            d.w_locals = w_locals


    @jit.unroll_safe
    def locals2fast(self, skip_free_vars=False):
        # Copy values from self.w_locals to the fastlocals
        w_locals = self.getorcreatedebug().w_locals
        assert w_locals is not None
        if self.getcode().co_flags & consts.CO_OPTIMIZED:
            varnames = self.getcode().getvarnames()
            numlocals = self.getcode().co_nlocals

            new_fastlocals_w = [None] * numlocals

            for i in range(min(len(varnames), numlocals)):
                name = varnames[i]
                w_value = self.space.finditem_str(w_locals, name)
                if w_value is not None:
                    new_fastlocals_w[i] = w_value

            self.setfastscope(new_fastlocals_w)
        # else: PEP 709 fast-hidden comprehension locals; never seeded from
        # nor synced to the locals dict, and must not be wiped here

        freevarnames = self.pycode.co_cellvars
        if self.pycode.co_flags & consts.CO_OPTIMIZED and not skip_free_vars:
            freevarnames = freevarnames + self.pycode.co_freevars
            # If the namespace is unoptimized, then one of the
            # following cases applies:
            # 1. It does not contain free variables, because it
            #    uses import * or is a top-level namespace.
            # 2. It is a class namespace.
            # We don't want to accidentally copy free variables
            # into the locals dict used by the class.
        for i in range(len(freevarnames)):
            if self._skip_cell_sync(i):
                continue
            name = freevarnames[i]
            cell = self._getcell(i)
            w_value = self.space.finditem_str(w_locals, name)
            if w_value is not None:
                cell.set(w_value)
            else:
                cell.set(None)

    @jit.unroll_safe
    def init_cells(self):
        """
        Initialize cellvars from self.locals_cells_stack_w.
        """
        args_to_copy = self.pycode._args_as_cellvars
        index = self.pycode.co_nlocals
        for i in range(len(args_to_copy)):
            argnum = args_to_copy[i]
            if argnum >= 0:
                cell = self.locals_cells_stack_w[index]
                assert isinstance(cell, Cell)
                cell.set(self.locals_cells_stack_w[argnum])
            index += 1

    def getclosure(self):
        return None

    def fget_code(self, space):
        return self.getcode()

    def fget_getdictscope(self, space):
        return self.getdictscope()

    def fget_w_globals(self, space):
        # bit silly, but GetSetProperty passes a space
        return self.get_w_globals()


    ### line numbers ###

    def fget_f_lineno(self, space):
        "Returns the line number of the instruction currently being executed."
        lineno = self.get_last_lineno()
        if self.get_w_f_trace() is None:
            if lineno == -1:
                return space.w_None
            return space.newint(lineno)
        else:
            if lineno == -1:
                lineno = self.pycode.co_firstlineno
            return space.newint(lineno)

    def fset_f_lineno(self, space, w_new_lineno):
        "Change the line number of the instruction currently being executed."
        try:
            new_lineno = space.int_w(w_new_lineno)
        except OperationError:
            raise oefmt(space.w_ValueError, "lineno must be an integer")

        # You can only do this from within a trace function, not via
        # _getframe or similar hackery.
        if space.int_w(self.fget_f_lasti(space)) == -1:
            raise oefmt(space.w_ValueError,
                        "can't jump from the 'call' trace event of a new frame")
        if self.get_w_f_trace() is None:
            raise oefmt(space.w_ValueError,
                        "f_lineno can only be set by a trace function")

        # Allow jumps from a 'line' event, or from a 'return' event when the
        # frame is suspended at a yield (FRAME_SUSPENDED in CPython terms).
        d = self.getorcreatedebug()
        if not d.is_in_line_tracing:
            code = self.pycode.co_code
            if ord(code[self.last_instr]) != YIELD_VALUE:
                raise oefmt(space.w_ValueError,
                            "can only jump from a 'line' trace event")

        line = self.pycode.co_firstlineno
        if new_lineno < line:
            raise oefmt(space.w_ValueError,
                        "line %d comes before the current code block", new_lineno)

        lines = self.pycode._marklines()
        x = first_line_not_before(lines, new_lineno)

        # If we didn't reach the requested line, return an error.
        if x == -1:
            raise oefmt(space.w_ValueError,
                        "line %d comes after the current code block", new_lineno)
        new_lineno = x

        stacks = mark_stacks(self.pycode)
        instr_idx = self.last_instr // 2
        start_stack = stacks[instr_idx]
        best_stack = stacks.UNINITIALIZED

        error = "cannot find bytecode for specified line"
        best_addr = -1
        for i in range(len(lines)):
            if lines[i] == new_lineno:
                target_stack = stacks[i]
                if stacks.compatible(start_stack, target_stack):
                    error = None
                    if target_stack > best_stack:
                        best_stack = target_stack
                        best_addr = i * 2
                elif error is not None:
                    if start_stack == stacks.OVERFLOWED:
                        error = "stack too deep to analyze"
                    elif start_stack == stacks.UNINITIALIZED:
                        error = "can't jump from unreachable code"
                    elif target_stack > 0:
                        error = stacks.explain_incompatible(target_stack)
                    else:
                        error = "code may be unreachable"
        if error is not None:
            raise OperationError(space.w_ValueError, space.newtext(error))

        # If suspended at a yield, YIELD_VALUE has already popped the value
        # from the runtime stack. Account for this before unwinding.
        # (CPython: "Account for value popped by yield", frameobject.c)
        _co_code = self.pycode.co_code
        if ord(_co_code[self.last_instr]) == YIELD_VALUE:
            start_stack = start_stack >> stacks.BITS

        while start_stack > best_stack:
            kind = start_stack & stacks.MASK
            if kind == stacks.EXCEPT:
                # pop prev_exc from value stack and restore sys.exc_info
                w_prev = self.popvalue()
                self._restore_exc_info(w_prev)
            elif kind == stacks.WITH:
                # pop __exit__ from value stack; no FinallyBlock to pop (Phase 6)
                self.popvalue()
            else:
                # Iterator, Object: just discard
                self.popvalue()
            start_stack = start_stack >> stacks.BITS

        # If the jump skipped over the assignment of some locals, warn and
        # then bind them to None (CPython: frame_setlineno, frameobject.c).
        # Do this in two passes so that, if warnings are errors, we bail out
        # before writing any Nones.
        nlocalsplus = self._stack_start()
        unbound = 0
        for i in range(nlocalsplus):
            w_val = self.locals_cells_stack_w[i]
            if w_val is None or (isinstance(w_val, Cell) and w_val.w_value is None):
                unbound += 1
        if unbound:
            if unbound == 1:
                msg = "assigning None to 1 unbound local"
            else:
                msg = "assigning None to %d unbound locals" % unbound
            space.warn(space.newtext(msg), space.w_RuntimeWarning)
            for i in range(nlocalsplus):
                w_val = self.locals_cells_stack_w[i]
                if w_val is None:
                    self.locals_cells_stack_w[i] = space.w_None
                elif isinstance(w_val, Cell) and w_val.w_value is None:
                    w_val.w_value = space.w_None

        d.f_lineno = new_lineno
        assert best_addr & 1 == 0
        self.last_instr = best_addr

    def get_last_lineno(self):
        "Returns the line number of the instruction currently being executed."
        return pytraceback.offset2lineno(self.pycode, self.last_instr)

    def fget_f_builtins(self, space):
        return self.get_builtin().getdict(space)

    def get_f_back(self):
        return ExecutionContext.getnextframe_nohidden(self)

    def fget_f_back(self, space):
        return self.get_f_back()

    def fget_f_lasti(self, space):
        return self.space.newint(self.last_instr)

    def fget_f_trace(self, space):
        return self.get_w_f_trace()

    def fset_f_trace(self, space, w_trace):
        if space.is_w(w_trace, space.w_None):
            self.getorcreatedebug().w_f_trace = None
        else:
            d = self.getorcreatedebug()
            d.w_f_trace = w_trace
            d.f_lineno = self.get_last_lineno()

    def fdel_f_trace(self, space):
        self.getorcreatedebug().w_f_trace = None

    def fget_f_trace_lines(self, space):
        return space.newbool(self.get_f_trace_lines())

    def fset_f_trace_lines(self, space, w_trace):
        self.getorcreatedebug().f_trace_lines = space.is_true(w_trace)

    def fget_f_trace_opcodes(self, space):
        return space.newbool(self.get_f_trace_opcodes())

    def fset_f_trace_opcodes(self, space, w_trace):
        self.getorcreatedebug().f_trace_opcodes = space.is_true(w_trace)

    def get_generator(self):
        if self.space.config.translation.rweakref:
            return self.f_generator_wref()
        else:
            return self.f_generator_nowref

    def descr_clear(self, space):
        """F.clear(): clear most references held by the frame"""
        # Clears a random subset of the attributes: the local variables
        # and the w_locals.  Note that CPython doesn't clear f_locals
        # (which can create leaks) but it's hard to notice because
        # the next Python-level read of 'frame.f_locals' will clear it.
        if not self.frame_finished_execution:
            if not self._is_generator_or_coroutine():
                raise oefmt(space.w_RuntimeError,
                            "cannot clear an executing frame")
            gen = self.get_generator()
            if gen is not None:
                if gen.running:
                    raise oefmt(space.w_RuntimeError,
                                "cannot clear an executing frame")
                gen._finalize_()
                if gen.frame is self:
                    entry = self.getcode().lookup_exceptiontable(
                        self.last_instr)
                    if entry[1] >= 0:
                        # an async generator handed over to its finalizer
                        # hook, which will run it again: keep the frame intact
                        return
                    # not started, or not suspended in a try or with block:
                    # like CPython's gen_close(), finish it without running it
                    gen.frame_is_finished()

        debug = self.getdebug()
        if debug is not None:
            debug.w_f_trace = None
            if debug.w_locals is not None:
                debug.w_locals = space.newdict()

        # clear the locals, including the cell/free vars, and the stack
        for i in range(len(self.locals_cells_stack_w)):
            w_oldvalue = self.locals_cells_stack_w[i]
            if isinstance(w_oldvalue, Cell):
                # we can't mutate w_oldvalue here, because that could still be
                # shared by an inner/outer function
                w_newvalue = Cell(
                    None, w_oldvalue.family)
            else:
                w_newvalue = None
            self.locals_cells_stack_w[i] = w_newvalue
        self.valuestackdepth = 0

    def _convert_unexpected_exception(self, e):
        from pypy.interpreter import error

        operr = error.get_converted_unexpected_exception(self.space, e)
        pytraceback.record_application_traceback(
            self.space, operr, self, self.last_instr)
        raise operr

    def descr_repr(self, space):
        code = self.pycode
        moreinfo = ", file '%s', line %s, code %s" % (
            code.co_filename, self.get_last_lineno(), code.co_name)
        return self.getrepr(space, "frame", moreinfo)

# ____________________________________________________________
# Abstract value-stack state tracking for fset_f_lineno.
# Stack values are packed integers: BITS bits per slot, TOS in the lowest bits.

class MarkStacks(object):
    """Abstract value-stack state computed by mark_stacks.

    Returned by mark_stacks(); supports index access (stacks[i]) and len().
    Stack values are packed ints: BITS bits per slot, TOS in lowest bits.
    """
    BITS = 3
    MASK = (1 << BITS) - 1
    # 20 slots on 64-bit, 10 on 32-bit: result must fit in a signed platform int
    _WILL_OVERFLOW = 1 << min(LONG_BIT - 2, 20 * BITS)

    UNINITIALIZED = -2
    OVERFLOWED    = -1
    EMPTY         = 0
    ITERATOR      = 1   # iterator pushed by GET_ITER/GET_AITER
    EXCEPT        = 2   # prev_exc pushed by PUSH_EXC_INFO
    OBJECT        = 3   # ordinary value
    WITH          = 4   # __exit__ callable pushed by BEFORE_WITH (PyPy-specific)
    LASTI         = 5   # raise-site offset pushed on lasti=True handler dispatch

    def __init__(self, n):
        self._stacks = [self.UNINITIALIZED] * (n + 1)
        self._stacks[0] = self.EMPTY

    def push(self, stack, kind):
        if stack < 0 or stack >= self._WILL_OVERFLOW:
            return self.OVERFLOWED
        return (stack << self.BITS) | kind

    def pop_to_level(self, stack, level):
        while True:
            depth = 0
            tmp = stack
            while tmp:
                depth += 1
                tmp >>= self.BITS
            if depth <= level:
                break
            stack >>= self.BITS
        return stack

    def set(self, idx, s, changed=False):
        if self._stacks[idx] == self.UNINITIALIZED:
            self._stacks[idx] = s
            return True
        return changed

    def __getitem__(self, idx):
        return self._stacks[idx]

    def __len__(self):
        return len(self._stacks)

    def compatible(self, from_stack, to_stack):
        if from_stack < 0 or to_stack < 0:
            return False
        from_depth = 0
        tmp = from_stack
        while tmp:
            from_depth += 1
            tmp >>= self.BITS
        to_depth = 0
        tmp = to_stack
        while tmp:
            to_depth += 1
            tmp >>= self.BITS
        if from_depth < to_depth:
            return False
        # Strip extra items from from_stack to match to_stack depth.
        fs = from_stack >> (self.BITS * (from_depth - to_depth))
        ts = to_stack
        while ts:
            fk = fs & self.MASK
            tk = ts & self.MASK
            if not self._compatible_kind(fk, tk):
                return False
            fs >>= self.BITS
            ts >>= self.BITS
        return True

    def _compatible_kind(self, from_kind, to_kind):
        if to_kind == self.OBJECT:
            return from_kind != 0
        return from_kind == to_kind

    def explain_incompatible(self, to_stack):
        if to_stack == self.OVERFLOWED:
            return "stack too deep to analyze"
        if to_stack == self.UNINITIALIZED or to_stack == self.EMPTY:
            return "code may be unreachable"
        ts = to_stack
        kind = self.EMPTY
        while ts:
            kind = ts & self.MASK
            ts >>= self.BITS
        if kind == self.EXCEPT:
            return "can't jump into an 'except' block as there's no exception"
        elif kind == self.ITERATOR:
            return "can't jump into the body of a for loop"
        elif kind == self.WITH:
            return "can't jump into the body of a with statement"
        else:
            return "can't jump to target"


def first_line_not_before(lines, line):
    result = sys.maxint
    for index, l in enumerate(lines):
        if l < result and l >= line:
            result = l
    if result == sys.maxint:
        return -1
    return result

def mark_stacks(code):
    """Compute abstract value-stack state at each instruction index.

    Returns a MarkStacks instance of length (len(co_code)//2 + 1).
    """
    from pypy.interpreter.astcompiler.assemble import _opcode_stack_effect
    from pypy.interpreter.pycode import _decode_varint

    n = len(code.co_code) // 2
    ms = MarkStacks(n)
    raw = code.co_exceptiontable

    changed = True
    while changed:
        changed = False
        for i in range(n):
            stack = ms[i]
            if stack < 0:
                continue
            opcode = ord(code.co_code[i * 2])
            # Handle EXTENDED_ARG: _get_arg reads at byte address i*2
            arg = _get_arg(code.co_code, i * 2)

            if opcode in (RETURN_VALUE, RETURN_CONST, RAISE_VARARGS, RERAISE):
                pass  # terminal; no fall-through
            elif opcode == JUMP_FORWARD:
                j = arg + i + 1   # instruction index
                changed = ms.set(j, stack, changed)
            elif opcode == JUMP_ABSOLUTE:
                j = arg           # instruction index
                changed = ms.set(j, stack, changed)
            elif (opcode == POP_JUMP_IF_FALSE or opcode == POP_JUMP_IF_TRUE):
                # pop TOS (condition), branch or fall
                popped = stack >> ms.BITS
                j = arg           # absolute instruction index
                changed = ms.set(j, popped, changed)
                changed = ms.set(i + 1, popped, changed)
            elif (opcode == POP_JUMP_FORWARD_IF_NONE or
                  opcode == POP_JUMP_FORWARD_IF_NOT_NONE):
                # pop TOS, branch forward (relative) or fall through
                popped = stack >> ms.BITS
                j = arg + i + 1   # relative instruction index
                changed = ms.set(j, popped, changed)
                changed = ms.set(i + 1, popped, changed)
            elif (opcode == JUMP_IF_FALSE_OR_POP or opcode == JUMP_IF_TRUE_OR_POP):
                j = arg           # absolute instruction index
                # branch: TOS stays; fall-through: TOS popped
                changed = ms.set(j, stack, changed)
                changed = ms.set(i + 1, stack >> ms.BITS, changed)
            elif opcode == JUMP_IF_NOT_EXC_MATCH:
                # pops two values (exc + type), branches if no match
                popped = stack >> (ms.BITS * 2)
                j = arg           # absolute instruction index
                changed = ms.set(j, popped, changed)
                changed = ms.set(i + 1, popped, changed)
            elif opcode == FOR_ITER:
                # fall-through: iterator still on stack, push Object (loop var)
                ft = ms.push(stack, ms.OBJECT)
                changed = ms.set(i + 1, ft, changed)
                # branch (exhausted): pop iterator
                j = arg + i + 1
                changed = ms.set(j, stack >> ms.BITS, changed)
            elif opcode == GET_ITER or opcode == GET_AITER:
                # replace TOS Object with Iterator
                new_stack = ms.push(stack >> ms.BITS, ms.ITERATOR)
                changed = ms.set(i + 1, new_stack, changed)
            elif opcode == END_ASYNC_FOR:
                # pops 2: iterator + exception (or similar)
                new_stack = stack >> (ms.BITS * 2)
                changed = ms.set(i + 1, new_stack, changed)
            elif opcode == PUSH_EXC_INFO:
                # pops Object (new_exc), pushes prev_exc (Except) then new_exc (Object)
                below = stack >> ms.BITS
                new_stack = ms.push(ms.push(below, ms.EXCEPT), ms.OBJECT)
                changed = ms.set(i + 1, new_stack, changed)
            elif opcode == POP_EXCEPT:
                # pops the prev_exc (Except slot)
                new_stack = stack >> ms.BITS
                changed = ms.set(i + 1, new_stack, changed)
            elif opcode == BEFORE_WITH or opcode == BEFORE_ASYNC_WITH:
                # pops manager, pushes __exit__ (WITH kind) then __enter__ result (Object)
                below = stack >> ms.BITS
                new_stack = ms.push(ms.push(below, ms.WITH), ms.OBJECT)
                changed = ms.set(i + 1, new_stack, changed)
            elif opcode == EXTENDED_ARG:
                # Prefix byte; no stack effect.
                changed = ms.set(i + 1, stack, changed)
            else:
                delta = _opcode_stack_effect(opcode, arg)
                new_stack = stack
                if delta < 0:
                    new_stack = new_stack >> (ms.BITS * (-delta))
                elif delta > 0:
                    for _ in range(delta):
                        new_stack = ms.push(new_stack, ms.OBJECT)
                changed = ms.set(i + 1, new_stack, changed)
        # Exception table scan: seed handler entries from the body-range start stack.
        # Must be inside the while-changed loop so ms[start_raw] is initialized.
        pos = 0
        while pos < len(raw):
            start_raw, pos  = _decode_varint(raw, pos)
            length_raw, pos = _decode_varint(raw, pos)
            target_raw, pos = _decode_varint(raw, pos)
            dl, pos         = _decode_varint(raw, pos)
            depth = dl >> 1
            lasti = dl & 1
            start_stack = ms[start_raw]
            if start_stack != ms.UNINITIALIZED:
                handler_stack = ms.pop_to_level(start_stack, depth)
                if lasti:
                    handler_stack = ms.push(handler_stack, ms.LASTI)
                handler_stack = ms.push(handler_stack, ms.EXCEPT)
                changed = ms.set(target_raw, handler_stack, changed)
    return ms

def _get_arg(code, addr):
    # read backwards for EXTENDED_ARG; addr is a byte address
    oparg = ord(code[addr + 1])
    if addr >= 2 and ord(code[addr - 2]) == EXTENDED_ARG:
        oparg |= ord(code[addr - 1]) << 8
        if addr >= 4 and ord(code[addr - 4]) == EXTENDED_ARG:
            oparg |= ord(code[addr - 3]) << 16
            if addr >= 6 and ord(code[addr - 6]) == EXTENDED_ARG:
                oparg |= ord(code[addr - 5]) << 24
    return oparg



# ____________________________________________________________
# The vmprof shadow stack is an interpreter feature, not a profiler one:
# faulthandler walks it to dump python frames on a platform where the
# sampling profiler does not run.  So the wrapper and the code registration
# live here rather than in pypy/module/_vmprof, which is not always built.

def _vmprof_get_code(frame, w_arg_or_err):
    return frame.pycode

def _vmprof_safe(s):
    if len(s) > 110:
        s = s[:107] + '...'
    return s.replace(':', ';')

def vmprof_get_full_name(pycode):
    # careful, must not have extraneous ':' or be longer than 255 chars
    return "py:%s:%d:%s" % (_vmprof_safe(pycode.co_name),
                            pycode.co_firstlineno,
                            _vmprof_safe(pycode.co_filename))

def _vmprof_init_ready(pycode):
    rvmprof.register_code(pycode, vmprof_get_full_name)

# All call sites pass exactly w_arg_or_err (None when omitted), so this
# can be bound as PyFrame.execute_frame directly.
PyFrame.execute_frame = rvmprof.vmprof_execute_code(
    "pypy", _vmprof_get_code, W_Root)(PyFrame.execute_frame)

rvmprof.register_code_object_class(pycode.PyCode, vmprof_get_full_name)
pycode.PyCode._init_ready = _vmprof_init_ready
