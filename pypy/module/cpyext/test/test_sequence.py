from rpython.rtyper.lltypesystem import rffi
from pypy.interpreter.error import OperationError
from pypy.module.cpyext.test.test_api import BaseApiTest, raises_w
from pypy.module.cpyext.test.test_cpyext import AppTestCpythonExtensionBase
from pypy.module.cpyext.sequence import (
    PySequence_Contains,
    PySequence_GetItem, PySequence_SetItem, PySequence_DelItem)
from pypy.module.cpyext.pyobject import get_w_obj_and_decref, from_ref
from pypy.module.cpyext.state import State
import pytest

class TestSequence(BaseApiTest):
    def test_check(self, space, api):
        assert api.PySequence_Check(space.newlist([]))
        assert not api.PySequence_Check(space.newdict())

    def test_sequence_api(self, space, api):
        w_l = space.wrap([1, 2, 3, 4])

        py_result = api.PySequence_Fast_GET_ITEM(w_l, 1)
        w_result = from_ref(space, py_result)
        assert space.int_w(w_result) == 2
        assert api.PySequence_Fast_GET_SIZE(w_l) == 4

        w_set = space.wrap(set((1, 2, 3, 4)))
        w_seq = api.PySequence_List(w_set)
        assert space.type(w_seq) is space.w_list
        assert sorted(space.unwrap(w_seq)) == [1, 2, 3, 4]

    def test_getitem_error_messages(self, space, api):
        from pypy.interpreter.error import OperationError
        # neither a sequence nor a mapping -> "does not support indexing"
        try:
            PySequence_GetItem(space, space.newint(100), 0)
            assert False, "expected TypeError"
        except OperationError as e:
            assert e.match(space, space.w_TypeError)
            assert "'int' object does not support indexing" in e.errorstr(space)
        # a mapping-but-not-sequence -> "X is not a sequence"
        try:
            PySequence_GetItem(space, space.newdict(), 0)
            assert False, "expected TypeError"
        except OperationError as e:
            assert e.match(space, space.w_TypeError)
            assert "is not a sequence" in e.errorstr(space)

    def test_repeat(self, space, api):
        def test(seq, count):
            w_seq = space.wrap(seq)
            w_repeated = api.PySequence_Repeat(w_seq, count)
            assert space.eq_w(w_repeated, space.wrap(seq * count))

        test((1, 2, 3, 4), 3)
        test([1, 2, 3, 4], 3)

        with raises_w(space, SystemError):
            api.PySequence_Repeat(None, 2)
        with raises_w(space, TypeError):
            api.PySequence_Repeat(space.wrap(42), 2)
        with raises_w(space, TypeError):
            api.PySequence_Repeat(space.call_function(space.w_set), 2)

    def test_concat(self, space, api):
        w_t1 = space.wrap(range(4))
        w_t2 = space.wrap(range(4, 8))
        assert space.unwrap(api.PySequence_Concat(w_t1, w_t2)) == range(8)
        with raises_w(space, SystemError):
            api.PySequence_Concat(None, w_t2)
        with raises_w(space, SystemError):
            api.PySequence_Concat(w_t1, None)
        with raises_w(space, TypeError):
            api.PySequence_Concat(space.wrap(42), space.wrap(43))

    def test_inplace_concat(self, space, api):
        w_t1 = space.wrap(range(4))
        w_t2 = space.wrap(range(4, 8))
        w_t3 = api.PySequence_InPlaceConcat(w_t1, w_t2)
        assert space.unwrap(w_t3) == range(8)
        assert space.unwrap(w_t1) == range(8)
        with raises_w(space, SystemError):
            api.PySequence_InPlaceConcat(None, w_t2)
        with raises_w(space, SystemError):
            api.PySequence_InPlaceConcat(w_t1, None)
        with raises_w(space, TypeError):
            api.PySequence_InPlaceConcat(space.wrap(42), space.wrap(43))

    def test_inplace_repeat(self, space, api):
        w_t1 = space.wrap(range(2))
        w_t2 = api.PySequence_InPlaceRepeat(w_t1, 3)
        assert space.unwrap(w_t2) == [0, 1, 0, 1, 0, 1]
        with raises_w(space, SystemError):
            api.PySequence_InPlaceRepeat(None, 2)
        with raises_w(space, TypeError):
            api.PySequence_InPlaceRepeat(space.wrap(42), 2)

    def test_get_slice(self, space, api):
        w_t = space.wrap([1, 2, 3, 4, 5])
        assert api.PySequence_DelSlice(w_t, 1, 4) == 0
        assert space.eq_w(w_t, space.wrap([1, 5]))
        assert api.PySequence_SetSlice(w_t, 1, 1, space.wrap((3,))) == 0
        assert space.eq_w(w_t, space.wrap([1, 3, 5]))

        assert api.PySequence_SetSlice(w_t, 1, 2, None) == 0
        assert space.eq_w(w_t, space.wrap([1, 5]))
        with raises_w(space, SystemError):
            api.PySequence_SetSlice(None, 0, 1, w_t)
        with raises_w(space, SystemError):
            api.PySequence_DelSlice(None, 0, 1)

    def test_get_slice_fast(self, space, api):
        w_t = space.wrap([1, 2, 3, 4, 5])
        api.PyList_GetItem(w_t, 0)  # converts to cpy strategy
        assert api.PySequence_DelSlice(w_t, 1, 4) == 0
        assert space.eq_w(w_t, space.wrap([1, 5]))
        assert api.PySequence_SetSlice(w_t, 1, 1, space.wrap((3,))) == 0
        assert space.eq_w(w_t, space.wrap([1, 3, 5]))

    def test_iter(self, space, api):
        w_t = space.wrap((1, 2))
        w_iter = api.PySeqIter_New(w_t)
        assert space.unwrap(space.next(w_iter)) == 1
        assert space.unwrap(space.next(w_iter)) == 2
        exc = pytest.raises(OperationError, space.next, w_iter)
        assert exc.value.match(space, space.w_StopIteration)

    def test_contains(self, space):
        w_t = space.wrap((1, 'ha'))
        assert PySequence_Contains(space, w_t, space.wrap(u'ha'))
        assert not PySequence_Contains(space, w_t, space.wrap(2))
        with raises_w(space, TypeError):
            PySequence_Contains(space, space.w_None, space.wrap(2))

        w_empty = space.newlist([])
        assert PySequence_Contains(space, w_empty, None) == 0
        with raises_w(space, SystemError):
            PySequence_Contains(space, space.newlist([space.wrap(1)]), None)

    def test_setitem(self, space, api):
        state = space.fromcache(State)
        w_value = space.wrap(42)

        l = api.PyList_New(1)
        result = api.PySequence_SetItem(l, 0, w_value)
        assert result != -1
        assert space.eq_w(space.getitem(l, space.wrap(0)), w_value)
        with raises_w(space, IndexError):
            PySequence_SetItem(space, l, 3, w_value)

        t = state.C.PyTuple_New(1)
        api.PyTuple_SetItem(t, 0, l)
        with raises_w(space, TypeError):
            PySequence_SetItem(space, t, 0, w_value)
        with raises_w(space, TypeError):
            PySequence_SetItem(space, space.newdict(), 0, w_value)

        w_l = space.newlist([space.wrap('a'), space.wrap('b'), space.wrap('c')])
        assert api.PySequence_SetItem(w_l, 0, None) == 0
        assert space.eq_w(w_l, space.wrap(['b', 'c']))
        with raises_w(space, SystemError):
            PySequence_SetItem(space, None, 0, w_value)

    def test_delitem(self, space, api):
        w_l = space.wrap([1, 2, 3, 4])
        result = api.PySequence_DelItem(w_l, 2)
        assert result == 0
        assert space.eq_w(w_l, space.wrap([1, 2, 4]))
        with raises_w(space, IndexError):
            PySequence_DelItem(space, w_l, 3)
        with raises_w(space, TypeError):
            PySequence_DelItem(space, space.newdict(), 1)

    def test_getitem(self, space, api):
        thelist = [8, 7, 6, 5, 4, 3, 2, 1]
        w_l = space.wrap(thelist)
        py_result = api.PySequence_GetItem(w_l, 4)
        result = get_w_obj_and_decref(space, py_result)
        assert space.is_true(space.eq(result, space.wrap(4)))
        py_result = api.PySequence_ITEM(w_l, 4)
        result = get_w_obj_and_decref(space, py_result)
        assert space.is_true(space.eq(result, space.wrap(4)))
        with raises_w(space, IndexError):
            PySequence_GetItem(space, w_l, 9000)
        with raises_w(space, TypeError):
            PySequence_GetItem(space, space.newdict(), 1)

    def test_index(self, space, api):
        thelist = [9, 8, 7, 6, 5, 4, 3, 2, 1]
        w_l = space.wrap(thelist)
        w_tofind = space.wrap(5)

        result = api.PySequence_Index(w_l, w_tofind)
        assert result == thelist.index(5)

        w_tofind = space.wrap(9001)
        with raises_w(space, ValueError):
            api.PySequence_Index(w_l, w_tofind)

        w_gen = space.appexec([], """():
           return (x ** 2 for x in range(40))""")
        w_tofind = space.wrap(16)
        result = api.PySequence_Index(w_gen, w_tofind)
        assert result == 4

        w_gen = space.appexec([], """():
           return (x // 4 for x in range(40))""")
        w_tofind = space.wrap(3)
        result = api.PySequence_Count(w_gen, w_tofind)
        assert result == 4

    def test_sequence_getitem(self, space, api):
        # PySequence_GetItem() is defined to return a new reference.
        # When it happens to be called on a list or tuple, it returns
        # a new reference that is also kept alive by the fact that it
        # lives in the list/tuple.  Some code like PyArg_ParseTuple()
        # relies on this fact: it decrefs the result of
        # PySequence_GetItem() but then expects it to stay alive.  Meh.
        # Here, we check that we try hard not to break this kind of
        # code: if written naively, it could return a fresh PyIntObject,
        # for example.
        w1 = space.wrap((41, 42, 43))
        p1 = api.PySequence_GetItem(w1, 1)
        p2 = api.PySequence_GetItem(w1, 1)
        assert p1 == p2
        assert p1.c_ob_refcnt > 1
        #
        w1 = space.wrap([41, 42, 43])
        p1 = api.PySequence_GetItem(w1, 1)
        p2 = api.PySequence_GetItem(w1, 1)
        assert p1 == p2
        assert p1.c_ob_refcnt > 1
        p1 = api.PySequence_GetItem(w1, -1)
        p2 = api.PySequence_GetItem(w1, 2)
        assert p1 == p2


