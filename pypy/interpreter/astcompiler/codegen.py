"""
Generate Python bytecode from a Abstract Syntax Tree.
"""

# NOTE TO READERS: All the ugly and "obvious" isinstance assertions here are to
# help the annotator.  To it, unfortunately, everything is not so obvious.  If
# you figure out a way to remove them, great, but try a translation first,
# please.
import struct

from rpython.rlib.objectmodel import specialize, we_are_translated
from pypy.interpreter.astcompiler import ast, assemble, symtable, consts, misc
from pypy.interpreter.astcompiler.assemble import _SETUP_FINALLY, _SETUP_CLEANUP, _SETUP_WITH, _POP_BLOCK
from pypy.interpreter.astcompiler import optimize # For side effects
from pypy.interpreter.pyparser.error import SyntaxError
from pypy.tool import stdlib_opcode as ops

C_INT_MAX = (2 ** (struct.calcsize('i') * 8)) / 2 - 1

def compile_ast(space, module, info, set_debug_flag=False):
    """Generate a code object from AST."""
    symbols = symtable.SymtableBuilder(space, module, info)
    return TopLevelCodeGenerator(space, module, symbols, info, set_debug_flag).assemble()

MAX_STACKDEPTH_CONTAINERS = 100

name_ops_default = misc.dict_to_switch({
    ast.Load: ops.LOAD_NAME,
    ast.Store: ops.STORE_NAME,
    ast.Del: ops.DELETE_NAME
})

name_ops_fast = misc.dict_to_switch({
    ast.Load: ops.LOAD_FAST,
    ast.Store: ops.STORE_FAST,
    ast.Del: ops.DELETE_FAST
})

name_ops_deref = misc.dict_to_switch({
    ast.Load: ops.LOAD_DEREF,
    ast.Store: ops.STORE_DEREF,
    ast.Del: ops.DELETE_DEREF,
})

name_ops_global = misc.dict_to_switch({
    ast.Load: ops.LOAD_GLOBAL,
    ast.Store: ops.STORE_GLOBAL,
    ast.Del: ops.DELETE_GLOBAL
})


unary_operations = misc.dict_to_switch({
    ast.Invert: ops.UNARY_INVERT,
    ast.Not: ops.UNARY_NOT,
    ast.UAdd: ops.UNARY_POSITIVE,
    ast.USub: ops.UNARY_NEGATIVE
})

binary_operations = misc.dict_to_switch({
    ast.Add: ops.BINARY_ADD,
    ast.Sub: ops.BINARY_SUBTRACT,
    ast.Mult: ops.BINARY_MULTIPLY,
    ast.Div: ops.BINARY_TRUE_DIVIDE,
    ast.Mod: ops.BINARY_MODULO,
    ast.Pow: ops.BINARY_POWER,
    ast.LShift: ops.BINARY_LSHIFT,
    ast.RShift: ops.BINARY_RSHIFT,
    ast.BitOr: ops.BINARY_OR,
    ast.BitAnd: ops.BINARY_AND,
    ast.BitXor: ops.BINARY_XOR,
    ast.FloorDiv: ops.BINARY_FLOOR_DIVIDE,
    ast.MatMult: ops.BINARY_MATRIX_MULTIPLY
})

inplace_operations = misc.dict_to_switch({
    ast.Add: ops.INPLACE_ADD,
    ast.Sub: ops.INPLACE_SUBTRACT,
    ast.Mult: ops.INPLACE_MULTIPLY,
    ast.Div: ops.INPLACE_TRUE_DIVIDE,
    ast.Mod: ops.INPLACE_MODULO,
    ast.Pow: ops.INPLACE_POWER,
    ast.LShift: ops.INPLACE_LSHIFT,
    ast.RShift: ops.INPLACE_RSHIFT,
    ast.BitOr: ops.INPLACE_OR,
    ast.BitAnd: ops.INPLACE_AND,
    ast.BitXor: ops.INPLACE_XOR,
    ast.FloorDiv: ops.INPLACE_FLOOR_DIVIDE,
    ast.MatMult: ops.INPLACE_MATRIX_MULTIPLY
})

compare_operations = misc.dict_to_switch({
    ast.Eq: (ops.COMPARE_OP, 2),
    ast.NotEq: (ops.COMPARE_OP, 3),
    ast.Lt: (ops.COMPARE_OP, 0),
    ast.LtE: (ops.COMPARE_OP, 1),
    ast.Gt: (ops.COMPARE_OP, 4),
    ast.GtE: (ops.COMPARE_OP, 5),
    ast.In: (ops.CONTAINS_OP, 0),
    ast.NotIn: (ops.CONTAINS_OP, 1),
    ast.Is: (ops.IS_OP, 0),
    ast.IsNot: (ops.IS_OP, 1)
})


class __extend__(ast.AST):
    _literal_type = False

class __extend__(
        ast.Constant,
        ast.Tuple,
        ast.List,
        ast.ListComp,
        ast.Dict,
        ast.DictComp,
        ast.Set,
        ast.SetComp,
        ast.GeneratorExp,
        ast.JoinedStr,
        ast.FormattedValue
    ):
    _literal_type = True

class __extend__(ast.GeneratorExp):

    def build_container_and_load_iter(self, codegen):
        codegen.comprehension_load_iter()

    def get_generators(self):
        return self.generators

    def accept_comp_iteration(self, codegen, index):
        self.elt.walkabout(codegen)
        codegen.update_position(self.elt)
        codegen.emit_op(ops.YIELD_VALUE)
        codegen.emit_op(ops.POP_TOP)


class __extend__(ast.ListComp):

    def build_container_and_load_iter(self, codegen):
        single = False
        if len(self.generators) == 1:
            gen, = self.generators
            assert isinstance(gen, ast.comprehension)
            if not gen.ifs:
                single = True
        if single:
            codegen.comprehension_load_iter()
            codegen.emit_op(ops.BUILD_LIST_FROM_ARG)
        else:
            codegen.emit_op_arg(ops.BUILD_LIST, 0)
            codegen.comprehension_load_iter()

    def get_generators(self):
        return self.generators

    def accept_comp_iteration(self, codegen, index):
        self.elt.walkabout(codegen)
        codegen.update_position(self.elt)
        codegen.emit_op_arg(ops.LIST_APPEND, index + 1)


class __extend__(ast.SetComp):

    def build_container_and_load_iter(self, codegen):
        codegen.emit_op_arg(ops.BUILD_SET, 0)
        codegen.comprehension_load_iter()

    def get_generators(self):
        return self.generators

    def accept_comp_iteration(self, codegen, index):
        self.elt.walkabout(codegen)
        codegen.update_position(self.elt)
        codegen.emit_op_arg(ops.SET_ADD, index + 1)


class __extend__(ast.DictComp):

    def build_container_and_load_iter(self, codegen):
        codegen.emit_op_arg(ops.BUILD_MAP, 0)
        codegen.comprehension_load_iter()

    def get_generators(self):
        return self.generators

    def accept_comp_iteration(self, codegen, index):
        self.key.walkabout(codegen)
        self.value.walkabout(codegen)
        codegen.update_position((self.key.lineno, self.value.end_lineno,
                                 self.key.col_offset, self.value.end_col_offset))
        codegen.emit_op_arg(ops.MAP_ADD, index + 1)


# These are frame blocks.
fblock_kind_to_str = []
for i, name in enumerate("F_WHILE_LOOP F_FOR_LOOP F_TRY_EXCEPT F_FINALLY_TRY F_FINALLY_END F_WITH F_ASYNC_WITH F_HANDLER_CLEANUP F_POP_VALUE F_EXCEPTION_HANDLER F_EXCEPTION_GROUP_HANDLER".split()):
    globals()[name] = i
    fblock_kind_to_str.append(name)
del name, i


class FrameBlockInfo(object):
    def __init__(self, kind, block, end, datum):
        self.kind = kind
        self.block = block
        self.end = end
        self.datum = datum # an ast node needed for specific kinds of blocks

    def __repr__(self):
        # for debugging
        return "<FrameBlockInfo kind=%s block=%s end=%s>" % (fblock_kind_to_str[self.kind], self.block, self.end)


def _get_positions_for_expr(node):
    return (
        node.lineno,
        node.end_lineno,
        node.col_offset,
        node.end_col_offset,
    )

def _start_position_at_attr(node, attr_lookup):
    # mirrors CPython's update_start_location_to_match_attr(): a method call
    # written across several lines is reported from the method name onwards,
    # a single-line one from the start of the whole expression
    lineno = node.lineno
    end_lineno = node.end_lineno
    col_offset = node.col_offset
    end_col_offset = node.end_col_offset
    if lineno != attr_lookup.end_lineno:
        lineno = attr_lookup.end_lineno
        attr_len = len(attr_lookup.attr)
        if attr_len <= attr_lookup.end_col_offset:
            col_offset = attr_lookup.end_col_offset - attr_len
        else:
            # a hand-built AST, drop the columns rather than invent them
            col_offset = -1
            end_col_offset = -1
        if end_lineno < lineno:
            end_lineno = lineno
        if lineno == end_lineno and end_col_offset < col_offset:
            end_col_offset = col_offset
    return (lineno, end_lineno, col_offset, end_col_offset)

def update_pos_expr(func):
    def updater(self, expr):
        assert isinstance(expr, ast.expr)
        if expr.lineno > 0:
            new_position_info = _get_positions_for_expr(expr)
        else:
            new_position_info = (-1,) * 4
        old_position_info = self.position_info
        self.position_info = new_position_info
        try:
            return func(self, expr)
        finally:
            self.position_info = old_position_info
    updater.func_name = func.func_name + "_pos_updater"
    return updater

def update_pos_pattern(func):
    def updater(self, pattern):
        assert isinstance(pattern, ast.pattern)
        old_position_info = self.update_position(pattern)
        try:
            return func(self, pattern)
        finally:
            self.position_info = old_position_info
    updater.func_name = func.func_name + "_pos_updater"
    return updater


