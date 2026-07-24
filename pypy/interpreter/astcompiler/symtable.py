"""
Symbol tabling building.
"""

from rpython.rlib.objectmodel import specialize
from pypy.interpreter.astcompiler import ast, consts, misc
from pypy.interpreter.pyparser.error import SyntaxError

# These are for internal use only:
SYM_BLANK = 0
SYM_GLOBAL = 1
SYM_ASSIGNED = 2  # (DEF_LOCAL in CPython3). Or deleted actually.
SYM_PARAM = 2 << 1
SYM_NONLOCAL = 2 << 2
SYM_USED = 2 << 3
SYM_ANNOTATED = 2 << 4
SYM_COMP_ITER = 2 << 5
SYM_TYPE_PARAM = 2 << 6
SYM_BOUND = (SYM_PARAM | SYM_ASSIGNED)

# codegen.py actually deals with these:
SCOPE_UNKNOWN = 0
SCOPE_GLOBAL_IMPLICIT = 1
SCOPE_GLOBAL_EXPLICIT = 2
SCOPE_LOCAL = 3
SCOPE_FREE = 4
SCOPE_CELL = 5
SCOPE_CELL_CLASS = 6     # for "__class__" inside class bodies only

# The kinds an annotation scope can have.  They pick the wording of the
# "<what> cannot be used within <where>" errors, exactly as ste_type does in
# symtable_raise_if_annotation_block().
TYPE_PARAM_BLOCK = 0
TYPE_ALIAS_BLOCK = 1
TYPE_VAR_BOUND_BLOCK = 2

BLOCK_CONTEXTS = [
    "the definition of a generic",   # TYPE_PARAM_BLOCK
    "a type alias",                  # TYPE_ALIAS_BLOCK
    "a TypeVar bound",               # TYPE_VAR_BOUND_BLOCK
]


class TypeParamsNode(ast.AST):
    """A wrapper node for the type params scope key.

    This is needed because node.type_params is a list which isn't hashable.
    We use this wrapper as the scope key for the TypeParamBlock scope.
    Works with TypeAlias, FunctionDef, AsyncFunctionDef, and ClassDef nodes.
    """
    def __init__(self, node):
        self.node = node  # TypeAlias, FunctionDef, AsyncFunctionDef, or ClassDef


