import sys
import os
import pytest
from rpython.rtyper.lltypesystem import rffi, lltype
from pypy.module.cpyext.test.test_cpyext import AppTestCpythonExtensionBase
from pypy.module.cpyext.test.test_api import BaseApiTest, raises_w
from pypy.module.cpyext.object import PyObject_GetItem
from pypy.module.cpyext.pythonrun import Py_AtExit
from pypy.module.cpyext.eval import (
    Py_single_input, Py_file_input, Py_eval_input, PyCompilerFlags,
    PyEval_EvalCode,
    PyRun_String, PyRun_StringFlags, PyRun_File,
    PyEval_GetLocals, PyEval_GetGlobals,
    _PyEval_SliceIndex)
from pypy.module.cpyext.api import (
    c_fopen, c_fclose, c_fileno, Py_ssize_tP)
from pypy.module.cpyext.pyobject import get_w_obj_and_decref
from pypy.interpreter.gateway import interp2app
from pypy.interpreter.error import OperationError
from pypy.interpreter.astcompiler import consts
from rpython.tool.udir import udir

class TestEval(BaseApiTest):
    def test_evalcode(self, space):
        w_f = space.appexec([], """():
            def f(*args):
                assert isinstance(args, tuple)
                return len(args) + 8
            return f
            """)

        w_t = space.newtuple([space.wrap(1), space.wrap(2)])
        w_globals = space.newdict()
        w_locals = space.newdict()
        space.setitem(w_locals, space.wrap("args"), w_t)
        w_res = PyEval_EvalCode(space, w_f.code, w_globals, w_locals)

        assert space.int_w(w_res) == 10


    def test_run_string(self, space):
        def run(code, start, w_globals, w_locals):
            buf = rffi.str2charp(code)
            try:
                return PyRun_String(space, buf, start, w_globals, w_locals)
            finally:
                rffi.free_charp(buf)

        w_globals = space.newdict()
        assert 42 * 43 == space.unwrap(
            run("42 * 43", Py_eval_input, w_globals, w_globals))
        # __builtins__ is added
        assert space.len_w(w_globals) == 1

        assert run("a = 42 * 43", Py_single_input,
                   w_globals, w_globals) == space.w_None
        py_obj = PyObject_GetItem(space, w_globals, space.wrap("a"))
        assert 42 * 43 == space.unwrap(get_w_obj_and_decref(space, py_obj))

    def test_run_string_flags(self, space):
        flags = lltype.malloc(PyCompilerFlags, flavor='raw')
        flags.c_cf_flags = rffi.cast(rffi.INT, consts.PyCF_SOURCE_IS_UTF8)
        flags.c_cf_feature_version = rffi.cast(rffi.INT, -1)
        w_globals = space.newdict()
        buf = rffi.str2charp("a = 'caf\xc3\xa9'")
        try:
            PyRun_StringFlags(space, buf, Py_single_input, w_globals,
                              w_globals, flags)
        finally:
            rffi.free_charp(buf)
        w_a = space.getitem(w_globals, space.wrap("a"))
        assert space.utf8_w(w_a) == u'caf\xe9'.encode("utf-8")
        lltype.free(flags, flavor='raw')

    def test_run_file(self, space):
        filepath = udir / "cpyext_test_runfile.py"
        filepath.write("raise ZeroDivisionError")
        fp = c_fopen(str(filepath), "rb")
        filename = rffi.str2charp(str(filepath))
        w_globals = w_locals = space.newdict()
        with raises_w(space, ZeroDivisionError):
            PyRun_File(space, fp, filename, Py_file_input, w_globals, w_locals)
        c_fclose(fp)

        # try again, but with a closed file
        if self.runappdirect:
            # according to man 2 fclose, any access of fp is undefined
            # behaviour. This crashes on some linux systems untranslated
            fp = c_fopen(str(filepath), "rb")
            c_fclose(fp)
            with raises_w(space, IOError):
                PyRun_File(space, fp, filename, Py_file_input, w_globals, w_locals)
        rffi.free_charp(filename)

    def test_getglobals(self, space):
        assert PyEval_GetLocals(space) is None
        assert PyEval_GetGlobals(space) is None

        def cpyvars(space):
            return space.newtuple([PyEval_GetGlobals(space),
                                   PyEval_GetLocals(space)])
        w_cpyvars = space.wrap(interp2app(cpyvars))

        w_result = space.appexec([w_cpyvars], """(cpyvars):
            x = 1
            return cpyvars()
        \ny = 2
        """)
        globals, locals = space.unwrap(w_result)
        assert sorted(locals) == ['cpyvars', 'x']
        assert sorted(globals) == ['__builtins__', 'anonymous', 'y']

    def test_sliceindex(self, space):
        pi = lltype.malloc(Py_ssize_tP.TO, 1, flavor='raw')
        with pytest.raises(OperationError):
            _PyEval_SliceIndex(space, space.w_None, pi)

        assert _PyEval_SliceIndex(space, space.wrap(123), pi) == 1
        assert pi[0] == 123

        assert _PyEval_SliceIndex(space, space.wrap(1 << 66), pi) == 1
        assert pi[0] == sys.maxint

        lltype.free(pi, flavor='raw')

    def test_atexit(self, space):
        lst = []
        def func():
            lst.append(42)
        Py_AtExit(space, func)
        cpyext = space.getbuiltinmodule('cpyext')
        cpyext.shutdown(space)  # simulate shutdown
        assert lst == [42]