class PythonCodeGenerator(assemble.PythonCodeMaker):
    """Base code generator.

    A subclass of this is created for every scope to be compiled.  It walks
    across the AST tree generating bytecode as needed.
    """

    def __init__(self, space, name, tree, lineno, symbols, compile_info,
                 qualname):
        self.scope = symbols.find_scope(tree)
        assemble.PythonCodeMaker.__init__(self, space, name, lineno,
                                          self.scope, compile_info)
        self.symbols = symbols
        self.frame_blocks = []
        self.interactive = False
        self.temporary_name_counter = 1
        # PEP 709: names forced to fast locals while compiling an inlined
        # comprehension in a non-function scope (CPython's u_fasthidden), and
        # names forced to globals (a name used by a comprehension that only
        # became a local of this scope through another inlined comprehension
        # keeps resolving as a global, per the comprehension's own symtable)
        self.fasthidden = {}
        self.forced_globals = {}
        self.qualname = qualname
        self._allow_top_level_await = compile_info.flags & consts.PyCF_ALLOW_TOP_LEVEL_AWAIT
        self._compile(tree)

    def _compile(self, tree):
        """Override in subclasses to compile a scope."""
        raise NotImplementedError

    def sub_scope(self, kind, name, node, lineno):
        """Convenience function for compiling a sub scope."""
        if self.scope.lookup(name) == symtable.SCOPE_GLOBAL_EXPLICIT:
            qualname = name
        elif self.qualname:
            if isinstance(self.scope, symtable.AnnotationScope):
                # PEP 695: annotation scopes are "invisible" in qualnames
                qualname = self.qualname
            elif isinstance(self.scope, symtable.FunctionScope):
                qualname = '%s.<locals>.%s' % (self.qualname, name)
            else:
                qualname = '%s.%s' % (self.qualname, name)
        else:
            qualname = name
        generator = kind(self.space, name, node, lineno, self.symbols,
                         self.compile_info, qualname)
        return generator.assemble(), qualname

    def push_frame_block(self, kind, block, end=None, datum=None):
        self.frame_blocks.append(FrameBlockInfo(kind, block, end, datum))

    def pop_frame_block(self, kind, block):
        fblock = self.frame_blocks.pop()
        assert fblock.kind == kind and fblock.block is block, \
            "mismatched frame blocks"

    def unwind_fblock(self, fblock, preserve_tos):
        """ Unwind a frame block.  If preserve_tos is true, the TOS before
        popping the blocks will be restored afterwards, unless another return,
        break or continue is found. In which case, the TOS will be popped."""

        kind = fblock.kind
        if kind == F_FOR_LOOP:
            if preserve_tos:
                self.emit_op(ops.ROT_TWO)
            self.emit_op(ops.POP_TOP) # pop iterator
        elif kind == F_WHILE_LOOP or kind == F_EXCEPTION_HANDLER or kind == F_EXCEPTION_GROUP_HANDLER:
            pass
        elif kind == F_TRY_EXCEPT:
            self.emit_op(_POP_BLOCK)
        elif kind == F_FINALLY_TRY:
            self.emit_op(_POP_BLOCK)
            if preserve_tos:
                self.push_frame_block(F_POP_VALUE, None)
            # emit the finally block, restoring the line number when done
            tr = fblock.datum
            if isinstance(tr, ast.Try):
                finalbody = tr.finalbody
            else:
                assert isinstance(tr, ast.TryStar)
                finalbody = tr.finalbody
            assert finalbody
            self._visit_body(finalbody)
            if preserve_tos:
                self.pop_frame_block(F_POP_VALUE, None)
            self.no_position_info() # make the unwind be artificial
        elif kind == F_FINALLY_END:
            # new-mode stack: [..., prev_exc, exc] (placed by PUSH_EXC_INFO).
            # POP_EXCEPT pops prev_exc from value stack (-1 effect).
            if preserve_tos:
                self.emit_op(ops.ROT_THREE)  # [..., prev_exc, exc, tos] -> [..., tos, prev_exc, exc]
            self.emit_op(ops.POP_TOP)        # pop exc
            self.emit_op(_POP_BLOCK)         # end the outer_cleanup scope of the finally body
            self.emit_op(ops.POP_EXCEPT)     # pop prev_exc, restore sys.exc_info

        elif kind == F_WITH or kind == F_ASYNC_WITH:
            node = fblock.datum
            assert isinstance(node, ast.withitem)
            # end the with-body scope, so that the with's cleanup handler
            # doesn't catch an exception raised by __exit__ below
            self.emit_op(_POP_BLOCK)
            self.update_position(node.context_expr)
            if preserve_tos:
                self.emit_op(ops.ROT_TWO)
            self.call_exit_with_nones()
            if kind == F_ASYNC_WITH:
                self.emit_op_arg(ops.GET_AWAITABLE, 2)
                self.load_const(self.space.w_None)
                self.emit_op(ops.YIELD_FROM)
            self.emit_op(ops.POP_TOP)
            self.no_position_info()
        elif kind == F_HANDLER_CLEANUP:
            self.emit_op(_POP_BLOCK)  # end inner cleanup scope (SETUP_CLEANUP cleanup_end)
            self.emit_op(_POP_BLOCK)  # end outer cleanup scope (SETUP_CLEANUP outer_cleanup)
            # new-mode: prev_exc is on value stack below tos (if preserve_tos)
            if preserve_tos:
                self.emit_op(ops.ROT_TWO)  # bring prev_exc to TOS
            self.emit_op(ops.POP_EXCEPT)   # pop prev_exc, restore sys.exc_info
            if fblock.datum:
                self.load_const(self.space.w_None)
                excepthandler = fblock.datum
                assert isinstance(excepthandler, ast.ExceptHandler)
                self.name_op(excepthandler.name, ast.Store, excepthandler)
                self.name_op(excepthandler.name, ast.Del, excepthandler)
        elif kind == F_POP_VALUE:
            if preserve_tos:
                self.emit_op(ops.ROT_TWO)
            self.emit_op(ops.POP_TOP)
        else:
            assert 0, "unreachable"

    def unwind_fblock_stack(self, preserve_tos, cause, find_loop_block=False):
        """ Unwind block stack. If find_loop_block is True, return the first
        loop block, otherwise return None. """
        # XXX This is a bit ridiculous, but we really need to remove the
        # blocks and then re-add them for the benefit of unwinding a try with
        # a finally block, which will emit the code of the finally block in
        # situ, which might then do more unwinding!
        if not self.frame_blocks:
            return None
        fblock_top = self.frame_blocks[-1]
        if find_loop_block and (fblock_top.kind == F_WHILE_LOOP
                or fblock_top.kind == F_FOR_LOOP):
            return fblock_top
        fblock = self.frame_blocks.pop()
        if fblock.kind == F_EXCEPTION_GROUP_HANDLER:
            if isinstance(cause, ast.Return):
                self.error("'return' cannot appear in an except* block", cause)
            elif isinstance(cause, ast.Break):
                self.error("'break' cannot appear in an except* block", cause)
            else:
                assert isinstance(cause, ast.Continue)
                self.error("'continue' cannot appear in an except* block", cause)
        self.unwind_fblock(fblock, preserve_tos)
        res = self.unwind_fblock_stack(preserve_tos, cause, find_loop_block)
        self.frame_blocks.append(fblock)
        return res

    def error(self, msg, node):
        # NB: SyntaxError's offset is 1-based!
        raise SyntaxError.fromast(msg, node, filename=self.compile_info.filename)

    def name_op(self, identifier, ctx, node):
        """Generate an operation appropriate for the scope of the identifier."""
        # node is used only for the possible syntax error
        self.check_forbidden_name(identifier, node, ctx)

        if self.fasthidden.get(identifier, False):
            self.emit_op_arg(name_ops_fast(ctx),
                             self.add_name(self.var_names, identifier))
            return
        if self.forced_globals.get(identifier, False):
            self.emit_op_arg(name_ops_global(ctx),
                             self.add_name(self.names, identifier))
            return

        scope = self.scope.lookup(identifier)
        op = ops.NOP
        container = self.names
        if scope == symtable.SCOPE_LOCAL:
            if self.scope.can_be_optimized:
                container = self.var_names
                op = name_ops_fast(ctx)
        elif scope == symtable.SCOPE_FREE:
            op = name_ops_deref(ctx)
            if op == ops.LOAD_DEREF and isinstance(self, ClassCodeGenerator):
                op = ops.LOAD_CLASSDEREF
            container = self.free_vars
        elif scope == symtable.SCOPE_CELL:
            op = name_ops_deref(ctx)
            container = self.cell_vars
        elif scope == symtable.SCOPE_GLOBAL_IMPLICIT:
            if self.scope.optimized:
                op = name_ops_global(ctx)
        elif scope == symtable.SCOPE_GLOBAL_EXPLICIT:
            op = name_ops_global(ctx)
        if op == ops.NOP:
            op = name_ops_default(ctx)
        self.emit_op_arg(op, self.add_name(container, identifier))

    def possible_docstring(self, node):
        if isinstance(node, ast.Expr) and self.compile_info.optimize < 2:
            expr_value = node.value
            if isinstance(expr_value, ast.Constant) and self.space.isinstance_w(expr_value.value, self.space.w_unicode):
                return expr_value
        return None

    def ensure_docstring_constant(self, body):
        # If there's a docstring, store it as the first constant.
        if body:
            doc_expr = self.possible_docstring(body[0])
        else:
            doc_expr = None
        if doc_expr is not None:
            self.add_const(doc_expr.value)
            self.scope.doc_removable = True
            return True
        else:
            self.add_const(self.space.w_None)
            return False

    def _get_code_flags(self):
        return 0

    def _check_async_function(self):
        """Returns true if 'await' is allowed."""
        return False

    def _handle_body(self, body):
        """Compile a list of statements, handling doc strings if needed."""
        if body:
            start = 0
            doc_expr = self.possible_docstring(body[0])
            if doc_expr is not None:
                start = 1
                doc_expr.walkabout(self)
                if doc_expr.lineno > 0:
                    self.update_position(doc_expr)
                self.name_op("__doc__", ast.Store, doc_expr)
                self.scope.doc_removable = True
            self._visit_body(body, start)
            return True
        else:
            return False

    def _maybe_setup_annotations(self):
        # if the scope contained an annotated variable assignment,
        # this will emit the requisite SETUP_ANNOTATIONS
        if self.scope.contains_annotated and not isinstance(self, AbstractFunctionCodeGenerator):
            return self.emit_op(ops.SETUP_ANNOTATIONS)

    def call_exit_with_nones(self):
        self.load_const(self.space.w_None)
        self.emit_op(ops.DUP_TOP)
        self.emit_op(ops.DUP_TOP)
        self.emit_op_arg(ops.CALL_FUNCTION, 3)

    def visit_Module(self, mod):
        self._handle_body(mod.body)

    def visit_Interactive(self, mod):
        self.interactive = True
        self._visit_body(mod.body)

    def visit_Expression(self, mod):
        self.add_none_to_final_return = False
        mod.body.walkabout(self)

    def _visit_body(self, body, start=0):
        if body is None:
            return
        for i in range(start, len(body)):
            stmt = body[i]
            if stmt is not None:
                assert isinstance(stmt, ast.stmt)
                if stmt.lineno > 0:
                    self.update_position(stmt)
                stmt.walkabout(self)

    def _make_function(self, code, oparg=0, qualname=None):
        """Emit the opcodes to turn a code object into a function."""
        w_qualname = self.space.newtext(qualname or code.co_name)
        if code.co_freevars:
            oparg = oparg | 0x08
            # Load cell and free vars to pass on.
            for free in code.co_freevars:
                free_scope = self.scope.lookup(free)
                if free_scope in (symtable.SCOPE_CELL,
                                  symtable.SCOPE_CELL_CLASS):
                    index = self.cell_vars[free]
                else:
                    index = self.free_vars[free]
                self.emit_op_arg(ops.LOAD_CLOSURE, index)
            self.emit_op_arg(ops.BUILD_TUPLE, len(code.co_freevars))
        self.load_const(code)
        self.emit_op_arg(ops.MAKE_FUNCTION, oparg)

    def _visit_kwonlydefaults(self, args):
        defaults = 0
        keys_w = []
        for i, default in enumerate(args.kw_defaults):
            if default:
                kwonly = args.kwonlyargs[i]
                assert isinstance(kwonly, ast.arg)
                mangled = self.scope.mangle(kwonly.arg)
                keys_w.append(self.space.newtext(mangled))
                default.walkabout(self)
                defaults += 1
        if keys_w:
            w_tup = self.space.newtuple(keys_w)
            self.load_const(w_tup)
            self.emit_op_arg(ops.BUILD_CONST_KEY_MAP, len(keys_w))
        return defaults

    def _visit_arg_annotation(self, name, ann, names, can_be_starred=False):
        if ann:
            if can_be_starred and isinstance(ann, ast.Starred):
                ann.value.walkabout(self)
                self.emit_op_arg(ops.UNPACK_SEQUENCE, 1)
            else:
                ann.walkabout(self)
            names.append(self.scope.mangle(name))

    def _visit_arg_annotations(self, args, names):
        if args:
            for arg in args:
                assert isinstance(arg, ast.arg)
                self._visit_arg_annotation(arg.arg, arg.annotation, names)

    @specialize.argtype(1)
    def _visit_annotations(self, func, args, returns):
        space = self.space
        names = []
        self._visit_arg_annotations(args.posonlyargs, names)
        self._visit_arg_annotations(args.args, names)
        vararg = args.vararg
        if vararg:
            self._visit_arg_annotation(vararg.arg, vararg.annotation,
                                       names, can_be_starred=True)
        self._visit_arg_annotations(args.kwonlyargs, names)
        kwarg = args.kwarg
        if kwarg:
            self._visit_arg_annotation(kwarg.arg, kwarg.annotation,
                                       names)
        self._visit_arg_annotation("return", returns, names)
        l = len(names)
        if l:
            if l > 65534:
                self.error("too many annotations", func)
            w_tup = space.newtuple([space.newtext(name) for name in names])
            self.load_const(w_tup)
            self.emit_op_arg(ops.BUILD_CONST_KEY_MAP, l)
        return l

    def _visit_defaults(self, defaults):
        assert len(defaults) > 0
        w_tup = self._tuple_of_consts(defaults)
        if w_tup:
            self.update_position(defaults[-1])
            self.load_const(w_tup)
        else:
            self.visit_sequence(defaults)
            self.emit_op_arg(ops.BUILD_TUPLE, len(defaults))

    @specialize.argtype(1)
    def _visit_function(self, func):
        # Load decorators first, but apply them after the function is created.
        if func.decorator_list:
            for dec in func.decorator_list:
                if dec.lineno > 0:
                    self.update_position(dec)
                dec.walkabout(self)

        if func.lineno > 0:
            self.update_position(func)

        args = func.args
        assert isinstance(args, ast.arguments)

        # PEP 695: check if this is a generic function
        is_generic = bool(func.type_params)

        if is_generic:
            # Get the TypeParamsNode stored by symtable
            type_params_node = self.symbols.type_params_nodes[func]

            # 1. Compile defaults in OUTER scope. This ensures defaults are evaluated
            # BEFORE entering the type params scope, so they cannot see type parameters
            # (e.g., T=1; def f[T](x=T): pass -> x should be 1)
            num_typeparam_args = 0
            if args.defaults is not None and len(args.defaults):
                num_typeparam_args += 1
                self._visit_defaults(args.defaults)
            if args.kwonlyargs:
                kw_default_count = self._visit_kwonlydefaults(args)
                num_typeparam_args += kw_default_count > 0

            # 2. Create the type params wrapper function
            code, qualname = self.sub_scope(GenericFunctionTypeParamsCodeGenerator,
                                            func.name, type_params_node, func.lineno)
            self._make_function(code, qualname=qualname)

            # 3. Rotate wrapper under the defaults for the call
            if num_typeparam_args:
                self.emit_op(ops.ROT_THREE if num_typeparam_args == 2 else ops.ROT_TWO)

            # 4. Call wrapper with defaults as args
            self.emit_op_arg(ops.CALL_FUNCTION, num_typeparam_args)
        else:
            # Non-generic: compile defaults here, then use shared helper
            funcflags = 0
            if args.defaults is not None and len(args.defaults):
                self._visit_defaults(args.defaults)
                funcflags |= 0x01
            if args.kwonlyargs:
                kw_default_count = self._visit_kwonlydefaults(args)
                if kw_default_count:
                    funcflags |= 0x02
            self._make_function_body(func, funcflags)

        # Apply decorators (same for both generic and non-generic)
        if func.decorator_list:
            n = len(func.decorator_list)
            for i in range(n):
                self.update_position(func.decorator_list[n - 1 - i])
                self.emit_op_arg(ops.CALL_FUNCTION, 1)
            self.update_position(func)
        self.name_op(func.name, ast.Store, func)

    @specialize.argtype(1)
    def _make_function_body(self, func, funcflags):
        """Compile annotations and function body.

        Takes funcflags for defaults (0x01 for positional, 0x02 for kw-only).
        The caller is responsible for compiling/loading defaults
        onto the stack before calling this method.
        """
        num_annotations = self._visit_annotations(func, func.args, func.returns)
        if num_annotations:
            funcflags |= 0x04

        code_generator = FunctionCodeGenerator if isinstance(func, ast.FunctionDef) else AsyncFunctionCodeGenerator
        code, qualname = self.sub_scope(code_generator, func.name, func, func.lineno)
        self._make_function(code, funcflags, qualname=qualname)

    visit_FunctionDef = _visit_function
    visit_AsyncFunctionDef = _visit_function

    @update_pos_expr
    def visit_Lambda(self, lam):
        args = lam.args
        assert isinstance(args, ast.arguments)

        oparg = 0
        if args.defaults is not None and len(args.defaults):
            oparg = oparg | 0x01
            self._visit_defaults(args.defaults)

        if args.kwonlyargs:
            kw_default_count = self._visit_kwonlydefaults(args)
            if kw_default_count:
                oparg = oparg | 0x02
        code, qualname = self.sub_scope(
            LambdaCodeGenerator, "<lambda>", lam, lam.lineno)
        self._make_function(code, oparg, qualname=qualname)

    def visit_ClassDef(self, cls):
        self.visit_sequence(cls.decorator_list)

        # PEP 695: check if this is a generic class
        is_generic = bool(cls.type_params)

        if is_generic:
            # Get the TypeParamsNode stored by symtable
            type_params_node = self.symbols.type_params_nodes[cls]
            # Compile the type params wrapper which creates the inner class
            code, qualname = self.sub_scope(GenericClassTypeParamsCodeGenerator,
                                            cls.name, type_params_node, cls.lineno)
            self._make_function(code, qualname=qualname)
            # Call to get the class with __type_params__ set
            self.emit_op_arg(ops.CALL_FUNCTION, 0)
        else:
            # Non-generic: compile class directly using shared helper
            self._make_class_body(cls)

        # Apply decorators (same for both)
        if cls.decorator_list:
            n = len(cls.decorator_list)
            for i in range(n):
                self.update_position(cls.decorator_list[n - 1 - i])
                self.emit_op_arg(ops.CALL_FUNCTION, 1)
            self.update_position(cls)
        # Store into <name>
        self.name_op(cls.name, ast.Store, cls)

    def _make_class_body(self, cls, bases=None):
        """Compile class body and call __build_class__. Shared by generic and non-generic paths.
        Takes an optional list of base class nodes. If None, uses cls.bases.
        """
        # 1. compile the class body into a code object
        code, qualname = self.sub_scope(
            ClassCodeGenerator, cls.name, cls, cls.lineno)
        # 2. load the 'build_class' function
        self.emit_op(ops.LOAD_BUILD_CLASS)
        # 3. load a function (or closure) made from the code object
        self._make_function(code, qualname=qualname)
        # 4. load class name
        self.load_const(self.space.newtext(cls.name))
        # 5. generate the rest of the code for the call
        self._make_call(2, bases or cls.bases, cls.keywords)

    def visit_AugAssign(self, assign):
        target = assign.target
        if isinstance(target, ast.Attribute):
            self.check_forbidden_name(target.attr, target)
            target.value.walkabout(self)
            self.emit_op(ops.DUP_TOP)
            attr_col = target.end_col_offset - len(target.attr)
            attr_position = (target.end_lineno, target.end_lineno, attr_col, target.end_col_offset)
            self.update_position(attr_position)
            self.emit_op_name(ops.LOAD_ATTR, self.names, target.attr)
            assign.value.walkabout(self)
            self.emit_op(inplace_operations(assign.op))
            self.emit_op(ops.ROT_TWO)
            self.emit_op_name(ops.STORE_ATTR, self.names, target.attr)
        elif isinstance(target, ast.Subscript):
            target.value.walkabout(self)
            target.slice.walkabout(self)
            self.emit_op(ops.DUP_TOP_TWO)
            self.emit_op(ops.BINARY_SUBSCR)
            assign.value.walkabout(self)
            self.emit_op(inplace_operations(assign.op))
            self.emit_op(ops.ROT_THREE)
            self.emit_op(ops.STORE_SUBSCR)
        elif isinstance(target, ast.Name):
            self.name_op(target.id, ast.Load, target)
            assign.value.walkabout(self)
            self.emit_op(inplace_operations(assign.op))
            self.name_op(target.id, ast.Store, target)
        else:
            self.error("illegal expression for augmented assignment", assign)

    def _assert_test_always_true(self, test):
        if isinstance(test, ast.Tuple):
            return len(test.elts) > 0
        if (isinstance(test, ast.Constant) and
                self.space.isinstance_w(test.value, self.space.w_tuple)):
            return self.space.len_w(test.value) > 0
        return False

    def visit_Assert(self, asrt):
        if self._assert_test_always_true(asrt.test):
            misc.syntax_warning(
                self.space,
                "assertion is always true, perhaps remove parentheses?",
                self.compile_info.filename,
                asrt.lineno,
                asrt.col_offset
            )
        if self.compile_info.optimize >= 1:
            return
        assert self.compile_info.optimize == 0
        test_constant = asrt.test.as_constant_truth(
            self.space, self.compile_info)
        if test_constant == optimize.CONST_FALSE:
            self.emit_line_tracing_nop()
            end = None
        else:
            end = self.new_block()
            asrt.test.accept_jump_if(self, True, end)
        self.emit_op(ops.LOAD_ASSERTION_ERROR)
        if asrt.msg:
            asrt.msg.walkabout(self)
            self.emit_op_arg(ops.CALL_FUNCTION, 1)
        # the traceback caret should point at the assert condition
        self.update_position(asrt.test)
        self.emit_op_arg(ops.RAISE_VARARGS, 1)
        if end is not None:
            self.use_next_block(end)

    def _binop(self, op):
        return binary_operations(op)

    @update_pos_expr
    def visit_BinOp(self, binop):
        binop.left.walkabout(self)
        binop.right.walkabout(self)
        self.emit_op(self._binop(binop.op))

    def visit_Return(self, ret):
        if ret.value is not None and self.scope.is_coroutine and self.scope.is_generator:
            self.error("'return' with value in async generator", ret)
        preserve_tos = ret.value is not None and not isinstance(ret.value, ast.Constant)
        if preserve_tos:
            ret.value.walkabout(self)
        elif ret.value:
            self.emit_line_tracing_nop(ret.value)
        self.emit_line_tracing_nop(ret)
        self.unwind_fblock_stack(preserve_tos, ret)
        if ret.value is None:
            self.load_const(self.space.w_None)
        elif not preserve_tos:
            value = ret.value
            assert isinstance(value, ast.Constant)
            # not using walkabout here because that might mess up line numbers
            # if there is a finally block
            self.load_const(value.value)
        if not isinstance(self, AbstractFunctionCodeGenerator):
            self.error("'return' outside function", ret)
        self.emit_op(ops.RETURN_VALUE)

    def visit_Delete(self, delete):
        self.visit_sequence(delete.targets)

    def visit_If(self, if_):
        end = self.new_block()
        saved_depth = self._stack_depth  # break/return/continue in body can corrupt
        test_constant = if_.test.as_constant_truth(
            self.space, self.compile_info)
        if test_constant == optimize.CONST_FALSE:
            self.emit_line_tracing_nop()
            with self.all_dead_code():
                self._visit_body(if_.body)
            self._visit_body(if_.orelse)
        elif test_constant == optimize.CONST_TRUE:
            self.emit_line_tracing_nop()
            self._visit_body(if_.body)
            with self.all_dead_code():
                self._visit_body(if_.orelse)
        else:
            if if_.orelse:
                otherwise = self.new_block()
            else:
                otherwise = end
            if_.test.accept_jump_if(self, False, otherwise)
            self._visit_body(if_.body)
            if if_.orelse:
                self.emit_jump_noline(ops.JUMP_FORWARD, end)
                self.use_next_block(otherwise)
                self._stack_depth = saved_depth
                self._visit_body(if_.orelse)
        self.use_next_block(end)
        self._stack_depth = saved_depth

    def visit_Break(self, br):
        self.emit_line_tracing_nop()
        loop_fblock = self.unwind_fblock_stack(False, br, find_loop_block=True)
        if loop_fblock is None:
            self.error("'break' not properly in loop", br)
        self.unwind_fblock(loop_fblock, False)
        assert loop_fblock.end is not None
        self.emit_jump(ops.JUMP_ABSOLUTE, loop_fblock.end)

    def visit_Continue(self, cont):
        self.emit_line_tracing_nop()
        loop_fblock = self.unwind_fblock_stack(False, cont, find_loop_block=True)
        if loop_fblock is None:
            self.error("'continue' not properly in loop", cont)
        self.emit_jump(ops.JUMP_ABSOLUTE, loop_fblock.block)

    def visit_For(self, fr):
        start = self.new_block()
        cleanup = self.new_block()
        end = self.new_block()
        # self.emit_jump(ops.SETUP_LOOP, end)
        self.push_frame_block(F_FOR_LOOP, start, end)
        saved_depth = self._stack_depth
        fr.iter.walkabout(self)
        # walkabout() (via update_pos_expr) restores position_info to
        # whatever it was before visiting fr.iter, so GET_ITER/FOR_ITER
        # need their own explicit update to keep the iterable's position
        # (matching CPython) instead of inheriting the whole for-loop's.
        self.update_position(fr.iter)
        self.emit_op(ops.GET_ITER)
        self.use_next_block(start)
        self.emit_jump(ops.FOR_ITER, cleanup)
        fr.target.walkabout(self)
        self._visit_body(fr.body)
        self.no_position_info()
        self.emit_jump(ops.JUMP_ABSOLUTE, start)
        self.use_next_block(cleanup)
        # Restore: FOR_ITER exhaustion pops the iterator; depth is back to pre-loop.
        self._stack_depth = saved_depth
        self.pop_frame_block(F_FOR_LOOP, start)
        self._visit_body(fr.orelse)
        self.use_next_block(end)

    def visit_AsyncFor(self, fr):
        if not self._check_async_function():
            self.error("'async for' outside async function", fr)
        b_start = self.new_block()
        b_except = self.new_block()
        b_reraise = self.new_block()
        b_end = self.new_block()

        fr.iter.walkabout(self)
        # see the comment in visit_For about restoring the iterable's
        # position after walkabout() undoes it
        self.update_position(fr.iter)
        self.emit_op(ops.GET_AITER)

        self.use_next_block(b_start)
        self.push_frame_block(F_FOR_LOOP, b_start, b_end)

        b_anext = self.use_next_block()
        b_after_yield = self.new_block()
        # Narrow SETUP_FINALLY/POP_BLOCK pair covering only GET_ANEXT/YIELD_FROM.
        # The inner scope overrides any enclosing SETUP_WITH/SETUP_ASYNC_WITH for
        # these two instructions, routing StopAsyncIteration to b_except.
        self.emit_jump(_SETUP_FINALLY, b_except)
        self.emit_op(ops.GET_ANEXT)
        self.load_const(self.space.w_None)
        self.emit_op(ops.YIELD_FROM)
        self.emit_op(_POP_BLOCK)
        self.use_next_block(b_after_yield)
        fr.target.walkabout(self)
        self._visit_body(fr.body)
        self.no_position_info()
        self.emit_jump(ops.JUMP_ABSOLUTE, b_start)
        self.pop_frame_block(F_FOR_LOOP, b_start)

        self._emit_async_for_handler(b_except, b_reraise, b_end,
                                     position_node=fr.iter, orelse=fr.orelse)

    def _emit_async_for_handler(self, b_except, b_reraise, b_end,
                                position_node=None, orelse=None):
        """Emit the StopAsyncIteration-checking exception handler block shared
        by visit_AsyncFor and _comp_async_generator.

        Covers: use_next_block(b_except) ... use_next_block(b_end).
        position_node: if given, update source position before PUSH_EXC_INFO.
        orelse: if given, visit those nodes before jumping to b_end."""
        # Exception table handler for GET_ANEXT / YIELD_FROM.
        # Entry stack (from table dispatch): [..., aiter, w_exc].
        self.use_next_block(b_except)
        if position_node is not None:
            self.update_position(position_node)
        self.emit_op(ops.PUSH_EXC_INFO)
        # Stack: [..., aiter, w_prev, w_exc]
        # StopAsyncIteration is a builtin; emit LOAD_GLOBAL directly because
        # this name is not in the scope table (user code never wrote it).
        self.emit_op_arg(ops.LOAD_GLOBAL, self.add_name(self.names, "StopAsyncIteration"))
        self.emit_op(ops.CHECK_EXC_MATCH)
        self.emit_jump(ops.POP_JUMP_IF_FALSE, b_reraise)
        # StopAsyncIteration: normal end of iteration.
        self.emit_op(ops.POP_TOP)    # pop w_exc
        self.emit_op(ops.POP_EXCEPT) # pop w_prev, restore sys.exc_info
        self.emit_op(ops.POP_TOP)    # pop aiter
        if orelse is not None:
            self._visit_body(orelse)
        self.emit_jump(ops.JUMP_ABSOLUTE, b_end)

        # Non-StopAsyncIteration: re-raise into the enclosing handler.
        # Stack: [..., aiter, prev, exc].  Restore sys.exc_info (POP_EXCEPT
        # on prev), drop aiter, then RERAISE 0 with just exc on top.  Use
        # ROT_THREE to move exc below aiter+prev, POP_EXCEPT prev, POP_TOP
        # aiter, RERAISE 0 exc.
        self.use_next_block(b_reraise)
        self.emit_op(ops.ROT_THREE)  # [aiter, prev, exc] -> [exc, aiter, prev]
        self.emit_op(ops.POP_EXCEPT)  # pop prev, restore sys.exc_info
        self.emit_op(ops.POP_TOP)     # pop aiter
        self.emit_op_arg(ops.RERAISE, 0)

        self.use_next_block(b_end)

    def visit_While(self, wh):
        test_constant = wh.test.as_constant_truth(self.space, self.compile_info)
        if test_constant == optimize.CONST_FALSE:
            self.emit_line_tracing_nop()
            with self.all_dead_code():
                end = self.new_block()
                loop = self.new_block()
                self.push_frame_block(F_WHILE_LOOP, loop, end)
                self._visit_body(wh.body)
                self.pop_frame_block(F_WHILE_LOOP, loop)
            self._visit_body(wh.orelse)
        else:
            end = self.new_block()
            anchor = None
            if test_constant == optimize.CONST_NOT_CONST:
                anchor = self.new_block()
            loop = self.new_block()
            self.push_frame_block(F_WHILE_LOOP, loop, end)
            self.use_next_block(loop)
            if test_constant == optimize.CONST_NOT_CONST:
                wh.test.accept_jump_if(self, False, anchor)
            else:
                self.emit_line_tracing_nop()
            self._visit_body(wh.body)
            self.no_position_info()
            self.emit_jump(ops.JUMP_ABSOLUTE, loop)
            if test_constant == optimize.CONST_NOT_CONST:
                self.use_next_block(anchor)
            self.pop_frame_block(F_WHILE_LOOP, loop)
            self._visit_body(wh.orelse)
            self.use_next_block(end)

    def _visit_try_except(self, tr):
        # copies CPython compiler_try_except (compile.c)
        #
        #   try_body              ; table: body -> exc          (lasti=False)
        #   [orelse]
        #   JUMP_FORWARD end      ; skip handlers
        #   <exc handler entry>
        #   SETUP_CLEANUP outer_cleanup
        #   PUSH_EXC_INFO                                       ; stack: [prev, exc]
        #   (for each handler i:)
        #     check_i             ; table entry i: check + STORE -> outer_cleanup (lasti=True)
        #     body_i              ; table: body_i -> inner_cleanup_i (lasti=True)
        #     POP_EXCEPT; LOAD None; STORE name; DEL name; JUMP end
        #     inner_cleanup_i:    ; stack [prev, lasti, exc]
        #        LOAD None; STORE name; DEL name
        #        RERAISE 1
        #   no_match:
        #     RERAISE 0                                        ; caught by outer_cleanup
        #   outer_cleanup:        ; stack [prev, lasti, exc]
        #     COPY 3; POP_EXCEPT; RERAISE 1
        #   end:
        body = self.new_block()
        exc = self.new_block()
        end = self.new_block()
        outer_cleanup = self.new_block()
        saved_depth = self._stack_depth
        body = self.use_next_block(body)
        self.emit_jump(_SETUP_FINALLY, exc)  # open try-body scope; seeds exc.forced_initial_depth
        self.push_frame_block(F_TRY_EXCEPT, body)
        self._visit_body(tr.body)
        self.pop_frame_block(F_TRY_EXCEPT, body)
        self.no_position_info()
        self.emit_op(_POP_BLOCK)  # close try-body scope
        self._visit_body(tr.orelse)
        self.emit_jump_noline(ops.JUMP_FORWARD, end)
        self.use_next_block(exc)
        # stack: [..., prev_exc, exc]  (after PUSH_EXC_INFO executed at handler entry)
        self.emit_jump(_SETUP_CLEANUP, outer_cleanup)  # open outer scope; seeds forced_initial_depth
        self.emit_op(ops.PUSH_EXC_INFO)
        self.push_frame_block(F_EXCEPTION_HANDLER, None)
        handler = None
        for i, handler in enumerate(tr.handlers):
            assert isinstance(handler, ast.ExceptHandler)
            self.update_position(handler)
            next_except = self.new_block()
            if handler.type:
                handler.type.walkabout(self)
                self.emit_op(ops.CHECK_EXC_MATCH)
                self.emit_jump(ops.POP_JUMP_IF_FALSE, next_except)
            else:
                if i != len(tr.handlers) - 1:
                    self.error(
                        "bare 'except:' must be the last except block", handler)
            cleanup_end = self.new_block()
            if handler.name:
                self.name_op(handler.name, ast.Store, handler)
            else:
                self.emit_op(ops.POP_TOP)  # pop exc, stack: [prev_exc]
            cleanup_body = self.use_next_block()
            # Open inner cleanup scope for the handler body; seeds cleanup_end.forced_initial_depth.
            # The outer_cleanup scope (opened above PUSH_EXC_INFO) covers the check region.
            self.emit_jump(_SETUP_CLEANUP, cleanup_end)
            if handler.name:
                self.push_frame_block(F_HANDLER_CLEANUP, cleanup_body, None, handler)
            else:
                self.push_frame_block(F_HANDLER_CLEANUP, cleanup_body)
            self._visit_body(handler.body)
            self.pop_frame_block(F_HANDLER_CLEANUP, cleanup_body)
            self.no_position_info()
            self.emit_op(_POP_BLOCK)  # close inner cleanup scope
            self.emit_op(_POP_BLOCK)  # close outer_cleanup scope
            self.emit_op(ops.POP_EXCEPT)
            if handler.name:
                self.load_const(self.space.w_None)
                self.name_op(handler.name, ast.Store, handler)
                self.name_op(handler.name, ast.Del, handler)
            self.emit_jump(ops.JUMP_FORWARD, end)

            # cleanup_end (inner cleanup): reached by exception table when the
            # handler body raises.  Stack [prev, lasti, exc].  Clear the name,
            # then RERAISE 1 reads lasti, pops exc, reraises.  The reraise is
            # caught by the next outer_cleanup table entry (added on the next
            # loop iteration, or after the loop for the last handler).
            self.use_next_block(cleanup_end)
            self.no_position_info()
            if handler.name:
                self.load_const(self.space.w_None)
                self.name_op(handler.name, ast.Store, handler)
                self.name_op(handler.name, ast.Del, handler)
            self.emit_op_arg(ops.RERAISE, 1)
            self.use_next_block(next_except)
        if handler is not None:
            self.update_position(handler)
        self.pop_frame_block(F_EXCEPTION_HANDLER, None)
        # no_match: fallthrough from the last POP_JUMP_IF_FALSE.  Stack
        # [prev, lasti, exc].  RERAISE 0 pops exc and reraises; caught by
        # the outer_cleanup scope opened above PUSH_EXC_INFO.
        self.emit_op_arg(ops.RERAISE, 0)
        self.emit_op(_POP_BLOCK)  # close outer_cleanup scope

        # outer_cleanup: reached when a handler's code or the no-match path
        # raises.  Stack [prev, lasti, exc].  COPY 3 duplicates prev,
        # POP_EXCEPT pops the duplicate and restores sys.exc_info to prev,
        # RERAISE 1 reads lasti and reraises exc upward.  Any enclosing
        # with-statement's SETUP_WITH scope naturally covers this block.
        self.use_next_block(outer_cleanup)
        self.no_position_info()
        self.emit_op_arg(ops.COPY, 3)
        self.emit_op(ops.POP_EXCEPT)
        self.emit_op_arg(ops.RERAISE, 1)
        self.use_next_block(end)
        # Restore: try/except is stack-neutral.
        self._stack_depth = saved_depth

    def _visit_try_finally(self, tr, has_handlers, trybody, finalbody):
        body = self.new_block()
        end = self.new_block()
        exit = self.new_block()
        # CPython 3.11-parity layout: body -> end (depth=0, no lasti), handler
        # does PUSH_EXC_INFO + finally body + RERAISE 0.  An outer_cleanup
        # covering the PUSH_EXC_INFO...RERAISE 0 range catches reraises from
        # it and emits COPY 3; POP_EXCEPT; RERAISE 1 -- restoring sys.exc_info
        # and propagating with the original raise site preserved in lasti.
        outer_cleanup = self.new_block()

        saved_depth = self._stack_depth
        body = self.use_next_block(body)
        self.emit_jump(_SETUP_FINALLY, end)  # open try-body scope; seeds end.forced_initial_depth
        self.push_frame_block(F_FINALLY_TRY, body, end, tr)
        if has_handlers:
            if isinstance(tr, ast.Try):
                self._visit_try_except(tr)
            else:
                assert isinstance(tr, ast.TryStar)
                self._visit_try_except_star(tr)
        else:
            self._visit_body(trybody)
        self.no_position_info()
        self.emit_op(_POP_BLOCK)  # close try-body scope

        # finally block, unexceptional case: inline (CPython: VISIT_SEQ finalbody then JUMP exit)
        self.pop_frame_block(F_FINALLY_TRY, body)
        self._visit_body(finalbody)
        self.emit_jump_noline(ops.JUMP_FORWARD, exit)

        # finally block, exceptional case: stack at entry is [exc] (depth 1).
        self.no_position_info()  # SETUP_CLEANUP/PUSH_EXC_INFO are artificial; line event must
        self.use_next_block(end) # fire at the first real statement of the finally body so that
        self.emit_jump(_SETUP_CLEANUP, outer_cleanup)  # open outer scope; seeds forced_initial_depth
        self.emit_op(ops.PUSH_EXC_INFO)
        self.push_frame_block(F_FINALLY_END, end)
        self._visit_body(finalbody)
        self.pop_frame_block(F_FINALLY_END, end)
        # RERAISE 0 pops exc and reraises; caught by outer_cleanup scope.
        # Keep current line (last line of finally body) -- matches CPython.
        self.emit_op_arg(ops.RERAISE, 0)
        self.emit_op(_POP_BLOCK)  # close outer_cleanup scope

        # outer_cleanup: re-entry with [prev, lasti, exc]; COPY 3 duplicates prev,
        # POP_EXCEPT restores sys.exc_info, RERAISE 1 reads lasti and reraises.
        # Any enclosing with-statement's SETUP_WITH scope naturally covers this.
        # Keep current line so _marklines finds the finally-body end line here,
        # allowing fset_f_lineno to detect this as an exception-handler target.
        self.use_next_block(outer_cleanup)
        self.emit_op_arg(ops.COPY, 3)
        self.emit_op(ops.POP_EXCEPT)
        self.emit_op_arg(ops.RERAISE, 1)
        self.use_next_block(exit)
        # Restore depth counter: try/finally is stack-neutral.
        self._stack_depth = saved_depth


    def visit_Try(self, tr):
        self.update_position(tr)
        self.emit_op(ops.NOP)
        if tr.finalbody:
            return self._visit_try_finally(
                    tr, bool(tr.handlers), tr.body, tr.finalbody)
        else:
            return self._visit_try_except(tr)

    def visit_TryStar(self, tr):
        self.update_position(tr)
        self.emit_op(ops.NOP)
        if tr.finalbody:
            return self._visit_try_finally(
                    tr, bool(tr.handlers), tr.body, tr.finalbody)
        else:
            return self._visit_try_except_star(tr)

    def _visit_try_except_star(self, tr):
        # copies cpython compiler_try_star_except
        """
        Code generated for "try: S except* E1 as V1: S1 except* E2 as V2: S2 ...":
        (The contents of the value stack is shown in [], with the top
        at the right; 'tb' is trace-back info, 'val' the exception instance,
        and 'typ' the exception's type.)

        Value stack                   Label         Instruction     Argument
        []                                         SETUP_FINALLY         L1 TODO: is SETUP_EXCEPT
        []                                         <code for S>
        []                                         POP_BLOCK
        []                                         JUMP                  L0

        [exc]                            L1:       COPY 1       )  save copy of the original exception
        [orig, exc]                                BUILD_LIST   )  list for raised/reraised excs ("result")
        [orig, exc, res]                           SWAP 2 TODO: can use ROT_TWO?

        [orig, res, exc]                           <evaluate E1>
        [orig, res, exc, E1]                       CHECK_EG_MATCH:     # TODO: new bytecode
        [orig, res, rest/exc, match?]              COPY 1              # TODO: DUP
        [orig, res, rest/exc, match?, match?]      POP_JUMP_IF_NONE      C1 # TODO: use LOAD_CONST(None), IS_OP, POP_JUMP_IF_TRUE

        [orig, res, rest, match]                   <assign to V1>  (or POP if no V1) # TODO: also delete after block!

        [orig, res, rest]                          SETUP_FINALLY         R1: TODO: is SETUP_EXCEPT?
        [orig, res, rest]                          <code for S1>
        [orig, res, rest]                          JUMP                  L2 TODO: missing POP_BLOCK before the jump?

        [orig, res, rest, i, v]          R1:       LIST_APPEND   3 ) exc raised in except* body - add to res
        [orig, res, rest, i]                       POP
        [orig, res, rest]                          JUMP                  LE2

        [orig, res, rest]                L2:       NOP  ) for lineno
        [orig, res, rest]                          JUMP                  LE2

        [orig, res, rest/exc, None]      C1:       POP

        [orig, res, rest]               LE2:       <evaluate E2>
        .............................etc.......................

        [orig, res, rest]                Ln+1:     LIST_APPEND 1  ) add unhandled exc to res (could be None)

        [orig, res]                                PREP_RERAISE_STAR: TODO: implement me
        [exc]                                      COPY 1
        [exc, exc]                                 POP_JUMP_IF_NOT_NONE  RER: TODO: don't have POP_JUMP_IF_NOT_NONE
        [exc]                                      POP_TOP
             TODO: missing in cpython comment: POP_EXCEPT
        []                                         JUMP                  L0

        [exc]                            RER:      SWAP 2
        [exc, prev_exc_info]                       POP_EXCEPT
        [exc]                                      RERAISE               0

        []                               L0:       <next statement>
        """
        body = self.new_block()
        exc = self.new_block()
        orelse = self.new_block()
        end = self.new_block()
        cleanup = self.new_block()
        reraise_star = self.new_block()

        saved_depth = self._stack_depth
        body = self.use_next_block(body)
        self.emit_jump(_SETUP_FINALLY, exc)
        self.push_frame_block(F_TRY_EXCEPT, body)
        self._visit_body(tr.body)
        self.pop_frame_block(F_TRY_EXCEPT, body)
        self.no_position_info()
        self.emit_op(_POP_BLOCK)
        self.emit_jump(ops.JUMP_FORWARD, orelse)

        self.use_next_block(exc)
        self.no_position_info()
        self.emit_jump(_SETUP_CLEANUP, cleanup)
        self.emit_op(ops.PUSH_EXC_INFO)
        self.push_frame_block(F_EXCEPTION_GROUP_HANDLER, None)

        n = len(tr.handlers)
        for i, handler in enumerate(tr.handlers):
            assert isinstance(handler, ast.ExceptHandler)
            self.update_position(handler)

            except_block = self.new_block()       # NOP block (holds propagated lineno)
            except_with_error = self.new_block()  # merge point
            no_match = self.new_block()

            assert handler.type is not None
            if i == 0:
                self.emit_op_arg(ops.COPY, 1)
                self.emit_op(ops.BUILD_LIST)
                self.emit_op_arg(ops.SWAP, 2)

            handler.type.walkabout(self)
            self.emit_op(ops.CHECK_EG_MATCH)
            self.emit_op_arg(ops.COPY, 1)
            self.emit_jump(ops.POP_JUMP_FORWARD_IF_NONE, no_match)

            cleanup_end = self.new_block()
            cleanup_body = self.new_block()

            if handler.name is not None:
                self.name_op(handler.name, ast.Store, handler)
            else:
                self.emit_op(ops.POP_TOP)

            cleanup_body = self.use_next_block(cleanup_body)
            self.emit_jump(_SETUP_CLEANUP, cleanup_end)
            if handler.name:
                self.push_frame_block(F_HANDLER_CLEANUP, cleanup_body, None, handler)
            else:
                self.push_frame_block(F_HANDLER_CLEANUP, cleanup_body)
            self._visit_body(handler.body)
            self.pop_frame_block(F_HANDLER_CLEANUP, cleanup_body)
            self.no_position_info()
            self.emit_op(_POP_BLOCK)
            if handler.name:
                self.load_const(self.space.w_None)
                self.name_op(handler.name, ast.Store, handler)
                self.name_op(handler.name, ast.Del, handler)
            self.emit_jump(ops.JUMP_FORWARD, except_block)

            self.use_next_block(cleanup_end)
            self.no_position_info()
            if handler.name:
                self.load_const(self.space.w_None)
                self.name_op(handler.name, ast.Store, handler)
                self.name_op(handler.name, ast.Del, handler)
            self.emit_op_arg(ops.LIST_APPEND, 3)
            self.emit_op(ops.POP_TOP)  # lasti
            self.emit_jump(ops.JUMP_FORWARD, except_with_error)

            self.use_next_block(except_block)
            self.emit_op(ops.NOP)
            self.emit_jump(ops.JUMP_FORWARD, except_with_error)

            self.use_next_block(no_match)
            self.emit_op(ops.POP_TOP)  # match (None)

            self.use_next_block(except_with_error)

            if i == n - 1:
                self.emit_op_arg(ops.LIST_APPEND, 1)
                self.emit_jump(ops.JUMP_FORWARD, reraise_star)

        self.no_position_info()
        self.pop_frame_block(F_EXCEPTION_GROUP_HANDLER, None)

        reraise = self.new_block()

        self.use_next_block(reraise_star)
        self.emit_op(ops.PREP_RERAISE_STAR)
        self.emit_op_arg(ops.COPY, 1)
        self.emit_jump(ops.POP_JUMP_FORWARD_IF_NOT_NONE, reraise)

        self.emit_op(ops.POP_TOP)
        self.emit_op(_POP_BLOCK)
        self.emit_op(ops.POP_EXCEPT)
        self.emit_jump(ops.JUMP_FORWARD, end)

        self.use_next_block(reraise)
        self.emit_op(_POP_BLOCK)
        self.emit_op_arg(ops.SWAP, 2)
        self.emit_op(ops.POP_EXCEPT)
        self.emit_op(ops.RERAISE)

        self.use_next_block(cleanup)
        self.no_position_info()
        self.emit_op_arg(ops.COPY, 3)
        self.emit_op(ops.POP_EXCEPT)
        self.emit_op_arg(ops.RERAISE, 1)

        self.use_next_block(orelse)
        self._stack_depth = saved_depth
        self._visit_body(tr.orelse)
        self.use_next_block(end)
        self._stack_depth = saved_depth

    def _import_as(self, alias, imp):
        # in CPython this is roughly compile_import_as
        # The IMPORT_NAME opcode was already generated.  This function
        # merely needs to bind the result to a name.

        # If there is a dot in name, we need to split it and emit a
        # IMPORT_FROM for each name.
        source_name = alias.name
        dot = source_name.find(".")
        if dot > 0:
            # Consume the base module name to get the first attribute
            while True:
                start = dot + 1
                dot = source_name.find(".", start)
                if dot < 0:
                    end = len(source_name)
                else:
                    end = dot
                attr = source_name[start:end]
                self.emit_op_name(ops.IMPORT_FROM, self.names, attr)
                if dot < 0:
                    break
                self.emit_op(ops.ROT_TWO)
                self.emit_op(ops.POP_TOP)
            self.name_op(alias.asname, ast.Store, imp)
            self.emit_op(ops.POP_TOP)
            return
        self.name_op(alias.asname, ast.Store, imp)

    def visit_Import(self, imp):
        for alias in imp.names:
            assert isinstance(alias, ast.alias)
            level = 0
            self.load_const(self.space.newint(level))
            self.load_const(self.space.w_None)
            self.emit_op_name(ops.IMPORT_NAME, self.names, alias.name)
            # If there's no asname then we store the root module.  If there is
            # an asname, _import_as stores the last module of the chain into it.
            if alias.asname:
                self._import_as(alias, imp)
            else:
                dot = alias.name.find(".")
                if dot < 0:
                    store_name = alias.name
                else:
                    store_name = alias.name[:dot]
                self.name_op(store_name, ast.Store, imp)

    def visit_ImportFrom(self, imp):
        space = self.space
        first = imp.names[0]
        assert isinstance(first, ast.alias)
        star_import = len(imp.names) == 1 and first.name == "*"
        # Various error checking for future imports.
        if imp.module == "__future__" and imp.level == 0:
            last_line, last_offset = self.compile_info.last_future_import
            if imp.lineno > last_line or \
                    imp.lineno == last_line and imp.col_offset > last_offset:
                self.error("__future__ statements must appear at beginning "
                               "of file", imp)
            if star_import:
                self.error("* not valid in __future__ imports", first)
            compiler = space.createcompiler()
            for alias in imp.names:
                assert isinstance(alias, ast.alias)
                if alias.name not in compiler.future_flags.compiler_features:
                    if alias.name == "braces":
                        self.error("not a chance", alias)
                    self.error("future feature %s is not defined" %
                               (alias.name,), alias)
        self.load_const(space.newint(imp.level))
        names_w = [None]*len(imp.names)
        for i in range(len(imp.names)):
            alias = imp.names[i]
            assert isinstance(alias, ast.alias)
            names_w[i] = space.newtext(alias.name)
        self.load_const(space.newtuple(names_w))
        if imp.module:
            mod_name = imp.module
        else:
            # In the case of a relative import.
            mod_name = ""
        self.emit_op_name(ops.IMPORT_NAME, self.names, mod_name)
        if star_import:
            self.emit_op(ops.IMPORT_STAR)
        else:
            for alias in imp.names:
                assert isinstance(alias, ast.alias)
                self.emit_op_name(ops.IMPORT_FROM, self.names, alias.name)
                if alias.asname:
                    store_name = alias.asname
                else:
                    store_name = alias.name
                self.name_op(store_name, ast.Store, imp)
            self.emit_op(ops.POP_TOP)

    def visit_Assign(self, assign):
        if self._optimize_unpacking(assign):
            return
        assign.value.walkabout(self)
        duplications = len(assign.targets) - 1
        for i in range(len(assign.targets)):
            if i < duplications:
                self.emit_op(ops.DUP_TOP)
            assign.targets[i].walkabout(self)

    def _optimize_unpacking(self, assign):
        """Try to optimize out BUILD_TUPLE and UNPACK_SEQUENCE opcodes."""
        if len(assign.targets) != 1:
            return False
        targets = assign.targets[0].as_node_list(self.space)
        if targets is None:
            return False
        values = assign.value.as_node_list(self.space)
        if values is None:
            return False
        targets_count = len(targets)
        values_count = len(values)
        if targets_count != values_count:
            return False
        for value in values:
            if isinstance(value, ast.Starred):
                return False # more complicated
        for target in targets:
            if not isinstance(target, ast.Name):
                if isinstance(target, ast.Starred):
                    # these require extra checks
                    return False
                break
        else:
            self.visit_sequence(values)
            seen_names = {}
            for i in range(targets_count - 1, -1, -1):
                target = targets[i]
                assert isinstance(target, ast.Name)
                if target.id not in seen_names:
                    seen_names[target.id] = True
                    self.name_op(target.id, ast.Store, target)
                else:
                    self.emit_op(ops.POP_TOP)
            return True
        if values_count > 3:
            return False
        self.visit_sequence(values)
        if values_count == 2:
            self.emit_op(ops.ROT_TWO)
        elif values_count == 3:
            self.emit_op(ops.ROT_THREE)
            self.emit_op(ops.ROT_TWO)
        self.visit_sequence(targets)
        return True

    def _annotation_evaluate(self, item):
        # PEP 526 requires that some things be evaluated, to avoid bugs
        # where a non-assigning variable annotation references invalid items
        # this is effectively a NOP, but will fail if e.g. item is an
        # Attribute and one of the chained names does not exist
        item.walkabout(self)
        self.emit_op(ops.POP_TOP)

    def _annotation_eval_slice(self, target):
        if isinstance(target, ast.Slice):
            for val in [target.lower, target.upper, target.step]:
                if val:
                    self._annotation_evaluate(val)
        elif isinstance(target, ast.Tuple):
            for val in target.elts:
                self._annotation_eval_slice(val)
        else:
            self._annotation_evaluate(target)

    def visit_AnnAssign(self, assign):
        target = assign.target
        # if there's an assignment to be done, do it
        if assign.value:
            assign.value.walkabout(self)
            target.walkabout(self)
        # the PEP requires that certain parts of the target be evaluated at runtime
        # to avoid silent annotation-related errors
        if isinstance(target, ast.Name):
            self.check_forbidden_name(target.id, assign)
            # if it's just a simple name and we're not in a function, store
            # the annotation in __annotations__
            if assign.simple and not isinstance(self.scope, symtable.FunctionScope):
                assign.annotation.walkabout(self)
                self.emit_op_arg(ops.LOAD_NAME, self.add_name(self.names, '__annotations__'))
                name = target.id
                w_name = self.space.newtext(self.scope.mangle(name))
                self.load_const(misc.intern_if_common_string(self.space, w_name))
                self.emit_op(ops.STORE_SUBSCR)
        elif isinstance(target, ast.Attribute):
            # the spec requires that `a.b: int` evaluates `a`
            # and in a non-function scope, also evaluates `int`
            # (N.B.: if the target is of the form `a.b.c`, `a.b` will be evaluated)
            self.check_forbidden_name(target.attr, assign)
            if not assign.value:
                attr = target.value
                self._annotation_evaluate(attr)
        elif isinstance(target, ast.Subscript):
            if not assign.value:
                # similar to the above, `a[0:5]: int` evaluates the name and the slice argument
                # and if not in a function, also evaluates the annotation
                sl = target.slice
                self._annotation_evaluate(target.value)
                self._annotation_eval_slice(sl)
        else:
            self.error("can't handle annotation with %s" % (target,), target)
        # if this is not in a function, evaluate the annotation
        if not (assign.simple or isinstance(self.scope, symtable.FunctionScope)):
            self._annotation_evaluate(assign.annotation)


    def visit_With(self, wih):
        self.handle_withitem(wih, 0, is_async=False)

    @specialize.argtype(1)
    def handle_withitem(self, wih, pos, is_async):
        body_block = self.new_block()
        cleanup = self.new_block()
        witem = wih.items[pos]
        assert isinstance(witem, ast.withitem)
        witem.context_expr.walkabout(self)
        self.update_position(witem.context_expr)
        if not is_async:
            self.emit_op(ops.BEFORE_WITH)
            self.emit_jump(_SETUP_WITH, cleanup)
            fblock_kind = F_WITH
        else:
            self.emit_op(ops.BEFORE_ASYNC_WITH)
            self.emit_op_arg(ops.GET_AWAITABLE, 1)
            self.load_const(self.space.w_None)
            self.emit_op(ops.YIELD_FROM)
            self.emit_jump(_SETUP_WITH, cleanup)
            fblock_kind = F_ASYNC_WITH

        normal_exit = self.new_block()
        body_block = self.use_next_block(body_block)
        self.push_frame_block(fblock_kind, body_block, cleanup, witem)
        if witem.optional_vars:
            witem.optional_vars.walkabout(self)
        else:
            self.emit_op(ops.POP_TOP)
        if pos == len(wih.items) - 1:
            self._visit_body(wih.body)
        else:
            self.handle_withitem(wih, pos + 1, is_async=is_async)

        self.no_position_info()
        self.pop_frame_block(fblock_kind, body_block)
        # Always emit _POP_BLOCK to close the _SETUP_WITH scope on the
        # fall-through (normal exit) path.  When the body contains an early
        # return/break/continue, unwind_fblock already emitted _POP_BLOCK on
        # that code path; this _POP_BLOCK closes the scope on the fall-through
        # path.  The two _POP_BLOCKs are on separate control-flow paths, so
        # they do not double-close.  If the fall-through is dead code (every
        # body path exits early), emit_op is a no-op on a dead block, and
        # use_next_block below creates an unreachable block that is removed.
        self.emit_op(_POP_BLOCK)
        self.use_next_block(normal_exit)

        self.update_position(witem.context_expr)
        # end of body, successful outcome, start cleanup
        self.call_exit_with_nones()
        if is_async:
            self.emit_op_arg(ops.GET_AWAITABLE, 2)
            self.load_const(self.space.w_None)
            self.emit_op(ops.YIELD_FROM)
        self.emit_op(ops.POP_TOP)
        exit = self.new_block()
        self.emit_jump(ops.JUMP_ABSOLUTE, exit)

        # exceptional outcome: _SETUP_WITH opened lasti=True scope, so on
        # exception the stack on entry to `cleanup` is [..., __exit__, lasti, exc].
        # After PUSH_EXC_INFO: [..., __exit__, lasti, prev_exc, exc].
        # WITH_EXCEPT_START peeks __exit__ at depth 3 and pushes __exit__'s
        # return value.  If truthy: consume exc/prev/lasti/__exit__ and restore
        # exc_info.  If falsy: RERAISE 2 propagates.
        with_cleanup = self.new_block()
        self.use_next_block(cleanup)   # resets _stack_depth to cleanup.forced_initial_depth
        self.update_position(witem.context_expr)
        # Open inner scope for PUSH_EXC_INFO..RERAISE 2; seeds with_cleanup.forced_initial_depth.
        self.emit_jump(_SETUP_CLEANUP, with_cleanup)
        self.emit_op(ops.PUSH_EXC_INFO)
        self.emit_op(ops.WITH_EXCEPT_START)
        if is_async:
            self.emit_op_arg(ops.GET_AWAITABLE, 2)
            self.load_const(self.space.w_None)
            self.emit_op(ops.YIELD_FROM)
        rest_of_handler = self.new_block()
        self.use_next_block(rest_of_handler)
        exit2 = self.new_block()
        self.emit_jump(ops.POP_JUMP_IF_TRUE, exit2)
        # __exit__ returned false: propagate original exception.
        self.emit_op_arg(ops.RERAISE, 2)
        self.emit_op(_POP_BLOCK)  # close SETUP_CLEANUP scope
        # with_cleanup: [__exit__, lasti, prev, lasti_new, exc_new]; COPY 3
        # duplicates prev, POP_EXCEPT restores sys.exc_info, RERAISE 1 reraises.
        # Any enclosing SETUP_WITH scope naturally covers this block.
        self.use_next_block(with_cleanup)
        self.emit_op_arg(ops.COPY, 3)
        self.emit_op(ops.POP_EXCEPT)
        self.emit_op_arg(ops.RERAISE, 1)
        self.use_next_block(exit2)
        self.emit_op(ops.POP_TOP)    # pop exc
        self.emit_op(_POP_BLOCK)     # close SETUP_CLEANUP scope (matches CPython POP_BLOCK)
        exit2_rest = self.new_block()
        self.use_next_block(exit2_rest)
        self.emit_op(ops.POP_EXCEPT) # pop prev_exc, restore sys.exc_info
        self.emit_op(ops.POP_TOP)    # pop lasti
        self.emit_op(ops.POP_TOP)    # pop __exit__
        self.use_next_block(exit)

    def visit_AsyncWith(self, wih):
        if not self._check_async_function():
            self.error("'async with' outside async function", wih)
        self.handle_withitem(wih, 0, is_async=True)

    def visit_Raise(self, rais):
        arg = 0
        if rais.exc:
            rais.exc.walkabout(self)
            arg += 1
            if rais.cause:
                rais.cause.walkabout(self)
                arg += 1
        self.emit_op_arg(ops.RAISE_VARARGS, arg)

    def visit_Global(self, glob):
        # Handled in symbol table building.
        pass

    def visit_Nonlocal(self, glob):
        # Handled in symbol table building.
        pass

    def visit_Pass(self, pas):
        self.emit_line_tracing_nop()

    def visit_Expr(self, expr):
        if self.interactive:
            expr.value.walkabout(self)
            self.emit_op(ops.PRINT_EXPR)
        elif not isinstance(expr.value, ast.Constant):
            self.no_position_info()
            expr.value.walkabout(self)
            self.emit_op(ops.POP_TOP)
        else:
            self.emit_line_tracing_nop()

    @update_pos_expr
    def visit_Yield(self, yie):
        if yie.value:
            yie.value.walkabout(self)
        else:
            self.load_const(self.space.w_None)
        self.emit_op(ops.YIELD_VALUE)

    @update_pos_expr
    def visit_YieldFrom(self, yfr):
        yfr.value.walkabout(self)
        self.emit_op(ops.GET_YIELD_FROM_ITER)
        self.load_const(self.space.w_None)
        self.emit_op(ops.YIELD_FROM)

    @update_pos_expr
    def visit_Await(self, aw):
        if not self._check_async_function():
            self.error("'await' outside async function", aw)
        aw.value.walkabout(self)
        self.emit_op(ops.GET_AWAITABLE)
        self.load_const(self.space.w_None)
        self.emit_op(ops.YIELD_FROM)

    @update_pos_expr
    def visit_Constant(self, const):
        self.load_const(const.value)

    @update_pos_expr
    def visit_UnaryOp(self, op):
        op.operand.walkabout(self)
        self.emit_op(unary_operations(op.op))

    @update_pos_expr
    def visit_BoolOp(self, op):
        if op.op == ast.And:
            instr = ops.JUMP_IF_FALSE_OR_POP
        else:
            instr = ops.JUMP_IF_TRUE_OR_POP
        end = self.new_block()
        we_are_and = op.op == ast.And
        last = len(op.values) - 1
        for index in range(last):
            value = op.values[index]
            truth = value.as_constant_truth(
                    self.space, self.compile_info)
            if truth == optimize.CONST_NOT_CONST:
                value.walkabout(self)
                self.emit_jump(instr, end)
                continue
            if (truth != optimize.CONST_TRUE) == we_are_and:
                last = index
                with self.all_dead_code(): # error checking
                    for i in range(index + 1, len(op.values)):
                        op.values[i].walkabout(self)
                break
            else:
                with self.all_dead_code(): # error checking
                    value.walkabout(self)
        op.values[last].walkabout(self)
        self.use_next_block(end)

    @update_pos_expr
    def visit_Compare(self, comp):
        self._check_compare(comp)
        comp.left.walkabout(self)
        ops_count = len(comp.ops)
        cleanup = None
        if ops_count > 1:
            cleanup = self.new_block()
            comp.comparators[0].walkabout(self)
        for i in range(1, ops_count):
            self.emit_op(ops.DUP_TOP)
            self.emit_op(ops.ROT_THREE)
            self.emit_compare(comp.ops[i - 1])
            self.emit_jump(ops.JUMP_IF_FALSE_OR_POP, cleanup)
            if i < (ops_count - 1):
                comp.comparators[i].walkabout(self)
        last_op, last_comparator = comp.ops[-1], comp.comparators[-1]
        if not self._optimize_comparator(last_op, last_comparator):
            last_comparator.walkabout(self)
        self.emit_compare(last_op)
        if ops_count > 1:
            end = self.new_block()
            saved_depth = self._stack_depth  # result at D+1; cleanup path also leaves D+1
            self.emit_jump(ops.JUMP_FORWARD, end)
            self.use_next_block(cleanup)
            self.emit_op(ops.ROT_TWO)
            self.emit_op(ops.POP_TOP)
            self.use_next_block(end)
            self._stack_depth = saved_depth  # restore: result is on stack

    def _literal_type_name(self, node):
        # returns the type name to report for the "is"/"is not" literal
        # warning, or None if `node` isn't a literal for this purpose
        if isinstance(node, ast.Constant):
            for singleton in [
                self.space.w_None,
                self.space.w_True,
                self.space.w_False,
                self.space.w_Ellipsis
            ]:
                if self.space.is_w(node.value, singleton):
                    return None
            return self.space.type(node.value).name
        elif isinstance(node, ast.Tuple):
            return "tuple"
        elif isinstance(node, ast.List) or isinstance(node, ast.ListComp):
            return "list"
        elif isinstance(node, ast.Dict) or isinstance(node, ast.DictComp):
            return "dict"
        elif isinstance(node, ast.Set) or isinstance(node, ast.SetComp):
            return "set"
        elif isinstance(node, ast.GeneratorExp):
            return "generator"
        elif isinstance(node, ast.Lambda):
            return "function"
        elif isinstance(node, ast.JoinedStr) or isinstance(node, ast.FormattedValue):
            return "str"
        return None

    def _check_compare(self, node):
        left = node.left
        for i in range(min(len(node.ops), len(node.comparators))):
            op = node.ops[i]
            right = node.comparators[i]
            if op in (ast.Is, ast.IsNot):
                left_type = self._literal_type_name(left)
                right_type = self._literal_type_name(right)
                if left_type is not None or right_type is not None:
                    if op is ast.Is:
                        operator, replacement = "is", "=="
                    else:
                        operator, replacement = "is not", "!="
                    typename = left_type if left_type is not None else right_type
                    misc.syntax_warning(
                        self.space,
                        '"%s" with \'%s\' literal. Did you mean "%s"?'
                        % (operator, typename, replacement),
                        self.compile_info.filename,
                        node.lineno,
                        node.col_offset
                    )
            left = right

    def _optimize_comparator(self, op, node):
        """Fold lists/sets of constants in the context of "in"/"not in".

        lists are folded into tuples, sets into frozensets, otherwise
        returns False
        """
        if op in (ast.In, ast.NotIn):
            is_list = isinstance(node, ast.List)
            if is_list or isinstance(node, ast.Set):
                w_const = self._tuple_of_consts(node.elts)
                if w_const is not None:
                    if not is_list:
                        from pypy.objspace.std.setobject import (
                            W_FrozensetObject)
                        w_const = W_FrozensetObject(self.space, w_const)
                    self.load_const(w_const)
                    return True
        return False

    def _tuple_of_consts(self, elts):
        """Return a tuple of consts from elts if possible, or None"""
        count = len(elts) if elts is not None else 0
        consts_w = [None] * count
        for i in range(count):
            w_value = elts[i].as_constant(self.space, self.compile_info)
            if w_value is None:
                # Not all constants
                return None
            consts_w[i] = w_value
        return self.space.newtuple(consts_w)

    @update_pos_expr
    def visit_IfExp(self, ifexp):
        end = self.new_block()
        otherwise = self.new_block()
        ifexp.test.accept_jump_if(self, False, otherwise)
        saved_depth = self._stack_depth
        ifexp.body.walkabout(self)
        self.emit_jump_noline(ops.JUMP_FORWARD, end)
        self.use_next_block(otherwise)
        self._stack_depth = saved_depth  # restore: otherwise entered before then-branch
        ifexp.orelse.walkabout(self)
        self.use_next_block(end)

    def _visit_starunpack(self, node, elts, build_op, add_op, extend_op, is_tuple=False):
        elt_count = len(elts) if elts else 0
        contains_starred = False
        for i in range(elt_count):
            elt = elts[i]
            if isinstance(elt, ast.Starred):
                contains_starred = True
                break
        if not contains_starred:
            if elt_count > MAX_STACKDEPTH_CONTAINERS:
                if is_tuple:
                    self.emit_op_arg(ops.BUILD_LIST, 0)
                    add_op = ops.LIST_APPEND
                else:
                    self.emit_op_arg(build_op, 0)
                for elt in elts:
                    elt.walkabout(self)
                    self.emit_op_arg(add_op, 1)
                if is_tuple:
                    self.emit_op(ops.LIST_TO_TUPLE)
            else:
                for i in range(elt_count):
                    elt = elts[i]
                    elt.walkabout(self)
                if is_tuple:
                    self.emit_op_arg(ops.BUILD_TUPLE, elt_count)
                else:
                    self.emit_op_arg(build_op, elt_count)
            return

        seen_star = False
        for i in range(elt_count):
            elt = elts[i]
            if isinstance(elt, ast.Starred):
                if not seen_star:
                    self.emit_op_arg(build_op, i)
                    seen_star = True
                elt.value.walkabout(self)
                self.emit_op_arg(extend_op, 1)
            else:
                elt.walkabout(self)
                if seen_star:
                    self.emit_op_arg(add_op, 1)
        assert seen_star
        if is_tuple:
            self.emit_op(ops.LIST_TO_TUPLE)

    def _visit_assignment(self, node, elts, ctx):
        elt_count = len(elts) if elts else 0
        if ctx == ast.Store:
            seen_star = False
            for i in range(elt_count):
                elt = elts[i]
                is_starred = isinstance(elt, ast.Starred)
                if is_starred and not seen_star:
                    if i >= 1 << 8 or elt_count - i - 1 >= (C_INT_MAX >> 8):
                        self.error("too many expressions in star-unpacking "
                                   "assignment", node)
                    self.emit_op_arg(ops.UNPACK_EX,
                                     i + ((elt_count - i - 1) << 8))
                    seen_star = True
                    elts[i] = elt.value
                elif is_starred:
                    self.error("multiple starred expressions in assignment", elt)
            if not seen_star:
                self.emit_op_arg(ops.UNPACK_SEQUENCE, elt_count)
        self.visit_sequence(elts)

    def visit_Starred(self, star):
        if star.ctx != ast.Store:
            self.error("can't use starred expression here",
                       star)
        self.error("starred assignment target must be in a list or tuple", star)

    @update_pos_expr
    def visit_Tuple(self, tup):
        if tup.ctx == ast.Store:
            self._visit_assignment(tup, tup.elts, tup.ctx)
        elif tup.ctx == ast.Load:
            self._visit_starunpack(tup, tup.elts, ops.BUILD_LIST, ops.LIST_APPEND, ops.LIST_EXTEND, is_tuple=True)
        else:
            self.visit_sequence(tup.elts)

    @update_pos_expr
    def visit_List(self, l):
        if l.ctx == ast.Store:
            self._visit_assignment(l, l.elts, l.ctx)
        elif l.ctx == ast.Load:
            self._visit_starunpack(l, l.elts, ops.BUILD_LIST, ops.LIST_APPEND, ops.LIST_EXTEND)
        else:
            self.visit_sequence(l.elts)

    @update_pos_expr
    def visit_Dict(self, d):
        containers = 0
        elements = 0
        is_unpacking = False
        all_constant_keys_w = None
        if d.values:
            unpacking_anywhere = False
            for key in d.keys:
                if key is None:
                    unpacking_anywhere = True
                    break
            if not unpacking_anywhere and len(d.keys) > MAX_STACKDEPTH_CONTAINERS:
                # do it in a small amount of stack
                self.emit_op_arg(ops.BUILD_MAP, 0)
                for i in range(len(d.values)):
                    key = d.keys[i]
                    assert key is not None
                    key.walkabout(self)
                    d.values[i].walkabout(self)
                    self.emit_op_arg(ops.MAP_ADD, 1)
                return
            assert len(d.keys) < 0xffff
            all_constant_keys_w = []
            for key in d.keys:
                if key is None:
                    constant_key = None
                else:
                    constant_key = key.as_constant(
                        self.space, self.compile_info)
                if constant_key is None:
                    all_constant_keys_w = None
                    break
                else:
                    all_constant_keys_w.append(constant_key)
            for i in range(len(d.values)):
                key = d.keys[i]
                is_unpacking = key is None
                if elements == 0xFFFF or (elements and is_unpacking):
                    assert all_constant_keys_w is None
                    self.emit_op_arg(ops.BUILD_MAP, elements)
                    if containers > 0:
                        self.emit_op(ops.DICT_UPDATE)
                    else:
                        containers = 1
                    elements = 0
                if is_unpacking:
                    if containers == 0:
                        self.emit_op_arg(ops.BUILD_MAP, 0)
                        containers = 1
                    assert all_constant_keys_w is None
                    d.values[i].walkabout(self)
                    self.emit_op(ops.DICT_UPDATE)
                else:
                    if not all_constant_keys_w:
                        key.walkabout(self)
                    d.values[i].walkabout(self)
                    elements += 1
        if elements or containers == 0:
            if all_constant_keys_w:
                w_tup = self.space.newtuple(all_constant_keys_w)
                self.load_const(w_tup)
                self.emit_op_arg(ops.BUILD_CONST_KEY_MAP, elements)
                containers = 1
            else:
                self.emit_op_arg(ops.BUILD_MAP, elements)
                if containers > 0:
                    self.emit_op(ops.DICT_UPDATE)
                else:
                    containers = 1
        assert containers == 1

    @update_pos_expr
    def visit_Set(self, s):
        self._visit_starunpack(s, s.elts, ops.BUILD_SET, ops.SET_ADD, ops.SET_UPDATE)

    @update_pos_expr
    def visit_Name(self, name):
        self.name_op(name.id, name.ctx, name)

    def visit_keyword(self, keyword):
        if keyword.arg is not None:
            self.load_const(self.space.newtext(keyword.arg))
        keyword.value.walkabout(self)

    def _load_constant_tuple(self, content_w):
        self.load_const(self.space.newtuple(content_w[:]))

    def _make_call(self, nargs_pushed, args, keywords):
        space = self.space
        CallCodeGenerator(self, nargs_pushed, args, keywords).emit_call()

    @update_pos_expr
    def visit_Call(self, call):
        if self._optimize_method_call(call):
            return
        self._check_caller(call.func)
        call.func.walkabout(self)
        self._make_call(0, call.args, call.keywords)

    def _check_caller(self, func):
        if func._literal_type:
            misc.syntax_warning(
                self.space,
                "'%s' object is not callable; perhaps you "
                "missed a comma?" % func._get_type_name(self.space),
                self.compile_info.filename,
                func.lineno,
                func.col_offset
            )

    def _call_has_no_star_args(self, call):
        if call.args is not None:
            for elt in call.args:
                if isinstance(elt, ast.Starred):
                    return False
        if call.keywords is not None:
            for kw in call.keywords:
                assert isinstance(kw, ast.keyword)
                if kw.arg is None:
                    return False
        return True

    def _call_has_simple_args(self, call):
        return self._call_has_no_star_args(call) and not call.keywords

    def _optimize_method_call(self, call):
        space = self.space
        if not self._call_has_no_star_args(call) or \
           not isinstance(call.func, ast.Attribute):
            return False
        arg_count = len(call.args) if call.args is not None else 0
        kw_count = len(call.keywords) if call.keywords is not None else 0
        if arg_count > MAX_STACKDEPTH_CONTAINERS // 2 or kw_count > MAX_STACKDEPTH_CONTAINERS // 2:
            return False
        attr_lookup = call.func
        assert isinstance(attr_lookup, ast.Attribute)
        attr_lookup.value.walkabout(self)
        attr_col = attr_lookup.end_col_offset - len(attr_lookup.attr)
        self.update_position((attr_lookup.end_lineno, attr_lookup.end_lineno, attr_col, attr_lookup.end_col_offset))
        call_position = _start_position_at_attr(call, attr_lookup)
        self.emit_op_name(ops.LOAD_METHOD, self.names, attr_lookup.attr)
        self.visit_sequence(call.args)
        if not call.keywords:
            self.update_position(call_position)
            self.emit_op_arg(ops.CALL_METHOD, arg_count)
        else:
            keyword_names_w = []
            for kw in call.keywords:
                assert isinstance(kw, ast.keyword)
                assert kw.arg  # checked by self._call_has_no_star_args
                w_name = space.newtext(kw.arg)
                keyword_names_w.append(misc.intern_if_common_string(space, w_name))
                kw.value.walkabout(self)
            self._load_constant_tuple(keyword_names_w)
            self.update_position(call_position)
            self.emit_op_arg(ops.CALL_METHOD_KW, len(keyword_names_w) + arg_count)
        return True

    @update_pos_expr
    def visit_ListComp(self, lc):
        self._compile_comprehension(lc, "<listcomp>",
                                    ComprehensionCodeGenerator)

    def _comp_generator(self, node, generators, gen_index=0, built_object_stackdepth=0):
        gen = generators[gen_index]
        assert isinstance(gen, ast.comprehension)
        if gen.is_async:
            self._comp_async_generator(node, generators, gen_index, built_object_stackdepth)
        else:
            self._comp_sync_generator(node, generators, gen_index, built_object_stackdepth)

    def _comp_sync_generator(self, node, generators, gen_index, built_object_stackdepth):
        anchor = self.new_block()
        gen = generators[gen_index]
        assert isinstance(gen, ast.comprehension)
        iter = gen.iter
        if gen_index > 0 and isinstance(iter, ast.List) and iter.elts is not None and len(iter.elts) == 1:
            # assignment "idiom" (hack really)
            iter.elts[0].walkabout(self)
            start = None
            if_cleanup = anchor
        else:
            if gen_index > 0:
                iter.walkabout(self)
                # see the comment in visit_For about restoring the
                # iterable's position after walkabout() undoes it
                self.update_position(iter)
                self.emit_op(ops.GET_ITER)
            start = self.new_block()
            if_cleanup = self.new_block()
            self.use_next_block(start)
            self.update_position(iter)
            self.emit_jump(ops.FOR_ITER, anchor)
            self.use_next_block()
            built_object_stackdepth += 1
        gen.target.walkabout(self)
        if gen.ifs:
            for if_ in gen.ifs:
                if_.accept_jump_if(self, False, if_cleanup)
                self.use_next_block()
        gen_index += 1
        if gen_index < len(generators):
            self._comp_generator(node, generators, gen_index, built_object_stackdepth)
        else:
            node.accept_comp_iteration(self, built_object_stackdepth)
        if start is not None:
            self.use_next_block(if_cleanup)
            self.emit_jump(ops.JUMP_ABSOLUTE, start)
        self.use_next_block(anchor)

    def _comp_async_generator(self, node, generators, gen_index, built_object_stackdepth):
        b_start = self.new_block()
        b_except = self.new_block()
        b_reraise = self.new_block()
        b_if_cleanup = self.new_block()
        b_end = self.new_block()
        gen = generators[gen_index]
        assert isinstance(gen, ast.comprehension)
        if gen_index > 0:
            gen.iter.walkabout(self)
            # see the comment in visit_For about restoring the iterable's
            # position after walkabout() undoes it
            self.update_position(gen.iter)
            self.emit_op(ops.GET_AITER)

        self.use_next_block(b_start)

        b_anext = self.use_next_block()
        b_after_yield = self.new_block()
        # Narrow SETUP_FINALLY/POP_BLOCK pair covering only GET_ANEXT/YIELD_FROM.
        # The inner scope overrides any enclosing SETUP_WITH/SETUP_ASYNC_WITH,
        # routing StopAsyncIteration to b_except.
        self.emit_jump(_SETUP_FINALLY, b_except)
        self.emit_op(ops.GET_ANEXT)
        self.load_const(self.space.w_None)
        self.emit_op(ops.YIELD_FROM)
        self.emit_op(_POP_BLOCK)
        self.use_next_block(b_after_yield)
        gen.target.walkabout(self)

        if gen.ifs:
            for if_ in gen.ifs:
                if_.accept_jump_if(self, False, b_if_cleanup)
                self.use_next_block()
        gen_index += 1
        built_object_stackdepth += 1

        if gen_index < len(generators):
            self._comp_generator(node, generators, gen_index, built_object_stackdepth)
        else:
            node.accept_comp_iteration(self, gen_index)

        self.use_next_block(b_if_cleanup)
        self.emit_jump(ops.JUMP_ABSOLUTE, b_start)

        self._emit_async_for_handler(b_except, b_reraise, b_end,
                                     position_node=node)

    def _restore_inlined_comp_locals(self, indices, is_cell):
        # stack: [saved_rotated..., tos] where tos is the result (normal path)
        # or the exception (cleanup path); rotate tos below the saved values
        # and store them back in reverse order, as in CPython's
        # restore_inlined_comprehension_locals
        n = len(indices)
        if n == 0:      # e.g. "for () in it": nothing was saved
            return
        self.emit_op_arg(ops.SWAP, n + 1)
        i = n - 1
        while i >= 0:
            if is_cell[i]:
                self.emit_op_arg(ops.STORE_CELL, indices[i])
            else:
                self.emit_op_arg(ops.STORE_FAST, indices[i])
            i -= 1

    def _compile_inlined_comprehension(self, node, comp_scope):
        # PEP 709: emit the comprehension body directly in this scope.  The
        # names bound by the comprehension are isolated from the enclosing
        # scope by saving+clearing them (LOAD_FAST_AND_CLEAR) and restoring
        # them after, also on exception, matching CPython.  The saved values
        # live at the bottom of the region and do not affect the loop's
        # stack layout.
        self.update_position(node)
        saved_depth = self._stack_depth
        first = node.get_generators()[0]
        assert isinstance(first, ast.comprehension)
        first.iter.walkabout(self)
        self.update_position(first.iter)
        if first.is_async:
            self.emit_op(ops.GET_AITER)
        else:
            self.emit_op(ops.GET_ITER)
        self.update_position(node)
        indices = []
        is_cell = []
        bound_names = comp_scope.inlined_bound_names
        assert bound_names is not None   # set when comp_inlined was set
        # Three cases per bound name.  A cell (a scope nested in the
        # comprehension, or a sibling, closes over it): save the cell object
        # and make a fresh one for this execution.  A plain fast local:
        # save/clear the slot.  Anything else (module dict, global, closure):
        # a fast-hidden slot while compiling the body (CPython's temp-symbols
        # swap / u_fasthidden).
        hidden_names = []
        for name in bound_names:
            scope_kind = self.scope.lookup(name)
            if scope_kind == symtable.SCOPE_CELL:
                index = self.cell_vars[name]
                self.emit_op_arg(ops.LOAD_CLOSURE, index)
                self.emit_op_arg(ops.MAKE_CELL, index)
                indices.append(index)
                is_cell.append(True)
                continue
            index = self.add_name(self.var_names, name)
            self.emit_op_arg(ops.LOAD_FAST_AND_CLEAR, index)
            indices.append(index)
            is_cell.append(False)
            if not self.scope.can_be_optimized or \
                    scope_kind != symtable.SCOPE_LOCAL:
                hidden_names.append(name)
        for name in hidden_names:
            self.fasthidden[name] = True
        # the comprehension's own symtable is authoritative for names it
        # merely uses: a name that is global there but (via another inlined
        # comprehension) a local/cell here still compiles as a global inside
        # this comprehension (CPython's temp-symbols swap for used names)
        forced_global_names = []
        if self.scope.can_be_optimized:
            comp_symbols = comp_scope.symbols
            assert comp_symbols is not None
            for name, comp_kind in comp_symbols.iteritems():
                if name == '.0' or name in bound_names:
                    continue
                if comp_kind == symtable.SCOPE_GLOBAL_IMPLICIT:
                    parent_kind = self.scope.lookup(name)
                    if parent_kind == symtable.SCOPE_LOCAL or \
                            parent_kind == symtable.SCOPE_CELL:
                        forced_global_names.append(name)
        for name in forced_global_names:
            self.forced_globals[name] = True
        n = len(indices)
        # stack: [iter, saved1..savedN]; rotate the iterator back to the top
        # (this leaves the saved values rotated, undone on restore)
        if n:
            self.emit_op_arg(ops.SWAP, n + 1)
        # protect build+loop so that on exception the saved locals are
        # restored before reraising
        cleanup = self.new_block()
        end = self.new_block()
        self.emit_jump(_SETUP_FINALLY, cleanup)
        if isinstance(node, ast.ListComp):
            if len(node.get_generators()) == 1 and not first.ifs:
                # preallocate via __length_hint__; [.., iter] -> [.., list, iter]
                self.emit_op(ops.BUILD_LIST_FROM_ARG)
            else:
                self.emit_op_arg(ops.BUILD_LIST, 0)
                self.emit_op_arg(ops.SWAP, 2)
        elif isinstance(node, ast.SetComp):
            self.emit_op_arg(ops.BUILD_SET, 0)
            self.emit_op_arg(ops.SWAP, 2)
        else:
            assert isinstance(node, ast.DictComp)
            self.emit_op_arg(ops.BUILD_MAP, 0)
            self.emit_op_arg(ops.SWAP, 2)
        # stack: [saved..., result, iter]
        self._comp_generator(node, node.get_generators())
        # like visit_For: FOR_ITER exhaustion popped the iterator, the linear
        # counter is stale here; stack is [saved..., result]
        self._stack_depth = saved_depth + n + 1
        self.no_position_info()
        self.emit_op(_POP_BLOCK)
        self.emit_jump_noline(ops.JUMP_FORWARD, end)
        # cleanup: [saved..., result, exc]; drop the incomplete result,
        # restore the saved locals, reraise
        self.use_next_block(cleanup)
        self.emit_op_arg(ops.SWAP, 2)
        self.emit_op(ops.POP_TOP)
        self.update_position(node)
        self._restore_inlined_comp_locals(indices, is_cell)
        self.emit_op_arg(ops.RERAISE, 0)
        # end: [saved..., result]
        self.use_next_block(end)
        self._stack_depth = saved_depth + n + 1
        self._restore_inlined_comp_locals(indices, is_cell)
        for name in hidden_names:
            self.fasthidden[name] = False
        for name in forced_global_names:
            self.forced_globals[name] = False

    def _compile_comprehension(self, node, name, sub_scope):
        comp_scope = self.symbols.find_scope(node)
        is_async_comprehension = comp_scope.is_coroutine
        if is_async_comprehension and not self._check_async_function():
            if (not isinstance(node, ast.GeneratorExp) and
                    not isinstance(self.scope, symtable.AsyncFunctionScope) and
                    not isinstance(self.scope, symtable.ComprehensionScope)):
                self.error("asynchronous comprehension outside of "
                           "an asynchronous function", node)
        if comp_scope.comp_inlined:
            self._compile_inlined_comprehension(node, comp_scope)
            return
        code, qualname = self.sub_scope(sub_scope, name, node, node.lineno)

        self.update_position(node)
        self._make_function(code, qualname=qualname)
        first_comp = node.get_generators()[0]
        assert isinstance(first_comp, ast.comprehension)
        first_comp.iter.walkabout(self)
        # see the comment in visit_For about restoring the iterable's
        # position after walkabout() undoes it
        self.update_position(first_comp.iter)
        if first_comp.is_async:
            self.emit_op(ops.GET_AITER)
        else:
            self.emit_op(ops.GET_ITER)
        self.emit_op_arg(ops.CALL_FUNCTION, 1)
        if is_async_comprehension and sub_scope is not GenExpCodeGenerator:
            self.emit_op(ops.GET_AWAITABLE)
            self.load_const(self.space.w_None)
            self.emit_op(ops.YIELD_FROM)

    @update_pos_expr
    def visit_GeneratorExp(self, genexp):
        self._compile_comprehension(genexp, "<genexpr>", GenExpCodeGenerator)

    @update_pos_expr
    def visit_SetComp(self, setcomp):
        self._compile_comprehension(setcomp, "<setcomp>",
                                    ComprehensionCodeGenerator)

    @update_pos_expr
    def visit_DictComp(self, dictcomp):
        self._compile_comprehension(dictcomp, "<dictcomp>",
                                    ComprehensionCodeGenerator)

    def check_forbidden_name(self, name, node, ctx=ast.Store):
        if misc.check_forbidden_name(self.space, name):
            if ctx == ast.Store:
                self.error("cannot assign to " + name, node)
            elif ctx == ast.Load:
                # XXX not in CPython, but needed for __debug__ += 1
                pass
            else:
                assert ctx == ast.Del
                self.error("cannot delete " + name, node)

    @update_pos_expr
    def visit_Attribute(self, attr):
        names = self.names
        ctx = attr.ctx
        attr.value.walkabout(self)
        attr_col = attr.end_col_offset - len(attr.attr)
        self.update_position((attr.end_lineno, attr.end_lineno, attr_col, attr.end_col_offset))
        if ctx == ast.Load:
            self.emit_op_name(ops.LOAD_ATTR, names, attr.attr)
            return
        self.check_forbidden_name(attr.attr, attr, ctx)
        if ctx == ast.Store:
            self.emit_op_name(ops.STORE_ATTR, names, attr.attr)
        elif ctx == ast.Del:
            self.emit_op_name(ops.DELETE_ATTR, names, attr.attr)
        else:
            raise AssertionError("unknown context")

    @update_pos_expr
    def visit_Slice(self, slc):
        if slc.lower:
            slc.lower.walkabout(self)
        else:
            self.load_const(self.space.w_None)
        if slc.upper:
            slc.upper.walkabout(self)
        else:
            self.load_const(self.space.w_None)
        arg = 2
        if slc.step:
            slc.step.walkabout(self)
            arg += 1
        self.emit_op_arg(ops.BUILD_SLICE, arg)

    @update_pos_expr
    def visit_Subscript(self, sub):
        ctx = sub.ctx
        if ctx == ast.Load:
            self._check_subscripter(sub.value)
            self._check_index(sub, sub.value, sub.slice)
            op = ops.BINARY_SUBSCR
        elif ctx == ast.Store:
            op = ops.STORE_SUBSCR
        elif ctx == ast.Del:
            op = ops.DELETE_SUBSCR
        else:
            assert 0
        sub.value.walkabout(self)
        sub.slice.walkabout(self)
        self.emit_op(op)

    def _check_subscripter(self, sub):
        if (
            isinstance(sub, ast.Constant)
            and (
                self.space.isinstance_w(sub.value, self.space.w_tuple)
                or self.space.isinstance_w(sub.value, self.space.w_unicode)
                or self.space.isinstance_w(sub.value, self.space.w_bytes)
            )
        ):
            return None
        elif (type(sub) is not ast.Constant and type(sub) is not ast.Set and
              type(sub) is not ast.SetComp and
              type(sub) is not ast.GeneratorExp and
              type(sub) is not ast.Lambda):
            return None

        misc.syntax_warning(
            self.space,
            "'%s' object is not subscriptable; perhaps"
            " you missed a comma?" % sub._get_type_name(self.space),
            self.compile_info.filename,
            sub.lineno,
            sub.col_offset
        )

    def _check_index(self, node, sub, index):
        if not index._literal_type:
            return None

        if isinstance(index, ast.Constant):
            if self.space.isinstance_w(
                index.value, self.space.w_int
            ):
                return None

        if (isinstance(sub, ast.Constant)
            and not (
                self.space.isinstance_w(sub.value, self.space.w_tuple)
                or self.space.isinstance_w(sub.value, self.space.w_unicode)
                or self.space.isinstance_w(sub.value, self.space.w_bytes)
            )
        ):
            return None

        if (
            type(sub) is not ast.Constant and
            type(sub) is not ast.Tuple and
            type(sub) is not ast.List and
            type(sub) is not ast.ListComp and
            type(sub) is not ast.JoinedStr and
            type(sub) is not ast.FormattedValue
        ):
            return None

        # not quotes (on purpose to comply with TypeErrors)
        misc.syntax_warning(
            self.space,
            "%s indices must be integers or slices, "
            "not %s; perhaps you missed a comma?" % (
                sub._get_type_name(self.space),
                index._get_type_name(self.space)
            ),
            self.compile_info.filename,
            node.lineno,
            node.col_offset
        )

    @update_pos_expr
    def visit_JoinedStr(self, joinedstr):
        for node in joinedstr.values:
            node.walkabout(self)
        if len(joinedstr.values) != 1:
            self.emit_op_arg(ops.BUILD_STRING, len(joinedstr.values))

    @update_pos_expr
    def visit_FormattedValue(self, fmt):
        fmt.value.walkabout(self)
        arg = 0
        if fmt.conversion == ord('s'): arg = consts.FVC_STR
        if fmt.conversion == ord('r'): arg = consts.FVC_REPR
        if fmt.conversion == ord('a'): arg = consts.FVC_ASCII
        if fmt.format_spec is not None:
            arg |= consts.FVS_HAVE_SPEC
            fmt.format_spec.walkabout(self)
        self.emit_op_arg(ops.FORMAT_VALUE, arg)

    @update_pos_expr
    def visit_NamedExpr(self, namedexpr):
        namedexpr.value.walkabout(self)
        self.emit_op(ops.DUP_TOP)
        namedexpr.target.walkabout(self)

    def _revdb_metavar(self, node):
        # moved in its own function for the import statement
        from pypy.interpreter.reverse_debugging import dbstate
        if not dbstate.standard_code:
            self.emit_op_arg(ops.LOAD_REVDB_VAR, node.metavar)
            return True
        return False

    @update_pos_expr
    def visit_RevDBMetaVar(self, node):
        if self.space.reverse_debugging and self._revdb_metavar(node):
            return
        self.error("Unknown character ('$NUM' is only valid in the "
                   "reverse-debugger)", node)

    def allows_top_level_await(self):
        return (
            self._allow_top_level_await
            and isinstance(self.scope, symtable.ModuleScope)
        )

    def visit_Match(self, match):
        if not match.cases:
            return

        end = self.new_block()
        match.subject.walkabout(self)
        with self.new_match_context() as match_context:
            last_index_for_dup = len(match.cases) - 1
            # TODO: fix this optimization: do we need to check for both pattern and name?
            # if isinstance(match.cases[-1], ast.MatchAs) and not match.cases[-1].name:
                # last_index_for_dup -= 1
            for i, case in enumerate(match.cases):
                is_last_case = i == last_index_for_dup
                # only the last case is allowed to always succeed
                assert isinstance(case, ast.match_case)
                match_context.allow_always_passing = is_last_case or case.guard is not None
                if not is_last_case:
                    self.emit_op(ops.DUP_TOP)

                assert match_context.on_top == 0
                self.update_position(case.pattern)
                case.pattern.walkabout(self)
                assert match_context.on_top == 0
                # the pattern visit methods will conditionally jump away if
                # it's not a match. so if the execution is still here, it's a
                # match

                # now we need to actually do the variable bindings (the pattern
                # only stores the values on the stack)
                for i, name in enumerate(match_context.names_list):
                    self.name_op(name, ast.Store, match_context.names_origins[i])

                if case.guard:
                    case.guard.accept_jump_if(self, False, match_context.next)

                if not is_last_case:
                    self.emit_op(ops.POP_TOP)

                self._visit_body(case.body)
                self.emit_jump(ops.JUMP_FORWARD, end)
                match_context.next_case(case.pattern)
            self.use_next_block(end)
        # self.emit_op(ops.POP_TOP)

    @update_pos_pattern
    def visit_MatchValue(self, match_value):
        # check that it's either a literal or an attribute lookup
        value = match_value.value
        if (not isinstance(value, ast.Constant) and
                not isinstance(value, ast.Attribute)):
            self.error("patterns may only match literals and attribute lookups",
                       match_value.value)
        match_value.value.walkabout(self)
        self.emit_compare(ast.Eq)
        self.match_context.emit_fail_jump(ops.POP_JUMP_IF_FALSE)

    @update_pos_pattern
    def visit_MatchSingleton(self, match_singleton):
        w_value = match_singleton.value
        self.load_const(w_value)
        self.emit_op_arg(ops.IS_OP, 0)
        self.match_context.emit_fail_jump(ops.POP_JUMP_IF_FALSE)

    def _pattern_store_name(self, name, node, match_context):
        if name is None:
            self.emit_op(ops.POP_TOP)
            return

        match_context.add_name(name, node, self)

        # rotate this below any items we need to preserve
        targetpos = match_context.on_top + len(match_context.names_stored)
        self.emit_swaps(targetpos)

    @update_pos_pattern
    def visit_MatchAs(self, match_as):
        match_context = self.match_context
        if match_as.pattern is None:
            # this pattern always passes, check whether that is ok
            if not match_context.allow_always_passing:
                if match_as.name:
                    self.error(
                        "name capture '%s' makes remaining patterns unreachable" % (
                            match_as.name, ),
                        match_as)
                else:
                    self.error(
                        "wildcard makes remaining patterns unreachable",
                        match_as)
            self._pattern_store_name(match_as.name, match_as, match_context)
            return

        targetname = match_as.name
        if targetname:
            self.emit_op(ops.DUP_TOP)
            match_context.on_top += 1

        # this will jump away if the pattern doesn't match
        match_as.pattern.walkabout(self)

        if targetname:
            match_context.on_top -= 1
            self._pattern_store_name(match_as.name, match_as, match_context)

    @update_pos_pattern
    def visit_MatchSequence(self, match_sequence):
        match_context = self.match_context
        patterns = match_sequence.patterns
        if patterns is None:
            patterns = []

        # input: (1, 2, 3, 4, 5)
        # pattern: (1, *rest, 4, 5)
        # stack = [(1,2,3,4,5)]

        match_context.on_top += 1 # subject is on top
        self.emit_op(ops.MATCH_SEQUENCE)
        # stack = [(1,2,3,4,5), True]

        match_context.emit_fail_jump(ops.POP_JUMP_IF_FALSE)
        # stack = [(1,2,3,4,5)]

        star_index = -1
        star_captures = False
        for i, pattern in enumerate(patterns):
            if isinstance(pattern, ast.MatchStar):
                if star_index != -1:
                    self.error("multiple starred names in sequence pattern", pattern)
                star_index = i
                star_captures = pattern.name is not None

        length = len(patterns)
        if star_index >= 0:
            if length > 1:
                self.emit_op(ops.GET_LEN)
                # stack = [(1,2,3,4,5), 5]
                self.load_const(self.space.newint(length - 1))
                # stack = [(1,2,3,4,5), 3]

                self.emit_compare(ast.GtE)
                # stack = [(1,2,3,4,5), True]

                match_context.emit_fail_jump(ops.POP_JUMP_IF_FALSE)
                # stack = [(1,2,3,4,5)]
            left = star_index
            right = length - star_index - 1
        else:
            self.emit_op(ops.GET_LEN)
            # stack = [(1,2,3,4,5), 5]
            self.load_const(self.space.newint(length))
            self.emit_compare(ast.Eq)
            left = length - 1
            right = 0
            match_context.emit_fail_jump(ops.POP_JUMP_IF_FALSE)
            # stack = [(1,2,3,4,5)]


        match_context.on_top -= 1 # the rest consumes the subject

        if star_index >= 0 and not star_captures:
            self._pattern_sequence_subscr(match_sequence, star_index, match_context)
            return

        if star_index >= 0:
            self.emit_op_arg(ops.UNPACK_EX, left + (right << 8))
            # stack = [(1,2,3,4,5), 5, 4, (2, 3), 1]
        elif length > 0:
            self.emit_op_arg(ops.UNPACK_SEQUENCE, length)
        else:
            self.emit_op(ops.POP_TOP)

        match_context.on_top += length
        with self.sub_pattern_context():
            for i, pattern in enumerate(patterns):
                match_context.on_top -= 1
                pattern.walkabout(self)

    def _pattern_sequence_subscr(self, match_sequence, star_index, match_context):
        # optimization: don't unpack the whole iterable, just access positions
        patterns = match_sequence.patterns
        match_context.on_top += 1 # keep subject around
        with self.sub_pattern_context():
            size = len(patterns)
            for i, pattern in enumerate(patterns):
                if i == star_index:
                    continue
                self.emit_op(ops.DUP_TOP)
                if i < star_index:
                    self.load_const(self.space.newint(i))
                else:
                    self.emit_op(ops.GET_LEN)
                    self.load_const(self.space.newint(size - i))
                    self.emit_op(ops.BINARY_SUBTRACT)
                self.emit_op(ops.BINARY_SUBSCR)
                pattern.walkabout(self)
        match_context.on_top -= 1
        self.emit_op(ops.POP_TOP)

    @update_pos_pattern
    def visit_MatchStar(self, match_star):
        self._pattern_store_name(match_star.name, match_star, self.match_context)

    @update_pos_pattern
    def visit_MatchMapping(self, match_mapping):
        match_context = self.match_context

        self.emit_op(ops.MATCH_MAPPING)
        match_context.on_top += 1
        match_context.emit_fail_jump(ops.POP_JUMP_IF_FALSE)

        if match_mapping.keys:
            length = len(match_mapping.keys)
            self.emit_op(ops.GET_LEN)
            self.load_const(self.space.newint(length))
            self.emit_compare(ast.GtE)
            match_context.emit_fail_jump(ops.POP_JUMP_IF_FALSE)

            # check for duplicates and wrong kinds of nodes
            w_seen = self.space.newset()
            for key in match_mapping.keys:
                if isinstance(key, ast.Constant):
                    if self.space.contains_w(w_seen, key.value):
                        keyrepr = self.space.text_w(self.space.repr(key.value))
                        self.error("mapping pattern checks duplicate key (%s)" % keyrepr, key)
                    self.space.call_method(w_seen, "add", key.value)
                elif not isinstance(key, ast.Attribute):
                    self.error("mapping pattern keys may only match literals and attribute lookups", key)

            w_keys = self._tuple_of_consts(match_mapping.keys)
            if w_keys is not None:
                self.load_const(w_keys)
            else:
                for key in match_mapping.keys:
                    key.walkabout(self)
                self.emit_op_arg(ops.BUILD_TUPLE, len(match_mapping.keys))
        else:
            length = 0
            self.load_const(self.space.newtuple([]))

        # stack: [subject, keys_tuple]
        self.emit_op(ops.MATCH_KEYS)
        # stack: [subject, keys_tuple, values_or_None]
        match_context.on_top += 2  # keys_tuple and values_or_None above subject

        # COPY 1 + LOAD_CONST None + IS_OP 1 mirrors CPython's compile.c pattern;
        # the peephole optimizer folds this into POP_JUMP_FORWARD_IF_NONE in CPython.
        self.emit_op_arg(ops.COPY, 1)
        self.load_const(self.space.w_None)
        self.emit_op_arg(ops.IS_OP, 1)  # True if values_copy is not None
        match_context.emit_fail_jump(ops.POP_JUMP_IF_FALSE)
        # stack (success): [subject, keys_tuple, values_tuple]

        if length:
            self.emit_op_arg(ops.UNPACK_SEQUENCE, length)
            # stack: [subject, keys_tuple, v_{n-1}, ..., v_0]
            match_context.on_top += length - 1  # values_tuple replaced by length values

            with self.sub_pattern_context():
                for i in range(length):
                    match_context.on_top -= 1
                    match_mapping.patterns[i].walkabout(self)
        else:
            # empty {}: values_or_None is an empty tuple; discard it
            self.emit_op(ops.POP_TOP)
            match_context.on_top -= 1

        # stack: [subject, keys_tuple]
        if match_mapping.rest:
            self.emit_op(ops.COPY_DICT_WITHOUT_KEYS)
            self.name_op(match_mapping.rest, ast.Store, match_mapping)
        else:
            self.emit_op(ops.POP_TOP)  # discard keys_tuple
        match_context.on_top -= 1

        self.emit_op(ops.POP_TOP)  # discard subject
        match_context.on_top -= 1

    @update_pos_pattern
    def visit_MatchOr(self, match_or):
        end = self.new_block()

        control = None
        control_list = None
        control_origins = None
        outer_match_context = self.match_context
        allow_always_passing = outer_match_context.allow_always_passing

        with self.new_match_context() as match_context:
            for i, pattern in enumerate(match_or.patterns):
                is_not_last = i < len(match_or.patterns) - 1
                match_context.allow_always_passing = allow_always_passing and not is_not_last
                self.emit_op(ops.DUP_TOP)

                assert match_context.on_top == 0
                if control is not None: # not the first case
                    match_context._init_names()
                pattern.walkabout(self)

                # make sure that the set of stored names is the same in all
                # branches
                if control is None:
                    control = match_context.names_stored
                    control_list = match_context.names_list
                    control_origins = match_context.names_origins
                else:
                    # check that the names are the same in the later alternative
                    if len(control) != len(match_context.names_stored):
                        self.error("alternative patterns bind different names", match_or)
                    permutation = [-1] * len(control)
                    for index, name in enumerate(match_context.names_list):
                        if name not in control:
                            self.error("alternative patterns bind different names", match_or)
                        permutation[index] = control[name]
                    permutation.reverse()
                    rots = compute_reordering(permutation)
                    for rot in rots:
                        self.emit_swaps(rot)
                self.emit_jump(ops.JUMP_FORWARD, end)
                match_context.next_case()

        # compile the "no match" case. pop the copy of the subject and fail
        # unconditionally.
        self.emit_op(ops.POP_TOP)
        outer_match_context.emit_fail_jump(ops.JUMP_FORWARD)

        self.use_next_block(end)
        # now we need more rotates! yay yay yay!
        assert control_list is not None
        nstores = len(control_list)
        nrots = nstores + 1 + outer_match_context.on_top + len(outer_match_context.names_stored)
        for i, name in enumerate(control_list):
            self.emit_swaps(nrots)
            outer_match_context.add_name(name, control_origins[i], self)

        # pop the copy of the subject
        self.emit_op(ops.POP_TOP)

    @update_pos_pattern
    def visit_MatchClass(self, match_class):
        match_context = self.match_context

        if match_class.kwd_attrs:
            attrs = {}
            for attr in match_class.kwd_attrs:
                if attr in attrs:
                    self.error("attribute name repeated in class pattern: '%s'" % attr, match_class)
                attrs[attr] = None
            kwd_attrs_w = [self.space.newtext(attr) for attr in match_class.kwd_attrs]
        else:
            kwd_attrs_w = []

        nargs = len(match_class.patterns) if match_class.patterns else 0
        nattrs = len(kwd_attrs_w)
        n = nargs + nattrs

        match_class.cls.walkabout(self)
        self.load_const(self.space.newtuple(kwd_attrs_w))
        self.emit_op_arg(ops.MATCH_CLASS, nargs)
        match_context.on_top += 1  # preserve the tuple (or None)

        match_context.emit_fail_jump(ops.POP_JUMP_IF_FALSE)

        if n:
            self.emit_op_arg(ops.UNPACK_SEQUENCE, n)
            # stack: [v_{n-1}, ..., v_0]
            match_context.on_top += n - 1  # tuple replaced by n values

            with self.sub_pattern_context():
                for i in range(n):
                    match_context.on_top -= 1
                    if i < nargs:
                        pattern = match_class.patterns[i]
                    else:
                        pattern = match_class.kwd_patterns[i - nargs]
                    pattern.walkabout(self)
            # tuple already consumed by UNPACK_SEQUENCE
        else:
            # no sub-patterns: discard the empty tuple
            match_context.on_top -= 1
            self.emit_op(ops.POP_TOP)

    # PEP 695 type parameter support

    def _load_pypy_typing_attr(self, attr_name):
        """Load an attribute from the _pypy_typing module."""
        # Import _pypy_typing and get attribute
        # Use IMPORT_NAME to import the module
        self.load_const(self.space.newint(0))  # level = 0
        self.load_const(self.space.newtuple([self.space.newtext(attr_name)]))  # fromlist
        self.emit_op_name(ops.IMPORT_NAME, self.names, '_pypy_typing')
        self.emit_op_name(ops.IMPORT_FROM, self.names, attr_name)
        self.emit_op(ops.ROT_TWO)
        self.emit_op(ops.POP_TOP)  # Pop the module, keep the attribute

    def _emit_type_alias_type_call(self, type_alias, alias_name, type_param_names):
        """Emit code to create a TypeAliasType.

        This is shared between visit_TypeAlias (for simple type aliases)
        and TypeParamBlockCodeGenerator._compile (for generic type aliases).

        Args:
            type_alias: The TypeAlias AST node
            alias_name: The name of the type alias
            type_param_names: List of type parameter names (empty for simple aliases)
        """
        # 1. Load TypeAliasType & name
        self._load_pypy_typing_attr('_make_typealiastype')
        self.load_const(self.space.newtext(alias_name))

        # 2. Create evaluate function for lazy value evaluation
        code, qualname = self.sub_scope(TypeAliasValueCodeGenerator,
                                        alias_name, type_alias, type_alias.lineno)
        self._make_function(code, qualname=qualname)

        # 3. Build type_params tuple
        for name in type_param_names:
            self.name_op(name, ast.Load, type_alias)
        self.emit_op_arg(ops.BUILD_TUPLE, len(type_param_names))

        # 4. Call _make_typealiastype(name, evaluate_func, type_params)
        self.emit_op_arg(ops.CALL_FUNCTION, 3)

    def visit_TypeAlias(self, type_alias):
        """Generate code for: type X[T, ...] = value

        Creates a TypeAliasType with lazy value evaluation.
        """
        target = type_alias.name
        assert isinstance(target, ast.Name)
        alias_name = target.id

        if type_alias.type_params:
            # For generic type aliases (with type params), use the TypeParamBlockCodeGenerator
            # which handles the nested scope structure properly.
            type_params_node = self.symbols.type_params_nodes[type_alias]
            code, qualname = self.sub_scope(TypeParamBlockCodeGenerator,
                                            alias_name, type_params_node,
                                            type_alias.lineno)
            self._make_function(code, qualname=qualname)
            self.emit_op_arg(ops.CALL_FUNCTION, 0)  # Call the function to get the TypeAliasType
        else:
            # For simple type aliases (no type params), create the TypeAliasType directly
            self._emit_type_alias_type_call(type_alias, alias_name, [])

        # Store result to alias name
        self.name_op(alias_name, ast.Store, type_alias)

    def visit_TypeVar(self, type_var):
        """Generate code to create a TypeVar.

        For bounds/constraints, creates lazy evaluation functions.
        """
        name = type_var.name

        if type_var.bound is not None:
            # Call _pypy_typing._make_typevar_with_bound(name, evaluate_bound)
            # or _pypy_typing._make_typevar_with_constraints(name, evaluate_constraints).
            # Check if bound is a Tuple (constraints) or single expression (bound)
            self._load_pypy_typing_attr('_make_typevar_with_constraints' if isinstance(type_var.bound, ast.Tuple) else '_make_typevar_with_bound')

            # Load name
            self.load_const(self.space.newtext(type_var.name))

            # Create lambda for lazy bound evaluation
            code, qualname = self.sub_scope(TypeVarBoundCodeGenerator,
                                            type_var.name, type_var, type_var.lineno)
            self._make_function(code, qualname=qualname)

            self.emit_op_arg(ops.CALL_FUNCTION, 2)
        else:
            # Simple TypeVar without bound or constraints
            # Call _pypy_typing._make_typevar(name)
            self._load_pypy_typing_attr('_make_typevar')
            self.load_const(self.space.newtext(type_var.name))
            self.emit_op_arg(ops.CALL_FUNCTION, 1)

        # Store to the name
        self.name_op(name, ast.Store, type_var)

    def visit_ParamSpec(self, param_spec):
        """Generate code to create a ParamSpec."""
        # Call _pypy_typing._make_paramspec(name)
        self._load_pypy_typing_attr('_make_paramspec')
        self.load_const(self.space.newtext(param_spec.name))
        self.emit_op_arg(ops.CALL_FUNCTION, 1)

        # Store to the name
        self.name_op(param_spec.name, ast.Store, param_spec)

    def visit_TypeVarTuple(self, type_var_tuple):
        """Generate code to create a TypeVarTuple."""
        # Call _pypy_typing._make_typevartuple(name)
        self._load_pypy_typing_attr('_make_typevartuple')
        self.load_const(self.space.newtext(type_var_tuple.name))
        self.emit_op_arg(ops.CALL_FUNCTION, 1)

        # Store to the name
        self.name_op(type_var_tuple.name, ast.Store, type_var_tuple)