class Scope(object):

    can_be_optimized = False
    is_coroutine = False
    class_entry = None  # Set by AnnotationScope for class scope visibility
    # PEP 709; defined here so plain attribute reads work on any Scope (no
    # getattr in RPython).  maybe_inline/comp_inlined/inlined_bound_names are
    # set on ComprehensionScope; comp_private_names is set on the enclosing
    # scope: names known here only through an inlined comprehension, which
    # must stay invisible to sibling child scopes.
    maybe_inline = False
    comp_inlined = False
    inlined_bound_names = None
    comp_private_names = None

    def __init__(self, name, lineno=0, col_offset=0):
        self.lineno = lineno
        self.col_offset = col_offset
        self.parent = None
        self.name = name
        self.optimized = False
        self.symbols = None
        self.roles = {}
        self.varnames = []
        self.children = []
        self.free_vars = []    # a bag of names: the order doesn't matter here
        self.temp_name_counter = 1
        self.has_free = False
        self.child_has_free = False
        self.nested = False
        self.doc_removable = False
        self.contains_annotated = False
        self.nonlocal_directives = {} # name -> ast node
        self._in_try_body_depth = 0
        self.comp_iter_target = False
        self.comp_iter_expr = 0

    def error(self, msg, ast_node):
        if ast_node is None:
            lineno = self.lineno
            col_offset = self.col_offset + 1
            end_lineno = end_col_offset = 0
        else:
            lineno = ast_node.lineno
            col_offset = ast_node.col_offset + 1
            end_lineno = ast_node.end_lineno
            end_col_offset = ast_node.end_col_offset + 1
        raise SyntaxError(
            msg, lineno, col_offset,
            end_lineno=end_lineno, end_offset=end_col_offset)

    def lookup(self, name):
        """Find the scope of identifier 'name'."""
        return self.symbols.get(self.mangle(name), SCOPE_UNKNOWN)

    def lookup_role(self, name):
        return self.roles.get(self.mangle(name), SYM_BLANK)

    def new_temporary_name(self):
        """Return the next temporary name.

        This must be in sync with PythonCodeGenerator's counter.
        """
        self.note_symbol("_[%d]" % (self.temp_name_counter,), SYM_ASSIGNED)
        self.temp_name_counter += 1

    def note_symbol(self, identifier, role, ast_node=None):
        """Record that identifier occurs in this scope."""
        mangled = self.mangle(identifier)
        new_role = role
        if mangled in self.roles:
            old_role = self.roles[mangled]
            if old_role & SYM_PARAM and role & SYM_PARAM:
                err = "duplicate argument '%s' in function definition" % \
                    (identifier,)
                self.error(err, ast_node)
            if old_role & SYM_TYPE_PARAM and role & SYM_TYPE_PARAM:
                err = "duplicate type parameter '%s'" % (identifier,)
                self.error(err, ast_node)
            new_role |= old_role
        if self.comp_iter_target:
            if new_role & (SYM_GLOBAL | SYM_NONLOCAL):
                self.error(
                    "comprehension inner loop cannot rebind assignment expression target '%s'" % identifier,
                    ast_node)
            new_role |= SYM_COMP_ITER
        self.roles[mangled] = new_role
        if role & SYM_PARAM:
            self.varnames.append(mangled)
        return mangled

    def note_try_start(self, try_node):
        """Called when a try is found, before visiting the body."""
        self._in_try_body_depth += 1

    def note_try_end(self, try_node):
        """Called after visiting a try body."""
        self._in_try_body_depth -= 1

    def note_yield(self, yield_node):
        """Called when a yield is found."""
        self.error("'yield' outside function", yield_node)

    def note_yieldFrom(self, yieldFrom_node):
        """Called when a yield from is found."""
        self.error("'yield' outside function", yieldFrom_node)

    def note_await(self, await_node):
        """Called when await is found."""
        self.error("'await' outside function", await_node)

    def note_return(self, ret):
        """Called when a return statement is found."""
        pass

    def note_import_star(self, imp):
        """Called when a star import is found."""
        return False

    def mangle(self, name):
        if self.parent:
            return self.parent.mangle(name)
        else:
            return name

    def add_child(self, child_scope):
        """Note a new child scope."""
        child_scope.parent = self
        self.children.append(child_scope)
        # like CPython, disallow *all* assignment expressions in the outermost
        # iterator expression of a comprehension, even those inside a nested
        # comprehension or a lambda expression.
        child_scope.comp_iter_expr = self.comp_iter_expr

    def _finalize_name(self, name, flags, local, bound, free, globs, typeparams):
        """Decide on the scope of a name."""
        if flags & SYM_GLOBAL:
            self.symbols[name] = SCOPE_GLOBAL_EXPLICIT
            globs[name] = None
            if bound:
                try:
                    del bound[name]
                except KeyError:
                    pass
        elif flags & SYM_NONLOCAL:
            if name in typeparams:
                err = "nonlocal binding not allowed for type parameter '%s'" % (name,)
                self.error(err, self.nonlocal_directives.get(name, None))
            if name not in bound:
                err = "no binding for nonlocal '%s' found" % (name,)
                self.error(err, self.nonlocal_directives.get(name, None))
            self.symbols[name] = SCOPE_FREE
            self.free_vars.append(name)
            free[name] = None
            self.has_free = True
        elif flags & (SYM_BOUND | SYM_ANNOTATED):
            self.symbols[name] = SCOPE_LOCAL
            local[name] = None
            try:
                del globs[name]
            except KeyError:
                pass
        else:
            # If a name is bound in the enclosing class, we want runtime resolution
            # to check the class namespace (__classdict__) then globals, NOT the
            # enclosing function's closure. Setting GLOBAL_IMPLICIT (instead of FREE)
            # achieves this: both use LOAD_FROM_DICT_OR_* which checks __classdict__
            # first, but GLOBAL_IMPLICIT falls back to globals while FREE falls back
            # to the closure cell. This is required to maintain the principle that name
            # resolution within an annotation scope is exactly as if the code was
            # directly within the enclosing class body.
            # Exclude __class__/__classdict__ - they need FREE.
            if self.class_entry is not None and name not in ('__class__', '__classdict__'):
                class_flags = self.class_entry.roles.get(name, SYM_BLANK)
                if class_flags & SYM_GLOBAL:
                    self.symbols[name] = SCOPE_GLOBAL_EXPLICIT
                    return
                if class_flags & SYM_BOUND and not (class_flags & SYM_NONLOCAL):
                    self.symbols[name] = SCOPE_GLOBAL_IMPLICIT
                    return
            if bound and name in bound:
                self.symbols[name] = SCOPE_FREE
                self.free_vars.append(name)
                free[name] = None
                self.has_free = True
            elif name in globs:
                self.symbols[name] = SCOPE_GLOBAL_IMPLICIT
            else:
                if self.nested:
                    self.has_free = True
                self.symbols[name] = SCOPE_GLOBAL_IMPLICIT

    def _pass_on_bindings(self, local, bound, globs, new_bound, new_globs):
        """Allow child scopes to see names bound here and in outer scopes."""
        new_globs.update(globs)
        if bound:
            new_bound.update(bound)

    def _finalize_cells(self, free):
        """Hook for FunctionScope."""
        pass

    def _check_optimization(self):
        pass

    _hide_bound_from_nested_scopes = False

    def _inline_comprehension_children_module(self):
        """PEP 709 at module level: comprehension-bound names become
        fast-hidden locals, disjoint from the module dict, so no role merge
        and no name-conflict or sibling-scope concerns apply (sibling scopes
        reach module names through globals, never through cells)."""
        for child in self.children:
            if not isinstance(child, ComprehensionScope):
                continue
            if not child.maybe_inline or child.children:
                continue
            if child.is_coroutine:
                # async comprehension with top-level await: keep the old path
                continue
            bound_names = []
            for name, flags in child.roles.iteritems():
                if name == '.0':
                    continue
                if flags & SYM_ASSIGNED and \
                        not flags & (SYM_GLOBAL | SYM_NONLOCAL):
                    bound_names.append(name)
            child.inlined_bound_names = bound_names
            child.comp_inlined = True

    def _inline_comprehension_children(self):
        """PEP 709: fold simple list/set/dict comprehension children into this
        scope so their bodies can be emitted inline by the code generator."""
        if isinstance(self, ModuleScope):
            self._inline_comprehension_children_module()
            return
        if not isinstance(self, FunctionScope) or \
                isinstance(self, AnnotationScope):
            return
        for child in self.children:
            # Siblings (functions, lambdas, genexprs) are fine: names merged
            # from inlined comprehensions stay invisible to them.
            if not isinstance(child, ComprehensionScope) or \
                    not child.maybe_inline:
                continue
            if child.children:
                # A comprehension containing nested scopes gets fresh cells
                # per execution (MAKE_CELL).  A bound name whose resolution
                # here differs (used-only/global/nonlocal) would need a
                # hidden *cell*, which we don't support: keep the old path.
                # Detect before merging, as the merge mutates self.roles.
                conflict = False
                for name, flags in child.roles.iteritems():
                    if name == '.0' or \
                            flags & (SYM_GLOBAL | SYM_NONLOCAL) or \
                            not (flags & SYM_ASSIGNED):
                        continue
                    pflags = self.roles.get(name, SYM_BLANK)
                    if pflags != SYM_BLANK and \
                            not (pflags & (SYM_BOUND | SYM_ANNOTATED)) or \
                            pflags & (SYM_GLOBAL | SYM_NONLOCAL):
                        conflict = True
                        break
                if conflict:
                    continue
            bound_names = []
            for name, flags in child.roles.iteritems():
                if name == '.0':
                    continue
                if flags & (SYM_GLOBAL | SYM_NONLOCAL):
                    # walrus target: resolves (and escapes) via this scope,
                    # visit_NamedExpr already noted it here
                    continue
                pflags = self.roles.get(name, SYM_BLANK)
                if flags & SYM_ASSIGNED:
                    if pflags == SYM_BLANK or \
                            (pflags & (SYM_BOUND | SYM_ANNOTATED) and
                             not pflags & (SYM_GLOBAL | SYM_NONLOCAL)):
                        # unknown here, or a local here too: share the slot.
                        # Purely comp-private names must stay invisible to
                        # sibling child scopes (they resolve as globals
                        # there, like CPython).
                        if pflags == SYM_BLANK:
                            if self.comp_private_names is None:
                                self.comp_private_names = {}
                            self.comp_private_names[name] = None
                        self.roles[name] = pflags | \
                                (flags & (SYM_ASSIGNED | SYM_USED))
                        bound_names.append(name)
                    else:
                        # used/global/nonlocal here but bound in the
                        # comprehension: the code generator compiles it to a
                        # fast-hidden slot inside the comprehension
                        # (CPython's temp-symbols swap), leaving resolution
                        # outside unchanged
                        bound_names.append(name)
                else:
                    # merely used in the comprehension: resolves via this
                    # scope
                    self.roles[name] = pflags | (flags & SYM_USED)
            # save/restore order is the roles insertion order, which is
            # deterministic (RPython dicts and the host's are both ordered)
            child.inlined_bound_names = bound_names
            child.comp_inlined = True

    def finalize(self, bound, free, globs, typeparams):
        """Enter final bookeeping data in to self.symbols."""
        self._inline_comprehension_children()
        self.symbols = {}
        local = {}
        new_globs = {}
        new_bound = {}
        new_free = {}
        new_typeparams = typeparams.copy()
        if self._hide_bound_from_nested_scopes:
            self._pass_on_bindings(local, bound, globs, new_bound, new_globs)
        for name, flags in self.roles.iteritems():
            self._finalize_name(name, flags, local, bound, free, globs, typeparams)
            # Track type parameters for nested scopes
            if flags & SYM_TYPE_PARAM:
                new_typeparams[name] = None
            else:
                new_typeparams.pop(name, None)
        if not self._hide_bound_from_nested_scopes:
            self._pass_on_bindings(local, bound, globs, new_bound, new_globs)
        else:
            self._pass_special_names(local, new_bound)
        if self.comp_private_names is not None:
            # names local here only because of an inlined comprehension are
            # invisible to child scopes; in them they resolve as globals
            for name in self.comp_private_names:
                if name in new_bound:
                    del new_bound[name]
        child_frees = {}
        for child in self.children:
            if child.comp_inlined:
                # Inlined comprehensions contribute no separate scope; their
                # names were folded into this scope (or made fast-hidden).
                # Still finalize them for introspection.
                child_free = new_free.copy()
                child.finalize(new_bound.copy(), child_free,
                               new_globs.copy(), new_typeparams)
                if child.children:
                    # scopes nested in the comprehension may close over
                    # names of this scope (making them cells here) ...
                    child_frees.update(child_free)
                    if child.has_free or child.child_has_free:
                        self.child_has_free = True
                    # ... and names they close over that the comprehension
                    # binds become cells of this scope, refreshed per
                    # execution by MAKE_CELL
                    for name, scope_kind in child.symbols.iteritems():
                        if scope_kind == SCOPE_CELL and name != '.0':
                            self.symbols[name] = SCOPE_CELL
                continue
            # Symbol dictionaries are copied to avoid having child scopes
            # pollute each other's.
            child_free = new_free.copy()
            child.finalize(new_bound.copy(), child_free, new_globs.copy(), new_typeparams)
            child_frees.update(child_free)
            if child.has_free or child.child_has_free:
                self.child_has_free = True
        new_free.update(child_frees)
        self._finalize_cells(new_free)
        for name in new_free:
            try:
                role_here = self.roles[name]
            except KeyError:
                if bound and name in bound:
                    self.symbols[name] = SCOPE_FREE
                    self.free_vars.append(name)
            else:
                if role_here & (SYM_BOUND | SYM_GLOBAL) and \
                        self._hide_bound_from_nested_scopes and \
                        not role_here & SYM_NONLOCAL:
                    # This happens when a class level attribute or method has
                    # the same name as a free variable passing through the class
                    # scope.  We add the name to the class scope's list of free
                    # vars, so it will be passed through by the interpreter, but
                    # we leave the scope alone, so it can be local on its own.
                    self.free_vars.append(name)
                else:
                    self._note_passthrough_free(name)
        self._check_optimization()
        free.update(new_free)

    def _note_passthrough_free(self, name):
        """Hook for AnnotationScope free-var pass-through."""
        pass


