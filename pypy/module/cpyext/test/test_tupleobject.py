import py

from pypy.module.cpyext.pyobject import (
    PyObject, PyObjectP, make_ref, from_ref, incref, decref)
from pypy.module.cpyext.test.test_api import BaseApiTest, raises_w
from pypy.module.cpyext.test.test_cpyext import AppTestCpythonExtensionBase
from rpython.rtyper.lltypesystem import rffi, lltype
from rpython.rlib.debug import FatalError
from pypy.module.cpyext.state import State
from pypy.module.cpyext.tupleobject import (
    PyTupleObject, PyTuple_Check, PyTuple_SetItem, PyTuple_Size)


class TestTupleObject(BaseApiTest):

    def test_tupleobject_base(self, space):
        assert not PyTuple_Check(space, space.w_None)
        with raises_w(space, SystemError):
            n = make_ref(space, space.w_None)
            incref(space, n)
            PyTuple_SetItem(space, n, 0, n)
        atuple = space.newtuple([space.wrap(0), space.wrap(1),
                                 space.wrap('yay')])
        assert PyTuple_Size(space, atuple) == 3
        with raises_w(space, SystemError):
            PyTuple_Size(space, space.newlist([]))

    def test_tuple_realize_refuses_nulls(self, space, api):
        state = space.fromcache(State)
        py_tuple = state.ccall("PyTuple_New", 1)
        py.test.raises(FatalError, from_ref, space, py_tuple)
        decref(space, py_tuple)

    def test_tuple_resize(self, space, api):
        w_42 = space.wrap(42)
        w_43 = space.wrap(43)
        w_44 = space.wrap(44)
        ar = lltype.malloc(PyObjectP.TO, 1, flavor='raw')

        state = space.fromcache(State)
        py_tuple = state.ccall("PyTuple_New", 3)
        # inside py_tuple is an array of "PyObject *" items which each hold
        # a reference
        rffi.cast(PyTupleObject, py_tuple).c_ob_item[0] = make_ref(space, w_42)
        rffi.cast(PyTupleObject, py_tuple).c_ob_item[1] = make_ref(space, w_43)
        ar[0] = py_tuple
        api._PyTuple_Resize(ar, 2)
        w_tuple = from_ref(space, ar[0])
        assert space.int_w(space.len(w_tuple)) == 2
        assert space.int_w(space.getitem(w_tuple, space.wrap(0))) == 42
        assert space.int_w(space.getitem(w_tuple, space.wrap(1))) == 43
        decref(space, ar[0])

        py_tuple = state.ccall("PyTuple_New", 3)
        rffi.cast(PyTupleObject, py_tuple).c_ob_item[0] = make_ref(space, w_42)
        rffi.cast(PyTupleObject, py_tuple).c_ob_item[1] = make_ref(space, w_43)
        rffi.cast(PyTupleObject, py_tuple).c_ob_item[2] = make_ref(space, w_44)
        ar[0] = py_tuple
        api._PyTuple_Resize(ar, 10)
        assert api.PyTuple_Size(ar[0]) == 10
        for i in range(3, 10):
            rffi.cast(PyTupleObject, ar[0]).c_ob_item[i] = make_ref(
                space, space.wrap(42 + i))
        w_tuple = from_ref(space, ar[0])
        assert space.int_w(space.len(w_tuple)) == 10
        for i in range(10):
            assert space.int_w(space.getitem(w_tuple, space.wrap(i))) == 42 + i
        decref(space, ar[0])

        py_tuple = state.ccall("PyTuple_New", 1)
        ar[0] = py_tuple
        api._PyTuple_Resize(ar, 1)
        assert api.PyTuple_Size(ar[0]) == 1
        decref(space, ar[0])

        py_tuple = state.ccall("PyTuple_New", 1)
        ar[0] = py_tuple
        api._PyTuple_Resize(ar, 5)
        assert api.PyTuple_Size(ar[0]) == 5
        decref(space, ar[0])

        lltype.free(ar, flavor='raw')

    def test_setitem(self, space, api):
        state = space.fromcache(State)
        py_tuple = state.ccall("PyTuple_New", 2)
        api.PyTuple_SetItem(py_tuple, 0, make_ref(space, space.wrap(42)))
        api.PyTuple_SetItem(py_tuple, 1, make_ref(space, space.wrap(43)))

        w_tuple = from_ref(space, py_tuple)
        assert space.eq_w(w_tuple, space.newtuple([space.wrap(42),
                                                   space.wrap(43)]))
        decref(space, py_tuple)