class TopLevelCodeGenerator(PythonCodeGenerator):

    def __init__(self, space, tree, symbols, compile_info, set_debug_flag=False):
        if not we_are_translated():
            self._debug_flag = set_debug_flag # to set strategic pdbs
        self.is_async_seen = False
        PythonCodeGenerator.__init__(self, space, "<module>", tree, -1,
                                     symbols, compile_info, qualname=None)

    def _compile(self, tree):
        if isinstance(tree, ast.Module):
            self.first_lineno = 1

        self._maybe_setup_annotations()
        tree.walkabout(self)

    def _get_code_flags(self):
        flags = 0
        if self.scope.doc_removable:
            flags |= consts.CO_KILL_DOCSTRING
        if self.is_async_seen:
            flags |= consts.CO_COROUTINE
        return flags

    def _check_async_function(self):
        top_level = self.allows_top_level_await()
        if top_level:
            self.is_async_seen = True
        return top_level


class AbstractFunctionCodeGenerator(PythonCodeGenerator):

    def _get_code_flags(self):
        scope = self.scope
        assert isinstance(scope, symtable.FunctionScope)
        flags = consts.CO_NEWLOCALS
        if scope.optimized:
            flags |= consts.CO_OPTIMIZED
        if scope.nested:
            flags |= consts.CO_NESTED
        if scope.is_generator and not scope.is_coroutine:
            flags |= consts.CO_GENERATOR
        if not scope.is_generator and scope.is_coroutine:
            flags |= consts.CO_COROUTINE
        if scope.is_generator and scope.is_coroutine:
            flags |= consts.CO_ASYNC_GENERATOR
        if scope.has_yield_inside_try:
            flags |= consts.CO_YIELD_INSIDE_TRY
        if scope.has_variable_arg:
            flags |= consts.CO_VARARGS
        if scope.has_keywords_arg:
            flags |= consts.CO_VARKEYWORDS
        if scope.doc_removable:
            flags |= consts.CO_KILL_DOCSTRING
        return PythonCodeGenerator._get_code_flags(self) | flags

    def _init_argcounts(self, args):
        if args.posonlyargs:
            self.argcount += len(args.posonlyargs)
            self.posonlyargcount = len(args.posonlyargs)
        if args.args:
            self.argcount += len(args.args)
        if args.kwonlyargs:
            self.kwonlyargcount = len(args.kwonlyargs)

    def _visit_type_params_and_collect_names(self, type_params):
        names = []
        for type_param in type_params:
            type_param.walkabout(self)
            assert (
                isinstance(type_param, ast.TypeVar)
                or isinstance(type_param, ast.ParamSpec)
                or isinstance(type_param, ast.TypeVarTuple)
            )
            names.append(type_param.name)
        return names