class ModuleScope(Scope):

    def __init__(self, allow_top_level_await=False):
        Scope.__init__(self, "<top-level>")
        self.allow_top_level_await = allow_top_level_await

    def note_await(self, await_node):
        if not self.allow_top_level_await:
            Scope.note_await(self, await_node)

class FunctionScope(Scope):

    can_be_optimized = True

    def __init__(self, name, lineno, col_offset):
        Scope.__init__(self, name, lineno, col_offset)
        self.has_variable_arg = False
        self.has_keywords_arg = False
        self.is_generator = False
        self.yield_node = None
        self.has_yield_inside_try = False
        self.optimized = True
        self.return_with_value = False
        self.import_star = None

    def note_symbol(self, identifier, role, ast_node=None):
        # Special-case super: it counts as a use of __class__
        if role == SYM_USED and identifier == 'super':
            self.note_symbol('__class__', SYM_USED, ast_node)
        return Scope.note_symbol(self, identifier, role, ast_node)

    def note_yield(self, yield_node):
        self.is_generator = True
        self.yield_node = yield_node
        if self._in_try_body_depth > 0:
            self.has_yield_inside_try = True

    def note_yieldFrom(self, yield_node):
        self.is_generator = True
        self.yield_node = yield_node
        if self._in_try_body_depth > 0:
            self.has_yield_inside_try = True

    def note_await(self, await_node):
        self.is_coroutine = True

    def note_return(self, ret):
        if ret.value:
            self.return_with_value = True
            self.ret = ret

    def note_import_star(self, imp):
        return True

    def note_variable_arg(self, vararg):
        self.has_variable_arg = True

    def note_keywords_arg(self, kwarg):
        self.has_keywords_arg = True

    def add_child(self, child_scope):
        Scope.add_child(self, child_scope)
        child_scope.nested = True

    def _pass_on_bindings(self, local, bound, globs, new_bound, new_globs):
        new_bound.update(local)
        Scope._pass_on_bindings(self, local, bound, globs, new_bound,
                                new_globs)

    def _finalize_cells(self, free):
        for name, role in self.symbols.iteritems():
            if role == SCOPE_LOCAL and name in free:
                self.symbols[name] = SCOPE_CELL
                del free[name]

    def _check_optimization(self):
        if (self.has_free or self.child_has_free) and not self.optimized:
            raise AssertionError("unknown reason for unoptimization")


