import pytest

from pypy.module.cpyext.test.test_api import BaseApiTest, raises_w
from pypy.module.cpyext.test.test_cpyext import AppTestCpythonExtensionBase
from rpython.rtyper.lltypesystem import rffi
from pypy.module.cpyext.pyobject import get_w_obj_and_decref
from pypy.module.cpyext.api import (
    Py_LT, Py_LE, Py_NE, Py_EQ, Py_GE, Py_GT, INTP_real)
from pypy.module.cpyext.object import (
    PyObject_GetAttrString,
    PyObject_GetAttr, PyObject_GetItem, PyObject_SetAttrString,
    PyObject_SetAttr,
    PyObject_IsInstance, PyObject_IsSubclass, PyObject_AsFileDescriptor,
    PyObject_Hash)

class TestObject(BaseApiTest):
    def test_HasAttr(self, space, api):
        hasattr_ = lambda w_obj, name: api.PyObject_HasAttr(w_obj,
                                                            space.wrap(name))
        assert hasattr_(space.wrap(''), '__len__')
        assert hasattr_(space.w_int, '__eq__')
        assert not hasattr_(space.w_int, 'nonexistingattr')

        buf = rffi.str2charp('__len__')
        assert api.PyObject_HasAttrString(space.w_bytes, buf)
        assert not api.PyObject_HasAttrString(space.w_int, buf)
        rffi.free_charp(buf)

    def test_SetAttr(self, space, api):
        w_obj = space.appexec([], """():
            class C:
                pass
            return C()""")

        api.PyObject_SetAttr(w_obj, space.wrap('test'), space.wrap(5))
        assert not api.PyErr_Occurred()
        assert space.unwrap(space.getattr(w_obj, space.wrap('test'))) == 5
        assert api.PyObject_HasAttr(w_obj, space.wrap('test'))
        api.PyObject_SetAttr(w_obj, space.wrap('test'), space.wrap(10))
        assert space.unwrap(space.getattr(w_obj, space.wrap('test'))) == 10

        buf = rffi.str2charp('test')
        api.PyObject_SetAttrString(w_obj, buf, space.wrap(20))
        rffi.free_charp(buf)
        assert space.unwrap(space.getattr(w_obj, space.wrap('test'))) == 20

    def test_getattr(self, space):
        charp1 = rffi.str2charp("__len__")
        charp2 = rffi.str2charp("not_real")
        assert get_w_obj_and_decref(space,
            PyObject_GetAttrString(space, space.wrap(""), charp1))

        with raises_w(space, AttributeError):
            PyObject_GetAttrString(space, space.wrap(""), charp2)
        with raises_w(space, AttributeError):
            PyObject_SetAttrString(space, space.wrap(""), charp1, None)
        rffi.free_charp(charp1)
        rffi.free_charp(charp2)

        charp3 = rffi.str2charp("\xff")
        with raises_w(space, UnicodeDecodeError):
            PyObject_GetAttrString(space, space.wrap(""), charp3)
        rffi.free_charp(charp3)

        assert get_w_obj_and_decref(space,
            PyObject_GetAttr(space, space.wrap(""), space.wrap("__len__")))
        with raises_w(space, AttributeError):
            PyObject_SetAttr(space, space.wrap(""), space.wrap("__len__"), None)

    def test_getitem(self, space, api):
        w_t = space.wrap((1, 2, 3, 4, 5))
        assert space.unwrap(get_w_obj_and_decref(space,
            api.PyObject_GetItem(w_t, space.wrap(3)))) == 4

        w_d = space.newdict()
        space.setitem(w_d, space.wrap("a key!"), space.wrap(72))
        assert space.unwrap(get_w_obj_and_decref(space,
            api.PyObject_GetItem(w_d, space.wrap("a key!")))) == 72

        assert api.PyObject_SetItem(w_d, space.wrap("key"), space.w_None) == 0
        assert space.getitem(w_d, space.wrap("key")) is space.w_None

        assert api.PyObject_DelItem(w_d, space.wrap("key")) == 0
        with raises_w(space, KeyError):
            PyObject_GetItem(space, w_d, space.wrap("key"))

        with raises_w(space, SystemError):
            PyObject_GetItem(space, None, space.wrap("key"))
        with raises_w(space, SystemError):
            PyObject_GetItem(space, w_d, None)
        with raises_w(space, SystemError):
            api.PyObject_SetItem(None, space.wrap("key"), space.wrap(1))
        with raises_w(space, SystemError):
            api.PyObject_DelItem(None, space.wrap("key"))

    def test_callable_check(self, space, api):
        assert api.PyCallable_Check(space.w_int) == 1
        assert api.PyCallable_Check(space.wrap(1)) == 0
        assert api.PyCallable_Check(None) == 0

    def test_str(self, space, api):
        w_list = space.newlist([space.w_None, space.wrap(42)])
        assert space.text_w(api.PyObject_Str(None)) == "<NULL>"
        assert space.text_w(api.PyObject_Str(w_list)) == "[None, 42]"
        assert space.text_w(api.PyObject_Str(space.wrap("a"))) == "a"

    def test_repr(self, space, api):
        w_list = space.newlist([space.w_None, space.wrap(42)])
        assert space.text_w(api.PyObject_Repr(None)) == "<NULL>"
        assert space.text_w(api.PyObject_Repr(w_list)) == "[None, 42]"
        assert space.text_w(api.PyObject_Repr(space.wrap("a"))) == "'a'"

    def test_RichCompare(self, space, api):
        def compare(w_o1, w_o2, opid):
            res = api.PyObject_RichCompareBool(w_o1, w_o2, opid)
            w_res = api.PyObject_RichCompare(w_o1, w_o2, opid)
            assert space.is_true(w_res) == res
            return res

        def test_compare(o1, o2):
            w_o1 = space.wrap(o1)
            w_o2 = space.wrap(o2)

            for opid, expected in [
                    (Py_LT, o1 < o2), (Py_LE, o1 <= o2),
                    (Py_NE, o1 != o2), (Py_EQ, o1 == o2),
                    (Py_GT, o1 > o2), (Py_GE, o1 >= o2)]:
                assert compare(w_o1, w_o2, opid) == expected

        test_compare(1, 2)
        test_compare(2, 2)
        test_compare('2', '1')

        w_i = space.wrap(1)
        with raises_w(space, SystemError):
            api.PyObject_RichCompareBool(w_i, w_i, 123456)

    def test_RichCompareNanlike(self, space,api):
        w_obj = space.appexec([], """():
            class Nanlike(object):
                def __eq__(self, other):
                    raise RuntimeError('unreachable')
            return Nanlike()""")
        res = api.PyObject_RichCompareBool(w_obj, w_obj, Py_EQ)
        assert res == 1
        res = api.PyObject_RichCompareBool(w_obj, w_obj, Py_NE)
        assert res == 0

    def test_IsInstance(self, space, api):
        assert api.PyObject_IsInstance(space.wrap(1), space.w_int) == 1
        assert api.PyObject_IsInstance(space.wrap(1), space.w_float) == 0
        assert api.PyObject_IsInstance(space.w_True, space.w_int) == 1
        assert api.PyObject_IsInstance(
            space.wrap(1), space.newtuple([space.w_int, space.w_float])) == 1
        assert api.PyObject_IsInstance(space.w_type, space.w_type) == 1
        with raises_w(space, TypeError):
            PyObject_IsInstance(space, space.wrap(1), space.w_None)

    def test_IsSubclass(self, space, api):
        assert api.PyObject_IsSubclass(space.w_type, space.w_type) == 1
        assert api.PyObject_IsSubclass(space.w_type, space.w_object) == 1
        assert api.PyObject_IsSubclass(space.w_object, space.w_type) == 0
        assert api.PyObject_IsSubclass(
            space.w_type, space.newtuple([space.w_int, space.w_type])) == 1
        with raises_w(space, TypeError):
            PyObject_IsSubclass(space, space.wrap(1), space.w_type)

    def test_fileno(self, space, api):
        assert api.PyObject_AsFileDescriptor(space.wrap(1)) == 1
        with raises_w(space, ValueError):
            PyObject_AsFileDescriptor(space, space.wrap(-20))

        w_File = space.appexec([], """():
            class File:
                def fileno(self):
                    return 42
            return File""")
        w_f = space.call_function(w_File)
        assert api.PyObject_AsFileDescriptor(w_f) == 42

    def test_hash(self, space, api):
        assert api.PyObject_Hash(space.wrap(72)) == 72
        assert api.PyObject_Hash(space.wrap(-1)) == -2
        with raises_w(space, TypeError):
            PyObject_Hash(space, space.wrap([]))

    def test_hash_double(self, space, api):
        from pypy.interpreter.typedef import default_identity_hash
        assert api._Py_HashDouble(space.newfloat(72.0), 72.0) == 72
        # for non-nans the object is ignored anyway
        assert api._Py_HashDouble(space.newfloat(72.0), 123.0) == 123

        w_F = space.appexec([], """():
        class F(float):
            def __hash__(self):
                return 42
        return F
        """)
        w_f = space.call_function(w_F, space.newfloat(72.0))
        assert api._Py_HashDouble(w_f, 72.0) == 72
        w_f = space.call_function(w_F, space.newfloat(float('nan')))
        assert api._Py_HashDouble(w_f, float('nan')) == space.int_w(default_identity_hash(space, w_f))

    def test_type(self, space, api):
        assert api.PyObject_Type(space.wrap(72)) is space.w_int

    def test_dir(self, space, api):
        w_dir = api.PyObject_Dir(space.sys)
        assert space.isinstance_w(w_dir, space.w_list)
        assert space.contains_w(w_dir, space.wrap('modules'))

    def test_format(self, space, api):
        w_int = space.wrap(42)
        fmt = space.text_w(api.PyObject_Format(w_int, space.wrap('#b')))
        assert fmt == '0b101010'

    def test_format_empty_spec_calls_dunder_format(self, space, api):
        # An empty format spec must still dispatch to __format__ for types
        # that override it (only exact str/int may skip it, as in CPython).
        w_obj = space.appexec([], """():
            class Listish(list):
                def __format__(self, spec):
                    self.append('format called')
                    return repr(self)
            l = Listish()
            l.append(123)
            return l
        """)
        api.PyObject_Format(w_obj, space.wrap(''))
        assert space.len_w(w_obj) == 2
        assert space.text_w(space.getitem(w_obj, space.wrap(1))) == 'format called'