class FunctionCodeGenerator(AbstractFunctionCodeGenerator):

    def _compile(self, func):
        assert isinstance(func, ast.FunctionDef)
        self.first_lineno = func.lineno
        if func.decorator_list and func.decorator_list[0].lineno > 0:
            self.first_lineno = func.decorator_list[0].lineno
        has_docstring = self.ensure_docstring_constant(func.body)
        args = func.args
        assert isinstance(args, ast.arguments)
        self._init_argcounts(args)
        start = 1 if has_docstring else 0
        self._visit_body(func.body, start)

class AsyncFunctionCodeGenerator(AbstractFunctionCodeGenerator):

    def _compile(self, func):
        assert isinstance(func, ast.AsyncFunctionDef)
        self.first_lineno = func.lineno
        if func.decorator_list and func.decorator_list[0].lineno > 0:
            self.first_lineno = func.decorator_list[0].lineno
        has_docstring = self.ensure_docstring_constant(func.body)
        args = func.args
        assert isinstance(args, ast.arguments)
        self._init_argcounts(args)
        start = 1 if has_docstring else 0
        self._visit_body(func.body, start)

    def _check_async_function(self):
        return True

class LambdaCodeGenerator(AbstractFunctionCodeGenerator):

    def _compile(self, lam):
        assert isinstance(lam, ast.Lambda)
        args = lam.args
        assert isinstance(args, ast.arguments)
        self._init_argcounts(args)
        # Prevent a string from being the first constant and thus a docstring.
        self.add_const(self.space.w_None)
        lam.body.walkabout(self)
        self.emit_op(ops.RETURN_VALUE)


