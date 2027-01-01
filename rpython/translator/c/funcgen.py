import os
import sys
from rpython.translator.c.support import cdecl
from rpython.translator.c.support import llvalue_from_constant, gen_assignments
from rpython.translator.c.support import c_string_constant, barebonearray
from rpython.translator.c.support import log
from rpython.flowspace.model import Variable, Constant, mkentrymap
from rpython.rtyper.lltypesystem.lltype import (Ptr, Void, Bool, Signed, Unsigned,
    SignedLongLong, Float, UnsignedLongLong, Char, UniChar, ContainerType,
    Array, FixedSizeArray, ForwardReference, FuncType, typeOf)
from rpython.rtyper.lltypesystem.rffi import INT
from rpython.rtyper.lltypesystem.llmemory import Address
from rpython.translator.backendopt.ssa import SSI_to_SSA
from rpython.translator.backendopt.innerloop import find_inner_loops
from rpython.tool.identity_dict import identity_dict
from rpython.rlib.objectmodel import CDefinedIntSymbolic
from rpython.tool.sourcetools import getsourcelines


_TRACEBACK_SOURCE_ROOT = os.path.realpath(
    os.path.join(os.path.dirname(__file__), '..', '..', '..'))


def _traceback_source_filename(filename):
    if not os.path.isfile(filename):
        return None
    try:
        relative = os.path.relpath(os.path.realpath(filename),
                                   _TRACEBACK_SOURCE_ROOT)
    except ValueError:
        return None
    return relative.replace(os.sep, '/')

LOCALVAR = 'l_%s'

KEEP_INLINED_GRAPHS = False

# Switches with at least this many cases use computed goto dispatch instead
# of a C switch statement.  Computed goto (a GCC extension) turns the switch
# into a direct jump through a static label-address table, collapsing all
# case blocks into a single C function and enabling GCC to do global register
# allocation and inlining across opcode handlers.
COMPUTED_GOTO_THRESHOLD = 5
# Maximum ratio of table slots to actual cases.  Switches where the opcode
# space is too sparse (e.g. Unicode codepoints, JIT resop codes) waste data
# segment and cache without any dispatch benefit.
COMPUTED_GOTO_MAX_SPARSE = 4

def _split_exits(block):
    """Return (non_default_links, default_link_or_None) for a switch block."""
    non_default = []
    defaultlink = None
    for link in block.exits:
        if link.exitcase == 'default':
            defaultlink = link
        else:
            non_default.append(link)
    return non_default, defaultlink

def _use_computed_goto(non_default):
    if len(non_default) < COMPUTED_GOTO_THRESHOLD:
        return False
    case_vals = [int(link.exitcase) for link in non_default]
    table_size = max(case_vals) - min(case_vals) + 1
    return table_size <= COMPUTED_GOTO_MAX_SPARSE * len(non_default)

def make_funcgen(graph, db, exception_policy, functionname):
    graph._seen_by_the_backend = True
    # apply the exception transformation
    if db.exctransformer:
        db.exctransformer.create_exception_handling(graph)
    # apply the gc transformation
    if db.gctransformer:
        db.gctransformer.transform_graph(graph)
    return FunctionCodeGenerator(graph, db, exception_policy, functionname)

class SourceLinesCache(object):
    """Cache func -> (src_lines, startline), so that getsourcelines() is not
    called for every block/operation.

    Keeping the source of all functions takes a lot of memory for huge programs
    (500 MB for one with five million lines).
    Therefore the cache is emptied when it has more than max_lines lines.  This
    is only done in between functions, by calling limit_size(): the body of a
    single function can need the source of many others, due to inlining.
    """
    def __init__(self, max_lines=200000):
        self.max_lines = max_lines
        self.clear()

    def clear(self):
        self.cache = {}
        self.num_lines = 0

    def limit_size(self):
        if self.num_lines > self.max_lines:
            self.clear()

    def get(self, func):
        try:
            return self.cache[func]
        except KeyError:
            result = self.cache[func] = getsourcelines(func)
            if result is not None:
                self.num_lines += len(result[0])
            return result

_source_lines_cache = SourceLinesCache()

def escape_c_comments(py_src):
    # Escape C comment delimiters within RPython source.
    py_src = py_src.replace('/*', '/ *')
    py_src = py_src.replace('*/', '* /')
    return py_src