class AppTestCall(AppTestCpythonExtensionBase):
    def test_run_simple_string(self):
        module = self.import_extension('foo', [
            ("run_ok", "METH_NOARGS",
             '''
             return PyLong_FromLong(PyRun_SimpleString("42 * 43"));
             '''
             ),
            ("run_err", "METH_NOARGS",
             '''
             /* On error PyRun_SimpleString calls PyErr_Print (clearing the
                indicator) and returns -1, rather than propagating. */
             return PyLong_FromLong(PyRun_SimpleString("4..3 * 43"));
             '''
             ),
            ])
        assert module.run_ok() == 0
        assert module.run_err() == -1

    def test_eval_code_ex(self):
        module = self.import_extension('foo', [
            ("eval_code_ex", "METH_VARARGS",
             """
                PyObject *result = NULL;
                PyObject *code, *globals, *locals = NULL, *argtuple = NULL,
                         *kwargs = NULL, *defaults = NULL, *kw_defaults = NULL,
                         *closure = NULL;
                PyObject **c_kwargs = NULL;
                if (!PyArg_ParseTuple(args, "OO|OO!O!O!OO:eval_code_ex",
                        &code, &globals, &locals,
                        &PyTuple_Type, &argtuple,
                        &PyDict_Type, &kwargs,
                        &PyTuple_Type, &defaults,
                        &kw_defaults, &closure))
                    return NULL;

                PyObject **c_args = NULL;
                Py_ssize_t c_args_len = 0;
                if (argtuple) {
                    c_args = &PyTuple_GET_ITEM(argtuple, 0);
                    c_args_len = PyTuple_Size(argtuple);
                }
                Py_ssize_t c_kwargs_len = 0;
                if (kwargs) {
                    c_kwargs_len = PyDict_Size(kwargs);
                    if (c_kwargs_len > 0) {
                        Py_ssize_t i = 0, pos = 0;
                        c_kwargs = PyMem_NEW(PyObject*, 2 * c_kwargs_len);
                        if (!c_kwargs) { PyErr_NoMemory(); return NULL; }
                        while (PyDict_Next(kwargs, &pos, &c_kwargs[i],
                                           &c_kwargs[i + 1]))
                            i += 2;
                        c_kwargs_len = i / 2;
                    }
                }
                PyObject **c_defaults = NULL;
                Py_ssize_t c_defaults_len = 0;
                if (defaults) {
                    c_defaults = &PyTuple_GET_ITEM(defaults, 0);
                    c_defaults_len = PyTuple_Size(defaults);
                }
                result = PyEval_EvalCodeEx(code, globals, locals,
                    c_args, (int)c_args_len, c_kwargs, (int)c_kwargs_len,
                    c_defaults, (int)c_defaults_len, kw_defaults, closure);
                if (c_kwargs)
                    PyMem_DEL(c_kwargs);
                return result;
             """),
            ])
        def f():
            return a       # noqa: F821 -- looked up in the passed globals
        assert module.eval_code_ex(f.__code__, {'a': 1}) == 1
        raises(NameError, module.eval_code_ex, f.__code__, {})
        from collections import UserDict
        raises(SystemError, module.eval_code_ex, f.__code__, UserDict(a=1))
        raises(SystemError, module.eval_code_ex, f.__code__, [])

        def g(a, b, c):
            return a
        assert module.eval_code_ex(g.__code__, {}, {}, (1, 2, 3)) == 1
        raises(TypeError, module.eval_code_ex, g.__code__, {}, {}, (1, 2))

        def h(a, b, c):
            return c
        # defaults fill the trailing parameters
        assert module.eval_code_ex(h.__code__, {}, {}, (1, 2), {}, (99,)) == 99

        # the file is parsed as Python 2 too: build the keyword-only
        # signature at runtime
        ns = {}
        exec("def k(*, a):\n    return a", ns)
        kcode = ns['k'].__code__
        assert module.eval_code_ex(kcode, {}, {}, (), {}, (), {'a': 7}) == 7
        raises(TypeError, module.eval_code_ex, kcode, {}, {}, (), {}, (), {})
        # kwdefaults must be a real dict
        raises(SystemError, module.eval_code_ex, kcode, {}, {}, (), {}, (),
               UserDict(a=1))
        raises(SystemError, module.eval_code_ex, kcode, {}, {}, (), {}, (), [])

        # non-optimized (exec) code runs against the given locals mapping
        code = compile("x = a + 1", "<test>", "exec")
        loc = {}
        module.eval_code_ex(code, {'a': 10}, loc)
        assert loc['x'] == 11

    def test_CallFunction(self):
        module = self.import_extension('foo', [
            ("call_func", "METH_VARARGS",
             """
                return PyObject_CallFunction(PyTuple_GetItem(args, 0),
                   "siiiiO", "text", 42, -41, 40, -39, Py_None);
             """),
            ("call_method", "METH_VARARGS",
             """
                return PyObject_CallMethod(PyTuple_GetItem(args, 0),
                   "count", "s", "t");
             """),
            ])
        def f(*args):
            return args
        assert module.call_func(f) == ("text", 42, -41, 40, -39, None)
        assert module.call_method("text") == 2

    def test_CallFunction_PY_SSIZE_T_CLEAN(self):
        module = self.import_extension('foo', [
            ("call_func", "METH_VARARGS",
             """
                return PyObject_CallFunction(PyTuple_GetItem(args, 0),
                   "s#s#", "text", (Py_ssize_t)3, "othertext", (Py_ssize_t)6);
             """),
            ("call_method", "METH_VARARGS",
             """
                return PyObject_CallMethod(PyTuple_GetItem(args, 0),
                   "find", "s#", "substring", (Py_ssize_t)6);
             """),
            ], PY_SSIZE_T_CLEAN=True)
        def f(*args):
            return args
        assert module.call_func(f) == ("tex", "othert")
        assert module.call_method("<<subst>>") == -1
        assert module.call_method("<<substr>>") == 2

    def test_CallFunctionObjArgs(self):
        module = self.import_extension('foo', [
            ("call_func", "METH_VARARGS",
             """
                PyObject *t = PyUnicode_FromString("t");
                PyObject *res = PyObject_CallFunctionObjArgs(
                   PyTuple_GetItem(args, 0),
                   Py_None, NULL);
                Py_DECREF(t);
                return res;
             """),
            ("call_method", "METH_VARARGS",
             """
                PyObject *t = PyUnicode_FromString("t");
                PyObject *count = PyUnicode_FromString("count");
                PyObject *res = PyObject_CallMethodObjArgs(
                   PyTuple_GetItem(args, 0),
                   count, t, NULL);
                Py_DECREF(t);
                Py_DECREF(count);
                return res;
             """),
            ("test_callnoarg", "METH_VARARGS",
             '''
                PyObject *func = NULL;
                if (!PyArg_ParseTuple(args, "O", &func)) {
                    return NULL;
                }
                return PyObject_CallNoArgs(func);
            '''),
            ("test_callonearg", "METH_VARARGS",
             '''
                PyObject *func = NULL, *arg = NULL;
                if (!PyArg_ParseTuple(args, "OO", &func, &arg)) {
                    return NULL;
                }
                return PyObject_CallOneArg(func, arg);
            '''),
            ("test_callmethod_noargs", "METH_VARARGS",
             '''
                PyObject *func = NULL, *arg = NULL;
                if (!PyArg_ParseTuple(args, "OO", &func, &arg)) {
                    return NULL;
                }
                return PyObject_CallMethodNoArgs(func, arg);
            '''),
            ("test_callmethod_onearg", "METH_VARARGS",
             '''
                PyObject *func = NULL, *name = NULL, *arg = NULL;
                if (!PyArg_ParseTuple(args, "OOO", &func, &name, &arg)) {
                    return NULL;
                }
                return PyObject_CallMethodOneArg(func, name, arg);
            '''),
        ])

        def f(*args):
            return args

        class A():
            def meth(self, *args):
                return args

        a = A()
        assert module.call_func(f) == (None,)
        assert module.call_method("text") == 2
        module.test_callnoarg(f) == ()
        module.test_callonearg(f, 4) == (4,)
        assert module.test_callmethod_noargs(a, "meth") == ()
        assert module.test_callmethod_onearg(a, "meth", 4) == (4,)

    def test_CompileString_and_Exec(self):
        import sys
        module = self.import_extension('foo', [
            ("compile_string", "METH_NOARGS",
             """
                return Py_CompileString(
                   "f = lambda x: x+5", "someFile", Py_file_input);
             """),
            ("exec_code", "METH_O",
             """
                return PyImport_ExecCodeModule("cpyext_test_modname", args);
             """),
            ("exec_code_ex", "METH_O",
             """
                return PyImport_ExecCodeModuleEx("cpyext_test_modname",
                                                 args, "otherFile");
             """),
            ])
        code = module.compile_string()
        assert code.co_filename == "someFile"
        assert code.co_name == "<module>"

        mod = module.exec_code(code)
        assert mod.__name__ == "cpyext_test_modname"
        assert mod.__file__ == "someFile"
        print(dir(mod))
        print(mod.__dict__)
        assert mod.f(42) == 47

        mod = module.exec_code_ex(code)
        assert mod.__name__ == "cpyext_test_modname"
        assert mod.__file__ == "otherFile"
        print(dir(mod))
        print(mod.__dict__)
        assert mod.f(42) == 47

        # Clean-up
        del sys.modules['cpyext_test_modname']

    def test_merge_compiler_flags(self):
        import sys
        module = self.import_extension('foo', [
            ("get_flags", "METH_NOARGS",
             """
                PyCompilerFlags flags;
                int result;
                flags.cf_flags = 0;
                result = PyEval_MergeCompilerFlags(&flags);
                return Py_BuildValue("ii", result, flags.cf_flags);
             """),
            ])
        assert module.get_flags() == (0, 0)

        ns = {'module': module}
        if not hasattr(sys, 'pypy_version_info'):  # no barry_as_FLUFL on pypy
            exec("""from __future__ import barry_as_FLUFL    \nif 1:
                    def nested_flags():
                        return module.get_flags()""", ns)
            assert ns['nested_flags']() == (1, 0x40000)

        # the division future should have no effect on Python 3
        exec("""from __future__ import division    \nif 1:
                def nested_flags():
                    return module.get_flags()""", ns)
        assert ns['nested_flags']() == (0, 0)

    @pytest.mark.xfail("'linux' not in sys.platform", reason='Hangs the process', run=False)
    @pytest.mark.skipif('config.option.runappdirect', reason='pypy/pypy#5520')
    def test_recursive_function(self):
        module = self.import_extension('foo', [
            ("call_recursive", "METH_NOARGS",
             """
                int oldlimit;
                int recurse(void);
                res = 0;
                oldlimit = Py_GetRecursionLimit();
                Py_SetRecursionLimit(oldlimit/100);
                res = recurse();
                Py_SetRecursionLimit(oldlimit);
                if (PyErr_Occurred())
                    return NULL;
                return PyLong_FromLong(res);
             """),], prologue= '''
                int res;
                int recurse(void) {
                    if (Py_EnterRecursiveCall(" while calling recurse")) {
                        return -1;
                    }
                    res ++;
                    return recurse();
                };
             '''
            )
        excinfo = raises(RecursionError, module.call_recursive)
        assert 'while calling recurse' in str(excinfo.value), str(excinfo.value)

    @pytest.mark.skipif("not config.option.runappdirect", reason='-A only')
    def test_recursion_through_c(self):
        # issue 5810: a stack overflow inside a C-API call should be a
        # RecursionError
        module = self.import_extension('reenter', [
            ("reenter", "METH_VARARGS",
             """
                PyObject *func, *arg, *scratch, *result;
                volatile char frame[4096];
                if (!PyArg_ParseTuple(args, "OO", &func, &arg))
                    return NULL;
                memset((char *)frame, 0, sizeof frame);
                scratch = PyDict_New();
                if (scratch == NULL)
                    return NULL;
                Py_DECREF(scratch);
                result = PyObject_CallOneArg(func, arg);
                frame[0] = frame[sizeof frame - 1];
                return result;
             """),
            ("reenter_fetch", "METH_VARARGS",
             """
                PyObject *func, *arg, *result, *type, *value, *tb, *details;
                volatile char frame[4096];
                if (!PyArg_ParseTuple(args, "OO", &func, &arg))
                    return NULL;
                memset((char *)frame, 0, sizeof frame);
                result = PyObject_CallOneArg(func, arg);
                frame[0] = frame[sizeof frame - 1];
                if (result != NULL)
                    return result;
                PyErr_Fetch(&type, &value, &tb);
                details = PyDict_New();
                if (details != NULL) {
                    PyDict_SetItemString(details, "error",
                                         value ? value : Py_None);
                    Py_DECREF(details);
                }
                PyErr_Clear();
                PyErr_Restore(type, value, tb);
                return NULL;
             """),
            ], prologue="#include <string.h>")

        def down(n):
            return module.reenter(down, n - 1) if n else 0
        raises(RecursionError, down, 100000)

        def down_dict(d):
            n = d['n']
            return module.reenter(down_dict, {'n': n - 1}) if n else 0
        raises(RecursionError, down_dict, {'n': 100000})

        def down_fetch(n):
            return module.reenter_fetch(down_fetch, n - 1) if n else 0
        raises(RecursionError, down_fetch, 100000)

    @pytest.mark.skipif("not config.option.runappdirect", reason='-A only')
    def test_dealloc_near_stack_limit(self):
        # issue 5810: a Py_DECREF deep in the stack must not fail, even when
        # the dealloc is implemented in RPython (bytes_dealloc here)
        module = self.import_extension('deepdealloc', [
            ("prepare", "METH_O",
             """
                Py_ssize_t i, n = PyLong_AsSsize_t(args);
                if (n < 0 || n > NPENDING) {
                    PyErr_SetString(PyExc_ValueError, "bad count");
                    return NULL;
                }
                for (i = 0; i < n; i++) {
                    PyObject *b = PyBytes_FromStringAndSize(NULL, 10);
                    if (b == NULL)
                        return NULL;
                    pending[npending++] = b;
                }
                Py_RETURN_NONE;
             """),
            ("release_all", "METH_NOARGS",
             """
                while (npending > 0)
                    Py_DECREF(pending[--npending]);
                Py_RETURN_NONE;
             """),
            ("reenter_release", "METH_VARARGS",
             """
                PyObject *func, *arg;
                if (!PyArg_ParseTuple(args, "OO", &func, &arg))
                    return NULL;
                if (release_one() < 0)
                    return NULL;
                return PyObject_CallOneArg(func, arg);
             """),
            ], prologue="""
                #include <string.h>
                #define NPENDING 10000
                static PyObject *pending[NPENDING];
                static Py_ssize_t npending = 0;

                /* the big buffer makes this the deepest point of each level,
                   so the stack limit is first hit in the dealloc */
                static int release_one(void) {
                    volatile char frame[65536];
                    memset((char *)frame, 0, sizeof frame);
                    if (npending > 0) {
                        Py_DECREF(pending[--npending]);
                        if (PyErr_Occurred()) {
                            PyErr_SetString(PyExc_SystemError,
                                            "Py_DECREF set an exception");
                            return -1;
                        }
                    }
                    frame[0] = frame[sizeof frame - 1];
                    return 0;
                }
            """)

        def down(n):
            return module.reenter_release(down, n - 1) if n else 0
        module.prepare(10000)
        try:
            raises(RecursionError, down, 100000)
        finally:
            module.release_all()

    def test_build_class(self):
            """
            # make sure PyObject_Call generates a proper PyTypeObject,
            # along the way verify that userslot has iter and next
            module = self.import_extension('foo', [
                ("object_call", "METH_O",
                 '''
                    return PyObject_Call((PyObject*)&PyType_Type, args, NULL);
                 '''),
                ('iter', "METH_O",
                 '''
                    if (NULL == args->ob_type->tp_iter)
                    {
                        PyErr_SetString(PyExc_TypeError, "NULL tp_iter");
                        return NULL;
                    }
                    return args->ob_type->tp_iter(args);
                 '''),
                ('next', "METH_O",
                 '''
                    if (NULL == args->ob_type->tp_iternext)
                    {
                        PyErr_SetString(PyExc_TypeError, "NULL tp_iternext");
                        return NULL;
                    }
                    return args->ob_type->tp_iternext(args);
                 '''),
                ('await_', "METH_O",
                 '''
                    if (NULL == args->ob_type->tp_as_async->am_await)
                    {
                        PyErr_SetString(PyExc_TypeError, "NULL am_await");
                        return NULL;
                    }
                    return args->ob_type->tp_as_async->am_await(args);
                 '''),
                ('aiter', "METH_O",
                 '''
                    if (NULL == args->ob_type->tp_as_async->am_aiter)
                    {
                        PyErr_SetString(PyExc_TypeError, "NULL am_aiter");
                        return NULL;
                    }
                    return args->ob_type->tp_as_async->am_aiter(args);
                 '''),
                ('anext', "METH_O",
                 '''
                    if (NULL == args->ob_type->tp_as_async->am_anext)
                    {
                        PyErr_SetString(PyExc_TypeError, "NULL am_anext");
                        return NULL;
                    }
                    return args->ob_type->tp_as_async->am_anext(args);
                 '''),
            ])
            def __init__(self, N):
                self.N = N
                self.i = 0

            def __iter__(self):
                return self

            def __next__(self):
                if self.i < self.N:
                    i = self.i
                    self.i += 1
                    return i
                raise StopIteration

            d = {'__init__': __init__, '__iter__': __iter__, 'next': __next__,
                 '__next__': __next__}
            C = module.object_call(('Iterable', (object,), d))
            c = C(5)
            i = module.iter(c)
            out = []
            try:
                while 1:
                    out.append(module.next(i))
            except StopIteration:
                pass
            assert out == [0, 1, 2, 3, 4]

            def run_async(coro):
                buffer = []
                result = None
                while True:
                    try:
                        buffer.append(coro.send(None))
                    except StopIteration as ex:
                        result = ex.value
                        break
                return buffer, result

            def __await__(self):
                yield 42
                return 100

            Awaitable = module.object_call((
                'Awaitable', (object,), {'__await__': __await__}))

            async def wrapper():
                return await Awaitable()

            assert run_async(module.await_(Awaitable())) == ([42], 100)
            assert run_async(wrapper()) == ([42], 100)

            def __aiter__(self):
                return self

            async def __anext__(self):
                if self.i < self.N:
                    res = self.i
                    self.i += 1
                    return res
                raise StopAsyncIteration

            AIter = module.object_call(('AIter', (object,),
                {'__init__': __init__, '__aiter__': __aiter__,
                 '__anext__': __anext__}))

            async def list1():
                s = []
                async for i in AIter(3):
                    s.append(i)
                return s
            async def list2():
                s = []
                ait = module.aiter(AIter(3))
                try:
                    while True:
                        s.append(await module.anext(ait))
                except StopAsyncIteration:
                    return s

            assert run_async(list1()) == ([], [0, 1, 2])
            assert run_async(list2()) == ([], [0, 1, 2])
            """

    def test_getframe(self):
        import sys
        module = self.import_extension('foo', [
            ("getframe1", "METH_NOARGS",
             """
                PyFrameObject *x = PyEval_GetFrame();
                Py_INCREF(x);
                return (PyObject *)x;
             """),], prologue="#include <frameobject.h>\n")
        res = module.getframe1()
        assert res is sys._getframe(0)

    def test_getbuiltins(self):
        module = self.import_extension('foo', [
            ("getbuiltins", "METH_NOARGS",
             """
                /* borrowed ref */
                PyObject *ret = PyEval_GetBuiltins();
                Py_INCREF(ret);
                return ret;
             """)])
        builtins = module.getbuiltins()
        assert builtins is __builtins__.__dict__

        def cpybuiltins():
            return module.getbuiltins()
        d = dict(__builtins__ = {'sum': sum}, cpybuiltins=cpybuiltins)
        result = eval("cpybuiltins()", d, d)
        assert len(result) == len(builtins)

    def test_call_c_tuple_releases_items(self):
        # A tuple that only C code has seen must not be handed to the
        # interpreter: its items would then stay alive until the next
        # collection, not until the tuple is decref'ed.
        module = self.import_extension('foo', [
            ("call", "METH_VARARGS",
             """
             Py_ssize_t before = Py_REFCNT(PyTuple_GET_ITEM(args, 1));
             int ok = 1;
             PyObject *res, *func = PyTuple_GET_ITEM(args, 0);
             PyObject *tup = c_tuple(PyTuple_GET_ITEM(args, 1));
             if (tup == NULL)
                 return NULL;
             res = PyObject_Call(func, tup, NULL);
             ok = ok && res == PyTuple_GET_ITEM(args, 1);
             Py_XDECREF(res);
             res = PyObject_CallObject(func, tup);
             ok = ok && res == PyTuple_GET_ITEM(args, 1);
             Py_XDECREF(res);
             res = PyEval_CallObjectWithKeywords(func, tup, NULL);
             ok = ok && res == PyTuple_GET_ITEM(args, 1);
             Py_XDECREF(res);
             res = PyCFunction_Call(func, tup, NULL);
             ok = ok && res == PyTuple_GET_ITEM(args, 1);
             Py_XDECREF(res);
             return c_tuple_done(tup, PyTuple_GET_ITEM(args, 1), before, ok);
             """),
            ("call_kw", "METH_VARARGS",
             """
             Py_ssize_t before = Py_REFCNT(PyTuple_GET_ITEM(args, 1));
             int ok = 1;
             PyObject *res, *func = PyTuple_GET_ITEM(args, 0);
             PyObject *tup = c_tuple(PyTuple_GET_ITEM(args, 1));
             if (tup == NULL)
                 return NULL;
             res = PyObject_Call(func, tup, PyTuple_GET_ITEM(args, 2));
             ok = ok && res != NULL && PyDict_Check(res)
                     && PyDict_Size(res) == 1;
             Py_XDECREF(res);
             res = PyEval_CallObjectWithKeywords(func, tup, PyTuple_GET_ITEM(args, 2));
             ok = ok && res != NULL && PyDict_Check(res)
                     && PyDict_Size(res) == 1;
             Py_XDECREF(res);
             return c_tuple_done(tup, PyTuple_GET_ITEM(args, 1), before, ok);
             """),
            ("call_helpers", "METH_VARARGS",
             """
             PyObject *res, *func = PyTuple_GET_ITEM(args, 0);
             PyObject *item = PyTuple_GET_ITEM(args, 1);
             Py_ssize_t before = Py_REFCNT(item);
             res = PyObject_CallFunctionObjArgs(func, item, NULL);
             if (res == NULL)
                 return NULL;
             Py_DECREF(res);
             res = PyObject_CallFunction(func, "O", item);
             if (res == NULL)
                 return NULL;
             Py_DECREF(res);
             return PyLong_FromSsize_t(Py_REFCNT(item) - before);
             """),
        ], prologue='''
            static PyObject *
            c_tuple(PyObject *item)
            {
                /* a tuple that only C code has seen */
                PyObject *tup = PyTuple_New(1);
                if (tup != NULL) {
                    Py_INCREF(item);
                    PyTuple_SET_ITEM(tup, 0, item);
                }
                return tup;
            }
            static PyObject *
            c_tuple_done(PyObject *tup, PyObject *item, Py_ssize_t before,
                         int ok)
            {
                /* the tuple must release item now, not at the next
                   collection: return the change in its refcount */
                Py_DECREF(tup);
                if (PyErr_Occurred())
                    return NULL;
                if (!ok) {
                    PyErr_SetString(PyExc_AssertionError, "wrong result");
                    return NULL;
                }
                return PyLong_FromSsize_t(Py_REFCNT(item) - before);
            }
            ''')
        def first(*args, **kwds):
            assert len(args) == 1
            return kwds or args[0]
        assert module.call(first, object()) == 0
        d = {'a': 1}
        assert module.call_kw(first, object(), d) == 0
        assert module.call_helpers(first, object()) == 0

    def test_call_object(self):
        module = self.import_extension('foo', [
            ("call", "METH_VARARGS",
             """
             PyObject *func, *arg, *kwds = NULL;
             if (!PyArg_ParseTuple(args, "OO|O", &func, &arg, &kwds))
                 return NULL;
             return PyObject_Call(func, arg, kwds);
             """),
            ("call_object", "METH_VARARGS",
             """
             PyObject *func, *arg = NULL;
             if (!PyArg_ParseTuple(args, "O|O", &func, &arg))
                 return NULL;
             return PyObject_CallObject(func, arg);
             """),
            ("call_with_keywords", "METH_VARARGS",
             """
             PyObject *func, *arg, *kwds = NULL;
             if (!PyArg_ParseTuple(args, "OO|O", &func, &arg, &kwds))
                 return NULL;
             return PyEval_CallObjectWithKeywords(func, arg, kwds);
             """),
            ("cfunction_call", "METH_VARARGS",
             """
             PyObject *func, *arg, *kwds = NULL;
             if (!PyArg_ParseTuple(args, "OO|O", &func, &arg, &kwds))
                 return NULL;
             return PyCFunction_Call(func, arg, kwds);
             """),
        ])
        l = []
        def f(arg1, arg2):
            l.append(arg1)
            l.append(arg2)
            return len(l)
        def g(*args, **kwds):
            assert isinstance(args, tuple)
            assert isinstance(kwds, dict)
            return len(kwds) + len(args) * 10

        assert module.call_with_keywords(f, (1, 2)) == 2
        assert l == [1, 2]
        assert module.call_with_keywords(g, (None, None), {'xyz': 3}) == 21
        assert module.call_object(f, (1, 2)) == 4
        assert l == [1, 2, 1, 2]
        assert module.call_object(g, (1, 2)) == 20
        assert module.call_object(g) == 0      # NULL args
        assert module.call(g, (1,)) == 10
        assert module.call(g, (1,), {'a': 1, 'b': 2}) == 12
        assert module.call(len, ('abc',)) == 3
        assert module.cfunction_call(g, (1,), {'a': 1}) == 11
        class T(tuple):
            pass
        assert module.call(g, T((1, 2))) == 20
        # unlike CPython, any iterable will do
        assert module.call_object(g, [1, 2, 3]) == 30
        raises(TypeError, module.call_object, g, 5)
        raises(TypeError, module.call, f, (1,))