class AnnotationScopeCodeGenerator(AbstractFunctionCodeGenerator):
    """Base class for annotation scope code generators with class dict access.

    This provides the overridden name_op method that uses LOAD_FROM_DICT_OR_*
    opcodes when inside a class context (i.e., when __classdict__ is a free var).
    """

    def _needs_classdict_lookup(self):
        """Check if this scope needs __classdict__ access."""
        return '__classdict__' in self.free_vars

    def name_op(self, identifier, ctx, node):
        """Override to use LOAD_FROM_DICT_OR_* when in class context.

        This implements CPython's class namespace access for annotation scopes:
        - SCOPE_GLOBAL_IMPLICIT: check class dict first, then globals
        - SCOPE_FREE: check class dict first, then cell

        Note: This means class-level names shadow type parameters when they
        have the same name, matching CPython's behavior.
        """
        if ctx != ast.Load or not self._needs_classdict_lookup():
            return PythonCodeGenerator.name_op(self, identifier, ctx, node)

        # Skip __classdict__ itself - use normal resolution
        if identifier == '__classdict__':
            return PythonCodeGenerator.name_op(self, identifier, ctx, node)

        scope = self.scope.lookup(identifier)

        # For implicit globals, check class dict first, then globals
        if scope == symtable.SCOPE_GLOBAL_IMPLICIT:
            self.emit_op_arg(ops.LOAD_DEREF, self.free_vars['__classdict__'])
            self.emit_op_name(ops.LOAD_FROM_DICT_OR_GLOBALS, self.names, identifier)
        # For free vars, check class dict first, then cell
        elif scope == symtable.SCOPE_FREE:
            self.emit_op_arg(ops.LOAD_DEREF, self.free_vars['__classdict__'])
            self.emit_op_arg(ops.LOAD_FROM_DICT_OR_DEREF,
                            self.add_name(self.free_vars, identifier))
        else:
            # Local, cell, or explicit global - use normal resolution
            return PythonCodeGenerator.name_op(self, identifier, ctx, node)