class TestCPyListStrategy(BaseApiTest):
    def test_getitem_setitem(self, space, api):
        w_l = space.wrap([1, 2, 3, 4])
        api.PyList_GetItem(w_l, 0)   # converts to cpy strategy
        assert space.int_w(space.len(w_l)) == 4
        assert space.int_w(space.getitem(w_l, space.wrap(1))) == 2
        assert space.int_w(space.getitem(w_l, space.wrap(0))) == 1
        e = pytest.raises(OperationError, space.getitem, w_l, space.wrap(15))
        assert "list index out of range" in e.value.errorstr(space)
        assert space.int_w(space.getitem(w_l, space.wrap(-1))) == 4
        space.setitem(w_l, space.wrap(1), space.wrap(13))
        assert space.int_w(space.getitem(w_l, space.wrap(1))) == 13

    def test_manipulations(self, space, api):
        w = space.wrap
        w_l = w([1, 2, 3, 4])

        api.PyList_GetItem(w_l, 0)   # converts to cpy strategy
        space.call_method(w_l, 'insert', w(0), w(0))
        assert space.int_w(space.len(w_l)) == 5
        assert space.int_w(space.getitem(w_l, w(3))) == 3

        api.PyList_GetItem(w_l, 0)   # converts to cpy strategy
        space.call_method(w_l, 'sort')
        assert space.int_w(space.len(w_l)) == 5
        assert space.int_w(space.getitem(w_l, w(0))) == 0

        api.PyList_GetItem(w_l, 0)   # converts to cpy strategy
        w_t = space.wrap(space.fixedview(w_l))
        assert space.int_w(space.len(w_t)) == 5
        assert space.int_w(space.getitem(w_t, w(0))) == 0
        w_l2 = space.wrap(space.listview(w_t))
        assert space.int_w(space.len(w_l2)) == 5
        assert space.int_w(space.getitem(w_l2, w(0))) == 0

        api.PyList_GetItem(w_l, 0)   # converts to cpy strategy
        w_sum = space.add(w_l, w_l)
        assert space.int_w(space.len(w_sum)) == 10

        api.PyList_GetItem(w_l, 0)   # converts to cpy strategy
        w_prod = space.mul(w_l, space.wrap(2))
        assert space.int_w(space.len(w_prod)) == 10

        api.PyList_GetItem(w_l, 0)   # converts to cpy strategy
        w_l.inplace_mul(2)
        assert space.int_w(space.len(w_l)) == 10

    def test_getstorage_copy(self, space, api):
        w = space.wrap
        w_l = w([1, 2, 3, 4])
        api.PyList_GetItem(w_l, 0)   # converts to cpy strategy

        w_l1 = w([])
        space.setitem(w_l1, space.newslice(w(0), w(0), w(1)), w_l)
        assert map(space.unwrap, space.unpackiterable(w_l1)) == [1, 2, 3, 4]