class AppTestTuple(AppTestCpythonExtensionBase):
    def test_slice_and_refcount(self):
        module = self.import_extension('foo', [
            ("getslice", "METH_VARARGS",
             '''
             PyObject *t; Py_ssize_t low, high;
             if (!PyArg_ParseTuple(args, "Onn", &t, &low, &high))
                 return NULL;
             return PyTuple_GetSlice(t, low, high);
             '''),
            ("run", "METH_NOARGS",
             """
                PyObject *item = PyTuple_New(0);
                PyObject *t = PyTuple_New(1);
                if (t->ob_refcnt <= 0 || item->ob_refcnt <= 0) {
                    PyErr_SetString(PyExc_SystemError, "bad initial refcnt");
                    return NULL;
                }

                PyTuple_SetItem(t, 0, item);
                if (t->ob_refcnt <= 0) {
                    PyErr_SetString(PyExc_SystemError, "SetItem: t refcnt <= 0");
                    return NULL;
                }
                if (item->ob_refcnt <= 0) {
                    PyErr_SetString(PyExc_SystemError, "item refcnt <= 0");
                    return NULL;
                }

                if (PyTuple_GetItem(t, 0) != item ||
                    PyTuple_GetItem(t, 0) != item) {
                    PyErr_SetString(PyExc_SystemError, "GetItem: bogus item");
                    return NULL;
                }

                if (t->ob_refcnt <= 0) {
                    PyErr_SetString(PyExc_SystemError, "GetItem: t refcnt <= 0");
                    return NULL;
                }
                if (item->ob_refcnt <= 0) {
                    PyErr_SetString(PyExc_SystemError, "item refcnt <= 0");
                    return NULL;
                }
                return t;
             """),
            ])
        x = module.run()
        assert x == ((),)

        # PyTuple_GetSlice() with low > len(tuple) must return an empty tuple,
        # like CPython's tupleslice().  A regression made the translated
        # RPython slice run off the end and raise MemoryError (surfacing as
        # "SystemError: <MemoryError object>").  This is exactly the shape
        # Cython emits when extracting *args, e.g. Swallow("Brian", airspeed=42)
        # where a keyword fills a positional slot (PyTuple_GetSlice(args, 2, 1)).
        assert module.getslice(("Brian",), 2, 1) == ()
        assert module.getslice(("Brian",), 2, 2) == ()
        assert module.getslice((), 5, 10) == ()
        assert module.getslice(("a", "b", "c"), 1, 3) == ("b", "c")
        assert module.getslice(("a", "b", "c"), 2, 1) == ()
        assert module.getslice(("a", "b", "c"), -1, 5) == ("a", "b", "c")

    def test_refcounts_more(self):
        module = self.import_extension('foo', [
            ("run", "METH_NOARGS",
             """
                Py_ssize_t prev;
                PyObject *t = PyTuple_New(1);
                prev = Py_True->ob_refcnt;
                Py_INCREF(Py_True);
                PyTuple_SetItem(t, 0, Py_True);
                Py_DECREF(t);
                if (Py_True->ob_refcnt != prev) {
                    PyErr_SetString(PyExc_SystemError,
                        "after: Py_True refcnt != prev");
                    return NULL;
                }
                Py_INCREF(Py_None);
                return Py_None;
             """),
            ])
        module.run()

    def test_tuple_subclass(self):
        module = self.import_module(name='foo')
        a = module.TupleLike(range(100, 400, 100))
        assert module.is_TupleLike(a) == 1
        assert isinstance(a, tuple)
        assert issubclass(type(a), tuple)
        assert list(a) == list(range(100, 400, 100))
        assert list(a) == list(range(100, 400, 100))
        assert list(a) == list(range(100, 400, 100))

    def test_setitem(self):
        module = self.import_extension('foo', [
            ("set_after_use", "METH_O",
             """
                PyObject *t2, *tuple = PyTuple_New(1);
                PyObject * one = PyLong_FromLong(1);
                int res;
                Py_INCREF(one);
                res = PyTuple_SetItem(tuple, 0, one);
                if (res != 0)
                {
                    Py_DECREF(one);
                    Py_DECREF(tuple);
                    return NULL;
                }
                Py_INCREF(args);
                res = PyTuple_SetItem(tuple, 0, args);
                if (res != 0)
                {
                    Py_DECREF(tuple);
                    return NULL;
                }
                /* Do something that passes the tuple to the interpreter,
                   but does not incref */
                t2 = PyObject_Repr(tuple);
                Py_XDECREF(t2);
                res = PyTuple_SetItem(tuple, 0, one);
                if (res != 0)
                {
                    Py_DECREF(tuple);
                    return NULL;
                }
                Py_DECREF(tuple);
                Py_INCREF(Py_None);
                return Py_None;
             """),
            ])
        import sys
        s = 'abc'
        if '__pypy__' in sys.builtin_module_names:
            raises(SystemError, module.set_after_use, s)
        else:
            module.set_after_use(s)

    def test_mp_length(self):
        # issue 2968: creating a subclass of tuple in C led to recursion
        # since the default tp_new needs to build a w_obj, but that needs
        # to call space.len_w, which needs to call tp_new.
        module = self.import_extension('foo', [
            ("get_size", "METH_NOARGS",
             """
                return (PyObject*)&THPSizeType;
             """),
            ], prologue='''
                #include "Python.h"

                struct THPSize {
                  PyTupleObject tuple;
                } THPSize;

                static PyMappingMethods THPSize_as_mapping = {
                    0, //PyTuple_Type.tp_as_mapping->mp_length,
                    0,
                    0
                };

                PyTypeObject THPSizeType = {
                  PyVarObject_HEAD_INIT(0, 0)
                  "torch.Size",                          /* tp_name */
                  sizeof(THPSize),                       /* tp_basicsize */
                };
            ''' , more_init = '''
                THPSize_as_mapping.mp_length = PyTuple_Type.tp_as_mapping->mp_length;
                THPSizeType.tp_base = &PyTuple_Type;
                THPSizeType.tp_flags = Py_TPFLAGS_DEFAULT;
                THPSizeType.tp_as_mapping = &THPSize_as_mapping;
                THPSizeType.tp_new = PyTuple_Type.tp_new;
                if (PyType_Ready(&THPSizeType) < 0) INITERROR;
            ''')
        SZ = module.get_size()
        s = SZ((1, 2, 3))
        assert len(s) == 3
        assert len(s) == 3

    def test_getslice(self):
        # A tuple that only C code has seen must not be handed to the
        # interpreter: its items would then stay alive until the next
        # collection, not until the tuple is decref'ed.
        module = self.import_extension('foo', [
            ("getslice", "METH_O",
             """
             Py_ssize_t before = Py_REFCNT(args);
             int ok = 1;
             PyObject *res;
             PyObject *tup = c_tuple(args);
             if (tup == NULL)
                 return NULL;
             res = PyTuple_GetSlice(tup, 0, 1);
             ok = ok && res != NULL && PyTuple_GET_SIZE(res) == 1
                     && PyTuple_GET_ITEM(res, 0) == args;
             Py_XDECREF(res);
             res = PyTuple_GetSlice(tup, -5, 5);
             ok = ok && res != NULL && PyTuple_GET_SIZE(res) == 1;
             Py_XDECREF(res);
             res = PyTuple_GetSlice(tup, 5, 0);
             ok = ok && res != NULL && PyTuple_GET_SIZE(res) == 0;
             Py_XDECREF(res);
             return c_tuple_done(tup, args, before, ok);
             """),
            ("getslice_of", "METH_VARARGS",
             """
             PyObject *tup;
             Py_ssize_t low, high;
             if (!PyArg_ParseTuple(args, "Onn", &tup, &low, &high))
                 return NULL;
             return PyTuple_GetSlice(tup, low, high);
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
        assert module.getslice(object()) == 0
        t = tuple(range(10))
        assert module.getslice_of(t, 3, 7) == (3, 4, 5, 6)
        # a negative index is clamped to 0, not relative to the end
        # (unlike Python slicing)
        assert module.getslice_of(t, 3, -3) == ()
        assert module.getslice_of(t, -3, 2) == (0, 1)
        # low beyond the length must clamp to an empty tuple
        assert module.getslice_of((1,), 2, 1) == ()
        assert module.getslice_of((1,), 5, 10) == ()
        raises(SystemError, module.getslice_of, [], 0, 0)