class TypeParamBlockCodeGenerator(AnnotationScopeCodeGenerator):
    """Code generator for the TypeParamBlock scope for type aliases.

    This generates code that:
    1. Creates type params (TypeVar, ParamSpec, TypeVarTuple)
    2. Creates the value evaluation function
    3. Creates and returns the TypeAliasType
    """

    def _compile(self, type_params_node):
        # type_params_node is a TypeParamsNode wrapper
        assert isinstance(type_params_node, symtable.TypeParamsNode)
        type_alias = type_params_node.node
        assert isinstance(type_alias, ast.TypeAlias)
        self.first_lineno = type_alias.lineno
        self.add_const(self.space.w_None)

        target = type_alias.name
        assert isinstance(target, ast.Name)
        alias_name = target.id

        # 1. Create type params and store them
        type_param_names = self._visit_type_params_and_collect_names(type_alias.type_params)

        # 2. Create and call TypeAliasType
        self._emit_type_alias_type_call(type_alias, alias_name, type_param_names)

        # Return the TypeAliasType
        self.emit_op(ops.RETURN_VALUE)


class TypeAliasValueCodeGenerator(AnnotationScopeCodeGenerator):
    """Code generator for the lazy evaluation function of a type alias value."""

    def _compile(self, type_alias):
        assert isinstance(type_alias, ast.TypeAlias)
        self.first_lineno = type_alias.lineno
        self.add_const(self.space.w_None)
        type_alias.value.walkabout(self)
        self.emit_op(ops.RETURN_VALUE)