class AppTestSequenceObject(AppTestCpythonExtensionBase):
    def test_sequence_macro_cast(self):
        module = self.import_extension('foo', [
            ("test_macro_cast", "METH_NOARGS",
             """
             PyObject *o = PyList_New(0);
             PyListObject* l;
             PyList_Append(o, o);
             l = (PyListObject*)o;

             PySequence_Fast_GET_ITEM(o, 0);
             PySequence_Fast_GET_ITEM(l, 0);

             PySequence_Fast_GET_SIZE(o);
             PySequence_Fast_GET_SIZE(l);

             PySequence_ITEM(o, 0);
             PySequence_ITEM(l, 0);

             return o;
             """
            )
        ])

    def test_getitem_c_tuple_releases_items(self):
        # Reading an item of a tuple that only C code has seen must not hand
        # the tuple to the interpreter: its items would then stay alive
        # until the next collection, not until the tuple is decref'ed.
        # Cython reads the arguments of a tp_new call this way.
        module = self.import_extension('foo', [
            ("getitem", "METH_O",
             """
             PyObject *tup, *item;
             Py_ssize_t before = Py_REFCNT(args), after;
             tup = PyTuple_New(1);
             if (tup == NULL)
                 return NULL;
             Py_INCREF(args);
             PyTuple_SET_ITEM(tup, 0, args);
             item = PySequence_GetItem(tup, 0);
             if (item != args) {
                 Py_XDECREF(item);
                 Py_DECREF(tup);
                 PyErr_SetString(PyExc_AssertionError, "wrong item");
                 return NULL;
             }
             Py_DECREF(item);
             item = PySequence_GetItem(tup, -1);
             Py_XDECREF(item);
             item = PySequence_ITEM(tup, 0);
             Py_XDECREF(item);
             Py_DECREF(tup);
             after = Py_REFCNT(args);
             return PyLong_FromSsize_t(after - before);
             """),
            ("getitem_out_of_range", "METH_O",
             """
             PyObject *tup = PyTuple_New(1);
             PyObject *item;
             if (tup == NULL)
                 return NULL;
             Py_INCREF(args);
             PyTuple_SET_ITEM(tup, 0, args);
             item = PySequence_GetItem(tup, 1);
             Py_DECREF(tup);
             return item;
             """),
        ])
        assert module.getitem(object()) == 0
        raises(IndexError, module.getitem_out_of_range, object())

    def test_fast(self):
        module = self.import_extension('foo', [
            ("test_fast_sequence", "METH_VARARGS",
             """
                int size, i;
                PyTypeObject * common_type;
                PyObject *foo, **objects;
                PyObject * seq = PyTuple_GetItem(args, 0);
                if (seq == NULL)
                    Py_RETURN_NONE;
                foo = PySequence_Fast(seq, "some string");
                objects = PySequence_Fast_ITEMS(foo);
                if (objects == NULL)
                    return NULL;
                size = PySequence_Fast_GET_SIZE(foo);
                for (i = 0; i < size; ++i) {
                    if (objects[i] != PySequence_Fast_GET_ITEM(foo, i))
                        return PyBool_FromLong(0);
                }
                common_type = size > 0 ? Py_TYPE(objects[0]) : NULL;
                for (i = 1; i < size; ++i) {
                    if (Py_TYPE(objects[i]) != common_type) {
                        common_type = NULL;
                        break;
                    }
                }
                Py_DECREF(foo);
                if (common_type == NULL)
                    return PyBool_FromLong(0);
                Py_DECREF(common_type);
                return PyBool_FromLong(1);
             """)])
        s = [1, 2, 3, 4]
        assert module.test_fast_sequence(s[0:-1])
        assert module.test_fast_sequence(s[::-1])
        s = (1, 2, 3, 4)
        assert module.test_fast_sequence(s[0:-1])
        assert module.test_fast_sequence(s[::-1])
        s = (1, 2)    # specialized tuple
        assert module.test_fast_sequence(s[0:-1])
        assert module.test_fast_sequence(s[::-1])
        s = "1234"
        assert module.test_fast_sequence(s[0:-1])
        assert module.test_fast_sequence(s[::-1])

    def test_fast_keyerror(self):
        module = self.import_extension('foo', [
            ("test_fast_sequence", "METH_VARARGS",
             """
                PyObject *foo;
                PyObject * seq = PyTuple_GetItem(args, 0);
                if (seq == NULL)
                    Py_RETURN_NONE;
                foo = PySequence_Fast(seq, "Could not convert object to sequence");
                if (foo != NULL)
                {
                    return foo;
                }
                if (PyErr_ExceptionMatches(PyExc_KeyError)) {
                    PyErr_Clear();
                    return PyBool_FromLong(1);
                }
                return NULL;
             """)])
        class Map(object):
            def __len__(self):
                return 1

            def __getitem__(self, index):
                raise KeyError()

        assert module.test_fast_sequence(Map()) is True

    def test_getitem_c(self):
        module = self.import_extension('foo', [
            ("dict_assignment", "METH_VARARGS",
             """
                PyObject *cls = PyTuple_GetItem(args, 0);
                PyObject *func = PyTuple_GetItem(args, 1);
                if (cls == NULL)
                    return NULL;
                if (func == NULL)
                    return NULL;
                /* Assign the func to the cls.__dict__ */
                if (PyObject_SetAttrString(cls, "__getitem__", func) != 0){
                    return NULL;
                }
                Py_RETURN_NONE;
            """),
            ("test_get_item", "METH_VARARGS",
             """
                PyObject *obj, *result=NULL;
                int i;
                if (PyArg_ParseTuple(args, "Oi:test_get_item", &obj, &i)) {
                    result = PySequence_GetItem(obj, i);
                };
                return result;
             """),
            ])
        class A(object):
            pass

        def getitem(*args):
            return 42

        module.dict_assignment(A, getitem)
        a = A()
        assert a[12] == 42
        assert module.test_get_item(a, 0) == 42
        assert module.test_get_item(b'a', 0) == ord('a')
        e = raises(IndexError, module.test_get_item, b'a', -2)
        assert "bytes index out of range" in str(e.value)
        raises(IndexError, module.test_get_item, b'a', 1)

    def test_c_tuple_releases_items(self):
        # A tuple that only C code has seen must not be handed to the
        # interpreter: its items would then stay alive until the next
        # collection, not until the tuple is decref'ed.
        module = self.import_extension('foo', [
            ("sizes", "METH_O",
             """
             Py_ssize_t before = Py_REFCNT(args);
             int ok = 1;
             PyObject *tup = c_tuple(args);
             if (tup == NULL)
                 return NULL;
             ok = ok && PySequence_Size(tup) == 1;
             ok = ok && PySequence_Length(tup) == 1;
             return c_tuple_done(tup, args, before, ok);
             """),
            ("copies", "METH_O",
             """
             Py_ssize_t before = Py_REFCNT(args);
             int ok = 1;
             PyObject *res;
             PyObject *tup = c_tuple(args);
             if (tup == NULL)
                 return NULL;
             res = PySequence_Fast(tup, "not a sequence");
             ok = ok && res == tup;
             Py_XDECREF(res);
             res = PySequence_Tuple(tup);
             ok = ok && res == tup;
             Py_XDECREF(res);
             res = PySequence_List(tup);
             ok = ok && res != NULL && PyList_GET_SIZE(res) == 1;
             Py_XDECREF(res);
             return c_tuple_done(tup, args, before, ok);
             """),
            ("slices", "METH_O",
             """
             Py_ssize_t before = Py_REFCNT(args);
             int ok = 1;
             PyObject *res;
             PyObject *tup = c_tuple(args);
             if (tup == NULL)
                 return NULL;
             res = PySequence_GetSlice(tup, 0, 1);
             ok = ok && res != NULL && PyTuple_GET_SIZE(res) == 1
                     && PyTuple_GET_ITEM(res, 0) == args;
             Py_XDECREF(res);
             res = PySequence_GetSlice(tup, -1, 5);
             ok = ok && res != NULL && PyTuple_GET_SIZE(res) == 1;
             Py_XDECREF(res);
             res = PySequence_GetSlice(tup, 1, 0);
             ok = ok && res != NULL && PyTuple_GET_SIZE(res) == 0;
             Py_XDECREF(res);
             return c_tuple_done(tup, args, before, ok);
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
        assert module.sizes(object()) == 0
        assert module.copies(object()) == 0
        assert module.slices(object()) == 0

    def test_sequence_api(self):
        module = self.import_extension('foo', [
            ("fast", "METH_O",
             """
             return PySequence_Fast(args, "message");
             """),
            ("tuple_", "METH_O",
             """
             return PySequence_Tuple(args);
             """),
            ("size", "METH_O",
             """
             Py_ssize_t res = PySequence_Size(args);
             if (res < 0)
                 return NULL;
             return PyLong_FromSsize_t(res);
             """),
            ("length", "METH_O",
             """
             Py_ssize_t res = PySequence_Length(args);
             if (res < 0)
                 return NULL;
             return PyLong_FromSsize_t(res);
             """),
            ("getslice", "METH_VARARGS",
             """
             PyObject *seq;
             Py_ssize_t i1, i2;
             if (!PyArg_ParseTuple(args, "Onn", &seq, &i1, &i2))
                 return NULL;
             return PySequence_GetSlice(seq, i1, i2);
             """),
            ("getslice_cpy_strategy", "METH_VARARGS",
             """
             PyObject *seq;
             Py_ssize_t i1, i2;
             if (!PyArg_ParseTuple(args, "Onn", &seq, &i1, &i2))
                 return NULL;
             if (PyList_GetItem(seq, 0) == NULL)  /* converts the list */
                 return NULL;
             return PySequence_GetSlice(seq, i1, i2);
             """),
            ("null_args", "METH_NOARGS",
             """
             if (PySequence_Size(NULL) != -1 ||
                     !PyErr_ExceptionMatches(PyExc_SystemError))
                 return NULL;
             PyErr_Clear();
             if (PySequence_Tuple(NULL) != NULL ||
                     !PyErr_ExceptionMatches(PyExc_SystemError))
                 return NULL;
             PyErr_Clear();
             if (PySequence_Fast(NULL, "message") != NULL ||
                     !PyErr_ExceptionMatches(PyExc_SystemError))
                 return NULL;
             PyErr_Clear();
             return PySequence_GetSlice(NULL, 0, 1);
             """),
        ])
        tup = (1, 2, 3, 4)
        lst = [1, 2, 3, 4]
        assert module.fast(tup) is tup
        assert module.fast(lst) is lst
        seq = module.fast(set(lst))
        assert type(seq) is tuple
        assert sorted(seq) == lst
        e = raises(TypeError, module.fast, 3)
        assert str(e.value) == "message"

        assert module.tuple_(tup) is tup
        seq = module.tuple_(set(lst))
        assert type(seq) is tuple
        assert sorted(seq) == lst
        raises(TypeError, module.tuple_, 3)

        for size in module.size, module.length:
            assert size(lst) == 4
            assert size(tup) == 4
            assert size("abc") == 3
            raises(TypeError, size, {})
            raises(TypeError, size, 3)

        for getslice in module.getslice, module.getslice_cpy_strategy:
            assert getslice([1, 2, 3, 4, 5], 2, 4) == [3, 4]
            assert getslice([1, 2, 3, 4, 5], 1, -1) == [2, 3, 4]
        assert module.getslice((1, 2, 3, 4, 5), 2, 4) == (3, 4)
        assert module.getslice((1, 2, 3, 4, 5), 1, -1) == (2, 3, 4)
        assert module.getslice((1, 2, 3, 4, 5), -2, 100) == (4, 5)
        assert module.getslice("abcde", 1, -1) == "bcd"
        raises(TypeError, module.getslice, 3, 0, 1)
        raises(SystemError, module.null_args)