class AsyncFunctionScope(FunctionScope):

    def __init__(self, name, lineno, col_offset):
        FunctionScope.__init__(self, name, lineno, col_offset)
        self.is_coroutine = True

    def note_yieldFrom(self, yield_node):
        self.error("'yield from' inside async function", yield_node)


class ComprehensionScope(FunctionScope):
    # PEP 709: list/set/dict comprehensions are inlined into the enclosing
    # scope.  maybe_inline is set at build time for the simple shapes we
    # currently inline; comp_inlined is set at analysis time once we confirm
    # the enclosing scope can absorb it.  inlined_bound_names lists the names
    # bound by the comprehension, to save/clear/restore.  (attributes on Scope)
    pass


class AnnotationScope(FunctionScope):
    """Special scope for PEP 695 annotation scopes (type params, type alias values).

    Key differences from FunctionScope:
    - Can access enclosing class namespace via LOAD_FROM_DICT_OR_* opcodes
    - Disallows yield, yield from, await, walrus operator
    - Selective name mangling for type parameters of a generic class only
      (CPython ste_mangled_names): __T is mangled to _Cls__T so the class
      body can see it, but other names like base class __Base are not mangled
    """
    can_be_optimized = True
    needs_classdict = False

    def __init__(self, name, lineno, col_offset, blocktype):
        FunctionScope.__init__(self, name, lineno, col_offset)
        # Which kind of annotation scope this is, one of the *_BLOCK values.
        self.blocktype = blocktype
        # If set, private name used for double-underscore mangling (class name).
        self.private = None
        # Names that should be mangled with self.private (type param names only).
        # None means "inherit / use parent mangling" (no selective set).
        # A dict used as a set means only those keys are mangled (CPython
        # ste_mangled_names).
        self.mangled_names = None

    # Causes translation error???
    # https://gist.github.com/BarrensZeppelin/30fe57eed1e88c81d0c1c324910a167c
    # @property
    # def needs_classdict(self):
    #     return self.class_entry is not None

    def mangle(self, name):
        # CPython _Py_MaybeMangle: when ste_mangled_names is set, only mangle
        # names that appear in that set (the type parameters themselves).
        if self.mangled_names is not None:
            if name in self.mangled_names and self.private is not None:
                return misc.mangle(name, self.private)
            # _Py_MaybeMangle leaves every non-selected name untouched.  In
            # particular, an enclosing class must not mangle globals used in
            # a nested generic class's bases or bounds.
            return name
        # Nested scopes (a bound, a lambda or a comprehension in a base) have
        # no selective set of their own; Scope.mangle sends them here.
        return FunctionScope.mangle(self, name)

    def _note_passthrough_free(self, name):
        # Free vars from nested scopes (e.g. a nested generic class body
        # referencing an outer function cell) must pass through annotation
        # scopes even when the same name is GLOBAL_IMPLICIT here due to an
        # enclosing class binding. Local resolution stays GLOBAL_IMPLICIT
        # (classdict-then-globals); free_vars is only for cell pass-through.
        # Avoid dict.get() (returns None) for RPython annotation.
        if name in self.symbols and self.symbols[name] == SCOPE_GLOBAL_IMPLICIT:
            if name not in self.free_vars:
                self.free_vars.append(name)
                self.has_free = True

    def not_allowed(self, what, node):
        self.error("%s cannot be used within %s"
                   % (what, BLOCK_CONTEXTS[self.blocktype]), node)

    def note_yield(self, yield_node):
        self.not_allowed("yield expression", yield_node)

    def note_yieldFrom(self, yieldFrom_node):
        self.not_allowed("yield expression", yieldFrom_node)

    def note_await(self, await_node):
        self.not_allowed("await expression", await_node)


class ClassScope(Scope):

    _hide_bound_from_nested_scopes = True

    def __init__(self, clsdef):
        Scope.__init__(self, clsdef.name, clsdef.lineno, clsdef.col_offset)

    def mangle(self, name):
        return misc.mangle(name, self.name)

    def _pass_special_names(self, local, new_bound):
        #assert '__class__' in local
        new_bound['__class__'] = None
        new_bound['__classdict__'] = None

    def _finalize_cells(self, free):
        for name, role in self.symbols.iteritems():
            if role == SCOPE_LOCAL and name in free:
                if name == '__class__':
                    self.symbols[name] = SCOPE_CELL_CLASS
                    del free[name]
                elif name == '__classdict__':
                    self.symbols[name] = SCOPE_CELL
                    del free[name]