class TypeVarBoundCodeGenerator(AnnotationScopeCodeGenerator):
    """Code generator for the lazy evaluation function of a TypeVar bound."""

    def _compile(self, type_var):
        assert isinstance(type_var, ast.TypeVar)
        self.first_lineno = type_var.lineno
        self.add_const(self.space.w_None)
        assert type_var.bound is not None
        type_var.bound.walkabout(self)
        self.emit_op(ops.RETURN_VALUE)


class GenericFunctionTypeParamsCodeGenerator(AnnotationScopeCodeGenerator):
    """Code generator for the TypeParamBlock scope for generic functions.

    This generates code that:
    1. Creates type params (TypeVar, ParamSpec, TypeVarTuple)
    2. Builds a tuple of type params
    3. Loads defaults from args (passed from outer scope)
    4. Creates the inner function (with annotations, body)
    5. Sets __type_params__ on the function
    6. Returns the function
    """

    def _compile(self, type_params_node):
        assert isinstance(type_params_node, symtable.TypeParamsNode)
        func = type_params_node.node
        assert isinstance(func, ast.FunctionDef) or isinstance(func, ast.AsyncFunctionDef)
        self.first_lineno = func.lineno
        self.add_const(self.space.w_None)

        # 1. Create type params and store them
        type_param_names = self._visit_type_params_and_collect_names(func.type_params)

        # 2. Build type_params tuple
        for name in type_param_names:
            self.name_op(name, ast.Load, func)
        self.emit_op_arg(ops.BUILD_TUPLE, len(type_param_names))

        # 3. Load defaults from args
        args = func.args
        funcflags = 0
        if args.defaults is not None and len(args.defaults) > 0:
            self.emit_op_arg(ops.LOAD_FAST, 0)
            funcflags |= 0x01
            self.argcount += 1
        if symtable.has_kw_defaults(args.kw_defaults):
            self.emit_op_arg(ops.LOAD_FAST, self.argcount)
            funcflags |= 0x02
            self.argcount += 1

        # 4. Create the inner function (annotations handled by _make_function_body)
        if isinstance(func, ast.AsyncFunctionDef):
            self._make_function_body(func, funcflags)
        else:
            assert isinstance(func, ast.FunctionDef)
            self._make_function_body(func, funcflags)

        # 5. Set __type_params__ on the function
        # Stack: [type_params_tuple, function]
        # STORE_ATTR does TOS.name = TOS1, so we need [value, object] = [type_params_tuple, function]
        self.emit_op(ops.DUP_TOP)  # [type_params_tuple, function, function]
        self.emit_op(ops.ROT_THREE)  # [function, type_params_tuple, function]
        self.emit_op_name(ops.STORE_ATTR, self.names, '__type_params__')  # [function]

        # 6. Return the function
        self.emit_op(ops.RETURN_VALUE)