class FunctionCodeGenerator(object):
    """
    Collects information about a function which we have to generate
    from a flow graph.
    """
    def __init__(self, graph, db, exception_policy, functionname):
        self.graph = graph
        self.db = db
        self.gcpolicy = db.gcpolicy
        self.exception_policy = exception_policy
        self.functionname = functionname

        self.collect_var_and_types()
        for v in self.vars:
            T = v.concretetype
            # obscure: skip forward references and hope for the best
            # (needed for delayed function pointers)
            if isinstance(T, Ptr) and T.TO.__class__ == ForwardReference:
                continue
            db.gettype(T)  # force the type to be considered by the database

        self.illtypes = None
        self._uses_computed_goto = self._check_for_computed_goto()
        translator = db.translator
        self.source_comments = (translator is None or
                                translator.config.translation.source_comments)

    def _iter_computed_goto_blocks(self):
        """Yield (block, non_default_links) for every block that uses computed goto."""
        for block in self.graph.iterblocks():
            if (block.exitswitch is not None and not block.canraise and
                    self.lltypemap_early(block.exitswitch) in (
                        Signed, Unsigned, SignedLongLong, UnsignedLongLong)):
                non_default, _defaultlink = _split_exits(block)
                if _use_computed_goto(non_default):
                    yield block, non_default

    def _check_for_computed_goto(self):
        for _block, _non_default in self._iter_computed_goto_blocks():
            return True
        return False

    def lltypemap_early(self, v):
        T = v.concretetype
        return T

    def collect_var_and_types(self):
        #
        # collect all variables and constants used in the body,
        # and get their types now
        #
        # NOTE: cannot use dictionaries with Constants as keys, because
        #       Constants may hash and compare equal but have different lltypes
        self.all_cached_consts = None # will be filled after implementation_end
        mix = [self.graph.getreturnvar()]
        self.more_ll_values = []
        for block in self.graph.iterblocks():
            mix.extend(block.inputargs)
            for op in block.operations:
                mix.extend(op.args)
                mix.append(op.result)
            for link in block.exits:
                mix.extend(link.getextravars())
                mix.extend(link.args)
                if hasattr(link, 'llexitcase'):
                    self.more_ll_values.append(link.llexitcase)
                elif link.exitcase is not None:
                    mix.append(Constant(link.exitcase))

        uniquemix = []
        seen = identity_dict()
        for v in mix:
            if v not in seen:
                uniquemix.append(v)
                seen[v] = True
        self.vars = uniquemix

    def implementation_begin(self):
        SSI_to_SSA(self.graph)
        self.collect_var_and_types()
        self.blocknum = {}
        for block in self.graph.iterblocks():
            self.blocknum[block] = len(self.blocknum)
        db = self.db
        lltypes = identity_dict()
        for v in self.vars:
            T = v.concretetype
            typename = db.gettype(T)
            lltypes[v] = T, typename
        self.illtypes = lltypes
        self.innerloops = {}    # maps the loop's header block to a Loop()
        for loop in find_inner_loops(self.graph, Bool):
            self.innerloops[loop.headblock] = loop

    def graphs_to_patch(self):
        yield self.graph

    def implementation_end(self):
        self.all_cached_consts = list(self.allconstantvalues())
        self.illtypes = None
        self.vars = None
        self.blocknum = None
        self.innerloops = None

    def argnames(self):
        return [LOCALVAR % v.name for v in self.graph.getargs()]

    def allvariables(self):
        return [v for v in self.vars if isinstance(v, Variable)]

    def allconstants(self):
        return [c for c in self.vars if isinstance(c, Constant)]

    def allconstantvalues(self):
        for c in self.vars:
            if isinstance(c, Constant):
                yield llvalue_from_constant(c)
        for llvalue in self.more_ll_values:
            yield llvalue

    def lltypemap(self, v):
        T, typename = self.illtypes[v]
        return T

    def lltypename(self, v):
        T, typename = self.illtypes[v]
        return typename

    def expr(self, v, special_case_void=True):
        if isinstance(v, Variable):
            if self.lltypemap(v) is Void and special_case_void:
                return '/* nothing */'
            else:
                return LOCALVAR % v.name
        elif isinstance(v, Constant):
            value = llvalue_from_constant(v)
            if value is None and not special_case_void:
                return 'nothing'
            else:
                return self.db.get(value)
        else:
            raise TypeError("expr(%r)" % (v,))

    # ____________________________________________________________

    def cfunction_declarations(self):
        # declare the local variables, excluding the function arguments
        seen = set()
        for a in self.graph.getargs():
            seen.add(a.name)

        # When computed goto is used, GCC cannot track control flow through
        # the indirect jump and emits false -Wmaybe-uninitialized warnings.
        # Zero-initializing all locals suppresses these; GCC optimizes away
        # the initializer wherever it can prove assignment happens first.
        init_suffix = ' = 0' if self._uses_computed_goto else ''

        result_by_name = []
        for v in self.allvariables():
            name = v.name
            if name not in seen:
                seen.add(name)
                T = self.lltypemap(v)
                if T is Void:
                    continue  #result = '/*%s*/' % result
                if self._uses_computed_goto and isinstance(T, Ptr):
                    suffix = ' = NULL'
                else:
                    suffix = init_suffix
                result = cdecl(self.lltypename(v), LOCALVAR % name) + suffix + ';'
                result_by_name.append((v._name, result))
        result_by_name.sort()
        return [result for name, result in result_by_name]

    # ____________________________________________________________

    extra_return_text = None

    def cfunction_body(self):
        if self.db.reverse_debugger:
            from rpython.translator.revdb import gencsupp
            (extra_enter_text, self.extra_return_text) = (
                gencsupp.prepare_function(self))
            if extra_enter_text:
                yield extra_enter_text
        graph = self.graph
        # Try to print python source code:
        if self.source_comments and hasattr(graph, 'func'):
            func = graph.func
            _source_lines_cache.limit_size()
            cached = _source_lines_cache.get(func)
            if cached is not None:
                src, startline = cached
                filename = getattr(getattr(func, '__code__', None),
                                   'co_filename', '<unknown>')
                yield '/* RPython source %r' % filename
                for i, line in enumerate(src):
                    line = line.rstrip()
                    line = escape_c_comments(line)
                    # FuncNode.funcgen_implementation treats lines ending in ':'
                    # as C blocks and special-cases them, which messes up the
                    # formatting.
                    # Work around this by adding a trailing space:
                    if line.endswith(':'):
                        line += ' '
                    yield ' * %4d : %s' % (startline + i, line)
                yield ' */'

        # ----- for gc_enter_roots_frame
        _seen = set()
        for block in graph.iterblocks():
            for op in block.operations:
                if op.opname == 'gc_enter_roots_frame':
                    _seen.add(tuple(op.args))
        if _seen:
            assert len(_seen) == 1, (
                "multiple different gc_enter_roots_frame in %r" % (graph,))
            for line in self.gcpolicy.enter_roots_frame(self, list(_seen)[0]):
                yield line
        # ----- done

        # Locate blocks with a single predecessor, which can be written
        # inline in place of a "goto":
        entrymap = mkentrymap(graph)
        self.inlinable_blocks = {
            block for block in entrymap if len(entrymap[block]) == 1}

        # Blocks that are targets of large switches must have labels so that
        # computed goto dispatch tables can reference them via &&blockN.
        for block, _non_default in self._iter_computed_goto_blocks():
            for link in block.exits:
                self.inlinable_blocks.discard(link.target)

        yield ''
        for line in self.gen_goto(graph.startblock):
            yield line

        # Only blocks left are those that have more than one predecessor.
        for block in graph.iterblocks():
            if block in self.inlinable_blocks:
                continue
            for line in self.gen_block(block):
                yield line

    def _source_comment(self, func, linenum):
        """Yield a C comment with the RPython source line, or nothing on error."""
        if not self.source_comments:
            return
        cached = _source_lines_cache.get(func)
        if cached is None:
            return
        src, startline = cached
        i = linenum - startline
        if 0 <= i < len(src):
            yield '/* %s:%d: %s */' % (
                func.__name__, linenum, escape_c_comments(src[i].strip()))

    def gen_block(self, block):
        if 1:      # (preserve indentation)
            self._current_block = block
            myblocknum = self.blocknum[block]
            if hasattr(block, 'source_func') and hasattr(block, 'source_line'):
                for line in self._source_comment(block.source_func,
                                                  block.source_line):
                    yield line
            if block in self.inlinable_blocks:
                # debug comment
                yield '/* block%d: (inlined) */' % myblocknum
            else:
                yield 'block%d:' % myblocknum
            if block in self.innerloops:
                for line in self.gen_while_loop_hack(block):
                    yield line
                return
            cur_sf = getattr(block, 'source_func', None)
            cur_sl = getattr(block, 'source_line', None)
            for i, op in enumerate(block.operations):
                op_sf = getattr(op, 'source_func', None)
                if op_sf is not None:
                    op_sl = getattr(op, 'source_line', None)
                    if op_sf is not cur_sf or op_sl != cur_sl:
                        for line in self._source_comment(op_sf, op_sl):
                            yield line
                        cur_sf = op_sf
                        cur_sl = op_sl
                for line in self.gen_op(op):
                    yield line
            if len(block.exits) == 0:
                assert len(block.inputargs) == 1
                # regular return block
                retval = self.expr(block.inputargs[0])
                if self.exception_policy != "exc_helper":
                    yield 'RPY_DEBUG_RETURN();'
                if self.extra_return_text:
                    yield self.extra_return_text
                yield 'return %s;' % retval
                return
            elif block.exitswitch is None:
                # single-exit block
                assert len(block.exits) == 1
                for op in self.gen_link(block.exits[0]):
                    yield op
            else:
                assert not block.canraise
                # block ending in a switch on a value
                TYPE = self.lltypemap(block.exitswitch)
                if TYPE == Bool:
                    expr = self.expr(block.exitswitch)
                    for link in block.exits[:0:-1]:
                        assert link.exitcase in (False, True)
                        if not link.exitcase:
                            expr = '!' + expr
                        yield 'if (%s) {' % expr
                        for op in self.gen_link(link):
                            yield '\t' + op
                        yield '}'
                    link = block.exits[0]
                    assert link.exitcase in (False, True)
                    for op in self.gen_link(link):
                        yield op
                elif TYPE in (Signed, Unsigned, SignedLongLong,
                              UnsignedLongLong, Char, UniChar):
                    expr = self.expr(block.exitswitch)
                    non_default, defaultlink = _split_exits(block)
                    if (TYPE not in (Char, UniChar) and
                            _use_computed_goto(non_default)):
                        for line in self.gen_computed_goto(
                                block, expr, non_default, defaultlink):
                            yield line
                    else:
                        for line in self.gen_switch(
                                expr, non_default, defaultlink):
                            yield line
                else:
                    raise TypeError("exitswitch type not supported"
                                    "  Got %r" % (TYPE,))

    def gen_switch(self, expr, non_default, defaultlink):
        """Emit a plain C switch statement for the given cases."""
        yield 'switch (%s) {' % expr
        for link in non_default:
            yield 'case %s:' % self.db.get(link.llexitcase)
            for op in self.gen_link(link):
                yield '\t' + op
            # 'break;' not needed, as gen_link ends in 'goto'
        yield 'default:'
        if defaultlink is None:
            yield '\tassert(!"bad switch!!"); abort();'
        else:
            for op in self.gen_link(defaultlink):
                yield '\t' + op
        yield '}'

    def gen_computed_goto(self, block, expr, non_default, defaultlink):
        """Emit a computed goto dispatch table instead of a switch statement.

        Uses GCC label-address extension (&&label, goto *expr).  Falls back to
        a plain switch on non-GCC compilers (e.g. MSVC) via #ifdef __GNUC__.

        Each case gets a per-case entry label (_cgoto_N_CASE) that performs
        the link assignments for that edge, then falls through to the target
        block's label.  This handles SSA link args correctly while still
        using computed goto for the dispatch itself.
        """
        myblocknum = self.blocknum[block]
        case_vals = [int(link.exitcase) for link in non_default]
        log.computedgoto('%s: %d cases' % (self.functionname, len(case_vals)))
        min_val = min(case_vals)
        max_val = max(case_vals)
        table_size = max_val - min_val + 1

        # Per-case entry label: _cgoto_N_CASE (N=switch block, CASE=opcode).
        # Negative values use 'n' prefix so the label is a valid C identifier.
        def case_label(exitcase):
            v = int(exitcase)
            if v < 0:
                return '_cgoto_%d_n%d' % (myblocknum, -v)
            return '_cgoto_%d_%d' % (myblocknum, v)

        if defaultlink is not None:
            default_label = '_cgoto_%d_default' % myblocknum
        else:
            default_label = None

        yield '#ifdef __GNUC__'
        yield ';'  # null stmt: block label may immediately precede this declaration

        # Emit the static dispatch table.
        table_name = '_cgoto_%d' % myblocknum
        yield 'static const void * const %s[%d] = {' % (table_name, table_size)
        val_to_link = {int(lnk.exitcase): lnk for lnk in non_default}
        for i in range(table_size):
            v = min_val + i
            if v in val_to_link:
                label = case_label(v)
            elif default_label is not None:
                label = default_label
            else:
                label = '_cgoto_abort_%d' % myblocknum
            yield '    /* %d */ &&%s,' % (v, label)
        yield '};'

        # Emit bounds check and indirect jump.
        if min_val == 0:
            bounds_expr = '(unsigned)(%s) < %d' % (expr, table_size)
        else:
            bounds_expr = ('(unsigned)(%s - %d) < %d'
                           % (expr, min_val, table_size))
        if default_label is not None:
            yield 'if (!(%s)) goto %s;' % (bounds_expr, default_label)
        else:
            yield 'if (!(%s)) { assert(!"bad switch!!"); abort(); }' % bounds_expr
        if min_val == 0:
            yield 'goto *%s[%s];' % (table_name, expr)
        else:
            yield 'goto *%s[%s - %d];' % (table_name, expr, min_val)

        # Emit per-case entry points (assignments + jump to target block).
        for link in non_default:
            yield '%s:' % case_label(link.exitcase)
            for line in self.gen_link(link):
                yield '\t' + line

        # Emit default entry point.
        if defaultlink is not None:
            yield '%s:' % default_label
            for line in self.gen_link(defaultlink):
                yield '\t' + line

        # Emit abort for gap entries when there is no default.
        if default_label is None and table_size > len(non_default):
            yield '_cgoto_abort_%d:' % myblocknum
            yield '    assert(!"bad switch!!"); abort();'

        yield '#else  /* no computed goto -- fallback for MSVC and other compilers */'
        for line in self.gen_switch(expr, non_default, defaultlink):
            yield line
        yield '#endif  /* __GNUC__ */'

    def gen_link(self, link):
        "Generate the code to jump across the given Link."
        assignments = []
        for a1, a2 in zip(link.args, link.target.inputargs):
            a2type, a2typename = self.illtypes[a2]
            if a2type is Void:
                continue
            src = self.expr(a1)
            dest = LOCALVAR % a2.name
            assignments.append((a2typename, dest, src))
        for line in gen_assignments(assignments):
            yield line
        for line in self.gen_goto(link.target, link):
            yield line

    def gen_goto(self, target, link=None):
        """Recursively expand block with inlining or goto.

        Blocks that have only one predecessor are inlined directly, all others
        are reached via goto.
        """
        label = 'block%d' % self.blocknum[target]
        if target in self.innerloops:
            loop = self.innerloops[target]
            if link is loop.links[-1]:   # link that ends a loop
                label += '_back'
        if target in self.inlinable_blocks:
            for line in self.gen_block(target):
                yield line
        else:
            yield 'goto %s;' % label

    def gen_op(self, op):
        macro = 'OP_%s' % op.opname.upper()
        line = None
        if (op.opname.startswith('gc_') and
            op.opname not in ('gc_load_indexed', 'gc_store',
                              'gc_store_indexed')):
            meth = getattr(self.gcpolicy, macro, None)
            if meth:
                line = meth(self, op)
        else:
            meth = getattr(self, macro, None)
            if meth:
                line = meth(op)
        if line is None:
            lst = [self.expr(v) for v in op.args]
            lst.append(self.expr(op.result))
            line = '%s(%s);' % (macro, ', '.join(lst))
        if self.db.reverse_debugger:
            from rpython.translator.revdb import gencsupp
            if op.opname in gencsupp.set_revdb_protected:
                line = gencsupp.emit(line, self.lltypename(op.result),
                                     self.expr(op.result))
        if "\n" not in line:
            yield line
        else:
            for line in line.splitlines():
                yield line

    def gen_while_loop_hack(self, headblock):
        # a GCC optimization hack: generate 'while' statement in the
        # source to convince the C compiler that it is really dealing
        # with loops.  For the head of a loop (i.e. the block where the
        # decision is) we produce code like this:
        #
        #             headblock:
        #               while (1) {
        #                   ...headblock operations...
        #                   if (!cond) break;
        #                   goto firstbodyblock;
        #                 headblock_back: ;
        #               }
        #
        # The real body of the loop is not syntactically within the
        # scope of { }, but apparently this doesn't matter to GCC as
        # long as it is within the { } via the chain of goto's starting
        # at firstbodyblock: and ending at headblock_back:.  We need to
        # duplicate the operations of headblock, though, because the
        # chain of gotos entering the loop must arrive outside the
        # while() at the headblock: label and the chain of goto's that
        # close the loop must arrive inside the while() at the
        # headblock_back: label.

        looplinks = self.innerloops[headblock].links
        enterlink = looplinks[0]
        assert len(headblock.exits) == 2
        assert isinstance(headblock.exits[0].exitcase, bool)
        assert isinstance(headblock.exits[1].exitcase, bool)
        i = list(headblock.exits).index(enterlink)
        exitlink = headblock.exits[1 - i]

        yield 'while (1) {'

        for i, op in enumerate(headblock.operations):
            for line in self.gen_op(op):
                yield '\t' + line

        expr = self.expr(headblock.exitswitch)
        if enterlink.exitcase == True:
            expr = '!' + expr
        yield '\tif (%s) break;' % expr
        for op in self.gen_link(enterlink):
            yield '\t' + op
        yield '  block%d_back: ;' % self.blocknum[headblock]
        yield '}'
        for op in self.gen_link(exitlink):
            yield op

    # ____________________________________________________________

    def generic_call(self, FUNC, fnexpr, args_v, v_result, targets=None):
        args = []
        assert len(args_v) == len(FUNC.TO.ARGS)
        for v, ARGTYPE in zip(args_v, FUNC.TO.ARGS):
            if ARGTYPE is Void:
                continue    # skip 'void' argument
            args.append(self.expr(v))
            # special case for rctypes: by-value container args:
            # XXX is this still needed now that rctypes is gone
            if isinstance(ARGTYPE, ContainerType):
                args[-1] = '*%s' % (args[-1],)

        line = '%s(%s);' % (fnexpr, ', '.join(args))
        if self.lltypemap(v_result) is not Void:
            # skip assignment of 'void' return value
            r = self.expr(v_result)
            line = '%s = %s' % (r, line)
        else:
            r = None
        if targets is not None:
            for graph in targets:
                if getattr(graph, 'inhibit_tail_call', False):
                    line += '\nPYPY_INHIBIT_TAIL_CALL();'
                    break
        elif self.db.reverse_debugger:
            from rpython.translator.revdb import gencsupp
            line = gencsupp.emit_residual_call(self, line, v_result, r)
        return line

    def OP_DIRECT_CALL(self, op):
        fn = op.args[0]
        try:
            targets = [fn.value._obj.graph]
        except AttributeError:
            targets = None
        FN_TYPE = fn.concretetype
        if FN_TYPE is Void:    # XXX no idea how this is possible
            FN_TYPE = typeOf(fn.value)
        return self.generic_call(FN_TYPE, self.expr(fn),
                                 op.args[1:], op.result, targets)

    def OP_INDIRECT_CALL(self, op):
        fn = op.args[0]
        return self.generic_call(fn.concretetype, self.expr(fn),
                                 op.args[1:-1], op.result, op.args[-1].value)

    def OP_ADR_CALL(self, op):
        ARGTYPES = [v.concretetype for v in op.args[1:]]
        RESTYPE = op.result.concretetype
        FUNC = Ptr(FuncType(ARGTYPES, RESTYPE))
        typename = self.db.gettype(FUNC)
        fnaddr = op.args[0]
        fnexpr = '((%s)%s)' % (cdecl(typename, ''), self.expr(fnaddr))
        return self.generic_call(FUNC, fnexpr, op.args[1:], op.result)

    def OP_JIT_CONDITIONAL_CALL(self, op):
        return 'abort();  /* jit_conditional_call */'

    def OP_JIT_CONDITIONAL_CALL_VALUE(self, op):
        return 'abort();  /* jit_conditional_call_value */'

    # low-level operations
    def generic_get(self, op, sourceexpr, accessing_mem=True):
        T = self.lltypemap(op.result)
        newvalue = self.expr(op.result, special_case_void=False)
        result = '%s = %s;' % (newvalue, sourceexpr)
        if T is Void:
            result = '/* %s */' % result
        if self.db.reverse_debugger:
            S = self.lltypemap(op.args[0]).TO
            if (S._gckind != 'gc' and not S._hints.get('is_excdata')
                    and not S._hints.get('static_immutable')
                    and not S._hints.get('ignore_revdb')
                    and accessing_mem):
                from rpython.translator.revdb import gencsupp
                result = gencsupp.emit(result, self.lltypename(op.result),
                                       newvalue)
        return result

    def generic_set(self, op, targetexpr):
        newvalue = self.expr(op.args[-1], special_case_void=False)
        result = '%s = %s;' % (targetexpr, newvalue)
        T = self.lltypemap(op.args[-1])
        if T is Void:
            result = '/* %s */' % result
        if self.db.reverse_debugger:
            S = self.lltypemap(op.args[0]).TO
            if S._gckind != 'gc' and not S._hints.get('is_excdata'):
                from rpython.translator.revdb import gencsupp
                result = gencsupp.emit_void(result)
        return result

    def _field_stat(self, op, structdef, access_kind):
        prefix = ''
        if self.db.all_field_names is not None:
            if hasattr(structdef, 'c_struct_field_name'):
                fieldname = structdef.c_struct_field_name(op.args[1].value)
                self.db.all_field_names.add(fieldname)
                prefix = 'rpy_access_stats.%s_%s++;\n' % (fieldname, access_kind)
        return prefix

    def OP_GETFIELD(self, op, ampersand='', accessing_mem=True):
        assert isinstance(op.args[1], Constant)
        STRUCT = self.lltypemap(op.args[0]).TO
        structdef = self.db.gettypedefnode(STRUCT)
        baseexpr_is_const = isinstance(op.args[0], Constant)
        prefix = self._field_stat(op, structdef, "read")
        expr = ampersand + structdef.ptr_access_expr(self.expr(op.args[0]),
                                                     op.args[1].value,
                                                     baseexpr_is_const)
        return prefix + self.generic_get(op, expr, accessing_mem=accessing_mem)

    def OP_BARE_SETFIELD(self, op):
        assert isinstance(op.args[1], Constant)
        STRUCT = self.lltypemap(op.args[0]).TO
        prefix = ''
        if op.args[1].value in STRUCT._hints.get("nonneg_int_fields", set()):
            prefix = 'RPyAssert(%s >= 0, "trying to set non-negative field to negative number"); ' % (self.expr(op.args[-1]), )
        structdef = self.db.gettypedefnode(STRUCT)
        baseexpr_is_const = isinstance(op.args[0], Constant)
        prefix = prefix + self._field_stat(op, structdef, "write")
        expr = structdef.ptr_access_expr(self.expr(op.args[0]),
                                         op.args[1].value,
                                         baseexpr_is_const)
        return prefix + self.generic_set(op, expr)

    def OP_GETSUBSTRUCT(self, op):
        RESULT = self.lltypemap(op.result).TO
        if (isinstance(RESULT, FixedSizeArray) or
                (isinstance(RESULT, Array) and barebonearray(RESULT))):
            return self.OP_GETFIELD(op, ampersand='', accessing_mem=False)
        else:
            return self.OP_GETFIELD(op, ampersand='&', accessing_mem=False)

    def OP_GETARRAYSIZE(self, op):
        ARRAY = self.lltypemap(op.args[0]).TO
        if isinstance(ARRAY, FixedSizeArray):
            return '%s = %d;' % (self.expr(op.result),
                                 ARRAY.length)
        else:
            return self.generic_get(op, '%s->length' % self.expr(op.args[0]))

    def OP_GETARRAYITEM(self, op):
        ARRAY = self.lltypemap(op.args[0]).TO
        ptr = self.expr(op.args[0])
        index = self.expr(op.args[1])
        arraydef = self.db.gettypedefnode(ARRAY)
        return self.generic_get(op, arraydef.itemindex_access_expr(ptr, index))

    def OP_SETARRAYITEM(self, op):
        ARRAY = self.lltypemap(op.args[0]).TO
        ptr = self.expr(op.args[0])
        index = self.expr(op.args[1])
        arraydef = self.db.gettypedefnode(ARRAY)
        return self.generic_set(op, arraydef.itemindex_access_expr(ptr, index))
    OP_BARE_SETARRAYITEM = OP_SETARRAYITEM

    def OP_GETARRAYSUBSTRUCT(self, op):
        ARRAY = self.lltypemap(op.args[0]).TO
        ptr = self.expr(op.args[0])
        index = self.expr(op.args[1])
        arraydef = self.db.gettypedefnode(ARRAY)
        item_expr = arraydef.itemindex_access_expr(ptr, index)
        if isinstance(ARRAY.OF, FixedSizeArray):
            return '%s = %s;' % (self.expr(op.result), item_expr)
        else:
            return '%s = &%s;' % (self.expr(op.result), item_expr)

    def interior_expr(self, args, rettype=False):
        TYPE = args[0].concretetype.TO
        expr = self.expr(args[0])
        for i, arg in enumerate(args[1:]):
            defnode = self.db.gettypedefnode(TYPE)
            if arg.concretetype is Void:
                fieldname = arg.value
                if i == 0:
                    expr = defnode.ptr_access_expr(expr, fieldname)
                else:
                    expr = defnode.access_expr(expr, fieldname)
                if isinstance(TYPE, FixedSizeArray):
                    TYPE = TYPE.OF
                else:
                    TYPE = getattr(TYPE, fieldname)
            else:
                indexexpr = self.expr(arg)
                if i == 0:
                    expr = defnode.itemindex_access_expr(expr, indexexpr)
                else:
                    expr = defnode.access_expr_varindex(expr, indexexpr)
                TYPE = TYPE.OF
        if rettype:
            return expr, TYPE
        else:
            return expr

    def OP_GETINTERIORFIELD(self, op):
        return self.generic_get(op, self.interior_expr(op.args))

    def OP_BARE_SETINTERIORFIELD(self, op):
        return self.generic_set(op, self.interior_expr(op.args[:-1]))

    def OP_GETINTERIORARRAYSIZE(self, op):
        expr, ARRAY = self.interior_expr(op.args, True)
        if isinstance(ARRAY, FixedSizeArray):
            return '%s = %d;'%(self.expr(op.result), ARRAY.length)
        else:
            assert isinstance(ARRAY, Array)
            return self.generic_get(op, '%s.length;' % expr)


    def OP_PTR_NONZERO(self, op):
        return '%s = (%s != NULL);' % (self.expr(op.result),
                                       self.expr(op.args[0]))
    def OP_PTR_ISZERO(self, op):
        return '%s = (%s == NULL);' % (self.expr(op.result),
                                       self.expr(op.args[0]))

    def OP_PTR_EQ(self, op):
        return '%s = (%s == %s);' % (self.expr(op.result),
                                     self.expr(op.args[0]),
                                     self.expr(op.args[1]))

    def OP_PTR_NE(self, op):
        return '%s = (%s != %s);' % (self.expr(op.result),
                                     self.expr(op.args[0]),
                                     self.expr(op.args[1]))

    def _op_boehm_malloc(self, op, is_atomic):
        expr_result = self.expr(op.result)
        res = 'OP_BOEHM_ZERO_MALLOC(%s, %s, void*, %d, 0);' % (
            self.expr(op.args[0]),
            expr_result,
            is_atomic)
        if self.db.reverse_debugger:
            from rpython.translator.revdb import gencsupp
            res += gencsupp.record_malloc_uid(expr_result)
        return res

    def OP_BOEHM_MALLOC(self, op):
        return self._op_boehm_malloc(op, 0)

    def OP_BOEHM_MALLOC_ATOMIC(self, op):
        return self._op_boehm_malloc(op, 1)

    def OP_BOEHM_REGISTER_FINALIZER(self, op):
        if self.db.reverse_debugger:
            from rpython.translator.revdb import gencsupp
            return gencsupp.boehm_register_finalizer(self, op)
        return 'GC_REGISTER_FINALIZER(%s, (GC_finalization_proc)%s, NULL, NULL, NULL);' \
               % (self.expr(op.args[0]), self.expr(op.args[1]))

    def OP_DIRECT_FIELDPTR(self, op):
        return self.OP_GETFIELD(op, ampersand='&', accessing_mem=False)

    def OP_DIRECT_ARRAYITEMS(self, op):
        ARRAY = self.lltypemap(op.args[0]).TO
        items = self.expr(op.args[0])
        if not isinstance(ARRAY, FixedSizeArray) and not barebonearray(ARRAY):
            items += '->items'
        return '%s = %s;' % (self.expr(op.result), items)

    def OP_DIRECT_PTRADD(self, op):
        ARRAY = self.lltypemap(op.args[0]).TO
        if ARRAY._hints.get("render_as_void"):
            return '%s = (char *)%s + %s;' % (
                self.expr(op.result),
                self.expr(op.args[0]),
                self.expr(op.args[1]))
        else:
            return '%s = %s + %s;' % (
                self.expr(op.result),
                self.expr(op.args[0]),
                self.expr(op.args[1]))

    def _check_split_gc_address_space(self, op):
        if self.db.split_gc_address_space:
            TYPE = self.lltypemap(op.result)
            TSRC = self.lltypemap(op.args[0])
            gcdst = isinstance(TYPE, Ptr) and TYPE.TO._gckind == 'gc'
            gcsrc = isinstance(TSRC, Ptr) and TSRC.TO._gckind == 'gc'
            if gcsrc != gcdst:
                raise Exception(
                  "cast between pointer types changes the address\n"
                  "space, but the 'split_gc_address_space' option is enabled:\n"
                  "  func: %s\n"
                  "    op: %s\n"
                  "  from: %s\n"
                  "    to: %s" % (self.graph, op, TSRC, TYPE))

    def OP_CAST_POINTER(self, op):
        self._check_split_gc_address_space(op)
        TYPE = self.lltypemap(op.result)
        typename = self.db.gettype(TYPE)
        result = []
        result.append('%s = (%s)%s;' % (self.expr(op.result),
                                        cdecl(typename, ''),
                                        self.expr(op.args[0])))
        return '\t'.join(result)

    OP_CAST_PTR_TO_ADR = OP_CAST_POINTER
    OP_CAST_ADR_TO_PTR = OP_CAST_POINTER
    OP_CAST_OPAQUE_PTR = OP_CAST_POINTER

    def OP_CAST_PTR_TO_INT(self, op):
        if self.db.reverse_debugger:
            TSRC = self.lltypemap(op.args[0])
            if isinstance(TSRC, Ptr) and TSRC.TO._gckind == 'gc':
                from rpython.translator.revdb import gencsupp
                return gencsupp.cast_gcptr_to_int(self, op)
        return self.OP_CAST_POINTER(op)

    def OP_REVDB_DO_NEXT_CALL(self, op):
        self.revdb_do_next_call = True
        return "/* revdb_do_next_call */"

    def OP_LENGTH_OF_SIMPLE_GCARRAY_FROM_OPAQUE(self, op):
        return ('%s = *(long *)(((char *)%s) + RPY_SIZE_OF_GCHEADER);'
                '  /* length_of_simple_gcarray_from_opaque */'
            % (self.expr(op.result), self.expr(op.args[0])))

    def OP_CAST_INT_TO_PTR(self, op):
        self._check_split_gc_address_space(op)
        TYPE = self.lltypemap(op.result)
        typename = self.db.gettype(TYPE)
        return "%s = (%s)%s;" % (self.expr(op.result), cdecl(typename, ""),
                                 self.expr(op.args[0]))

    def OP_SAME_AS(self, op):
        result = []
        TYPE = self.lltypemap(op.result)
        assert self.lltypemap(op.args[0]) == TYPE
        if TYPE is not Void:
            result.append('%s = %s;' % (self.expr(op.result),
                                        self.expr(op.args[0])))
        return '\t'.join(result)

    def OP_HINT(self, op):
        hints = op.args[1].value
        return '%s\t/* hint: %r */' % (self.OP_SAME_AS(op), hints)

    def OP_KEEPALIVE(self, op): # xxx what should be the sematics consequences of this
        v = op.args[0]
        TYPE = self.lltypemap(v)
        if TYPE is Void:
            return "/* kept alive: void */"
        if isinstance(TYPE, Ptr) and TYPE.TO._gckind == 'gc':
            meth = getattr(self.gcpolicy, 'GC_KEEPALIVE', None)
            if meth:
                return meth(self, v)
        return "/* kept alive: %s */" % self.expr(v)

    #address operations
    def OP_RAW_STORE(self, op):
        addr = self.expr(op.args[0])
        offset = self.expr(op.args[1])
        value = self.expr(op.args[2])
        TYPE = op.args[2].concretetype
        typename = cdecl(self.db.gettype(TYPE).replace('@', '*@'), '')
        return (
           '((%(typename)s) (((char *)%(addr)s) + %(offset)s))[0] = %(value)s;'
           % locals())
    OP_BARE_RAW_STORE = OP_RAW_STORE
    OP_GC_STORE = OP_RAW_STORE     # the difference is only in 'revdb_protect'

    def OP_RAW_LOAD(self, op):
        addr = self.expr(op.args[0])
        offset = self.expr(op.args[1])
        result = self.expr(op.result)
        TYPE = op.result.concretetype
        typename = cdecl(self.db.gettype(TYPE).replace('@', '*@'), '')
        return (
          "%(result)s = ((%(typename)s) (((char *)%(addr)s) + %(offset)s))[0];"
          % locals())

    def OP_GC_LOAD_INDEXED(self, op):
        addr = self.expr(op.args[0])
        index = self.expr(op.args[1])
        scale = self.expr(op.args[2])
        base_ofs = self.expr(op.args[3])
        result = self.expr(op.result)
        TYPE = op.result.concretetype
        typename = cdecl(self.db.gettype(TYPE).replace('@', '*@'), '')
        return (
          "%(result)s = ((%(typename)s) (((char *)%(addr)s) + "
          "%(base_ofs)s + %(scale)s * %(index)s))[0];"
          % locals())

    def OP_GC_STORE_INDEXED(self, op):
        addr = self.expr(op.args[0])
        index = self.expr(op.args[1])
        value = self.expr(op.args[2])
        scale = self.expr(op.args[3])
        base_ofs = self.expr(op.args[4])
        TYPE = op.args[2].concretetype
        typename = cdecl(self.db.gettype(TYPE).replace('@', '*@'), '')
        return (
          "((%(typename)s) (((char *)%(addr)s) + "
          "%(base_ofs)s + %(scale)s * %(index)s))[0] = %(value)s;"
          % locals())

    def OP_CAST_PRIMITIVE(self, op):
        self._check_split_gc_address_space(op)
        TYPE = self.lltypemap(op.result)
        val =  self.expr(op.args[0])
        result = self.expr(op.result)
        if TYPE == Bool:
            return "%(result)s = !!%(val)s;" % locals()
        ORIG = self.lltypemap(op.args[0])
        if ORIG is Char:
            val = "(unsigned char)%s" % val
        elif ORIG is UniChar:
            val = "(unsigned long)%s" % val
        typename = cdecl(self.db.gettype(TYPE), '')
        return "%(result)s = (%(typename)s)(%(val)s);" % locals()

    OP_FORCE_CAST = OP_CAST_PRIMITIVE   # xxx the same logic works

    def OP_RESUME_POINT(self, op):
        return '/* resume point %s */'%(op.args[0],)

    def OP_DEBUG_PRINT(self, op):
        # XXX
        from rpython.rtyper.lltypesystem.rstr import STR
        format = []
        argv = []
        if self.db.reverse_debugger:
            format.append('{%d} ')
            argv.append('(int)getpid()')
        free_line = ""
        for arg in op.args:
            T = arg.concretetype
            if T == Ptr(STR):
                if isinstance(arg, Constant):
                    format.append(''.join(arg.value.chars).replace('%', '%%'))
                else:
                    format.append('%s')
                    argv.append('RPyString_AsCharP(%s)' % self.expr(arg))
                    free_line = "RPyString_FreeCache();"
                continue
            elif T == Signed:
                if sys.platform == 'win32':
                    format.append('%Id')
                else:
                    format.append('%ld')
            elif T == INT:
                format.append('%d')
            elif T == Unsigned:
                if sys.platform == 'win32':
                    format.append('%Iu')
                else:
                    format.append('%lu')
            elif T == Float:
                format.append('%f')
            elif isinstance(T, Ptr) or T == Address:
                format.append('%p')
            elif T == Char:
                if isinstance(arg, Constant):
                    format.append(arg.value.replace('%', '%%'))
                    continue
                format.append('%c')
            elif T == Bool:
                format.append('%s')
                argv.append('(%s) ? "True" : "False"' % self.expr(arg))
                continue
            elif T == SignedLongLong:
                if sys.platform == 'win32':
                    format.append('%I64d')
                else:
                    format.append('%lld')
            elif T == UnsignedLongLong:
                if sys.platform == 'win32':
                    format.append('%I64u')
                else:
                    format.append('%llu')
            else:
                raise Exception("don't know how to debug_print %r" % (T,))
            argv.append(self.expr(arg))
        argv.insert(0, c_string_constant(' '.join(format) + '\n'))
        return (
            "if (PYPY_HAVE_DEBUG_PRINTS) { fprintf(PYPY_DEBUG_FILE, %s); %s}"
            % (', '.join(argv), free_line))

    def _op_debug(self, macro, op):
        v_cat, v_timestamp = op.args
        if isinstance(v_cat, Constant):
            string_literal = c_string_constant(''.join(v_cat.value.chars))
            return "%s = %s(%s, %s);" % (self.expr(op.result),
                                         macro,
                                         string_literal,
                                         self.expr(v_timestamp))
        else:
            x = "%s = %s(RPyString_AsCharP(%s), %s);\n" % (self.expr(op.result),
                                                           macro,
                                                           self.expr(v_cat),
                                                           self.expr(v_timestamp))
            x += "RPyString_FreeCache();"
            return x

    def OP_DEBUG_START(self, op):
        return self._op_debug('PYPY_DEBUG_START', op)

    def OP_DEBUG_STOP(self, op):
        return self._op_debug('PYPY_DEBUG_STOP', op)

    def OP_HAVE_DEBUG_PRINTS_FOR(self, op):
        arg = op.args[0]
        assert isinstance(arg, Constant) and isinstance(arg.value, str)
        string_literal = c_string_constant(arg.value)
        return '%s = pypy_have_debug_prints_for(%s);' % (
            self.expr(op.result), string_literal)

    def OP_DEBUG_ASSERT(self, op):
        return 'RPyAssert(%s, %s);' % (self.expr(op.args[0]),
                                       c_string_constant(op.args[1].value))

    def OP_DEBUG_ASSERT_NOT_NONE(self, op):
        return 'RPyAssert(%s != NULL, "ll_assert_not_none() failed");' % (
                    self.expr(op.args[0]),)

    def OP_DEBUG_FATALERROR(self, op):
        # XXX
        from rpython.rtyper.lltypesystem.rstr import STR
        msg = op.args[0]
        assert msg.concretetype == Ptr(STR)
        if isinstance(msg, Constant):
            msg = c_string_constant(''.join(msg.value.chars))
        else:
            msg = 'RPyString_AsCharP(%s)' % self.expr(msg)

        return 'fprintf(stderr, "%%s\\n", %s); abort();' % msg

    def OP_DEBUG_LLINTERPCALL(self, op):
        result = 'abort();  /* debug_llinterpcall should be unreachable */'
        TYPE = self.lltypemap(op.result)
        if TYPE is not Void:
            typename = self.db.gettype(TYPE)
            result += '\n%s = (%s)0;' % (self.expr(op.result),
                                         cdecl(typename, ''))
        return result

    def OP_DEBUG_NONNULL_POINTER(self, op):
        expr = self.expr(op.args[0])
        return 'if ((-8192 <= (Signed)%s) && (((Signed)%s) < 8192)) abort();' % (
            expr, expr)

    def OP_INSTRUMENT_COUNT(self, op):
        counter_label = op.args[1].value
        self.db.instrument_ncounter = max(self.db.instrument_ncounter,
                                          counter_label+1)
        counter_label = self.expr(op.args[1])
        return 'PYPY_INSTRUMENT_COUNT(%s);' % counter_label

    def OP_IS_EARLY_CONSTANT(self, op):
        return '%s = 0; /* IS_EARLY_CONSTANT */' % (self.expr(op.result),)

    def OP_JIT_MARKER(self, op):
        return '/* JIT_MARKER %s */' % op

    def OP_JIT_FORCE_VIRTUALIZABLE(self, op):
        return '/* JIT_FORCE_VIRTUALIZABLE %s */' % op

    def OP_JIT_FORCE_VIRTUAL(self, op):
        return '%s = %s; /* JIT_FORCE_VIRTUAL */' % (self.expr(op.result),
                                                     self.expr(op.args[0]))

    def OP_JIT_IS_VIRTUAL(self, op):
        return '%s = 0; /* JIT_IS_VIRTUAL */' % (self.expr(op.result),)

    def OP_JIT_FORCE_QUASI_IMMUTABLE(self, op):
        return '/* JIT_FORCE_QUASI_IMMUTABLE %s */' % op

    def OP_JIT_FFI_SAVE_RESULT(self, op):
        return '/* JIT_FFI_SAVE_RESULT %s */' % op

    def OP_JIT_ENTER_PORTAL_FRAME(self, op):
        return '/* JIT_ENTER_PORTAL_FRAME %s */' % op

    def OP_JIT_LEAVE_PORTAL_FRAME(self, op):
        return '/* JIT_LEAVE_PORTAL_FRAME %s */' % op

    def OP_GET_GROUP_MEMBER(self, op):
        typename = self.db.gettype(op.result.concretetype)
        return '%s = (%s)_OP_GET_GROUP_MEMBER(%s, %s);' % (
            self.expr(op.result),
            cdecl(typename, ''),
            self.expr(op.args[0]),
            self.expr(op.args[1]))

    def OP_GET_NEXT_GROUP_MEMBER(self, op):
        typename = self.db.gettype(op.result.concretetype)
        return '%s = (%s)_OP_GET_NEXT_GROUP_MEMBER(%s, %s, %s);' % (
            self.expr(op.result),
            cdecl(typename, ''),
            self.expr(op.args[0]),
            self.expr(op.args[1]),
            self.expr(op.args[2]))

    def getdebugtracebackinfo(self, op):
        """Return the traceback name index and source line."""
        filename = self.db.debug_traceback_cfilename
        lineno = 0
        name = self.functionname
        if name.startswith('pypy_g_'):
            name = name[7:]

        location = getattr(op, 'source_location', None)
        if location is not None:
            func, source_line = location
            source_filename = func.__code__.co_filename
            source_files = self.db.debug_traceback_source_files
            try:
                relative = source_files[source_filename]
            except KeyError:
                relative = source_files[source_filename] = (
                    _traceback_source_filename(source_filename))

            if source_line > 0 and relative is not None:
                filename = relative
                lineno = source_line
                name = func.__name__

        key = (filename, name)
        indexes = self.db.debug_traceback_indexes
        try:
            index = indexes[key]
        except KeyError:
            index = len(self.db.debug_traceback_names)
            self.db.debug_traceback_names.append(key)
            indexes[key] = index

        return index, lineno

    def OP_DEBUG_RECORD_TRACEBACK(self, op):
        index, lineno = self.getdebugtracebackinfo(op)
        return 'PYPY_DEBUG_RECORD_TRACEBACK(%d, %d);' % (
            index, lineno)

    def OP_DEBUG_CATCH_EXCEPTION(self, op):
        gottype = self.expr(op.args[0])
        exprs = []
        for c_limited_type in op.args[1:]:
            exprs.append('%s == %s' % (gottype, self.expr(c_limited_type)))
        index, lineno = self.getdebugtracebackinfo(op)
        return 'PYPY_DEBUG_CATCH_EXCEPTION(%d, %d, %s, %s);' % (
            index, lineno, gottype, ' || '.join(exprs))

    def OP_INT_BETWEEN(self, op):
        if (isinstance(op.args[0], Constant) and
            isinstance(op.args[2], Constant) and
            op.args[2].value - op.args[0].value == 1):
            # (a <= b < a+1) ----> (b == a)
            return '%s = (%s == %s);  /* was INT_BETWEEN */' % (
                self.expr(op.result),
                self.expr(op.args[1]),
                self.expr(op.args[0]))
        else:
            return None    # use the default

    def OP_THREADLOCALREF_GET(self, op):
        if isinstance(op.args[0], Constant):
            typename = self.db.gettype(op.result.concretetype)
            assert isinstance(op.args[0].value, CDefinedIntSymbolic)
            fieldname = op.args[0].value.expr
            assert fieldname.startswith('RPY_TLOFS_')
            fieldname = fieldname[10:]
            return '%s = (%s)RPY_THREADLOCALREF_GET(%s);' % (
                self.expr(op.result),
                cdecl(typename, ''),
                fieldname)
        else:
            # this is used for the fall-back path in the JIT
            return self.OP_THREADLOCALREF_LOAD(op)

    def OP_THREADLOCALREF_LOAD(self, op):
        typename = self.db.gettype(op.result.concretetype)
        return 'OP_THREADLOCALREF_LOAD(%s, %s, %s);' % (
            cdecl(typename, ''),
            self.expr(op.args[0]),
            self.expr(op.result))

    def OP_THREADLOCALREF_STORE(self, op):
        typename = self.db.gettype(op.args[1].concretetype)
        return 'OP_THREADLOCALREF_STORE(%s, %s, %s);' % (
            cdecl(typename, ''),
            self.expr(op.args[0]),
            self.expr(op.args[1]))
