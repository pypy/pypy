from pypy.module.cpyext.test.test_cpyext import AppTestCpythonExtensionBase

class AppTestFrameObject(AppTestCpythonExtensionBase):

    def test_forge_frame(self):
        module = self.import_extension('foo', [
            ("raise_exception", "METH_NOARGS",
             """
                 PyObject *py_srcfile = PyUnicode_FromString("filename");
                 PyObject *py_funcname = PyUnicode_FromString("funcname");
                 PyObject *py_globals = PyDict_New();
                 PyObject *py_locals = PyDict_New();
                 PyObject *empty_bytes = PyBytes_FromString("");
                 PyObject *empty_tuple = PyTuple_New(0);
                 PyCodeObject *py_code;
                 PyFrameObject *py_frame = NULL;

                 py_code = (PyCodeObject *)PyCode_New(
                     0,            /*int argcount,*/
                     0,            /*int kwonlyargcount,*/
                     0,            /*int nlocals,*/
                     0,            /*int stacksize,*/
                     0,            /*int flags,*/
                     empty_bytes,  /*PyObject *code,*/
                     empty_tuple,  /*PyObject *consts,*/
                     empty_tuple,  /*PyObject *names,*/
                     empty_tuple,  /*PyObject *varnames,*/
                     empty_tuple,  /*PyObject *freevars,*/
                     empty_tuple,  /*PyObject *cellvars,*/
                     py_srcfile,   /*PyObject *filename,*/
                     py_funcname,   /*PyObject *qualname,*/
                     py_funcname,  /*PyObject *name,*/
                     42,           /*int firstlineno,*/
                     empty_bytes,  /*PyObject *linetable,*/
                     empty_bytes   /*PyObject *exceptiontable*/
                 );

                 if (!py_code) goto bad;
                 py_frame = PyFrame_New(
                     PyThreadState_Get(), /*PyThreadState *tstate,*/
                     py_code,             /*PyCodeObject *code,*/
                     py_globals,          /*PyObject *globals,*/
                     py_locals            /*PyObject *locals*/
                 );
                 if (!py_frame) goto bad;
                 py_frame->f_lineno = 48; /* Does not work with CPython */
                 PyErr_SetString(PyExc_ValueError, "error message");
                 PyTraceBack_Here(py_frame);
             bad:
                 Py_XDECREF(py_srcfile);
                 Py_XDECREF(py_funcname);
                 Py_XDECREF(empty_bytes);
                 Py_XDECREF(empty_tuple);
                 Py_XDECREF(py_globals);
                 Py_XDECREF(py_locals);
                 Py_XDECREF(py_code);
                 Py_XDECREF(py_frame);
                 return NULL;
             """),
            ], prologue='#include "frameobject.h"')
        exc = raises(ValueError, module.raise_exception)
        exc.value.args[0] == 'error message'
        frame = exc.traceback.tb_frame
        if not self.runappdirect:
            frame = exc.traceback.tb_frame
            assert frame.f_code.co_filename == "filename"
            assert frame.f_code.co_name == "funcname"

            # Cython does not work on CPython as well...
            assert exc.traceback.tb_lineno in (-1, 42, 48) # should be 48
            assert frame.f_lineno in (-1, 42, 48)

    def test_forge_frame_newer(self):
        module = self.import_extension('foo', [
            ("raise_exception", "METH_NOARGS",
             """
                 PyCodeObject *py_code = NULL;
                 PyFrameObject *py_frame = NULL;
                 PyObject *py_globals = NULL;

                 py_code = PyCode_NewEmpty(
                    "filename", "funcname", 42);
                 py_globals = PyDict_New();

                 py_frame = PyFrame_New(
                     PyThreadState_Get(), /*PyThreadState *tstate,*/
                     py_code,             /*PyCodeObject *code,*/
                     py_globals,          /*PyObject *globals,*/
                     NULL                 /*PyObject *locals*/
                 );
                 PyErr_SetString(PyExc_ValueError, "error message");
                 PyTraceBack_Here(py_frame);

                 Py_XDECREF(py_globals);
                 Py_XDECREF(py_code);
                 Py_XDECREF(py_frame);
                 return NULL;
             """),
            ], prologue='#include "frameobject.h"')
        exc = raises(ValueError, module.raise_exception)
        exc.value.args[0] == 'error message'
        frame = exc.traceback.tb_frame
        if not self.runappdirect:
            assert frame.f_code.co_filename == "filename"
            assert frame.f_code.co_name == "funcname"

            assert exc.traceback.tb_lineno == 42
            assert frame.f_lineno == 42


    def test_traceback_check(self):
        module = self.import_extension('foo', [
            ("traceback_check", "METH_NOARGS",
             """
                 int check;
                 PyObject *type, *value, *tb;
                 PyObject *ret = PyRun_String("XXX", Py_eval_input,
                                              Py_None, Py_None);
                 if (ret) {
                     Py_DECREF(ret);
                     PyErr_SetString(PyExc_AssertionError, "should raise");
                     return NULL;
                 }
                 PyErr_Fetch(&type, &value, &tb);
                 if (tb == NULL) {
                     Py_XDECREF(type);
                     Py_XDECREF(value);
                     PyErr_SetString(PyExc_AssertionError, "No traceback");
                     return NULL;
                 }
                 check = PyTraceBack_Check(tb);
                 Py_XDECREF(type);
                 Py_XDECREF(value);
                 Py_XDECREF(tb);
                 if (check) {
                     Py_RETURN_TRUE;
                 }
                 else {
                     Py_RETURN_FALSE;
                 }
             """),
            ])
        # On CPython the traceback is NULL
        assert module.traceback_check()

    def test_get_xxx(self):
        module = self.import_extension('foo', [
            ("frame_getlocals", "METH_O",
             """
                if (!PyFrame_Check(args)) {
                    PyErr_SetString(PyExc_TypeError, "argument must be a frame");
                    return NULL;
                }
                return PyFrame_GetLocals((PyFrameObject *)args);

             """),
            ("frame_getglobals", "METH_O",
             """
                if (!PyFrame_Check(args)) {
                    PyErr_SetString(PyExc_TypeError, "argument must be a frame");
                    return NULL;
                }
                return PyFrame_GetGlobals((PyFrameObject *)args);
             """),
            ("frame_getgenerator", "METH_O",
             """
                if (!PyFrame_Check(args)) {
                    PyErr_SetString(PyExc_TypeError, "argument must be a frame");
                    return NULL;
                }
                return PyFrame_GetGenerator((PyFrameObject *)args);
             """),
            ("frame_getbuiltins", "METH_O",
             """
                if (!PyFrame_Check(args)) {
                    PyErr_SetString(PyExc_TypeError, "argument must be a frame");
                    return NULL;
                }
                return PyFrame_GetBuiltins((PyFrameObject *)args);
             """),
            ("frame_getlasti", "METH_O",
             """
                if (!PyFrame_Check(args)) {
                    PyErr_SetString(PyExc_TypeError, "argument must be a frame");
                    return NULL;
                }
                int lasti = PyFrame_GetLasti((PyFrameObject *)args);
                if (lasti < 0) {
                    assert(lasti == -1);
                    Py_RETURN_NONE;
                }
                return PyLong_FromLong(lasti);
             """),
            ("frame_getlinenumber", "METH_O",
             """
                if (!PyFrame_Check(args)) {
                    PyErr_SetString(PyExc_TypeError, "argument must be a frame");
                    return NULL;
                }
                int num = PyFrame_GetLineNumber((PyFrameObject *)args);
                if (num < 0) {
                    Py_RETURN_NONE;
                }
                return PyLong_FromLong(num);
             """),
            ("frame_getcode", "METH_O",
             """
                if (!PyFrame_Check(args)) {
                    PyErr_SetString(PyExc_TypeError, "argument must be a frame");
                    return NULL;
                }
                return (PyObject *)PyFrame_GetCode((PyFrameObject *)args);
             """),
            ("frame_getback", "METH_O",
             """
                if (!PyFrame_Check(args)) {
                    PyErr_SetString(PyExc_TypeError, "argument must be a frame");
                    return NULL;
                }
                PyFrameObject *back = PyFrame_GetBack((PyFrameObject *)args);
                if (back == NULL) {
                    if (PyErr_Occurred())
                        return NULL;
                    Py_RETURN_NONE;
                }
                return (PyObject *)back;
             """),
            ("frame_unstable_getcode", "METH_O",
             """
                if (!PyFrame_Check(args)) {
                    PyErr_SetString(PyExc_TypeError, "argument must be a frame");
                    return NULL;
                }
#ifdef PYPY_VERSION
                return (PyObject *)PyUnstable_InterpreterFrame_GetCode((_PyInterpreterFrame *)args);
#else
                Py_RETURN_NONE;
#endif
             """),
            ("frame_unstable_getlasti", "METH_O",
             """
                if (!PyFrame_Check(args)) {
                    PyErr_SetString(PyExc_TypeError, "argument must be a frame");
                    return NULL;
                }
#ifdef PYPY_VERSION
                int lasti = PyUnstable_InterpreterFrame_GetLasti((_PyInterpreterFrame *)args);
                if (lasti < 0) {
                    assert(lasti == -1);
                    Py_RETURN_NONE;
                }
                return PyLong_FromLong(lasti);
#else
                Py_RETURN_NONE;
#endif
             """),
            ("frame_unstable_getline", "METH_O",
             """
                if (!PyFrame_Check(args)) {
                    PyErr_SetString(PyExc_TypeError, "argument must be a frame");
                    return NULL;
                }
#ifdef PYPY_VERSION
                int num = PyUnstable_InterpreterFrame_GetLine((_PyInterpreterFrame *)args);
                if (num < 0) {
                    Py_RETURN_NONE;
                }
                return PyLong_FromLong(num);
#else
                Py_RETURN_NONE;
#endif
             """),
            ])
        import sys
        frame = sys._getframe()
        assert frame.f_locals is module.frame_getlocals(frame)
        assert frame.f_globals is module.frame_getglobals(frame)
        assert frame.f_builtins is module.frame_getbuiltins(frame)
        lasti = module.frame_getlasti(frame)
        assert abs(frame.f_lasti - lasti) < 40
        assert frame.f_lineno == module.frame_getlinenumber(frame)
        assert frame.f_code is module.frame_getcode(frame)
        assert frame.f_back is module.frame_getback(frame)
        outermost = frame
        while outermost.f_back is not None:
            outermost = outermost.f_back
        assert module.frame_getback(outermost) is None
        if '__pypy__' in sys.builtin_module_names:
            # PyPy-only: on CPython a _PyInterpreterFrame is not a frame object
            assert frame.f_code is module.frame_unstable_getcode(frame)
            unstable_lasti = module.frame_unstable_getlasti(frame)
            assert abs(frame.f_lasti - unstable_lasti) < 40
            assert frame.f_lineno == module.frame_unstable_getline(frame)

        def getgenframe():
            yield sys._getframe()

        gen = getgenframe()
        frame = next(gen)
        assert gen is module.frame_getgenerator(frame)

    def test_f_back_lazy(self):
        import sys
        if '__pypy__' not in sys.builtin_module_names:
            skip("PyFrameObject is opaque on CPython")
        module = self.import_extension('foo', [
            ("f_back_field", "METH_O",
             """
                PyObject *back = (PyObject *)((PyFrameObject *)args)->f_back;
                if (back == NULL)
                    Py_RETURN_NONE;
                Py_INCREF(back);
                return back;
             """),
            ("frame_getback", "METH_O",
             """
                PyFrameObject *back = PyFrame_GetBack((PyFrameObject *)args);
                if (back == NULL) {
                    if (PyErr_Occurred())
                        return NULL;
                    Py_RETURN_NONE;
                }
                return (PyObject *)back;
             """),
            ])

        def inner():
            frame = sys._getframe()
            # the field is not filled when the PyFrameObject is created:
            # doing so would convert the whole chain of frames
            before = module.f_back_field(frame)
            back = module.frame_getback(frame)
            return before, back, module.f_back_field(frame)

        before, back, after = inner()
        assert before is None
        assert back is sys._getframe()
        assert after is back

    def test_frame_getback_skips_hidden(self):
        try:
            from __pypy__ import hidden_applevel
        except ImportError:
            skip("only runs on top of pypy")
        module = self.import_extension('foo', [
            ("frame_getback", "METH_O",
             """
                if (!PyFrame_Check(args)) {
                    PyErr_SetString(PyExc_TypeError, "argument must be a frame");
                    return NULL;
                }
                PyFrameObject *back = PyFrame_GetBack((PyFrameObject *)args);
                if (back == NULL) {
                    if (PyErr_Occurred())
                        return NULL;
                    Py_RETURN_NONE;
                }
                return (PyObject *)back;
             """),
            ])
        import sys

        def inner():
            frame = sys._getframe()
            return module.frame_getback(frame), frame.f_back

        @hidden_applevel
        def hidden():
            return inner()

        def outer():
            return hidden(), sys._getframe()

        (back, f_back), outer_frame = outer()
        # the hidden frame between inner() and outer() is skipped
        assert f_back is outer_frame
        assert back is outer_frame

    def test_frame_getvar(self):
        module = self.import_extension('foo', [
            ("frame_getvar", "METH_VARARGS",
             """
                PyObject *frame, *name;
                if (!PyArg_ParseTuple(args, "OO", &frame, &name))
                    return NULL;
                if (!PyFrame_Check(frame)) {
                    PyErr_SetString(PyExc_TypeError, "argument must be a frame");
                    return NULL;
                }
                return PyFrame_GetVar((PyFrameObject *)frame, name);
             """),
            ("frame_getvarstring", "METH_VARARGS",
             """
                PyObject *frame;
                const char *name;
                if (!PyArg_ParseTuple(args, "Oy", &frame, &name))
                    return NULL;
                if (!PyFrame_Check(frame)) {
                    PyErr_SetString(PyExc_TypeError, "argument must be a frame");
                    return NULL;
                }
                return PyFrame_GetVarString((PyFrameObject *)frame, name);
             """),
            ], prologue='#include "frameobject.h"')
        import sys
        frame = sys._getframe()
        x = 1
        assert module.frame_getvar(frame, "x") == 1
        assert module.frame_getvarstring(frame, b"x") == 1
        raises(NameError, module.frame_getvar, frame, "y")
        raises(NameError, module.frame_getvarstring, frame, b"y")
        # name must be a str
        raises(TypeError, module.frame_getvar, frame, b"x")
        raises(TypeError, module.frame_getvar, frame, 123)
        
        
        
        
        