class GenericClassTypeParamsCodeGenerator(AnnotationScopeCodeGenerator):
    """Code generator for the TypeParamBlock scope for generic classes.

    This generates code that:
    1. Creates type params (TypeVar, ParamSpec, TypeVarTuple)
    2. Builds a tuple of type params
    3. Creates Generic[T, ...] base and stores to .generic_base
    4. Creates the inner class with Generic[T, ...] appended to bases
    5. Sets __type_params__ on the class
    6. Returns the class
    """

    def _compile(self, type_params_node):
        assert isinstance(type_params_node, symtable.TypeParamsNode)
        cls = type_params_node.node
        assert isinstance(cls, ast.ClassDef)
        self.first_lineno = cls.lineno
        self.add_const(self.space.w_None)

        # 1. Create type params and store them
        type_param_names = self._visit_type_params_and_collect_names(cls.type_params)

        # 2. Build type_params tuple
        for name in type_param_names:
            self.name_op(name, ast.Load, cls)
        self.emit_op_arg(ops.BUILD_TUPLE, len(type_param_names))

        # 3. Create Generic[T, ...] base (mirrors CPython's INTRINSIC_SUBSCRIPT_GENERIC)
        # Stack: [type_params_tuple]
        self.emit_op(ops.DUP_TOP)                       # [tuple, tuple]
        self._load_pypy_typing_attr('Generic')          # [tuple, tuple, Generic]
        self.emit_op(ops.ROT_TWO)                       # [tuple, Generic, tuple]
        self.emit_op(ops.BINARY_SUBSCR)                 # [tuple, Generic[T, ...]]
        self.name_op('.generic_base', ast.Store, cls)   # [tuple]

        # 4. Create the inner class with .generic_base appended to bases
        # Create synthetic AST Name node for .generic_base (like CPython)
        generic_base_node = ast.Name('.generic_base', ast.Load,
                                           cls.lineno, cls.col_offset,
                                           cls.end_lineno, cls.end_col_offset)
        # Build modified bases list
        bases = list(cls.bases) if cls.bases else []
        bases.append(generic_base_node)
        self._make_class_body(cls, bases=bases)

        # 5. Set __type_params__ on the class
        # Stack: [type_params_tuple, class]
        # STORE_ATTR does TOS.name = TOS1, so we need [value, object] = [type_params_tuple, class]
        self.emit_op(ops.DUP_TOP)  # [type_params_tuple, class, class]
        self.emit_op(ops.ROT_THREE)  # [class, type_params_tuple, class]
        # Now TOS=class (object), TOS1=type_params_tuple (value)
        self.emit_op_name(ops.STORE_ATTR, self.names, '__type_params__')  # [class]

        # 6. Return the class
        self.emit_op(ops.RETURN_VALUE)


class ComprehensionCodeGenerator(AbstractFunctionCodeGenerator):

    def _compile(self, node):
        self.argcount = 1
        assert isinstance(node, ast.expr)
        self.update_position(node)
        node.build_container_and_load_iter(self)
        self._comp_generator(node, node.get_generators())
        self._end_comp()

    def comprehension_load_iter(self):
        self.emit_op_arg(ops.LOAD_FAST, 0)

    def _end_comp(self):
        self.emit_op(ops.RETURN_VALUE)

    def _check_async_function(self):
        return True


class GenExpCodeGenerator(ComprehensionCodeGenerator):

    def _end_comp(self):
        pass

    def _get_code_flags(self):
        flags = ComprehensionCodeGenerator._get_code_flags(self)
        return flags | consts.CO_GENERATOR


class ClassCodeGenerator(PythonCodeGenerator):

    def _compile(self, cls):
        assert isinstance(cls, ast.ClassDef)
        self.ensure_docstring_constant(cls.body)
        self.first_lineno = cls.lineno
        if cls.decorator_list and cls.decorator_list[0].lineno > 0:
            self.first_lineno = cls.decorator_list[0].lineno
        # bit weird, but CPython does that too: the line of the artificial
        # first instructions is that of the first decorator
        self.update_position((self.first_lineno, -1, -1, -1))
        self.argcount = 1
        # Initialize __classdict__ with locals() if any annotation scope needs it
        # This must be done at the very start, before any names are stored
        classdict_scope = self.scope.lookup("__classdict__")
        if classdict_scope == symtable.SCOPE_CELL:
            self.emit_op(ops.LOAD_LOCALS)  # Push locals() dict
            self.emit_op_arg(ops.STORE_DEREF, self.cell_vars["__classdict__"])
        # load (global) __name__ ...
        self.name_op("__name__", ast.Load, None)
        # ... and store it as __module__
        self.name_op("__module__", ast.Store, None)
        # store the qualname
        w_qualname = self.space.newtext(self.qualname)
        self.load_const(w_qualname)
        self.name_op("__qualname__", ast.Store, None)
        self._maybe_setup_annotations()
        # compile the body proper
        self._handle_body(cls.body)

        self.no_position_info()
        # Store __classdictcell__ so type.__new__ can repoint the cell at the
        # real class __dict__ after the class is created (PEP 695 lazy bounds /
        # type aliases that read the class namespace after mutation).
        classdict_scope = self.scope.lookup("__classdict__")
        if classdict_scope == symtable.SCOPE_CELL:
            self.emit_op_arg(ops.LOAD_CLOSURE, self.cell_vars["__classdict__"])
            self.name_op("__classdictcell__", ast.Store, None)
        # return the (empty) __class__ cell
        scope = self.scope.lookup("__class__")
        if scope == symtable.SCOPE_CELL_CLASS:
            # Return the cell where to store __class__
            self.emit_op_arg(ops.LOAD_CLOSURE, self.cell_vars["__class__"])
            self.emit_op(ops.DUP_TOP)
            self.name_op("__classcell__", ast.Store, None)
        else:
            # This happens when nobody references the cell
            self.load_const(self.space.w_None)
        self.emit_op(ops.RETURN_VALUE)

    def _get_code_flags(self):
        flags = 0
        if self.scope.doc_removable:
            flags |= consts.CO_KILL_DOCSTRING
        return PythonCodeGenerator._get_code_flags(self) | flags


class CallCodeGenerator(object):
    def __init__(self, codegenerator, nargs_pushed, args, keywords):
        self.space = codegenerator.space
        self.codegenerator = codegenerator
        self.nargs_pushed = nargs_pushed
        self.args = args
        self.keywords = keywords

        self.have_starargs = False
        # the number of dictionaries on the stack
        self.have_kwargs = False
        self.keyword_names_w = []
        self.seen_keyword_names = {}

    def _make_starargs_list(self):
        if not self.have_starargs:
            self.codegenerator.emit_op_arg(ops.BUILD_LIST, self.nargs_pushed)
            self.have_starargs = True
            self.nargs_pushed = 0
        else:
            assert self.nargs_pushed == 0

    def _push_args(self):
        if len(self.args) == 1 and not self.nargs_pushed:
            arg = self.args[0]
            if isinstance(arg, ast.Starred):
                arg.value.walkabout(self.codegenerator)
                self.have_starargs = True
                return

        for elt in self.args:
            if isinstance(elt, ast.Starred):
                # we have a *arg
                self._make_starargs_list()
                elt.value.walkabout(self.codegenerator)
                self.codegenerator.emit_op_arg(ops.LIST_EXTEND, 1)
                continue
            if self.nargs_pushed >= MAX_STACKDEPTH_CONTAINERS // 2:
                # stack depth getting too big
                self._make_starargs_list()
            elt.walkabout(self.codegenerator)
            if self.have_starargs:
                self.codegenerator.emit_op_arg(ops.LIST_APPEND, 1)
            else:
                self.nargs_pushed += 1
        if self.have_starargs:
            self.codegenerator.emit_op(ops.LIST_TO_TUPLE)

    def _pack_kwargs_into_dict(self):
        if self.keyword_names_w:
            self.codegenerator._load_constant_tuple(self.keyword_names_w)
            # XXX use BUILD_MAP for size 1?
            self.codegenerator.emit_op_arg(ops.BUILD_CONST_KEY_MAP, len(self.keyword_names_w))
            self.keyword_names_w = []
            if self.have_kwargs: # we already have a map, merge the new one in
                self.codegenerator.emit_op(ops.DICT_MERGE)
            self.have_kwargs = True

    def _push_kwargs(self):
        if len(self.keywords) == 1:
            kw = self.keywords[0]
            assert isinstance(kw, ast.keyword)
            if kw.arg is None:
                # exactly a **kwarg, no need to copy dicts around
                # (cpython cannot do this, because the call machinery really
                # *needs* a dict. but in argument.py deals with non-dicts just
                # fine)
                kw.value.walkabout(self.codegenerator)
                self.have_kwargs = True
                return
        for kw in self.keywords:
            assert isinstance(kw, ast.keyword)
            self.codegenerator.check_forbidden_name(kw.arg, kw)
            if kw.arg is None:
                # if we see **args or if the number of keywords is huge,
                # pack up keywords on the stack so far
                self._pack_kwargs_into_dict()
                if not self.have_kwargs:
                    # no kwargs, build an empty dict
                    self.codegenerator.emit_op_arg(ops.BUILD_MAP, 0)
                kw.value.walkabout(self.codegenerator)
                self.codegenerator.emit_op(ops.DICT_MERGE)
                self.have_kwargs = True
                continue
            if kw.arg in self.seen_keyword_names:
                self.codegenerator.error(
                        "keyword argument repeated: %s" % (kw.arg, ), kw)
            self.seen_keyword_names[kw.arg] = None
            if len(self.keyword_names_w) > MAX_STACKDEPTH_CONTAINERS // 2:
                self._pack_kwargs_into_dict()
            w_name = self.space.newtext(kw.arg)
            self.keyword_names_w.append(misc.intern_if_common_string(self.space, w_name))
            kw.value.walkabout(self.codegenerator)

    def _make_starargs_at_end(self):
        if self.nargs_pushed == 0:
            self.codegenerator._load_constant_tuple([])
        else:
            self.codegenerator.emit_op_arg(ops.BUILD_TUPLE, self.nargs_pushed)
        self.have_starargs = True

    def _push_tuple_positional_args_if_necessary(self):
        if self.have_starargs:
            # can't use CALL_FUNCTION_KW anyway, because we already have a
            # tuple as the positional args
            return
        # we might get away with using CALL_FUNCTION_KW if there are no **kwargs
        for kw in self.keywords:
            assert isinstance(kw, ast.keyword)
            if kw.arg is None:
                # we found a **kwarg, thus we're using CALL_FUNCTION_EX, we
                # need to pack up positional arguments first
                self._make_starargs_at_end()
                break
        if not self.have_starargs and len(self.keywords) > MAX_STACKDEPTH_CONTAINERS // 2:
            # we have a huge amount of keyword args, thus we also need to use
            # CALL_FUNCTION_EX
            self._make_starargs_at_end()

    def emit_call(self):
        keywords = self.keywords
        codegenerator = self.codegenerator
        space = self.space
        if self.args is not None:
            self._push_args()

        # Repeat procedure for keyword args
        if keywords is None or len(keywords) == 0:
            if not self.have_starargs:
                # no *args, no keyword args, no **kwargs
                codegenerator.emit_op_arg(ops.CALL_FUNCTION, self.nargs_pushed)
                return
        else:
            self._push_tuple_positional_args_if_necessary()
            self._push_kwargs()

        if not self.have_kwargs and not self.have_starargs:
            # can use CALL_FUNCTION_KW
            assert len(self.keyword_names_w) > 0 # otherwise we would have used CALL_FUNCTION
            codegenerator._load_constant_tuple(self.keyword_names_w)
            codegenerator.emit_op_arg(ops.CALL_FUNCTION_KW, self.nargs_pushed + len(self.keyword_names_w))
        else:
            self._pack_kwargs_into_dict()
            codegenerator.emit_op_arg(ops.CALL_FUNCTION_EX, int(self.have_kwargs))

def rot_n(l, rotarg):
    # act like the ROT_N bytecode on l
    top = l[-1]
    for i in range(rotarg - 1):
        l[-i-1] = l[-i-2]
    l[-rotarg] = top

def compute_reordering(l):
    if not we_are_translated():
        assert set(l) == set(range(len(l)))

    # look for descending chains
    correct_lower_index = 0
    while correct_lower_index < len(l) - 1:
        if l[correct_lower_index] > l[correct_lower_index + 1]:
            correct_lower_index += 1
        else:
            break

    rot_sequence = []
    while correct_lower_index < len(l) - 1:
        # bring the top element to the right place
        top = l[-1]
        if top > l[correct_lower_index]:
            # merge it into the  chain at the beginning
            index = -1
            for index in range(correct_lower_index + 1):
                if l[index] < top:
                    break
            assert index >= 0
            rotarg = len(l) - index
        else:
            # sort it next to the ascending chain
            rotarg = len(l) - correct_lower_index - 1
        rot_sequence.append(rotarg)
        rot_n(l, rotarg)
        correct_lower_index += 1

    # paranoia
    target = len(l) - 1
    for element in l:
        assert element == target
        target -= 1
    assert target == -1
    return rot_sequence


def view(startblock):
    from rpython.translator.tool.graphpage import GraphPage, DotGen
    if isinstance(startblock, list):
        blocks = startblock
        startblock = None
    else:
        blocks = startblock.post_order()
    graph = DotGen('block')
    blocknames = {block: "block_%s" % (i, ) for i, block in enumerate(blocks)}
    for i, block in enumerate(blocks):
        name = blocknames[block]
        label = ["pos in blocks: %s/%s\\n" % (i + 1, len(blocks))]
        if hasattr(block, 'initial_depth'):
            label.append('initial stack depth: %s' % (block.initial_depth, ))
        if block.marked != 0:
            label.append("marked: %s\\n" % block.marked)

        fillcolor = "white"
        if block is startblock:
            fillcolor = "gray"
        color = "black"

        for j, instr in enumerate(block.instructions):
            str_instr = "%5s: %s" % (instr.position_info[0], instr.opname())
            if instr.opcode >= ops.HAVE_ARGUMENT and instr.jump is None:
                str_instr += " %s" % (instr.arg, )
            if instr._stack_depth_after != -99:
                str_instr += " stack depth after: %s" % instr._stack_depth_after
                if instr._stack_depth_after < 0:
                    fillcolor = "red"
            label.append(str_instr)
            if instr.jump is not None:
                graph.emit_node(name, shape="box", label="\\l".join(label), fillcolor=fillcolor, color=color)
                nextname = "block_%s_%s" % (i, j)
                graph.emit_edge(name, blocknames.get(instr.jump, "unknown_block"))
                if j != len(block.instructions) - 1:
                    label = []
                    graph.emit_edge(name, nextname, color="green")
                    name = nextname
                    color = "green"
        graph.emit_node(name, shape="box", label="\\l".join(label), fillcolor=fillcolor, color=color)
        if block.next_block is not None:
            if (not block.instructions or block.instructions[-1].opcode not in
                    (ops.JUMP_FORWARD, ops.JUMP_ABSOLUTE, ops.RETURN_VALUE,
                        ops.RETURN_CONST, ops.RERAISE, ops.RAISE_VARARGS)):
                color = "black"
            else:
                color = "grey"
            graph.emit_edge(name, blocknames.get(block.next_block, "unknown_block"), color=color)

        from rpython.translator.tool.graphpage import FlowGraphPage
    p = GraphPage()
    p.links = {}
    p.source = graph.generate(target=None)
    p.display()