class SymtableBuilder(ast.GenericASTVisitor):
    """Find symbol information from AST."""

    def __init__(self, space, module, compile_info):
        self.space = space
        self.module = module
        self.compile_info = compile_info
        self.scopes = {}
        self.type_params_nodes = {}
        self.scope = None
        self.stack = []
        allow_top_level_await = compile_info.flags & consts.PyCF_ALLOW_TOP_LEVEL_AWAIT
        top = ModuleScope(allow_top_level_await=allow_top_level_await)
        self.globs = top.roles
        self.push_scope(top, module)
        try:
            module.walkabout(self)
            top.finalize(None, {}, {}, {})
        except SyntaxError as e:
            e.filename = compile_info.filename
            raise
        self.pop_scope()
        assert not self.stack

    def error(self, msg, node):
        # NB: SyntaxError's offset is 1-based!
        raise SyntaxError(msg, node.lineno, node.col_offset + 1,
                          filename=self.compile_info.filename,
                          end_lineno=node.end_lineno,
                          end_offset=node.end_col_offset + 1)

    def push_scope(self, scope, node):
        """Push a child scope."""
        if self.stack:
            self.stack[-1].add_child(scope)
        self.stack.append(scope)
        self.scopes[node] = scope
        # Convenience
        self.scope = scope

    def pop_scope(self):
        self.stack.pop()
        if self.stack:
            self.scope = self.stack[-1]
        else:
            self.scope = None

    def find_scope(self, scope_node):
        """Lookup the scope for a given AST node."""
        return self.scopes[scope_node]

    def _push_annotation_scope(self, name, node, blocktype, scope_node=None):
        """Create and push an annotation scope with classdict handling.

        Args:
            name: The scope name
            node: The AST node (for lineno/col_offset)
            blocktype: Which kind of annotation scope, one of the *_BLOCK values
            scope_node: The node to use as key in the scopes dictionary
        """
        # Find the nearest enclosing ClassScope.
        # Regular functions break the chain - only annotation scopes can see
        # through to enclosing class scopes. This matches CPython behavior.
        if isinstance(self.scope, ClassScope):
            class_scope = self.scope
        else:
            class_scope = self.scope.class_entry

        scope = AnnotationScope(name, node.lineno, node.col_offset, blocktype)
        if class_scope is not None:
            scope.class_entry = class_scope
            scope.needs_classdict = True
            scope.note_symbol('__classdict__', SYM_USED)
        self.push_scope(scope, scope_node or node)

    @specialize.argtype(1)
    def _enter_typeparam_scope(self, node, name):
        """Enter a type parameter scope for generic definitions.

        Creates an AnnotationScope for the type parameters of a generic function,
        class, or type alias. This is the PyPy equivalent of CPython's
        symtable_enter_typeparam_block.

        Args:
            node: The AST node (FunctionDef, AsyncFunctionDef, ClassDef, or TypeAlias)
            name: The name to use for the scope (e.g., function/class/alias name)
        """
        type_params_node = TypeParamsNode(node)
        self.type_params_nodes[node] = type_params_node
        self._push_annotation_scope(name + ".<type_params>", node,
                                    TYPE_PARAM_BLOCK, type_params_node)

        # For functions with defaults, register implicit args so LOAD_FAST works.
        # Defaults are evaluated in the outer scope, then passed as args to the
        # type params wrapper function. Use .defaults/.kwdefaults names like CPython.
        if isinstance(node, ast.FunctionDef) or isinstance(node, ast.AsyncFunctionDef):
            args = node.args
            has_defaults = args.defaults is not None and len(args.defaults) > 0
            if has_defaults:
                self.note_symbol('.defaults', SYM_PARAM)
            if has_kw_defaults(args.kw_defaults):
                self.note_symbol('.kwdefaults', SYM_PARAM)
        elif isinstance(node, ast.ClassDef):
            # For classes, register .generic_base which holds Generic[T, ...]
            # This is used to automatically add Generic to bases like CPython does
            self.note_symbol('.generic_base', SYM_ASSIGNED | SYM_USED)
            # CPython sets ste_private + ste_mangled_names on the type-param
            # block: only the type parameter identifiers themselves are mangled
            # with the class name (so the class body can see _Cls__T), while
            # other names in bases/bounds (e.g. __Base) stay unmangled.
            # TypeVar.__name__ stays the unmangled '__T'.
            assert isinstance(self.scope, AnnotationScope)
            self.scope.private = name
            self.scope.mangled_names = {}

        self.visit_sequence(node.type_params)

    def implicit_arg(self, pos):
        """Note a implicit arg for implicit tuple unpacking."""
        name = ".%d" % (pos,)
        self.note_symbol(name, SYM_PARAM)

    def note_symbol(self, identifier, role, ast_node=None):
        """Note the identifier on the current scope."""
        mangled = self.scope.note_symbol(identifier, role, ast_node)
        if role & SYM_GLOBAL:
            if mangled in self.globs:
                role |= self.globs[mangled]
            self.globs[mangled] = role

    @specialize.argtype(1)
    def _visit_function(self, func, scope_class):
        self.note_symbol(func.name, SYM_ASSIGNED)
        # Function defaults and decorators happen in the outer scope.
        args = func.args
        assert isinstance(args, ast.arguments)
        self.visit_sequence(args.defaults)
        self.visit_kwonlydefaults(args.kw_defaults)
        self.visit_sequence(func.decorator_list)
        # PEP 695: if type_params, create outer TypeParamBlock scope
        if func.type_params:
            self._enter_typeparam_scope(func, func.name)
        # Visit annotations after entering type param scope (can reference type params)
        self._visit_annotations(func)
        # Create the function scope
        new_scope = scope_class(func.name, func.lineno, func.col_offset)
        self.push_scope(new_scope, func)
        func.args.walkabout(self)
        self.visit_sequence(func.body)
        self.pop_scope()
        # Pop type params scope if we created one
        if func.type_params:
            self.pop_scope()

    def visit_FunctionDef(self, func):
        self._visit_function(func, FunctionScope)

    def visit_AsyncFunctionDef(self, func):
        self._visit_function(func, AsyncFunctionScope)

    def visit_Await(self, aw):
        self.scope.note_await(aw)
        ast.GenericASTVisitor.visit_Await(self, aw)

    def visit_Return(self, ret):
        self.scope.note_return(ret)
        ast.GenericASTVisitor.visit_Return(self, ret)

    def visit_AnnAssign(self, assign):
        # __annotations__ is not setup or used in functions.
        if not isinstance(self.scope, FunctionScope):
            self.scope.contains_annotated = True
        target = assign.target
        if isinstance(target, ast.Name):
            name = target.id
            old_role = self.scope.lookup_role(name)
            if assign.simple and self.scope is not self.stack[0]:
                if old_role & SYM_GLOBAL:
                    self.error(
                        "annotated name '%s' can't be global" % name,
                        assign)
                if old_role & SYM_NONLOCAL:
                    self.error(
                        "annotated name '%s' can't be nonlocal" % name,
                        assign)
            scope = SYM_BLANK
            if assign.simple:
                scope |= SYM_ANNOTATED
            if assign.value:
                scope |= SYM_ASSIGNED
            if scope:
                self.note_symbol(name, scope)
        else:
            target.walkabout(self)
        if assign.value is not None:
            assign.value.walkabout(self)
        if assign.annotation is not None:
            assign.annotation.walkabout(self)

    def visit_ClassDef(self, clsdef):
        self.note_symbol(clsdef.name, SYM_ASSIGNED)
        # Decorators are visited in the enclosing scope
        self.visit_sequence(clsdef.decorator_list)
        # PEP 695: if type_params, create outer TypeParamBlock scope
        if clsdef.type_params:
            self._enter_typeparam_scope(clsdef, clsdef.name)
        # Bases and keywords are visited in type param scope (can reference type params)
        self.visit_sequence(clsdef.bases)
        self.visit_sequence(clsdef.keywords)
        # Create the class scope
        self.push_scope(ClassScope(clsdef), clsdef)
        self.note_symbol('__class__', SYM_ASSIGNED)
        self.note_symbol('__classdict__', SYM_ASSIGNED)
        self.note_symbol('__locals__', SYM_PARAM)
        self.visit_sequence(clsdef.body)
        self.pop_scope()
        # Pop type params scope if we created one
        if clsdef.type_params:
            self.pop_scope()

    def visit_ImportFrom(self, imp):
        for alias in imp.names:
            node = self._visit_alias(alias)
            if node:
                if self.scope.note_import_star(imp):
                    msg = "import * only allowed at module level"
                    self.error(msg, node)

    def _visit_alias(self, alias):
        assert isinstance(alias, ast.alias)
        if alias.asname:
            store_name = alias.asname
        else:
            store_name = alias.name
            if store_name == "*":
                return alias
            dot = store_name.find(".")
            if dot > 0:
                store_name = store_name[:dot]
        self.note_symbol(store_name, SYM_ASSIGNED)
        return None

    def visit_alias(self, alias):
        self._visit_alias(alias)

    def visit_ExceptHandler(self, handler):
        if handler.name:
            self.note_symbol(handler.name, SYM_ASSIGNED)
        ast.GenericASTVisitor.visit_ExceptHandler(self, handler)

    def visit_Yield(self, yie):
        self.scope.note_yield(yie)
        ast.GenericASTVisitor.visit_Yield(self, yie)

    def visit_YieldFrom(self, yfr):
        self.scope.note_yieldFrom(yfr)
        ast.GenericASTVisitor.visit_YieldFrom(self, yfr)

    def visit_Global(self, glob):
        for name in glob.names:
            old_role = self.scope.lookup_role(name)
            if (self.scope._hide_bound_from_nested_scopes and
                   name == '__class__'):
                msg = ("'global __class__' inside a class statement is not "
                       "implemented in PyPy")
                self.error(msg, glob)
            if old_role & SYM_PARAM:
                msg = "name '%s' is parameter and global" % (name,)
                self.error(msg, glob)
            if old_role & SYM_NONLOCAL:
                msg = "name '%s' is nonlocal and global" % (name,)
                self.error(msg, glob)

            if old_role & (SYM_USED | SYM_ASSIGNED | SYM_ANNOTATED):
                if old_role & SYM_ASSIGNED:
                    msg = "name '%s' is assigned to before global declaration"\
                        % (name,)
                elif old_role & SYM_ANNOTATED:
                    msg = "annotated name '%s' can't be global" \
                        % (name,)
                else:
                    msg = "name '%s' is used prior to global declaration" % \
                        (name,)
                self.error(msg, glob)
            self.note_symbol(name, SYM_GLOBAL)

    def visit_Nonlocal(self, nonl):
        for name in nonl.names:
            old_role = self.scope.lookup_role(name)
            msg = ""
            if old_role & SYM_GLOBAL:
                msg = "name '%s' is nonlocal and global" % (name,)
            if old_role & SYM_PARAM:
                msg = "name '%s' is parameter and nonlocal" % (name,)
            if isinstance(self.scope, ModuleScope):
                msg = "nonlocal declaration not allowed at module level"
            if old_role & SYM_ANNOTATED:
                msg = "annotated name '%s' can't be nonlocal" \
                    % (name,)
            if msg is not "":
                self.error(msg, nonl)

            if (old_role & (SYM_USED | SYM_ASSIGNED) and not
                    (name == '__class__' and
                     self.scope._hide_bound_from_nested_scopes)):
                if old_role & SYM_ASSIGNED:
                    msg = "name '%s' is assigned to before nonlocal declaration" \
                        % (name,)
                else:
                    msg = "name '%s' is used prior to nonlocal declaration" % \
                        (name,)
                self.error(msg, nonl)

            self.note_symbol(name, SYM_NONLOCAL)
            if name not in self.scope.nonlocal_directives:
                self.scope.nonlocal_directives[name] = nonl

    def visit_Lambda(self, lamb):
        # gh-109118: Lambda not allowed in annotation scope within class scope
        if isinstance(self.scope, AnnotationScope) and self.scope.needs_classdict:
            self.error("Cannot use lambda in annotation scope within class scope",
                       lamb)
        args = lamb.args
        assert isinstance(args, ast.arguments)
        self.visit_sequence(args.defaults)
        self.visit_kwonlydefaults(args.kw_defaults)
        new_scope = FunctionScope("<lambda>", lamb.lineno, lamb.col_offset)
        self.push_scope(new_scope, lamb)
        lamb.args.walkabout(self)
        lamb.body.walkabout(self)
        self.pop_scope()

    def visit_comprehension(self, comp):
        self.scope.comp_iter_target = True
        comp.target.walkabout(self)
        self.scope.comp_iter_target = False
        self.scope.comp_iter_expr += 1
        comp.iter.walkabout(self)
        self.scope.comp_iter_expr -= 1
        self.visit_sequence(comp.ifs)
        if comp.is_async:
            self.scope.note_await(comp)

    def _visit_comprehension(self, node, kind, comps, *consider):
        # gh-109118: Comprehension not allowed in annotation scope within class scope
        if isinstance(self.scope, AnnotationScope) and self.scope.needs_classdict:
            self.error("Cannot use comprehension in annotation scope within class scope",
                       node)
        outer = comps[0]
        assert isinstance(outer, ast.comprehension)
        self.scope.comp_iter_expr += 1
        outer.iter.walkabout(self)
        self.scope.comp_iter_expr -= 1
        new_scope = ComprehensionScope("<genexpr>", node.lineno, node.col_offset)
        # PEP 709: inline list/set/dict comprehensions, but not genexps
        if not isinstance(node, ast.GeneratorExp):
            new_scope.maybe_inline = True
        self.push_scope(new_scope, node)
        self.implicit_arg(0)
        new_scope.is_coroutine |= outer.is_async
        new_scope.comp_iter_target = True
        outer.target.walkabout(self)
        new_scope.comp_iter_target = False
        self.visit_sequence(outer.ifs)
        self.visit_sequence(comps[1:])
        for item in list(consider):
            item.walkabout(self)
        self.pop_scope()
        # http://bugs.python.org/issue10544: this became an error in 3.8
        if new_scope.is_generator:
            msg = "'yield' inside %s" % kind
            space = self.space
            assert new_scope.yield_node is not None
            self.error(msg, new_scope.yield_node)

        new_scope.is_generator |= isinstance(node, ast.GeneratorExp)
        is_async = new_scope.is_coroutine and not new_scope.is_generator
        # bpo-33346: in a nested comprehension, the outer one becomes a
        # coroutine if the inner one is
        self.scope.is_coroutine |= is_async

    def visit_ListComp(self, listcomp):
        self._visit_comprehension(listcomp, "list comprehension", listcomp.generators, listcomp.elt)

    def visit_GeneratorExp(self, genexp):
        self._visit_comprehension(genexp, "generator expression", genexp.generators, genexp.elt)

    def visit_SetComp(self, setcomp):
        self._visit_comprehension(setcomp, "set comprehension", setcomp.generators, setcomp.elt)

    def visit_DictComp(self, dictcomp):
        self._visit_comprehension(dictcomp, "dict comprehension", dictcomp.generators,
                                  dictcomp.value, dictcomp.key)

    def visit_With(self, wih):
        self.scope.new_temporary_name()
        self.visit_sequence(wih.items)
        self.scope.note_try_start(wih)
        self.visit_sequence(wih.body)
        self.scope.note_try_end(wih)

    def visit_withitem(self, witem):
        witem.context_expr.walkabout(self)
        if witem.optional_vars:
            witem.optional_vars.walkabout(self)

    def visit_AsyncWith(self, aw):
        self.scope.new_temporary_name()
        self.visit_sequence(aw.items)
        self.scope.note_try_start(aw)
        self.visit_sequence(aw.body)
        self.scope.note_try_end(aw)

    def visit_arguments(self, arguments):
        scope = self.scope
        assert isinstance(scope, FunctionScope)  # Annotator hint.
        if arguments.posonlyargs:
            self._handle_params(arguments.posonlyargs, True)
        if arguments.args:
            self._handle_params(arguments.args, True)
        if arguments.kwonlyargs:
            self._handle_params(arguments.kwonlyargs, True)
        if arguments.vararg:
            self.check_forbidden_name(arguments.vararg.arg, arguments.vararg)
            self.note_symbol(arguments.vararg.arg, SYM_PARAM, arguments.vararg)
            scope.note_variable_arg(arguments.vararg)
        if arguments.kwarg:
            self.check_forbidden_name(arguments.kwarg.arg, arguments.kwarg)
            self.note_symbol(arguments.kwarg.arg, SYM_PARAM, arguments.kwarg)
            scope.note_keywords_arg(arguments.kwarg)

    def check_forbidden_name(self, name, node):
        if misc.check_forbidden_name(self.space, name):
            self.error(
                "cannot assign to " + name,
                node)

    def _handle_params(self, params, is_toplevel):
        for param in params:
            assert isinstance(param, ast.arg)
            arg = param.arg
            self.check_forbidden_name(arg, param)
            self.note_symbol(arg, SYM_PARAM, param)

    def _visit_annotations(self, func):
        args = func.args
        assert isinstance(args, ast.arguments)
        if args.posonlyargs:
            self._visit_arg_annotations(args.posonlyargs)
        if args.args:
            self._visit_arg_annotations(args.args)
        if args.vararg:
            self._visit_arg_annotation(args.vararg)
        if args.kwarg:
            self._visit_arg_annotation(args.kwarg)
        if args.kwonlyargs:
            self._visit_arg_annotations(args.kwonlyargs)
        if func.returns:
            func.returns.walkabout(self)

    def _visit_arg_annotations(self, args):
        for arg in args:
            assert isinstance(arg, ast.arg)
            self._visit_arg_annotation(arg)

    def _visit_arg_annotation(self, arg):
        if arg.annotation:
            arg.annotation.walkabout(self)

    def visit_Name(self, name):
        if name.ctx == ast.Load:
            role = SYM_USED
        else:
            role = SYM_ASSIGNED
        self.note_symbol(name.id, role, name)

    def visit_Try(self, node):
        self.scope.note_try_start(node)
        self.visit_sequence(node.body)
        self.scope.note_try_end(node)
        self.visit_sequence(node.handlers)
        self.visit_sequence(node.orelse)
        self.visit_sequence(node.finalbody)

    def visit_NamedExpr(self, node):
        scope = self.scope
        target = node.target
        assert isinstance(target, ast.Name)
        name = target.id
        if scope.comp_iter_expr > 0:
            self.error(
                "assignment expression cannot be used in a comprehension iterable expression",
                node)
        if isinstance(scope, AnnotationScope):
            scope.not_allowed("named expression", node)
        if isinstance(scope, ComprehensionScope):
            for i in range(len(self.stack) - 1, -1, -1):
                parent = self.stack[i]
                if isinstance(parent, ComprehensionScope):
                    role = parent.lookup_role(name)
                    if role & SYM_COMP_ITER and role & SYM_ASSIGNED:
                        self.error(
                            "assignment expression cannot rebind comprehension iteration variable '%s'" % name,
                            node)
                    continue

                if isinstance(parent, AnnotationScope):
                    self.error(
                        "assignment expression within a comprehension cannot be used in an annotation scope",
                        node)
                elif isinstance(parent, FunctionScope):
                    parent.note_symbol(name, SYM_ASSIGNED, node)
                    if parent.lookup_role(name) & SYM_GLOBAL:
                        flag = SYM_GLOBAL
                    else:
                        flag = SYM_NONLOCAL
                    scope.note_symbol(name, flag, node)
                    break
                elif isinstance(parent, ModuleScope):
                    parent.note_symbol(name, SYM_GLOBAL, node)
                    scope.note_symbol(name, SYM_GLOBAL, node)
                elif isinstance(parent, ClassScope):
                    self.error(
                        "assignment expression within a comprehension cannot be used in a class body",
                        node)

        node.target.walkabout(self)
        node.value.walkabout(self)

    def visit_MatchAs(self, match_as):
        if match_as.name:
            self.note_symbol(match_as.name, SYM_ASSIGNED, match_as)
        if match_as.pattern:
            match_as.pattern.walkabout(self)

    def visit_MatchStar(self, match_star):
        if match_star.name:
            self.note_symbol(match_star.name, SYM_ASSIGNED, match_star)

    # PEP 695 type parameter support

    def visit_TypeAlias(self, type_alias):
        """Visit a type alias statement: type X[T] = ..."""
        # The alias name is assigned in the enclosing scope
        target = type_alias.name
        assert isinstance(target, ast.Name)
        self.note_symbol(target.id, SYM_ASSIGNED)

        # Following CPython's design with two scopes:
        # 1. TypeParamBlock for type params (if any)
        # 2. TypeAliasBlock for the value expression
        if type_alias.type_params:
            self._enter_typeparam_scope(type_alias, target.id)

        # Create a scope for the value expression
        self._push_annotation_scope(target.id, type_alias, TYPE_ALIAS_BLOCK)

        type_alias.value.walkabout(self)

        self.pop_scope()  # Pop value scope

        if type_alias.type_params:
            self.pop_scope()

    def _register_type_param_name(self, name):
        """Record a type parameter name for selective class mangling.

        CPython only mangles type-parameter identifiers in the type-param
        block (ste_mangled_names); other names stay unmangled so base classes
        like ``__Base`` resolve correctly.
        """
        if isinstance(self.scope, AnnotationScope):
            mangled_names = self.scope.mangled_names
            if mangled_names is not None:
                mangled_names[name] = None

    def visit_TypeVar(self, type_var):
        """Visit a TypeVar in a type parameter list."""
        self._register_type_param_name(type_var.name)
        self.note_symbol(type_var.name, SYM_TYPE_PARAM | SYM_ASSIGNED, type_var)

        # If there's a bound, create a sub-scope for lazy evaluation
        if type_var.bound is not None:
            self._push_annotation_scope(type_var.name + ".<bound>", type_var,
                                        TYPE_VAR_BOUND_BLOCK)
            type_var.bound.walkabout(self)
            self.pop_scope()

    def visit_ParamSpec(self, param_spec):
        """Visit a ParamSpec in a type parameter list."""
        self._register_type_param_name(param_spec.name)
        self.note_symbol(param_spec.name, SYM_TYPE_PARAM | SYM_ASSIGNED, param_spec)

    def visit_TypeVarTuple(self, type_var_tuple):
        """Visit a TypeVarTuple in a type parameter list."""
        self._register_type_param_name(type_var_tuple.name)
        self.note_symbol(type_var_tuple.name, SYM_TYPE_PARAM | SYM_ASSIGNED, type_var_tuple)

    def visit_MatchMapping(self, match_mapping):
        self.visit_sequence(match_mapping.keys)
        self.visit_sequence(match_mapping.patterns)
        if match_mapping.rest:
            self.note_symbol(match_mapping.rest, SYM_ASSIGNED, match_mapping)


def has_kw_defaults(kw_defaults):
    """Check if there are any keyword-only defaults."""
    if kw_defaults:
        for d in kw_defaults:
            if d is not None:
                return True
    return False