class AppTestObject(AppTestCpythonExtensionBase):
    def setup_class(cls):
        from rpython.rlib import rgc
        from pypy.interpreter import gateway

        AppTestCpythonExtensionBase.setup_class.im_func(cls)
        tmpname = str(pytest.ensuretemp('out', dir=0))
        cls.w_tmpname = cls.space.wrap(tmpname)

        if not cls.runappdirect:
            cls.total_mem = 0
            def add_memory_pressure(estimate, object=None):
                assert estimate >= 0
                cls.total_mem += estimate
            cls.orig_add_memory_pressure = [rgc.add_memory_pressure]
            rgc.add_memory_pressure = add_memory_pressure

            def _reset_memory_pressure(space):
                cls.total_mem = 0
            cls.w_reset_memory_pressure = cls.space.wrap(
                gateway.interp2app(_reset_memory_pressure))

            def _cur_memory_pressure(space):
                return space.newint(cls.total_mem)
            cls.w_cur_memory_pressure = cls.space.wrap(
                gateway.interp2app(_cur_memory_pressure))
        else:
            def _skip_test(*ignored):
                skip("not for -A testing")
            cls.w_reset_memory_pressure = _skip_test

    def teardown_class(cls):
        from rpython.rlib import rgc
        if hasattr(cls, 'orig_add_memory_pressure'):
            [rgc.add_memory_pressure] = cls.orig_add_memory_pressure

    def test_object_malloc(self):
        module = self.import_extension('foo', [
            ("malloctest", "METH_NOARGS",
             """
                 PyObject *obj = PyObject_MALLOC(sizeof(PyFloatObject));
                 obj = PyObject_Init(obj, &PyFloat_Type);
                 if (obj != NULL)
                     ((PyFloatObject *)obj)->ob_fval = -12.34;
                 return obj;
             """)])
        x = module.malloctest()
        assert type(x) is float
        assert x == -12.34

    def test_object_malloc_heaptype_fields(self):
        # nanobind allocates instances of its heap types with
        # PyObject_Malloc + PyObject_Init, then writes fields right after
        # the header and reads them back on the next call into C
        module = self.import_extension('foo', [
            ("make", "METH_O",
             """
                 PyTypeObject *tp = (PyTypeObject *)args;
                 Inst *obj = PyObject_Malloc(sizeof(Inst));
                 if (obj == NULL)
                     return PyErr_NoMemory();
                 PyObject_Init((PyObject *)obj, tp);
                 obj->offset = 0;
                 obj->state = 0;
                 obj->offset = -1234;
                 obj->state = 0x12345678;
                 return (PyObject *)obj;
             """),
            ("read", "METH_O",
             """
                 Inst *obj = (Inst *)args;
                 return Py_BuildValue("(il)", obj->offset, (long)obj->state);
             """),
            ("make_type", "METH_NOARGS",
             """
                 PyType_Slot slots[] = {{0, NULL}};
                 PyType_Spec spec = {"foo.Inst", sizeof(Inst), 0,
                                     Py_TPFLAGS_DEFAULT, slots};
                 return PyType_FromSpec(&spec);
             """),
            ], prologue='''
            typedef struct {
                PyObject_HEAD
                int offset;
                unsigned int state;
            } Inst;
            ''')
        T = module.make_type()
        objs = [module.make(T) for i in range(20)]
        for o in objs:
            assert type(o) is T
            assert module.read(o) == (-1234, 0x12345678)
        o = objs[0]
        o2 = o
        del objs
        self.debug_collect()
        assert module.read(o2) == (-1234, 0x12345678)

    def test_object_calloc(self):
        module = self.import_extension('foo', [
            ("calloctest", "METH_NOARGS",
             """
                 PyObject *obj = PyObject_Calloc(1, sizeof(PyFloatObject));
                 if (obj == NULL)
                    return NULL;
                 obj = PyObject_Init(obj, &PyFloat_Type);
                 return obj;
             """)])
        x = module.calloctest()
        assert type(x) is float
        assert x == 0.0

    def test_object_realloc(self):
        if not self.runappdirect:
            skip('no untranslated support for realloc')
        module = self.import_extension('foo', [
            ("realloctest", "METH_NOARGS",
             """
                 PyObject * ret;
                 char *copy, *orig = PyObject_MALLOC(12);
                 memcpy(orig, "hello world", 12);
                 copy = PyObject_REALLOC(orig, 15);
                 /* realloc() takes care of freeing orig, if changed */
                 if (copy == NULL)
                     Py_RETURN_NONE;
                 ret = PyBytes_FromStringAndSize(copy, 12);
                 PyObject_Free(copy);
                 return ret;
             """)])
        x = module.realloctest()
        assert x == b'hello world\x00'

    def test_TypeCheck(self):
        module = self.import_extension('foo', [
            ("typecheck", "METH_VARARGS",
             """
                 PyObject *obj = PyTuple_GET_ITEM(args, 0);
                 PyTypeObject *type = (PyTypeObject *)PyTuple_GET_ITEM(args, 1);
                 return PyBool_FromLong(PyObject_TypeCheck(obj, type));
             """)])
        assert module.typecheck(1, int)
        assert module.typecheck('foo', str)
        assert module.typecheck('foo', object)
        assert module.typecheck(True, bool)
        assert module.typecheck(1.2, float)
        assert module.typecheck(int, type)

    def test_print(self):
        module = self.import_extension('foo', [
            ("dump", "METH_VARARGS",
             """
                 PyObject *fname = PyTuple_GetItem(args, 0);
                 PyObject *obj = PyTuple_GetItem(args, 1);

                 FILE *fp = fopen(_PyUnicode_AsString(fname), "wb");
                 int ret;
                 if (fp == NULL)
                     Py_RETURN_NONE;
                 ret = PyObject_Print(obj, fp, Py_PRINT_RAW);
                 if (ret < 0) {
                     fclose(fp);
                     return NULL;
                 }
                 ret = PyObject_Print(NULL, fp, Py_PRINT_RAW);
                 if (ret < 0) {
                     fclose(fp);
                     return NULL;
                 }
                 fclose(fp);
                 Py_RETURN_TRUE;
             """),
             ("print_empty", "METH_O",
              """
                 FILE *fp = fopen(_PyUnicode_AsString(args), "wb");
                 if (fp == NULL)
                     Py_RETURN_NONE;
                 PyObject *obj = PyUnicode_FromStringAndSize(NULL, 0);
                 int ret = PyObject_Print(obj, fp, 0);
                 fclose(fp);
                 if (ret < 0) {
                     return NULL;
                 }
                 Py_RETURN_TRUE;
              """)])
        assert module.dump(self.tmpname, None)
        result = ''
        with open(self.tmpname) as fid:
            result = fid.read()
        assert result == 'None<nil>'
        assert module.print_empty(self.tmpname)
        with open(self.tmpname) as fid:
            result = fid.read()
        # print("result=", result, len(result))
        assert result == "''"

    def test_isinstance(self):
        module = self.import_extension('foo', [
            ("ismapping", "METH_O",
             """
                 PyObject* collections_mod =
                     PyImport_ImportModule("collections.abc");
                 if (collections_mod == NULL) {
                    return NULL;
                 }
                 PyObject* mapping_t = PyObject_GetAttrString(
                     collections_mod, "Mapping");
                 Py_DECREF(collections_mod);
                 if (mapping_t == NULL) {
                    return NULL;
                 }
                 if (PyObject_IsInstance(args, mapping_t)) {
                     Py_DECREF(mapping_t);
                     Py_RETURN_TRUE;
                 } else {
                     Py_DECREF(mapping_t);
                     Py_RETURN_FALSE;
                 }
             """),
            ("is_function", "METH_O",
             """
                if (PyObject_IsInstance(args, (PyObject *)&PyFunction_Type)) {
                     Py_RETURN_TRUE;
                } else {
                     Py_RETURN_FALSE;
                }
             """),])
        import collections.abc
        assert isinstance(dict(), collections.abc.Mapping)
        assert module.ismapping(dict())
        def f():
            pass
        assert not module.is_function(1)
        assert module.is_function(f)

    def test_format_returns_unicode(self):
        module = self.import_extension('foo', [
            ("empty_format", "METH_O",
            """
                PyObject* empty_unicode = PyUnicode_FromStringAndSize("", 0);
                PyObject* obj = PyObject_Format(args, empty_unicode);
                return obj;
            """)])
        a = module.empty_format('hello')
        assert isinstance(a, str)
        a = module.empty_format(type('hello'))
        assert isinstance(a, str)

    def test_Bytes(self):
        class sub1(bytes):
            pass
        class sub2(bytes):
            def __bytes__(self):
                return self
        module = self.import_extension('test_Bytes', [
            ('asbytes', 'METH_O',
             """
                return PyObject_Bytes(args);
             """)])
        assert type(module.asbytes(sub1(b''))) is bytes
        assert type(module.asbytes(sub2(b''))) is sub2
        assert module.asbytes(list(b"a")) == b"a"

    def test_LengthHint(self):
        import operator
        class WithLen:
            def __len__(self):
                return 1
            def __length_hint__(self):
                return 42
        class NoLen:
            def __length_hint__(self):
                return 2
        module = self.import_extension('test_LengthHint', [
            ('length_hint', 'METH_VARARGS',
             """
                 PyObject *obj = PyTuple_GET_ITEM(args, 0);
                 Py_ssize_t i = PyLong_AsSsize_t(PyTuple_GET_ITEM(args, 1));
                 return PyLong_FromSsize_t(PyObject_LengthHint(obj, i));
             """)])
        assert module.length_hint(WithLen(), 5) == operator.length_hint(WithLen(), 5) == 1
        assert module.length_hint(NoLen(), 5) == operator.length_hint(NoLen(), 5) == 2
        assert module.length_hint(object(), 5) == operator.length_hint(object(), 5) == 5

    def test_add_memory_pressure(self):
        self.reset_memory_pressure()    # for the potential skip
        module = self.import_extension('foo', [
            ("foo", "METH_O",
            """
                PyTraceMalloc_Track(0, 0, PyLong_AsLong(args) - sizeof(long));
                Py_INCREF(Py_None);
                return Py_None;
            """)])
        self.reset_memory_pressure()
        module.foo(42)
        assert self.cur_memory_pressure() == 0
        module.foo(65000 - 42)
        assert self.cur_memory_pressure() == 0
        module.foo(536)
        assert self.cur_memory_pressure() == 65536
        module.foo(40000)
        assert self.cur_memory_pressure() == 65536
        module.foo(40000)
        assert self.cur_memory_pressure() == 65536 + 80000
        module.foo(35000)
        assert self.cur_memory_pressure() == 65536 + 80000
        module.foo(35000)
        assert self.cur_memory_pressure() == 65536 + 80000 + 70000

    def test_tp_finalize_runs_once(self):
        # Cython's shape for __del__ on a cdef class: tp_dealloc calls
        # PyObject_CallFinalizerFromDealloc, while on PyPy the same
        # tp_finalize is also reachable as the type's __del__, which PyPy's
        # own finalizer calls when the object dies
        module = self.import_extension('foo_finalize', [
            ("cycle_foreign", "METH_NOARGS",
             """
                /* an instance PyPy never sees: allocated and freed in C */
                PyTypeObject *tp = (PyTypeObject *)the_type;
                PyObject *o = tp->tp_alloc(tp, 0);
                if (o == NULL) return NULL;
                Py_DECREF(o);
                Py_RETURN_NONE;
             """),
            ("counters", "METH_NOARGS",
             """
                return Py_BuildValue("iiiii", finalize_count, dealloc_count,
                                     flag_before, flag_after,
                                     inherited_count);
             """),
            ("cycle_inherited", "METH_NOARGS",
             """
                /* the type sets tp_finalize but no tp_dealloc, so only
                   subtype_dealloc can finalize its instances */
                PyTypeObject *tp = (PyTypeObject *)the_inherited_type;
                PyObject *o = tp->tp_alloc(tp, 0);
                if (o == NULL) return NULL;
                Py_DECREF(o);
                Py_RETURN_NONE;
             """),
            ], prologue="""
            static int finalize_count = 0;
            static int dealloc_count = 0;
            static int flag_before = -1;
            static int flag_after = -1;
            static int inherited_count = 0;
            static PyObject *the_type = NULL;
            static PyObject *the_inherited_type = NULL;

            static void my_finalize(PyObject *o)
            {
                finalize_count++;
            }

            static int my_traverse(PyObject *o, visitproc visit, void *arg)
            {
                return 0;
            }

            static void my_dealloc(PyObject *o)
            {
                PyTypeObject *tp = Py_TYPE(o);
                PyObject_GC_UnTrack(o);
                dealloc_count++;
                flag_before = PyObject_GC_IsFinalized(o);
                PyObject_CallFinalizerFromDealloc(o);
                flag_after = PyObject_GC_IsFinalized(o);
                tp->tp_free(o);
                Py_DECREF(tp);
            }

            static void inherited_finalize(PyObject *o)
            {
                inherited_count++;
            }

            static PyType_Slot fin_slots[] = {
                {Py_tp_finalize, my_finalize},
                {Py_tp_dealloc, my_dealloc},
                {Py_tp_traverse, my_traverse},
                {0, 0}};
            static PyType_Spec fin_spec = {
                "foo_finalize.Fin", sizeof(PyObject), 0,
                Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HAVE_GC, fin_slots};

            static PyType_Slot inherited_slots[] = {
                {Py_tp_finalize, inherited_finalize},
                {Py_tp_traverse, my_traverse},
                {0, 0}};
            static PyType_Spec inherited_spec = {
                "foo_finalize.Inherited", sizeof(PyObject), 0,
                Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HAVE_GC, inherited_slots};
            """, more_init="""
            the_type = PyType_FromSpec(&fin_spec);
            if (the_type == NULL) INITERROR;
            Py_INCREF(the_type);
            PyModule_AddObject(mod, "Fin", the_type);
            the_inherited_type = PyType_FromSpec(&inherited_spec);
            if (the_inherited_type == NULL) INITERROR;
            Py_INCREF(the_inherited_type);
            PyModule_AddObject(mod, "Inherited", the_inherited_type);
        """)
        Fin = module.Fin
        obj = Fin()
        del obj
        for i in range(10):
            if module.counters()[1]:
                break
            self.debug_collect()
        finalized, deallocated, before, after = module.counters()[:4]
        # the finalizer must not run both from PyPy's finalizer and again
        # from tp_dealloc
        assert deallocated == 1
        assert finalized == 1
        assert after == 1

        # an object PyPy never saw has no __del__ path at all, so tp_dealloc
        # is the only chance to finalize it
        module.cycle_foreign()
        finalized, deallocated, before, after = module.counters()[:4]
        assert deallocated == 2
        assert finalized == 2
        assert before == 0
        assert after == 1

        # a type with tp_finalize but no tp_dealloc of its own is finalized
        # by subtype_dealloc, as in CPython
        module.cycle_inherited()
        assert module.counters()[4] == 1
        obj = module.Inherited()
        del obj
        for i in range(10):
            if module.counters()[4] > 1:
                break
            self.debug_collect()
        assert module.counters()[4] == 2
    def test_repr_enter_leave(self):
        module = self.import_extension('foo', [
            ("enter", "METH_O",
            """
                return PyLong_FromLong(Py_ReprEnter(args));
            """),
            ("leave", "METH_O",
            """
                Py_ReprLeave(args);
                Py_INCREF(Py_None);
                return Py_None;
            """)])
        obj1 = [42]
        obj2 = [42]   # another list

        n = module.enter(obj1)
        assert n == 0
        module.leave(obj1)

        n = module.enter(obj1)
        assert n == 0
        n = module.enter(obj1)
        assert n == 1
        n = module.enter(obj1)
        assert n == 1
        module.leave(obj1)

        n = module.enter(obj1)
        assert n == 0
        n = module.enter(obj2)
        assert n == 0
        n = module.enter(obj1)
        assert n == 1
        n = module.enter(obj2)
        assert n == 1
        module.leave(obj1)
        n = module.enter(obj2)
        assert n == 1
        module.leave(obj2)

    def test_get(self):
        module = self.import_extension('test_get', [
            ('test1', 'METH_VARARGS',
             """
                 PyObject *obj = PyTuple_GET_ITEM(args, 0);
                 PyObject *newdict = PyTuple_GET_ITEM(args, 1);

                 PyObject *olddict = PyObject_GenericGetDict(obj, NULL);
                 if (olddict == NULL)
                    return NULL;
                 int res = PyObject_GenericSetDict(obj, newdict, NULL);
                 if (res != 0)
                     return NULL;
                 return olddict;
             """),
            ('itemdata_roundtrip', 'METH_O',
             """
                 Py_ssize_t n = PyLong_AsSsize_t(args);
                 static PyType_Slot slots[] = {{0, 0}};
                 static PyType_Spec spec = {
                     "test_get.ItemsAtEnd",
                     sizeof(PyVarObject),
                     sizeof(PyObject *),
                     Py_TPFLAGS_DEFAULT | Py_TPFLAGS_ITEMS_AT_END,
                     slots,
                 };
                 PyObject *type = PyType_FromSpec(&spec);
                 if (type == NULL)
                     return NULL;
                 PyObject *instance = ((PyTypeObject *)type)->tp_alloc(
                     (PyTypeObject *)type, n);
                 if (instance == NULL) {
                     Py_DECREF(type);
                     return NULL;
                 }
                 PyObject **data = PyObject_GetItemData(instance);
                 if (data == NULL) {
                     Py_DECREF(instance);
                     Py_DECREF(type);
                     return NULL;
                 }
                 PyObject *result = PyTuple_New(n);
                 Py_ssize_t i;
                 for (i = 0; i < n; i++) {
                     PyObject *v = PyLong_FromSsize_t(i * 10);
                     data[i] = v;    /* 'instance' owns this reference */
                     Py_INCREF(v);   /* the tuple gets its own reference */
                     PyTuple_SET_ITEM(result, i, v);
                 }
                 for (i = 0; i < n; i++) {
                     Py_DECREF(data[i]);
                     data[i] = NULL;
                 }
                 Py_DECREF(instance);
                 Py_DECREF(type);
                 return result;
             """),
            ('itemdata_typeerror', 'METH_O',
             """
                 void *p = PyObject_GetItemData(args);
                 if (p == NULL)
                     return NULL;
                 Py_RETURN_NONE;
             """),
            ])
        class A:
            pass
        a = A()
        a.x = 42
        nd = {'y': 43}
        d = module.test1(a, nd)
        assert d == {'x': 42}
        assert a.y == 43
        assert a.__dict__ is nd

        assert module.itemdata_roundtrip(3) == (0, 10, 20)
        raises(TypeError, module.itemdata_typeerror, object())

    def test_Py_Is(self):
        module = self.import_extension('foo', [
            ('test_is', 'METH_VARARGS',
             """
                 PyObject *obj1 = PyTuple_GET_ITEM(args, 0);
                 PyObject *obj2 = PyTuple_GET_ITEM(args, 1);
                 int res = Py_Is(obj1, obj2);
                 return PyLong_FromLong(res);
             """)])
        nan1 = float('nan')
        nan2 = float('nan')
        assert module.test_is(nan1, nan2)
        a = 1
        b = 1
        assert module.test_is(a, b)
        assert not module.test_is(a, nan1)

    def test_SetAttrNull(self):
        module = self.import_extension('foo', [
            ('set_attr_null', 'METH_VARARGS',
             """
                PyObject *obj = PyTuple_GET_ITEM(args, 0);
                PyObject *name = PyTuple_GET_ITEM(args, 1);
                PyObject_SetAttr(obj, name, NULL);
                Py_RETURN_TRUE;
             """),
            ('set_test_null', 'METH_O',
             """
                PyObject_SetAttrString(args, "test", NULL);
                Py_RETURN_TRUE;
             """),
            ])
        class A(object):
            pass
        a = A()
        a.test = 20
        module.set_attr_null(a, "test")
        assert not hasattr(a, "test")
        a.test = 20
        module.set_test_null(a)
        assert not hasattr(a, "test")

    def test_py_is(self):
        module = self.import_extension('foo', [
            ("is_same", "METH_VARARGS",
             """
                PyObject *a, *b;
                if (!PyArg_ParseTuple(args, "OO", &a, &b))
                    return NULL;
                return PyLong_FromLong(Py_Is(a, b));
             """),
            ])
        x = object()
        assert module.is_same(x, x) == 1
        assert module.is_same(x, object()) == 0
        assert module.is_same(None, None) == 1
        assert module.is_same(None, x) == 0

    def test_c_tuple_releases_items(self):
        # A tuple that only C code has seen must not be handed to the
        # interpreter: its items would then stay alive until the next
        # collection, not until the tuple is decref'ed.
        module = self.import_extension('foo', [
            ("truth", "METH_O",
             """
             Py_ssize_t before = Py_REFCNT(args);
             int ok = 1;
             PyObject *empty = PyTuple_New(0);
             PyObject *tup = c_tuple(args);
             if (tup == NULL)
                 return NULL;
             ok = ok && PyObject_Size(tup) == 1;
             ok = ok && PyObject_Length(tup) == 1;
             ok = ok && PyObject_IsTrue(tup) == 1;
             ok = ok && PyObject_Not(tup) == 0;
             ok = ok && empty != NULL && PyObject_IsTrue(empty) == 0;
             ok = ok && empty != NULL && PyObject_Not(empty) == 1;
             Py_XDECREF(empty);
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
        assert module.truth(object()) == 0

    def test_truth_and_size(self):
        module = self.import_extension('foo', [
            ("is_true", "METH_O",
             """
             int res = PyObject_IsTrue(args);
             if (res < 0)
                 return NULL;
             return PyLong_FromLong(res);
             """),
            ("not_", "METH_O",
             """
             int res = PyObject_Not(args);
             if (res < 0)
                 return NULL;
             return PyLong_FromLong(res);
             """),
            ("size", "METH_O",
             """
             Py_ssize_t res = PyObject_Size(args);
             if (res < 0)
                 return NULL;
             return PyLong_FromSsize_t(res);
             """),
            ("size_null", "METH_NOARGS",
             """
             Py_ssize_t res = PyObject_Size(NULL);
             if (res < 0)
                 return NULL;
             return PyLong_FromSsize_t(res);
             """),
        ])
        for obj in [1.0, True, 3.14, (0,), [0], "a", object()]:
            assert module.is_true(obj) == 1
            assert module.not_(obj) == 0
        for obj in [False, 0, None, (), [], ""]:
            assert module.is_true(obj) == 0
            assert module.not_(obj) == 1
        class C:
            def __bool__(self):
                raise ValueError
        raises(ValueError, module.is_true, C())
        raises(ValueError, module.not_, C())

        assert module.size([None]) == 1
        assert module.size((1, 2)) == 2
        assert module.size({1: 2}) == 1
        raises(TypeError, module.size, 5)
        raises(SystemError, module.size_null)


class AppTestPyBufferObject(AppTestCpythonExtensionBase):
    """
    PyBuffer_FillInfo populates the fields of a Py_buffer from its arguments.
    """
    def test_fillWithoutObject(self):
        """
        PyBuffer_FillInfo populates the C{buf} and C{length}fields of the
        Py_buffer passed to it.
        """
        module = self.import_extension('foo', [
                ("fillinfo", "METH_NOARGS",
                 """
    Py_buffer buf;
    PyObject *str = PyBytes_FromString("hello, world.");
    PyObject *result;

    if (PyBuffer_FillInfo(&buf, NULL, PyBytes_AsString(str), 13, 0, 0)) {
        return NULL;
    }

    /* Check a few things we want to have happened.
     */
    if (buf.buf != PyBytes_AsString(str)) {
        PyErr_SetString(PyExc_ValueError, "buf field not initialized");
        return NULL;
    }

    if (buf.len != 13) {
        PyErr_SetString(PyExc_ValueError, "len field not initialized");
        return NULL;
    }

    if (buf.obj != NULL) {
        PyErr_SetString(PyExc_ValueError, "obj field not initialized");
        return NULL;
    }

    /* Give back a new string to the caller, constructed from data in the
     * Py_buffer.
     */
    if (!(result = PyBytes_FromStringAndSize(buf.buf, buf.len))) {
        return NULL;
    }

    /* Free that string we allocated above.  result does not share storage with
     * it.
     */
    Py_DECREF(str);

    return result;
                 """)])
        result = module.fillinfo()
        assert b"hello, world." == result


    def test_fillWithObject(self):
        """
        PyBuffer_FillInfo populates the C{buf}, C{length}, and C{obj} fields of
        the Py_buffer passed to it and increments the reference count of the
        object.
        """
        module = self.import_extension('foo', [
                ("fillinfo", "METH_NOARGS",
                 """
    Py_buffer buf;
    PyObject *str = PyBytes_FromString("hello, world.");
    PyObject *result;

    if (PyBuffer_FillInfo(&buf, str, PyBytes_AsString(str), 13, 0, 0)) {
        return NULL;
    }

    /* Get rid of our own reference to the object, but the Py_buffer should
     * still have a reference.
     */
    Py_DECREF(str);

    /* Give back a new string to the caller, constructed from data in the
     * Py_buffer.  It better still be valid.
     */
    if (!(result = PyBytes_FromStringAndSize(buf.buf, buf.len))) {
        return NULL;
    }

    /* Now the data in the Py_buffer is really no longer needed, get rid of it
     *(could use PyBuffer_Release here, but that would drag in more code than
     * necessary).
     */
    Py_DECREF(buf.obj);

    /* Py_DECREF can't directly signal error to us, but if it makes a reference
     * count go negative, it will set an error.
     */
    if (PyErr_Occurred()) {
        return NULL;
    }

    return result;
                 """)])
        result = module.fillinfo()
        assert b"hello, world." == result


    def test_fillReadonly(self):
        """
        PyBuffer_FillInfo fails if WRITABLE is passed but object is readonly.
        """
        module = self.import_extension('foo', [
                ("fillinfo", "METH_NOARGS",
                 """
    Py_buffer buf;
    PyObject *str = PyBytes_FromString("hello, world.");

    if (PyBuffer_FillInfo(&buf, str, PyBytes_AsString(str), 13,
                          1, PyBUF_WRITABLE)) {
        Py_DECREF(str);
        return NULL;
    }
    Py_DECREF(str);
    PyBuffer_Release(&buf);
    Py_RETURN_NONE;
                 """)])
        raises((BufferError, ValueError), module.fillinfo)


    def test_decrefObject(self):
        """
        The PyObject referenced by Py_buffer.obj has its reference count
        decremented by PyBuffer_Release.
        """
        module = self.import_extension('foo', [
                ("release", "METH_NOARGS",
                 """
    Py_buffer buf;
    buf.obj = PyBytes_FromString("release me!");
    buf.buf = PyBytes_AsString(buf.obj);
    buf.len = PyBytes_Size(buf.obj);

    /* The Py_buffer owns the only reference to that string.  Release the
     * Py_buffer and the string should be released as well.
     */
    PyBuffer_Release(&buf);
    assert(!buf.obj);
    PyBuffer_Release(&buf);   /* call again, should not have any more effect */
    PyBuffer_Release(&buf);
    PyBuffer_Release(&buf);

    Py_RETURN_NONE;
                 """)])
        assert module.release() is None


    def test_richcomp_nan(self):
        module = self.import_extension('foo', [
               ("comp_eq", "METH_VARARGS",
                """
                PyObject *a = PyTuple_GetItem(args, 0);
                PyObject *b = PyTuple_GetItem(args, 1);
                int res = PyObject_RichCompareBool(a, b, Py_EQ);
                return PyLong_FromLong(res);
                """),])
        a = float('nan')
        b = float('nan')
        assert a is b
        res = module.comp_eq(a, b)
        assert res == 1
