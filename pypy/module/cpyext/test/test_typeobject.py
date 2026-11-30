import pytest
from pypy.interpreter import gateway
from rpython.rtyper.lltypesystem import rffi
from pypy.module.cpyext.test.test_cpyext import AppTestCpythonExtensionBase
from pypy.module.cpyext.test.test_api import BaseApiTest
from pypy.module.cpyext.api import generic_cpy_call
from pypy.module.cpyext.pyobject import make_ref, from_ref, decref, as_pyobj
from pypy.module.cpyext.typeobject import cts, PyTypeObjectPtr, W_PyCTypeObject



class AppTestTypeObject(AppTestCpythonExtensionBase):

    def setup_class(cls):
        AppTestCpythonExtensionBase.setup_class.im_func(cls)
        def _check_uses_shortcut(w_inst):
            res = hasattr(w_inst, "_cpy_ref") and w_inst._cpy_ref
            res = res and as_pyobj(cls.space, w_inst) == w_inst._cpy_ref
            return cls.space.newbool(res)
        cls.w__check_uses_shortcut = cls.space.wrap(
            gateway.interp2app(_check_uses_shortcut))

    def test_typeobject(self):
        import sys
        module = self.import_module(name='foo')
        assert 'foo' in sys.modules
        assert "copy" in dir(module.fooType)
        obj = module.new()
        #print(obj.foo)
        assert obj.foo == 42
        #print("Obj has type", type(obj))
        assert type(obj) is module.fooType
        #print("type of obj has type", type(type(obj)))
        #print("type of type of obj has type", type(type(type(obj))))
        assert module.fooType.__doc__ == "foo is for testing."

    def test_typeobject_method_descriptor(self):
        module = self.import_module(name='foo')
        obj = module.new()
        obj2 = obj.copy()
        assert module.new().name == "Foo Example"
        c = module.fooType.copy
        assert not "im_func" in dir(module.fooType.copy)
        assert module.fooType.copy.__objclass__ is module.fooType
        assert "copy" in repr(module.fooType.copy)
        assert repr(module.fooType) == "<class 'foo.foo'>"
        assert repr(obj2) == "<Foo>"
        assert repr(module.fooType.__call__) == "<slot wrapper '__call__' of 'foo.foo' objects>"
        assert obj2(foo=1, bar=2) == dict(foo=1, bar=2)
        assert module.fooType.__repr__.__text_signature__ == '($self, /)'

        print(obj.foo)
        assert obj.foo == 42
        assert obj.int_member == obj.foo

    def test_typeobject_data_member(self):
        module = self.import_module(name='foo')
        obj = module.new()
        obj.int_member = 23
        assert obj.int_member == 23
        obj.int_member = 42
        raises(TypeError, "obj.int_member = 'not a number'")
        raises(TypeError, "del obj.int_member")
        raises(AttributeError, "obj.int_member_readonly = 42")
        exc = raises(AttributeError, "del obj.int_member_readonly")
        assert "readonly" in str(exc.value)
        raises(SystemError, "obj.broken_member")
        raises(SystemError, "obj.broken_member = 42")
        assert module.fooType.broken_member.__doc__ is None
        assert module.fooType.object_member.__doc__ == "A Python object."
        assert str(type(module.fooType.int_member)) == "<class 'member_descriptor'>"

    def test_typeobject_object_member(self):
        module = self.import_module(name='foo')
        obj = module.new()
        assert obj.object_member is None
        obj.object_member = "hello"
        assert obj.object_member == "hello"
        del obj.object_member
        # Make sure a second call does not fail
        del obj.object_member
        assert obj.object_member is None
        raises(AttributeError, "obj.object_member_ex")
        obj.object_member_ex = None
        assert obj.object_member_ex is None
        obj.object_member_ex = 42
        assert obj.object_member_ex == 42
        del obj.object_member_ex
        raises(AttributeError, "del obj.object_member_ex")

        obj.set_foo = 32
        assert obj.foo == 32

    def test_typeobject_string_member(self):
        module = self.import_module(name='foo')
        obj = module.new()
        assert obj.string_member == "Hello from PyPy"
        raises(TypeError, "obj.string_member = 42")
        raises(TypeError, "del obj.string_member")
        obj.unset_string_member()
        assert obj.string_member is None
        assert obj.string_member_inplace == "spam"
        raises(TypeError, "obj.string_member_inplace = 42")
        raises(TypeError, "del obj.string_member_inplace")
        assert obj.char_member == "s"
        obj.char_member = "a"
        assert obj.char_member == "a"
        raises(TypeError, "obj.char_member = 'spam'")
        raises(TypeError, "obj.char_member = 42")
        #

    def test_typeobject_int_member(self):
        import sys, struct
        module = self.import_module(name='foo')
        obj = module.new()
        max_uint = struct.unpack_from("@L", b"\xFF" * 8)[0]
        bignum = max_uint//2 - 42
        obj.short_member = -12345;     assert obj.short_member == -12345
        obj.long_member = -bignum;     assert obj.long_member == -bignum
        obj.ushort_member = 45678;     assert obj.ushort_member == 45678
        obj.uint_member = 3000000000;  assert obj.uint_member == 3000000000
        obj.ulong_member = 2*bignum;   assert obj.ulong_member == 2*bignum
        obj.byte_member = -99;         assert obj.byte_member == -99
        obj.ubyte_member = 199;        assert obj.ubyte_member == 199
        obj.bool_member = True;        assert obj.bool_member is True
        obj.float_member = 9.25;       assert obj.float_member == 9.25
        obj.double_member = 9.25;      assert obj.double_member == 9.25
        obj.longlong_member = -2**59;  assert obj.longlong_member == -2**59
        obj.ulonglong_member = 2**63;  assert obj.ulonglong_member == 2**63
        obj.ssizet_member = sys.maxsize;assert obj.ssizet_member == sys.maxsize
        #
        obj.ulong_member = -3; assert obj.ulong_member == max_uint + 1 - 3, obj.ulong_member

    def test_int_member_index_protocol(self):
        # T_ULONG should accept objects implementing __index__, like T_UINT does
        module = self.import_module(name='foo')
        obj = module.new()
        class Index:
            def __init__(self, val): self.val = val
            def __index__(self): return self.val
        obj.uint_member = Index(42)
        assert obj.uint_member == 42
        obj.ulong_member = Index(99)
        assert obj.ulong_member == 99
        # T_PYSSIZET must NOT accept __index__ objects - plain int only
        raises(TypeError, setattr, obj, 'ssizet_member', Index(1))

    def test_overflow(self):
        import struct, warnings
        module = self.import_module(name='foo')
        obj = module.new()
        nbits_short = len(struct.pack("H", 0)) * 8 - 1
        shrt_min = -2 ** nbits_short
        with raises(OverflowError) as e:
            obj.ushort_member = -2**63 - 1
        assert "int too large to convert to C" in str(e.value)
        with warnings.catch_warnings(record=True) as w:
            warnings.simplefilter("always", RuntimeWarning)
            obj.ushort_member = shrt_min - 100
        assert len(w) == 1
        assert "runcation of value" in str(w[0]), str(w[0])

    def test_staticmethod(self):
        module = self.import_module(name="foo")
        obj = module.fooType.create()
        assert obj.foo == 42
        obj2 = obj.create()
        assert obj2.foo == 42
        assert obj2.create.__qualname__ == "foo.create"

    def test_classmethod(self):
        module = self.import_module(name="foo")
        classmeth = module.fooType.classmeth
        assert classmeth.__qualname__ == "foo.classmeth"
        obj = classmeth()
        assert obj is module.fooType
        class _C:
            def _m(self): pass
        MethodType = type(_C()._m)
        assert not isinstance(classmeth, MethodType)
        assert classmeth.__doc__ is None
        assert classmeth.__text_signature__ is None

    def test_class_getitem(self):
        module = self.import_module(name='foo')
        f = module.fooType.__class_getitem__
        print(dir(f))
        assert f.__qualname__ == "foo.__class_getitem__"
        out = f(42)
        assert str(out) == 'foo.foo[42]'
        assert f.__doc__ == "See PEP 585"
        assert f.__text_signature__ == '($type, x, /)'

    def test_methoddescr(self):
        module = self.import_module(name='foo')
        descr = module.fooType.copy
        print(descr.__qualname__)
        assert descr.__qualname__ == "foo.copy"
        assert type(descr).__name__ == 'method_descriptor'
        assert str(descr) in ("<method 'copy' of 'foo.foo' objects>",
            "<method 'copy' of 'foo' objects>")
        assert repr(descr) in ("<method 'copy' of 'foo.foo' objects>",
            "<method 'copy' of 'foo' objects>")
        raises(TypeError, descr, None)
        assert descr.__doc__ == "Copy the foo."
        assert descr.__text_signature__ == '($self, /)'
        import inspect
        assert not inspect.isbuiltin(descr)
        assert inspect.ismethoddescriptor(descr)

    def test_cython_fake_classmethod(self):
        module = self.import_module(name='foo')

        # Check that objects are printable
        print(module.fooType.fake_classmeth)  # bound method on the class
        print(module.fooType.__dict__['fake_classmeth']) # raw descriptor

        assert module.fooType.fake_classmeth() is module.fooType

    def test_new(self):
        # XXX cpython segfaults but if run singly (with -k test_new) this passes
        module = self.import_module(name='foo')
        obj = module.new()
        # call __new__
        newobj = module.UnicodeSubtype(u"xyz")
        assert newobj == u"xyz"
        assert isinstance(newobj, module.UnicodeSubtype)

        assert isinstance(module.fooType(), module.fooType)
        class bar(module.fooType):
            pass
        assert isinstance(bar(), bar)

        fuu = module.UnicodeSubtype
        class fuu2(fuu):
            def baz(self):
                return self
        assert fuu2(u"abc").baz().escape()
        raises(TypeError, module.fooType.object_member.__get__, 1)

    def test_shortcut(self):
        # test that instances of classes that are defined in C become an
        # instance of W_BaseCPyObject and thus can be converted faster back to
        # their pyobj, because they store a pointer to it directly.
        if self.runappdirect:
            skip("can't run with -A")
        module = self.import_module(name='foo')
        obj = module.fooType()
        assert self._check_uses_shortcut(obj)
        # W_TypeObjects use shortcut
        assert self._check_uses_shortcut(object)
        assert self._check_uses_shortcut(type)
        # None, True, False use shortcut
        assert self._check_uses_shortcut(None)
        assert self._check_uses_shortcut(True)
        assert self._check_uses_shortcut(False)
        assert not self._check_uses_shortcut(1)
        assert not self._check_uses_shortcut(object())

    def test_multiple_inheritance1(self):
        module = self.import_module(name='foo')
        obj = module.UnicodeSubtype(u'xyz')
        obj2 = module.UnicodeSubtype2()
        obj3 = module.UnicodeSubtype3()
        assert obj3.get_val() == 42
        assert len(type(obj3).mro()) == 5

    def test_init(self):
        module = self.import_module(name="foo")
        newobj = module.UnicodeSubtype()
        assert newobj.get_val() == 42

        # this subtype should inherit tp_init
        newobj = module.UnicodeSubtype2()
        assert newobj.get_val() == 42

        # this subclass redefines __init__
        class UnicodeSubclass2(module.UnicodeSubtype):
            def __init__(self):
                self.foobar = 32
                super(UnicodeSubclass2, self).__init__()

        newobj = UnicodeSubclass2()
        assert newobj.get_val() == 42
        assert newobj.foobar == 32

    def test_metatype(self):
        module = self.import_module(name='foo')
        assert module.MetaType.__mro__ == (module.MetaType, type, object)
        x = module.MetaType('name', (), {})
        assert isinstance(x, type)
        assert isinstance(x, module.MetaType)
        x()

    def test_metaclass_compatible(self):
        # metaclasses should not conflict here
        module = self.import_module(name='foo')
        assert module.MetaType.__mro__ == (module.MetaType, type, object)
        assert type(module.fooType).__mro__ == (type, object)
        y = module.MetaType('other', (module.MetaType,), {})
        assert isinstance(y, module.MetaType)
        x = y('something', (type(y),), {})
        del x, y

    def test_metaclass_compatible2(self):
        skip('fails even with -A, fooType has BASETYPE flag')
        # XXX FIX - must raise since fooType (which is a base type)
        # does not have flag Py_TPFLAGS_BASETYPE
        module = self.import_module(name='foo')
        raises(TypeError, module.MetaType, 'other', (module.fooType,), {})

    def test_init_error(self):
        module = self.import_module("foo")
        raises(ValueError, module.InitErrType)

    def test_cmps(self):
        module = self.import_module("comparisons")
        cmpr = module.CmpType()
        assert cmpr == 3
        assert cmpr != 42

    def test_richcompare(self):
        module = self.import_module("comparisons")
        cmpr = module.CmpType()

        # should not crash
        raises(TypeError, "cmpr < 4")
        raises(TypeError, "cmpr <= 4")
        raises(TypeError, "cmpr > 4")
        raises(TypeError, "cmpr >= 4")

        assert cmpr.__le__(4) is NotImplemented

    def test_hash(self):
        module = self.import_module("comparisons")
        cmpr = module.CmpType()
        assert hash(cmpr) == 3
        d = {}
        d[cmpr] = 72
        assert d[cmpr] == 72
        assert d[3] == 72

    def test_hash_inheritance(self):
        foo = self.import_module("foo")
        assert hash(foo.UnicodeSubtype(u'xyz')) == hash(u'xyz')
        assert foo.UnicodeSubtype.__hash__ is str.__hash__
        assert hash(foo.UnicodeSubtype3(u'xyz')) == hash(u'xyz')
        assert foo.UnicodeSubtype3.__hash__ is str.__hash__

    def test_unbound_getset_descriptor_to_c(self):
        # A GetSetProperty only becomes a PyGetSetDescrObject once it is bound
        # to a class, and the class is passed in as w_userdata when a type's
        # tp_dict is built (see dict_attach in cpyext/dictobject.py).  That
        # step is deliberately skipped for the type dict of GetSetProperty
        # itself, because it would recurse -- so the getset descriptors of
        # `getset_descriptor` never get a bound pair.  Handing one of them to
        # C then reaches getsetdescr_attach() in cpyext/typeobject.py with
        # w_userdata still None, which hits
        #     assert space.isinstance_w(w_userdata, space.w_type)
        # untranslated, and segfaults translated.
        #
        # Nothing exotic is needed to reach them: gc.get_objects() contains
        # them, so any extension that walks the heap trips over this.  Cython
        # does, in tests/memoryview/memoryview_in_subclasses.pyx, whose
        # count_memoryviews() does
        #     [... for o in gc.get_objects()]
        # and segfaults before reaching any memoryview.
        mod = self.import_extension('foo', [
            ('type_name', 'METH_O',
             '''
             return PyUnicode_FromString(Py_TYPE(args)->tp_name);
             '''
             ),
            ])
        # an ordinary getset descriptor, bound to int: this already works
        assert type(int.real).__name__ == 'getset_descriptor'
        assert mod.type_name(int.real) == 'getset_descriptor'
        # a getset descriptor of the getset_descriptor type itself
        unbound = type(int.real).__dict__['__name__']
        assert type(unbound).__name__ == 'getset_descriptor'
        assert mod.type_name(unbound) == 'getset_descriptor'

    def test_descriptor(self):
        module = self.import_module("foo")
        prop = module.Property()
        class C(object):
            x = prop
        obj = C()
        assert obj.x == (prop, obj, C)
        assert C.x == (prop, None, C)

        obj.x = 2
        assert obj.y == (prop, 2)
        del obj.x
        assert obj.z == prop

    def test_tp_dict(self):
        foo = self.import_module("foo")
        module = self.import_extension('test', [
            ("read_tp_dict", "METH_O",
            '''
                 PyObject *method;
                 if (!args->ob_type->tp_dict)
                 {
                     PyErr_SetNone(PyExc_ValueError);
                     return NULL;
                 }
                 method = PyDict_GetItemString(
                     args->ob_type->tp_dict, "copy");
                 Py_INCREF(method);
                 return method;
             '''),
            ("get_type_dict", "METH_O",
             '''
                PyObject* value = args->ob_type->tp_dict;
                if (value == NULL) value = Py_None;
                Py_INCREF(value);
                return value;
             '''),
            ("get_item_slots", "METH_O",
             """
                PyTypeObject *tp = Py_TYPE(args);
                return Py_BuildValue("(iiii)",
                    tp->tp_as_sequence && tp->tp_as_sequence->sq_item ? 1 : 0,
                    tp->tp_as_sequence && tp->tp_as_sequence->sq_ass_item ? 1 : 0,
                    tp->tp_as_mapping && tp->tp_as_mapping->mp_subscript ? 1 : 0,
                    tp->tp_as_mapping && tp->tp_as_mapping->mp_ass_subscript ? 1 : 0);
             """),
            ])
        obj = foo.new()
        assert module.read_tp_dict(obj) == foo.fooType.copy
        d = module.get_type_dict(obj)
        assert type(d) is dict
        d["_some_attribute"] = 1
        assert type(obj)._some_attribute == 1

        # (sq_item, sq_ass_item, mp_subscript, mp_ass_subscript), matching
        # CPython's real PyTypeObject structs
        expected = {
            'dict':       (0, 0, 1, 1),
            'list':       (1, 1, 1, 1),
            'tuple':      (1, 0, 1, 0),
            'bytearray':  (1, 1, 1, 1),
            'bytes':      (1, 0, 1, 0),
            'str':        (1, 0, 1, 0),
            'range':      (1, 0, 1, 0),
            'memoryview': (1, 0, 1, 1),
        }
        samples = {
            'dict': {}, 'list': [], 'tuple': (), 'bytearray': bytearray(1),
            'bytes': b'x', 'str': 'x', 'range': range(1),
            'memoryview': memoryview(bytearray(1)),
        }
        for name, sample in samples.items():
            got = module.get_item_slots(sample)
            assert got == expected[name], (name, got, expected[name])
        del d["_some_attribute"]

        d = module.get_type_dict(1)
        assert type(d) is dict
        try:
            d["_some_attribute"] = 1
        except TypeError:  # on PyPy, int.__dict__ is really immutable
            pass
        else:
            assert int._some_attribute == 1
            del d["_some_attribute"]

    def test_heaptype_item_slots(self):
        module = self.import_extension('foo', [
            ("get_item_slots", "METH_O",
             """
                PyTypeObject *tp = Py_TYPE(args);
                return Py_BuildValue("(iiii)",
                    tp->tp_as_sequence && tp->tp_as_sequence->sq_item ? 1 : 0,
                    tp->tp_as_sequence && tp->tp_as_sequence->sq_ass_item ? 1 : 0,
                    tp->tp_as_mapping && tp->tp_as_mapping->mp_subscript ? 1 : 0,
                    tp->tp_as_mapping && tp->tp_as_mapping->mp_ass_subscript ? 1 : 0);
             """),
        ])

        class FromList(list):
            def __getitem__(self, key):
                return list.__getitem__(self, key)
            def __setitem__(self, key, value):
                list.__setitem__(self, key, value)

        class FromDict(dict):
            def __getitem__(self, key):
                return dict.__getitem__(self, key)
            def __setitem__(self, key, value):
                dict.__setitem__(self, key, value)

        class Plain(object):
            def __getitem__(self, key):
                return None
            def __setitem__(self, key, value):
                pass

        import array
        import collections
        # CPython fills all four slots uniformly for any generic heap type
        # (Python class, or a MixedModule type like array.array) that
        # defines __setitem__, regardless of what it inherits from.
        expected = {
            'FromList': (1, 1, 1, 1), 'FromDict': (1, 1, 1, 1),
            'Plain': (1, 1, 1, 1), 'array': (1, 1, 1, 1),
            # 'deque': (1, 1, 0, 0),  # not worth chasing
        }
        samples = {
            'FromList': FromList(), 'FromDict': FromDict(), 'Plain': Plain(),
            'array': array.array('b', [0]),
        }
        for name, sample in samples.items():
            got = module.get_item_slots(sample)
            assert got == expected[name], (name, got, expected[name])

    def test_custom_allocation(self):
        foo = self.import_module("foo")
        obj = foo.newCustom()
        assert type(obj) is foo.Custom
        assert type(foo.Custom) is foo.MetaType

    def test_heaptype(self):
        module = self.import_extension('foo', [
           ("name_by_heaptype", "METH_O",
            '''
                 PyHeapTypeObject *heaptype = (PyHeapTypeObject *)args;
                 Py_INCREF(heaptype->ht_name);
                 return heaptype->ht_name;
             '''),
            ("setattr", "METH_O",
             '''
                int ret;
                PyObject* name = PyBytes_FromString("mymodule");
                PyObject *obj = PyType_Type.tp_alloc(&PyType_Type, 0);
                PyHeapTypeObject *type = (PyHeapTypeObject*)obj;
                /* this is issue #2434: logic from pybind11 */
                type->ht_type.tp_flags |= Py_TPFLAGS_HEAPTYPE;
                type->ht_type.tp_name = ((PyTypeObject*)args)->tp_name;
                type->ht_name = PyUnicode_FromString(type->ht_type.tp_name);
                PyType_Ready(&type->ht_type);
                ret = PyObject_SetAttrString((PyObject*)&type->ht_type,
                                    "__module__", name);
                Py_DECREF(name);
                if (ret < 0)
                    return NULL;
                return PyLong_FromLong(ret);
             '''),
            ])
        class C(object):
            pass
        assert module.name_by_heaptype(C) == "C"
        assert module.setattr(C) == 0


    def test_type_dict(self):
        foo = self.import_module("foo")
        module = self.import_extension('test', [
           ("hack_tp_dict", "METH_VARARGS",
            '''
                 PyTypeObject *type;
                 PyObject *a1 = PyLong_FromLong(1);
                 PyObject *a2 = PyLong_FromLong(2);
                 PyObject *obj, *value, *key;
                 if (!PyArg_ParseTuple(args, "OO", &obj, &key))
                     return NULL;
                 type = obj->ob_type;

                 if (PyDict_SetItem(type->tp_dict, key,
                         a1) < 0)
                     return NULL;
                 Py_DECREF(a1);
                 PyType_Modified(type);
                 value = PyObject_GetAttr((PyObject *)type, key);
                 Py_DECREF(value);

                 if (PyDict_SetItem(type->tp_dict, key,
                         a2) < 0)
                     return NULL;
                 Py_DECREF(a2);
                 PyType_Modified(type);
                 value = PyObject_GetAttr((PyObject *)type, key);
                 return value;
             '''
             ),
           ("hack_tp_repr", "METH_VARARGS",
            '''
                 PyTypeObject *type;
                 PyObject *obj;
                 if (!PyArg_ParseTuple(args, "O", &obj))
                     return NULL;
                 type = obj->ob_type;
                 type->tp_repr = hacked_repr;
                 PyType_Modified(type);
                 Py_RETURN_NONE;
             '''
             ),
            ], prologue='''
                static PyObject *
                hacked_repr(PyObject *self)
                {
                    return PyUnicode_FromString("<hacked repr>");
                }
            ''')
        obj = foo.new()
        assert module.hack_tp_dict(obj, "a") == 2
        class Sub(foo.fooType):
            pass
        obj = Sub()
        assert module.hack_tp_dict(obj, "b") == 2

        # PyType_Modified() invalidates the attribute lookup
        # cache and resyncs the dict_w entries that were
        # derived from slot function pointers.
        obj = foo.new()
        before = repr(obj)
        module.hack_tp_repr(obj)
        assert repr(obj) == "<hacked repr>"
        assert before != "<hacked repr>"


    def test_tp_new_wrapper_safety_checks(self):
        # C.__new__(D) must make the same checks as CPython's tp_new_wrapper,
        # so that it cannot build an object whose layout does not match D.
        module = self.import_extension('foo_tp_new_checks', [
            ("get_types", "METH_NOARGS",
             '''
                return Py_BuildValue("OOOO", (PyObject *)&Base_Type,
                                             (PyObject *)&Sub_Type,
                                             (PyObject *)&Other_Type,
                                             (PyObject *)&Inherit_Type);
             '''),
            ("tp_new_is_inherited", "METH_NOARGS",
             '''
                return PyBool_FromLong(
                    Inherit_Type.tp_new == Base_Type.tp_new);
             '''),
            ("get_extra_field", "METH_O",
             '''
                if (!PyObject_TypeCheck(args, &Sub_Type)) {
                    PyErr_SetString(PyExc_TypeError, "need a Sub");
                    return NULL;
                }
                return PyLong_FromLong(((SubObject *)args)->extra_field);
             '''),
            ], prologue='''
            typedef struct {
                PyObject ob_base;
                int extra_field;
            } SubObject;

            static PyObject *
            Base_new(PyTypeObject *type, PyObject *args, PyObject *kwds) {
                return type->tp_alloc(type, 0);
            }
            static PyObject *
            Sub_new(PyTypeObject *type, PyObject *args, PyObject *kwds) {
                SubObject *obj = (SubObject *)type->tp_alloc(type, 0);
                if (obj != NULL)
                    obj->extra_field = 42;
                return (PyObject *)obj;
            }
            static PyTypeObject Base_Type = {
                PyVarObject_HEAD_INIT(NULL, 0)
                "foo_tp_new_checks.Base", /* tp_name */
                sizeof(PyObject),         /* tp_basicsize */
                0,                        /* tp_itemsize */
                0,                        /* tp_dealloc */
                0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
                Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE,
            };
            /* Sub has a bigger layout and its own tp_new, as a Cython
               subclass of a Cython cdef class does. */
            static PyTypeObject Sub_Type = {
                PyVarObject_HEAD_INIT(NULL, 0)
                "foo_tp_new_checks.Sub",  /* tp_name */
                sizeof(SubObject),        /* tp_basicsize */
                0,                        /* tp_itemsize */
                0,                        /* tp_dealloc */
                0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
                Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE,
            };
            static PyTypeObject Other_Type = {
                PyVarObject_HEAD_INIT(NULL, 0)
                "foo_tp_new_checks.Other", /* tp_name */
                sizeof(PyObject),          /* tp_basicsize */
                0,                         /* tp_itemsize */
                0,                         /* tp_dealloc */
                0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
                Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE,
            };
            /* Inherit leaves tp_new at 0: PyType_Ready() must fill it in from
               Base, as CPython's inherit_slots() does. */
            static PyTypeObject Inherit_Type = {
                PyVarObject_HEAD_INIT(NULL, 0)
                "foo_tp_new_checks.Inherit", /* tp_name */
                sizeof(PyObject),            /* tp_basicsize */
                0,                           /* tp_itemsize */
                0,                           /* tp_dealloc */
                0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
                Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE,
            };
            ''', more_init='''
            Base_Type.tp_new = Base_new;
            if (PyType_Ready(&Base_Type) < 0) INITERROR;
            Sub_Type.tp_base = &Base_Type;
            Sub_Type.tp_new = Sub_new;
            if (PyType_Ready(&Sub_Type) < 0) INITERROR;
            Other_Type.tp_new = Base_new;
            if (PyType_Ready(&Other_Type) < 0) INITERROR;
            Inherit_Type.tp_base = &Base_Type;
            if (PyType_Ready(&Inherit_Type) < 0) INITERROR;
            ''')
        Base, Sub, Other, Inherit = module.get_types()
        assert module.tp_new_is_inherited()

        def outcome(*args):
            try:
                Base.__new__(*args)
            except Exception as e:
                return "%s: %s" % (type(e).__name__, e)
            return "no error"

        # reported together so one run shows every check at once.  CPython
        # additionally refuses Base.__new__(Sub), because Sub has a tp_new of
        # its own; see the comment in tp_new_wrapper for why that one is not
        # checked here.
        assert [outcome(), outcome(None), outcome(Other)] == [
            "TypeError: foo_tp_new_checks.Base.__new__(): "
                "not enough arguments",
            "TypeError: foo_tp_new_checks.Base.__new__(X): "
                "X is not a type object (NoneType)",
            "TypeError: foo_tp_new_checks.Base.__new__(foo_tp_new_checks."
                "Other): foo_tp_new_checks.Other is not a subtype of "
                "foo_tp_new_checks.Base",
            ]
        # the legitimate calls still work
        assert type(Base.__new__(Base)) is Base
        assert type(Sub.__new__(Sub)) is Sub
        assert type(Base.__new__(Inherit)) is Inherit

        # likewise a Python subclass, whose tp_new is a PyPy-side thunk
        class PySub(Base):
            pass
        assert type(Base.__new__(PySub)) is PySub

        import sys
        if hasattr(sys, 'pypy_version_info'):
            # Base.__new__(Sub) is the case CPython rejects as "not safe".
            # Allowing it is bounded: the subtype check above means Sub's
            # layout extends Base's, so Base_new's tp_alloc(Sub) allocates
            # Sub's size and zeroes it.  Sub_new's initialiser is skipped,
            # so extra_field reads 0 rather than garbage.
            assert module.get_extra_field(Sub.__new__(Sub)) == 42
            assert module.get_extra_field(Base.__new__(Sub)) == 0

    def test_metaclass_leaf_tp_new_mutation_excess_args(self):
        # Mimics numpy's exact DTypeMeta pattern (numpy gh _rational_tests.c):
        #   NPY_Rational2DType = (PyArray_DTypeMeta *)PyType_FromMetaclass(
        #           &PyArrayDTypeMeta_Type, m, &rational2_dtype_spec,
        #           (PyObject *)&PyArrayDescr_Type);
        #   if (NPY_Rational2DType == NULL) goto fail;
        #   if (PyArrayInitDTypeMeta_FromSpec(NPY_Rational2DType, &dtype_spec) < 0)
        #       goto fail;
        # -- a *metaclass* (like PyArrayDTypeMeta_Type: static,
        # DISALLOW_INSTANTIATION, no custom tp_new, tp_base=&PyType_Type)
        # is used to build a leaf type (MetaLeaf) whose *base* (like
        # PyArrayDescr_Type) is an ordinary static type (DescrLike) with
        # its own custom tp_new returning a cached MetaLeaf singleton --
        # exactly like arraydescr_new returning a cached user-dtype
        # descriptor for a registered scalar type. The
        # PyArrayInitDTypeMeta_FromSpec-equivalent step here is the
        # PyType_Modified() call, matching dtypemeta.c's legacy-proto
        # branch (mutate tp_new, then PyType_Modified).
        # Then `DescrLike(1, 2, 3)` mirrors `np.dtype(rational2)`:
        # DescrLike.__new__ returns the cached MetaLeaf instance, and
        # type.__call__'s follow-up step invokes
        # type(instance).__init__(instance, 1, 2, 3) = MetaLeaf.__init__ --
        # which must be tolerated (MetaLeaf never overrides __init__, its
        # tp_new is custom) exactly like CPython tolerates it.
        module4 = self.import_extension('probe_extra_args_meta', [
            ("finish_registration", "METH_NOARGS",
             """
                 PyObject *leaf_spec_obj = PyType_FromMetaclass(
                         &Meta_Type, NULL, &leaf_spec,
                         (PyObject *)&DescrLike_Type);
                 if (leaf_spec_obj == NULL) {
                     return NULL;
                 }
                 MetaLeaf_Type = (PyTypeObject *)leaf_spec_obj;
                 cached_instance = MetaLeaf_Type->tp_alloc(MetaLeaf_Type, 0);
                 if (cached_instance == NULL) {
                     return NULL;
                 }
                 /* Mirror dtypemeta.c exactly: mutate tp_new on the
                    *leaf* (DType) post-hoc, then PyType_Modified() on
                    that same leaf, like the legacy-proto branch does:
                       ((PyTypeObject *)DType)->tp_new = legacy_dtype_default_new;
                       PyType_Modified((PyTypeObject *)DType); */
                 MetaLeaf_Type->tp_new = metaleaf_new;
                 PyType_Modified(MetaLeaf_Type);
                 Py_RETURN_NONE;
             """),
            ], prologue="""
                static PyTypeObject *MetaLeaf_Type = NULL;
                static PyObject *cached_instance = NULL;

                static PyTypeObject Meta_Type = {
                    PyVarObject_HEAD_INIT(NULL, 0)
                    "probe_extra_args_meta.Meta",
                    0,
                    0,
                };
                static PyTypeObject DescrLike_Type = {
                    PyVarObject_HEAD_INIT(NULL, 0)
                    "probe_extra_args_meta.DescrLike",
                    sizeof(PyObject),
                    0,
                };

                static PyObject *
                metaleaf_new(PyTypeObject *subtype, PyObject *args, PyObject *kwds)
                {
                    Py_INCREF(cached_instance);
                    return cached_instance;
                }

                /* Permanent custom __new__, like PyArrayDescr_Type's own
                   arraydescr_new -- set once, at type-creation time, and
                   never mutated afterward. */
                static PyObject *
                descrlike_new(PyTypeObject *subtype, PyObject *args, PyObject *kwds)
                {
                    if (subtype == &DescrLike_Type) {
                        Py_INCREF(cached_instance);
                        return cached_instance;
                    }
                    return subtype->tp_alloc(subtype, 0);
                }

                static PyType_Slot leaf_slots[] = {
                    {0, 0},
                };
                static PyType_Spec leaf_spec = {
                    "probe_extra_args_meta.MetaLeaf",
                    0,
                    0,
                    Py_TPFLAGS_DEFAULT,
                    leaf_slots,
                };
            """, more_init="""
                Meta_Type.tp_basicsize = sizeof(PyHeapTypeObject);
                Meta_Type.tp_itemsize = sizeof(PyMemberDef);
                Meta_Type.tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_DISALLOW_INSTANTIATION;
                Meta_Type.tp_base = &PyType_Type;
                if (PyType_Ready(&Meta_Type) < 0) INITERROR;
                PyModule_AddObject(mod, "Meta", (PyObject *)&Meta_Type);

                /* Permanent custom __new__ from the start, like
                   PyArrayDescr_Type.tp_new = arraydescr_new. */
                DescrLike_Type.tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE;
                DescrLike_Type.tp_new = descrlike_new;
                DescrLike_Type.tp_base = &PyBaseObject_Type;
                if (PyType_Ready(&DescrLike_Type) < 0) INITERROR;
                PyModule_AddObject(mod, "DescrLike", (PyObject *)&DescrLike_Type);
            """)
        module4.finish_registration()
        # DISALLOW_INSTANTIATION rejects any arguments with the same message
        e = raises(TypeError, module4.Meta, "X", (), {})
        assert str(e.value) == "cannot create 'probe_extra_args_meta.Meta' instances"
        e = raises(TypeError, module4.Meta)
        assert str(e.value) == "cannot create 'probe_extra_args_meta.Meta' instances"
        # establish the MetaLeaf singleton without excess args first
        module4.DescrLike()
        # This mirrors `np.dtype(rational2)` exactly.
        obj4 = module4.DescrLike(1, 2, 3)
        assert obj4 is not None

    def test_tp_dict_ready(self):
        module = self.import_extension('foo', [
           ("new_obj", "METH_NOARGS",
            '''
                PyObject *obj;
                obj = PyObject_New(PyObject, &Foo_Type);
                return obj;
            '''
            )], prologue='''
            static PyTypeObject Foo_Type = {
                PyVarObject_HEAD_INIT(NULL, 0)
                "foo.foo",
            };
            ''', more_init = '''
                Foo_Type.tp_flags = Py_TPFLAGS_DEFAULT;
                Foo_Type.tp_dict = PyDict_New();
                PyDict_SetItemString(Foo_Type.tp_dict, "inserted", Py_True);
                if (PyType_Ready(&Foo_Type) < 0) INITERROR;
            ''')

        obj = module.new_obj()
        assert type(obj).inserted is True


    def test_tp_descr_get_set(self):
        module = self.import_extension('foo', [
           ("tp_descr_get", "METH_O",
            '''
                if (args->ob_type->tp_descr_get == NULL) {
                    Py_INCREF(Py_False);
                    return Py_False;
                }
                return args->ob_type->tp_descr_get(args, NULL,
                                                   (PyObject *)&PyLong_Type);
             '''
             ),
           ("tp_descr_set", "METH_O",
            '''
                if (args->ob_type->tp_descr_set == NULL) {
                    Py_INCREF(Py_False);
                    return Py_False;
                }
                if (args->ob_type->tp_descr_set(args, Py_False, Py_True) != 0)
                    return NULL;
                if (args->ob_type->tp_descr_set(args, Py_Ellipsis, NULL) != 0)
                    return NULL;

                Py_INCREF(Py_True);
                return Py_True;
             '''
             )
            ])
        assert module.tp_descr_get(42) is False

        class Y(object):
            def __get__(self, *args):
                return 42
            def unbound_method_example(self):
                pass
        assert module.tp_descr_get(Y()) == 42
        #
        p = property(lambda self: 42)
        result = module.tp_descr_get(p)
        assert result is p
        #
        f = lambda x: x + 1
        ubm = module.tp_descr_get(f)
        assert type(ubm) is type(Y.unbound_method_example)
        assert ubm(42) == 43

        assert module.tp_descr_set(42) is False

        class Y(object):
            def __set__(self, obj, value):
                assert obj is False
                assert value is True
            def __delete__(self, obj):
                assert obj is Ellipsis
        assert module.tp_descr_set(Y()) is True
        #
        def pset(obj, value):
            assert obj is False
            assert value is True
        def pdel(obj):
            assert obj is Ellipsis
        p = property(lambda: "never used", pset, pdel)
        assert module.tp_descr_set(p) is True

    def test_signature_and_attributes(self):
        import sys
        mod = self.import_module(name='docstrings')
        assert mod.no_doc.__doc__ is None
        assert mod.no_doc.__text_signature__ is None
        assert mod.empty_doc.__doc__ is None
        assert mod.empty_doc.__text_signature__ is None
        assert mod.no_sig.__doc__
        assert mod.no_sig.__text_signature__ is None
        assert mod.invalid_sig.__doc__
        assert mod.invalid_sig.__text_signature__ is None
        assert mod.invalid_sig2.__doc__
        assert mod.invalid_sig2.__text_signature__ is None
        assert mod.with_sig.__doc__
        assert mod.with_sig.__text_signature__ == '($module, /, sig)'
        assert mod.with_sig_but_no_doc.__doc__ is None
        assert mod.with_sig_but_no_doc.__text_signature__ == '($module, /, sig)'
        assert mod.with_signature_and_extra_newlines.__doc__
        assert (mod.with_signature_and_extra_newlines.__text_signature__ ==
                '($module, /, parameter)')

        htype = mod.HeapType
        assert htype().__doc__ == "A type with a signature"
        assert mod.SomeType.__text_signature__ == '()'
        assert mod.SomeType.__doc__ == 'A type with a signature'
        assert htype.__text_signature__ == '()'

        assert htype.__module__ == 'docstrings'
        assert htype.__name__ == 'HeapType'
        assert htype.__qualname__ == 'HeapType'


    def test_static_type_members_filled_from_c(self):
        # mirrors numpy's PyArrayDescr_Type: a static type declared inside a
        # larger struct, whose metaclass is a custom static type, with
        # tp_members reading fields that C code fills in directly
        module = self.import_extension('foo', [
            ("get_descr", "METH_NOARGS",
             '''
                Py_INCREF(descr_singleton);
                return (PyObject *)descr_singleton;
             '''),
            ("wrap_legacy", "METH_NOARGS",
             '''
                /* mirrors dtypemeta_wrap_legacy_descriptor: build a heap
                   subclass through the metaclass, then retype the existing
                   instance in place */
                PyType_Slot slots[] = {
                    {Py_tp_base, &Descr_Type},
                    {0, NULL},
                };
                PyType_Spec spec = {
                    "foo.Float64DType",
                    sizeof(DescrObject),
                    0,
                    Py_TPFLAGS_DEFAULT | Py_TPFLAGS_IMMUTABLETYPE,
                    slots,
                };
                PyObject *cls;
#if PY_VERSION_HEX >= 0x030c0000
                cls = PyType_FromMetaclass(&DTypeMeta_Type, NULL, &spec, NULL);
#else
                cls = PyType_FromSpec(&spec);
#endif
                if (cls == NULL) {
                    return NULL;
                }
                Py_INCREF(cls);
                Py_SET_TYPE(descr_singleton, (PyTypeObject *)cls);
                return cls;
             '''),
            ], prologue='''
                #include <structmember.h>

                typedef struct {
                    PyObject_HEAD
                    PyObject *typeobj;
                    char kind;
                    char type;
                    char byteorder;
                    int type_num;
                    Py_ssize_t elsize;
                } DescrObject;

                /* like PyArray_DTypeMeta */
                typedef struct {
                    PyHeapTypeObject super;
                    DescrObject *singleton;
                    int type_num;
                } DTypeMeta;

                static PyMemberDef descr_members[] = {
                    {"type", T_OBJECT, offsetof(DescrObject, typeobj),
                     READONLY, NULL},
                    {"kind", T_CHAR, offsetof(DescrObject, kind),
                     READONLY, NULL},
                    {"char", T_CHAR, offsetof(DescrObject, type),
                     READONLY, NULL},
                    {"byteorder", T_CHAR, offsetof(DescrObject, byteorder),
                     READONLY, NULL},
                    {"num", T_INT, offsetof(DescrObject, type_num),
                     READONLY, NULL},
                    {"itemsize", T_PYSSIZET, offsetof(DescrObject, elsize),
                     READONLY, NULL},
                    {NULL},
                };

                static PyTypeObject DTypeMeta_Type = {
                    PyVarObject_HEAD_INIT(NULL, 0)
                    "foo.dtypemeta",
                    sizeof(DTypeMeta),
                    0,
                };

                /* NOTE: declared as the metaclass instance struct, like
                   numpy's PyArrayDescr_TypeFull */
                static DTypeMeta Descr_TypeFull = {
                    {{
                        PyVarObject_HEAD_INIT(NULL, 0)
                        "foo.descr",
                        sizeof(DescrObject),
                        0,
                    },},
                    NULL,
                    -1,
                };
                #define Descr_Type (*(PyTypeObject *)&Descr_TypeFull)

                static DescrObject *descr_singleton;
            ''', more_init='''
                DTypeMeta_Type.tp_base = &PyType_Type;
                DTypeMeta_Type.tp_flags = Py_TPFLAGS_DEFAULT;
                if (PyType_Ready(&DTypeMeta_Type) < 0) INITERROR;

                Py_SET_TYPE(&Descr_Type, &DTypeMeta_Type);
                Descr_Type.tp_base = &PyBaseObject_Type;
                Descr_Type.tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE;
                Descr_Type.tp_members = descr_members;
                if (PyType_Ready(&Descr_Type) < 0) INITERROR;
                PyModule_AddObject(mod, "descr_type", (PyObject *)&Descr_Type);
                PyModule_AddObject(mod, "dtypemeta",
                                   (PyObject *)&DTypeMeta_Type);

                descr_singleton = PyObject_New(DescrObject, &Descr_Type);
                if (descr_singleton == NULL) INITERROR;
                Py_INCREF(&PyFloat_Type);
                descr_singleton->typeobj = (PyObject *)&PyFloat_Type;
                descr_singleton->kind = 'f';
                descr_singleton->type = 'd';
                descr_singleton->byteorder = '=';
                descr_singleton->type_num = 12;
                descr_singleton->elsize = 8;
            ''')
        d = module.get_descr()
        assert type(d) is module.descr_type
        assert type(type(d)).__name__ == 'dtypemeta'
        assert d.kind == 'f'
        assert d.char == 'd'
        assert d.byteorder == '='
        assert d.num == 12
        assert d.itemsize == 8
        assert d.type is float

        # numpy retypes the descr in place to a heap subclass built through
        # the metaclass; the member descriptors are then found by inheritance
        cls = module.wrap_legacy()
        assert cls.__name__ == 'Float64DType'
        assert cls.__base__ is module.descr_type
        assert d.kind == 'f'
        assert d.char == 'd'
        assert d.byteorder == '='
        assert d.num == 12
        assert d.itemsize == 8
        assert d.type is float
        d2 = module.get_descr()
        assert d2 is d
        assert d2.kind == 'f'
        assert d2.type is float
        import sys
        if sys.implementation.name != 'pypy':
            # cpyext does not see an in-place Py_SET_TYPE of a live instance
            assert type(d) is cls

    def test_static_instance_members(self):
        # mirrors numpy's builtin dtypes: statically allocated instances of a
        # static type, `PyObject_HEAD_INIT(&Descr_Type)`, never allocated
        # through tp_alloc/PyObject_New, read through tp_members
        module = self.import_extension('foo', [
            ("get_descr", "METH_O",
             '''
                long i = PyLong_AsLong(args);
                if (i < 0 || i >= 4) {
                    PyErr_SetString(PyExc_IndexError, "bad index");
                    return NULL;
                }
                Py_INCREF(&static_descrs[i]);
                return (PyObject *)&static_descrs[i];
             '''),
            ("check_from_c", "METH_O",
             '''
                /* read the same fields from C, to tell a member-lookup
                   problem apart from an actually clobbered struct */
                long i = PyLong_AsLong(args);
                DescrObject *d = &static_descrs[i];
                return Py_BuildValue("Oiii", d->typeobj ? d->typeobj : Py_None,
                                     (int)d->kind, d->type_num,
                                     (int)d->elsize);
             '''),
            ], prologue='''
                #include <structmember.h>

                typedef struct {
                    PyObject_HEAD
                    PyObject *typeobj;
                    char kind;
                    char type;
                    char byteorder;
                    int type_num;
                    Py_ssize_t elsize;
                } DescrObject;

                static PyMemberDef descr_members[] = {
                    {"type", T_OBJECT, offsetof(DescrObject, typeobj),
                     READONLY, NULL},
                    {"kind", T_CHAR, offsetof(DescrObject, kind),
                     READONLY, NULL},
                    {"char", T_CHAR, offsetof(DescrObject, type),
                     READONLY, NULL},
                    {"byteorder", T_CHAR, offsetof(DescrObject, byteorder),
                     READONLY, NULL},
                    {"num", T_INT, offsetof(DescrObject, type_num),
                     READONLY, NULL},
                    {"itemsize", T_PYSSIZET, offsetof(DescrObject, elsize),
                     READONLY, NULL},
                    {NULL},
                };

                static PyTypeObject Descr_Type = {
                    PyVarObject_HEAD_INIT(NULL, 0)
                    "foo.descr",
                    sizeof(DescrObject),
                    0,
                };

                /* laid out consecutively in .data, like numpy's
                   BOOL_Descr, BYTE_Descr, ... _builtin_descrs[] */
                static DescrObject static_descrs[4] = {
                    {PyObject_HEAD_INIT(&Descr_Type) NULL, 'b', '?', '|',
                     0, 1},
                    {PyObject_HEAD_INIT(&Descr_Type) NULL, 'i', 'l', '=',
                     7, 8},
                    {PyObject_HEAD_INIT(&Descr_Type) NULL, 'f', 'd', '=',
                     12, 8},
                    {PyObject_HEAD_INIT(&Descr_Type) NULL, 'U', 'U', '=',
                     19, 0},
                };
            ''', more_init='''
                Descr_Type.tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE;
                Descr_Type.tp_members = descr_members;
                if (PyType_Ready(&Descr_Type) < 0) INITERROR;
                PyModule_AddObject(mod, "descr_type", (PyObject *)&Descr_Type);

                static_descrs[0].typeobj = (PyObject *)&PyBool_Type;
                static_descrs[1].typeobj = (PyObject *)&PyLong_Type;
                static_descrs[2].typeobj = (PyObject *)&PyFloat_Type;
                static_descrs[3].typeobj = (PyObject *)&PyUnicode_Type;
            ''')
        expected = [(bool, 'b', '?', 0, 1),
                    (int, 'i', 'l', 7, 8),
                    (float, 'f', 'd', 12, 8),
                    (str, 'U', 'U', 19, 0)]
        descrs = [module.get_descr(i) for i in range(4)]
        for i, (typeobj, kind, char, num, elsize) in enumerate(expected):
            d = descrs[i]
            # what C still sees in the struct
            assert module.check_from_c(i) == (typeobj, ord(kind), num, elsize)
            # what the member descriptors report
            assert d.kind == kind
            assert d.char == char
            assert d.num == num
            assert d.itemsize == elsize
            assert d.type is typeobj
            assert module.get_descr(i) is d

class TestTypes(BaseApiTest):
    def test_type_attributes(self, space, api):
        w_class = space.appexec([], """():
            class A(object):
                pass
            return A
            """)
        ref = make_ref(space, w_class)

        py_type = rffi.cast(PyTypeObjectPtr, ref)
        assert py_type.c_tp_alloc
        w_tup = from_ref(space, py_type.c_tp_mro)
        assert space.fixedview(w_tup) == w_class.mro_w

        decref(space, ref)

    def test_type_dict(self, space, api):
        w_class = space.appexec([], """():
            class A(object):
                pass
            return A
            """)
        ref = make_ref(space, w_class)

        py_type = rffi.cast(PyTypeObjectPtr, ref)
        w_dict = from_ref(space, py_type.c_tp_dict)
        w_name = space.newtext('a')
        space.setitem(w_dict, w_name, space.wrap(1))
        assert space.int_w(space.getattr(w_class, w_name)) == 1
        space.delitem(w_dict, w_name)

    def test_multiple_inheritance2(self, space, api):
        w_class = space.appexec([], """():
            class A(object):
                pass
            class B(object):
                pass
            class C(A, B):
                pass
            return C
            """)
        ref = make_ref(space, w_class)
        decref(space, ref)

    def test_lookup(self, space, api):
        w_type = space.w_bytes
        w_obj = api._PyType_Lookup(w_type, space.wrap("upper"))
        assert space.is_w(w_obj, space.w_bytes.getdictvalue(space, "upper"))

        w_obj = api._PyType_Lookup(w_type, space.wrap("__invalid"))
        assert w_obj is None
        assert api.PyErr_Occurred() is None

    def test_typeslots(self, space):
        assert cts.macros['Py_tp_doc'] == 56

    def test_subclass_not_PyCTypeObject(self, space, api):
        pyobj = make_ref(space, api.PyLong_Type)
        py_type = rffi.cast(PyTypeObjectPtr, pyobj)
        w_pyclass = W_PyCTypeObject(space, py_type)
        w_class = space.appexec([w_pyclass], """(base):
            class Sub(base):
                def addattrib(self, value):
                    self.attrib = value
            return Sub
            """)
        assert w_pyclass in w_class.mro_w
        assert isinstance(w_pyclass, W_PyCTypeObject)
        assert not isinstance(w_class, W_PyCTypeObject)
        assert w_pyclass.is_cpytype()
        # XXX document the current status, not clear if this is desirable
        assert w_class.is_cpytype()


class AppTestSlots(AppTestCpythonExtensionBase):
    def setup_class(cls):
        AppTestCpythonExtensionBase.setup_class.im_func(cls)
        def _check_type_object(w_X):
            assert w_X.is_cpytype()
            assert not w_X.is_heaptype()
        cls.w__check_type_object = cls.space.wrap(
            gateway.interp2app(_check_type_object))

    def test_slot_dispatch_misc(self):
        module = self.import_extension('foo', [
            ("make", "METH_NOARGS",
             '''
                return PyObject_New(PyObject, &Probe_Type);
             '''),
            ("seq_getitem", "METH_VARARGS",
             '''
                PyObject *obj;
                Py_ssize_t i;
                if (!PyArg_ParseTuple(args, "On", &obj, &i))
                    return NULL;
                return PySequence_GetItem(obj, i);
             '''),
            ("last_ass_index", "METH_NOARGS",
             '''
                return PyLong_FromSsize_t(last_ass_index);
             '''),
            ("test_type", "METH_O",
             '''
                 /* "args->ob_type" is a strange way to get at 'type',
                    which should have a different tp_getattro/tp_setattro
                    than its tp_base, which is 'object'.
                  */

                 if (!args->ob_type->tp_setattro)
                 {
                     PyErr_SetString(PyExc_ValueError, "missing tp_setattro");
                     return NULL;
                 }
                 if (args->ob_type->tp_setattro ==
                     args->ob_type->tp_base->tp_setattro)
                 {
                     /* Note that unlike CPython, in PyPy 'type.tp_setattro'
                        is the same function as 'object.tp_setattro'.  This
                        test used to check that it was not, but that was an
                        artifact of the bootstrap logic only---in the final
                        C sources I checked and they are indeed the same.
                        So we ignore this problem here. */
                 }
                 if (!args->ob_type->tp_getattro)
                 {
                     PyErr_SetString(PyExc_ValueError, "missing tp_getattro");
                     return NULL;
                 }
                 if (args->ob_type->tp_getattro ==
                     args->ob_type->tp_base->tp_getattro)
                 {
                     PyErr_SetString(PyExc_ValueError, "recursive tp_getattro");
                     return NULL;
                 }
                 Py_RETURN_TRUE;
             '''
             ),
            ("test_tp_getattro", "METH_VARARGS",
             '''
                 #if PY_MAJOR_VERSION > 2
                 #define PyString_FromString PyUnicode_FromString
                 #define PyIntObject PyLongObject
                 #define PyInt_AsLong PyLong_AsLong
                 #endif
                 PyObject *name, *obj = PyTuple_GET_ITEM(args, 0);
                 PyObject *attr, *value = PyTuple_GET_ITEM(args, 1);
                 if (!obj->ob_type->tp_getattro)
                 {
                     PyErr_SetString(PyExc_ValueError, "missing tp_getattro");
                     return NULL;
                 }
                 name = PyString_FromString("attr1");
                 attr = obj->ob_type->tp_getattro(obj, name);
                 if (PyInt_AsLong(attr) != PyInt_AsLong(value))
                 {
                     PyErr_SetString(PyExc_ValueError,
                                     "tp_getattro returned wrong value");
                     return NULL;
                 }
                 Py_DECREF(name);
                 Py_DECREF(attr);
                 name = PyString_FromString("attr2");
                 attr = obj->ob_type->tp_getattro(obj, name);
                 if (attr == NULL && PyErr_ExceptionMatches(PyExc_AttributeError))
                 {
                     PyErr_Clear();
                 } else {
                     PyErr_SetString(PyExc_ValueError,
                                     "tp_getattro should have raised");
                     return NULL;
                 }
                 Py_DECREF(name);
                 Py_RETURN_TRUE;
             '''
             ),
            ("get_foo", "METH_O",
             '''
             #if PY_MAJOR_VERSION > 2
             #define PyString_FromString PyUnicode_FromString
             #endif
             char* name = "foo";
             PyTypeObject *tp = Py_TYPE(args);
             PyObject *res;
             if (tp->tp_getattr != NULL) {
                res = (*tp->tp_getattr)(args, name);
             }
             else if (tp->tp_getattro != NULL) {
                 PyObject *w = PyString_FromString(name);
                 res = (*tp->tp_getattro)(args, w);
                 Py_DECREF(w);
             }
             else {
                 res = Py_None;
             }
             return res;
             '''),
           ("tp_iter", "METH_VARARGS",
            '''
                 PyTypeObject *type = (PyTypeObject *)PyTuple_GET_ITEM(args, 0);
                 PyObject *obj = PyTuple_GET_ITEM(args, 1);
                 if (!type->tp_iter)
                 {
                     PyErr_SetNone(PyExc_ValueError);
                     return NULL;
                 }
                 return type->tp_iter(obj);
             '''
             ),
           ("tp_iternext", "METH_VARARGS",
            '''
                 PyTypeObject *type = (PyTypeObject *)PyTuple_GET_ITEM(args, 0);
                 PyObject *obj = PyTuple_GET_ITEM(args, 1);
                 PyObject *result;
                 if (!type->tp_iternext)
                 {
                     PyErr_SetNone(PyExc_ValueError);
                     return NULL;
                 }
                 result = type->tp_iternext(obj);
                 /* In py3, returning NULL from tp_iternext means the iterator
                  * is exhausted */
                 if (!result && !PyErr_Occurred())
                     result = PyBytes_FromString("stop!");
                 return result;
             '''
             ),
           ("fetch_tp_bases", "METH_O",
            '''
                PyTypeObject *tp;
                tp = (PyTypeObject*)args;
                Py_INCREF(tp->tp_bases);
                return tp->tp_bases;
            '''
            ),
           ("test_flags", "METH_VARARGS",
            '''
                long long in_flag, my_flag;
                PyObject * obj;
                if (!PyArg_ParseTuple(args, "OL", &obj, &in_flag))
                    return NULL;
                if (!PyType_Check(obj))
                {
                    PyErr_SetString(PyExc_ValueError, "input must be type");
                    return NULL;
                }
                my_flag = ((PyTypeObject*)obj)->tp_flags;
                if ((my_flag & in_flag) != in_flag)
                    return PyLong_FromLong(-1);
                if (!PyType_CheckExact(obj)) {
                    if ((my_flag & Py_TPFLAGS_TYPE_SUBCLASS) == Py_TPFLAGS_TYPE_SUBCLASS)
                        return PyLong_FromLong(-2);
                }
                return PyLong_FromLong(0);
            '''),
            ("issubclass", "METH_VARARGS",
             """
                PyObject *x = NULL, *y = NULL;
                if (!PyArg_ParseTuple(args, "OO", &x, &y)) {
                    return NULL;
                }
                if (!PyType_Check(x) | !PyType_Check(y))
                    return PyLong_FromLong(42);
                int subtype = PyType_IsSubtype((PyTypeObject *) x, (PyTypeObject *) y);
                return PyLong_FromLong(subtype);
             """),
            ], prologue='''
            static Py_ssize_t last_ass_index = -999;
            static PyObject *
            sq_item(PyObject *self, Py_ssize_t i)
            {
                return PyLong_FromSsize_t(i);
            }
            static int
            sq_ass_item(PyObject *self, Py_ssize_t i, PyObject *v)
            {
                last_ass_index = i;
                return 0;
            }
            static Py_ssize_t
            sq_length(PyObject *self)
            {
                return 3;
            }
            PySequenceMethods probe_as_sequence;
            static PyTypeObject Probe_Type = {
                PyVarObject_HEAD_INIT(NULL, 0)
                "foo.Probe",
            };
            ''', more_init='''
                Probe_Type.tp_flags = Py_TPFLAGS_DEFAULT;
                Probe_Type.tp_as_sequence = &probe_as_sequence;
                probe_as_sequence.sq_length = sq_length;
                probe_as_sequence.sq_item = sq_item;
                probe_as_sequence.sq_ass_item = sq_ass_item;
                if (PyType_Ready(&Probe_Type) < 0) INITERROR;
            ''')
        # issue 5526: __getitem__/__setitem__/__delitem__ must adjust a
        # negative index with sq_length before handing it to the slot,
        # matching the C-level PySequence_GetItem path
        obj = module.make()
        assert obj[0] == 0
        assert obj[2] == 2
        # negative indices are normalized the same way through both paths
        assert obj[-1] == module.seq_getitem(obj, -1) == 2
        assert obj[-2] == module.seq_getitem(obj, -2) == 1
        # __setitem__ and __delitem__ normalize too
        obj[-1] = 0
        assert module.last_ass_index() == 2
        del obj[-2]
        assert module.last_ass_index() == 1

        assert module.test_type(type(None))

        class C:
            def __init__(self):
                self.attr1 = 123
        assert module.test_tp_getattro(C(), 123)

        class Passthrough(object):
            def __getattr__(self, name):
                return name

        obj = Passthrough()
        assert module.get_foo(obj) == 'foo'

        l = [1]
        it = module.tp_iter(list, l)
        assert type(it) is type(iter([]))
        assert module.tp_iternext(type(it), it) == 1
        assert module.tp_iternext(type(it), it) == b"stop!"
        #
        class LL(list):
            def __iter__(self):
                return iter(())
        ll = LL([1])
        it = module.tp_iter(list, ll)
        assert type(it) is type(iter([]))
        x = list(it)
        assert x == [1]

        class A(object):
            pass
        class B(object):
            pass
        class Cbases(A, B):
            pass
        bases = module.fetch_tp_bases(Cbases)
        assert bases == (A, B)

        # copied from object.h
        Py_TPFLAGS_LONG_SUBCLASS = (1<<24)
        Py_TPFLAGS_LIST_SUBCLASS = (1<<25)
        Py_TPFLAGS_TUPLE_SUBCLASS = (1<<26)
        Py_TPFLAGS_BYTES_SUBCLASS = (1<<27)
        Py_TPFLAGS_UNICODE_SUBCLASS = (1<<28)
        Py_TPFLAGS_DICT_SUBCLASS = (1<<29)
        Py_TPFLAGS_BASE_EXC_SUBCLASS = (1<<30)
        Py_TPFLAGS_TYPE_SUBCLASS = (1<<31)
        for t,f in ((int, Py_TPFLAGS_LONG_SUBCLASS),
                    (list, Py_TPFLAGS_LIST_SUBCLASS),
                    (tuple, Py_TPFLAGS_TUPLE_SUBCLASS),
                    (bytes, Py_TPFLAGS_BYTES_SUBCLASS),
                    (str, Py_TPFLAGS_UNICODE_SUBCLASS),
                    (dict, Py_TPFLAGS_DICT_SUBCLASS),
                    (Exception, Py_TPFLAGS_BASE_EXC_SUBCLASS),
                    (type, Py_TPFLAGS_TYPE_SUBCLASS),
                   ):
            assert module.test_flags(t, f) == 0
        class MyList(list):
            pass
        assert module.test_flags(MyList, Py_TPFLAGS_LIST_SUBCLASS) == 0

        # issue 3976
        class Base: pass
        class Asub(Base): pass
        class Bsub(Base): pass
        assert not issubclass(Bsub, Asub)
        assert not module.issubclass(Bsub, Asub)
        Bsub.__bases__ = (Asub,)
        assert issubclass(Bsub, Asub)
        assert module.issubclass(Bsub, Asub)

    def test_nb_int_float(self):
        module = self.import_extension('foo', [
            ("nb_int", "METH_VARARGS",
             '''
                 PyTypeObject *type = (PyTypeObject *)PyTuple_GET_ITEM(args, 0);
                 PyObject *obj = PyTuple_GET_ITEM(args, 1);
                 if (!type->tp_as_number ||
                     !type->tp_as_number->nb_int)
                 {
                     PyErr_SetNone(PyExc_ValueError);
                     return NULL;
                 }
                 return type->tp_as_number->nb_int(obj);
             '''
             ),
            ("nb_float", "METH_VARARGS",
             '''
                 PyTypeObject *type = (PyTypeObject *)PyTuple_GET_ITEM(args, 0);
                 PyObject *obj = PyTuple_GET_ITEM(args, 1);
                 if (!type->tp_as_number ||
                     !type->tp_as_number->nb_float)
                 {
                     PyErr_SetNone(PyExc_ValueError);
                     return NULL;
                 }
                 return type->tp_as_number->nb_float(obj);
             '''
             )
            ])
        assert module.nb_int(int, 10) == 10
        assert module.nb_int(float, -12.3) == -12
        raises(ValueError, module.nb_int, str, "123")
        class F(float):
            def __int__(self):
                return 666
        expected = float.__int__(F(-12.3))
        assert module.nb_int(float, F(-12.3)) == expected
        assert module.nb_int(F, F(-12.3)) == 666
        class A:
            pass
        raises(ValueError, module.nb_int, A, A())

        assert module.nb_float(int, 10) == 10.0
        assert module.nb_float(float, -12.3) == -12.3
        raises(ValueError, module.nb_float, str, "123")
        #
        # check that calling PyInt_Type->tp_as_number->nb_float(x)
        # does not invoke a user-defined __float__()
        class I(int):
            def __float__(self):
                return -55.55
        class F(float):
            def __float__(self):
                return -66.66
        assert float(I(10)) == -55.55
        assert float(F(10.5)) == -66.66
        assert module.nb_float(int, I(10)) == 10.0
        assert module.nb_float(float, F(10.5)) == 10.5
        # XXX but the subtype's tp_as_number->nb_float(x) should really invoke
        # the user-defined __float__(); it doesn't so far
        #assert module.nb_float(I, I(10)) == -55.55
        #assert module.nb_float(F, F(10.5)) == -66.66

    def test_tp_call_init(self):
        module = self.import_extension('foo', [
            ("tp_call", "METH_VARARGS",
             '''
                 PyTypeObject *type = (PyTypeObject *)PyTuple_GET_ITEM(args, 0);
                 PyObject *obj = PyTuple_GET_ITEM(args, 1);
                 PyObject *c_args = PyTuple_GET_ITEM(args, 2);
                 if (!type->tp_call)
                 {
                     PyErr_SetNone(PyExc_ValueError);
                     return NULL;
                 }
                 return type->tp_call(obj, c_args, NULL);
             '''
             ),
            ("tp_init", "METH_VARARGS",
             '''
                 PyTypeObject *type = (PyTypeObject *)PyTuple_GET_ITEM(args, 0);
                 PyObject *obj = PyTuple_GET_ITEM(args, 1);
                 PyObject *c_args = PyTuple_GET_ITEM(args, 2);
                 if (!type->tp_init)
                 {
                     PyErr_SetNone(PyExc_ValueError);
                     return NULL;
                 }
                 if (type->tp_init(obj, c_args, NULL) < 0)
                     return NULL;
                 Py_INCREF(Py_None);
                 return Py_None;
             '''
             )
            ])
        class C:
            def __call__(self, *args):
                return args
        ret = module.tp_call(C, C(), ('x', 2))
        assert ret == ('x', 2)
        class D(type):
            def __call__(self, *args):
                return "foo! %r" % (args,)
        typ1 = D('d', (), {})
        #assert module.tp_call(D, typ1, ()) == "foo! ()" XXX not working so far
        assert isinstance(module.tp_call(type, typ1, ()), typ1)

        x = [42]
        assert module.tp_init(list, x, ("hi",)) is None
        assert x == ["h", "i"]
        class LL(list):
            def __init__(self, *ignored):
                raise Exception
        x = LL.__new__(LL)
        assert module.tp_init(list, x, ("hi",)) is None
        assert x == ["h", "i"]

        init_called = []
        class CALL(object):
            def __init__(self):
                init_called.append(42)
        x = object.__new__(CALL)
        x.__init__()
        module.tp_init(CALL, x, ())
        assert len(init_called) == 2, '%s' % len(init_called)

    def test_mp_subscript_ass_subscript(self):
        module = self.import_extension('foo', [
           ("new_obj", "METH_NOARGS",
            '''
                PyObject *obj;
                obj = PyObject_GC_New(PyObject, &Foo_Type);
                PyObject_GC_Track(obj);
                return obj;
            '''
            ),
           ("new_heap_obj", "METH_NOARGS",
            '''
                return PyObject_CallNoArgs(HeapFoo_Type);
            '''
            )], prologue='''
            #if PY_MAJOR_VERSION > 2
            #define PyString_FromString PyBytes_FromString
            #define PyInt_Check PyLong_Check
            #endif
            static PyObject*
            mp_subscript(PyObject *self, PyObject *key)
            {
                return Py_BuildValue("i", 42);
            }
            static int
            mp_ass_subscript(PyObject *self, PyObject *key, PyObject *value)
            {
                if (PyInt_Check(key)) {
                    PyErr_SetNone(PyExc_ZeroDivisionError);
                    return -1;
                }
                return 0;
            }
            static PyObject*
            sq_item(PyObject *self, Py_ssize_t i)
            {
                return Py_BuildValue("s", "sq_item_called");
            }
            static int
            sq_ass_item(PyObject *self, Py_ssize_t i, PyObject *value)
            {
                PyErr_SetString(PyExc_ValueError, "sq_ass_item called");
                return -1;
            }
            static int
            foo_traverse(PyObject *self, visitproc visit, void *arg)
            {
                return 0;
            }
            static int
            foo_clear(PyObject *self)
            {
                return 0;
            }
            PyMappingMethods tp_as_mapping;
            PySequenceMethods tp_as_sequence;
            static PyTypeObject Foo_Type = {
                PyVarObject_HEAD_INIT(NULL, 0)
                "foo.foo",
            };
            /* Same four slot functions, but wired up on a heap type built
               via PyType_FromSpec -- like Cython does for a cdef class
               defining both __getitem__ and __setitem__. */
            static PyType_Slot HeapFoo_slots[] = {
                {Py_mp_subscript, (void*)mp_subscript},
                {Py_mp_ass_subscript, (void*)mp_ass_subscript},
                {Py_sq_item, (void*)sq_item},
                {Py_sq_ass_item, (void*)sq_ass_item},
                {0, 0},
            };
            static PyType_Spec HeapFoo_spec = {
                "foo.HeapFoo",
                sizeof(PyObject),
                0,
                Py_TPFLAGS_DEFAULT,
                HeapFoo_slots,
            };
            static PyObject *HeapFoo_Type;
            ''', more_init = '''
                Foo_Type.tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HAVE_GC;
                Foo_Type.tp_as_mapping = &tp_as_mapping;
                Foo_Type.tp_as_sequence = &tp_as_sequence;
                Foo_Type.tp_traverse = foo_traverse;
                Foo_Type.tp_clear = foo_clear;
                tp_as_mapping.mp_subscript = (binaryfunc)mp_subscript;
                tp_as_mapping.mp_ass_subscript = mp_ass_subscript;
                tp_as_sequence.sq_item = sq_item;
                tp_as_sequence.sq_ass_item = sq_ass_item;
                if (PyType_Ready(&Foo_Type) < 0) INITERROR;
                HeapFoo_Type = PyType_FromSpec(&HeapFoo_spec);
                if (HeapFoo_Type == NULL) INITERROR;
                /* Cython calls PyType_Modified() after attaching a type
                   from its cross-module "common types" cache -- a
                   legitimate, documented pattern. This must not disturb
                   the mapping-vs-sequence precedence of __getitem__/
                   __setitem__ established by PyType_Ready/PyType_FromSpec. */
                PyType_Modified(&Foo_Type);
                PyType_Modified((PyTypeObject*)HeapFoo_Type);
            ''')
        obj = module.new_obj()
        assert obj[100] == 42
        raises(TypeError, "obj.__getitem__(100, 101)")
        raises(TypeError, "obj.__getitem__(100, a=42)")

        obj = module.new_obj()
        raises(ZeroDivisionError, obj.__setitem__, 5, None)
        res = obj.__setitem__('foo', None)
        assert res is None

        # prefer the mapping slot over the sequence slot
        obj = module.new_obj()
        assert obj['a'] == 42
        obj['a'] = 1  # must not raise (would raise ValueError if sq_ass_item won)

        # same check, but on a heap type built via PyType_FromSpec
        obj = module.new_heap_obj()
        assert obj['a'] == 42
        obj['a'] = 1

    def test_sq_contains_ass_item(self):
        module = self.import_extension('foo', [
           ("new_obj", "METH_NOARGS",
            '''
                PyObject *obj;
                obj = PyObject_New(PyObject, &Foo_Type);
                return obj;
            '''
            )], prologue='''
            #if PY_MAJOR_VERSION > 2
            #define PyInt_Check PyLong_Check
            #define PyInt_AsLong PyLong_AsLong
            #endif
            static int
            sq_contains(PyObject *self, PyObject *value)
            {
                return 42;
            }
            static int
            sq_ass_item(PyObject *self, Py_ssize_t i, PyObject *o)
            {
                int expected;
                if (o == NULL)              // delitem
                    expected = (i == 12);
                else                        // setitem
                    expected = (i == 10 && PyInt_Check(o) && PyInt_AsLong(o) == 42);
                if (!expected) {
                    PyErr_SetString(PyExc_ValueError, "test failed");
                    return -1;
                }
                return 0;
            }
            PySequenceMethods tp_as_sequence;
            static PyTypeObject Foo_Type = {
                PyVarObject_HEAD_INIT(NULL, 0)
                "foo.foo",
            };
            ''', more_init='''
                Foo_Type.tp_flags = Py_TPFLAGS_DEFAULT;
                Foo_Type.tp_as_sequence = &tp_as_sequence;
                tp_as_sequence.sq_contains = sq_contains;
                tp_as_sequence.sq_ass_item = sq_ass_item;
                if (PyType_Ready(&Foo_Type) < 0) INITERROR;
            ''')
        obj = module.new_obj()
        res = "foo" in obj
        assert res is True

        obj = module.new_obj()
        obj[10] = 42
        raises(ValueError, "obj[10] = 43")
        raises(ValueError, "obj[11] = 42")
        del obj[12]
        raises(ValueError, "del obj[13]")

    def test_gen_tp_iter(self):
        """
        module = self.import_extension('foo', [
           ("gen_tp_iternext", "METH_VARARGS",
            '''
                 PyObject *obj = PyTuple_GET_ITEM(args, 0);
                 iternextfunc next = Py_TYPE(obj)->tp_iternext;
                 PyObject *result = next(obj);
                 /* In py3, returning NULL from tp_iternext means the iterator
                  * is exhausted, and the result is given in a StopIteration object */
                 if (!result) {
                     if (!PyErr_Occurred()) {
                         PyErr_SetString(PyExc_AssertionError, "No StopIteration with NULL return value");
                         return NULL;
                     }

                     PyObject *ptype, *pvalue, *ptraceback;
                     PyErr_Fetch(&ptype, &pvalue, &ptraceback);
                     if (PyErr_GivenExceptionMatches(pvalue, PyExc_StopIteration)) {
                         result = PyObject_GetAttrString(pvalue, "value");
                         Py_XDECREF(pvalue);
                     }
                     else {
                         result = pvalue;
                     }
                     Py_XDECREF(ptype);
                     Py_XDECREF(ptraceback);
                 }
                 return result;
             '''
             )
            ])

        def generator():
            yield 1
            return 3

        gen = generator()
        assert module.gen_tp_iternext(gen) == 1
        assert module.gen_tp_iternext(gen) == 3
        """

    def test_intlike(self):
        module = self.import_extension('foo', [
            ("newInt", "METH_VARARGS",
             """
                IntLikeObject *intObj;
                long intval;

                if (!PyArg_ParseTuple(args, "i", &intval))
                    return NULL;

                intObj = PyObject_New(IntLikeObject, &IntLike_Type);
                if (!intObj) {
                    return NULL;
                }

                intObj->value = intval;
                return (PyObject *)intObj;
             """),
            ("check", "METH_VARARGS", """
                IntLikeObject *intObj;
                int intval, isint;

                if (!PyArg_ParseTuple(args, "i", &intval))
                    return NULL;
                intObj = PyObject_New(IntLikeObject, &IntLike_Type);
                if (!intObj) {
                    return NULL;
                }
                intObj->value = intval;
                isint = PyNumber_Check((PyObject*)intObj);
                Py_DECREF((PyObject*)intObj);
                return PyLong_FromLong(isint);
            """),
            ("newIntMath", "METH_VARARGS",
             """
                IntLikeObjectMath *intObj;
                long intval;

                if (!PyArg_ParseTuple(args, "l", &intval))
                    return NULL;

                intObj = PyObject_New(IntLikeObjectMath, &IntLike_Type_Math);
                if (!intObj) {
                    return NULL;
                }

                intObj->ival = intval;
                return (PyObject *)intObj;
             """),
             ("newIntNoOp", "METH_VARARGS",
             """
                IntLikeObjectNoOp *intObjNoOp;
                long intval;

                if (!PyArg_ParseTuple(args, "l", &intval))
                    return NULL;

                intObjNoOp = PyObject_New(IntLikeObjectNoOp, &IntLike_Type_NoOp);
                if (!intObjNoOp) {
                    return NULL;
                }

                intObjNoOp->ival = intval;
                return (PyObject *)intObjNoOp;
             """)
            ], prologue= """
            #include <math.h>
            typedef struct
            {
                PyObject_HEAD
                int value;
            } IntLikeObject;

            static int
            intlike_nb_bool(PyObject *o)
            {
                IntLikeObject *v = (IntLikeObject*)o;
                if (v->value == -42) {
                    PyErr_SetNone(PyExc_ValueError);
                    return -1;
                }
                /* Returning -1 should be for exceptions only! */
                return v->value;
            }

            static PyObject*
            intlike_nb_int(PyObject* o)
            {
                IntLikeObject *v = (IntLikeObject*)o;
                return PyLong_FromLong(v->value);
            }

            PyTypeObject IntLike_Type = {
                PyVarObject_HEAD_INIT(NULL, 0)
                /*tp_name*/             "IntLike",
                /*tp_basicsize*/        sizeof(IntLikeObject),
            };
            static PyNumberMethods intlike_as_number;

            #if PY_MAJOR_VERSION > 2
            #define PyInt_Check PyLong_Check
            #define PyInt_AsLong PyLong_AsLong
            #define PyInt_FromLong PyLong_FromLong
            #endif
            typedef struct
            {
                PyObject_HEAD
                long ival;
            } IntLikeObjectMath;
            static PyObject *
            intlike_nb_add(PyObject *self, PyObject *other)
            {
                long val2, val1 = ((IntLikeObjectMath *)(self))->ival;
                if (PyInt_Check(other)) {
                  long val2 = PyInt_AsLong(other);
                  return PyInt_FromLong(val1+val2);
                }

                val2 = ((IntLikeObjectMath *)(other))->ival;
                return PyInt_FromLong(val1+val2);
            }

            static PyObject *
            intlike_nb_pow(PyObject *self, PyObject *other, PyObject * z)
            {
                long val2, val1 = ((IntLikeObjectMath *)(self))->ival;
                if (PyInt_Check(other)) {
                  long val2 = PyInt_AsLong(other);
                  return PyInt_FromLong(val1+val2);
                }

                val2 = ((IntLikeObjectMath *)(other))->ival;
                return PyInt_FromLong((int)pow(val1,val2));
             }

            PyTypeObject IntLike_Type_Math = {
                PyVarObject_HEAD_INIT(NULL, 0)
                /*tp_name*/             "IntLike",
                /*tp_basicsize*/        sizeof(IntLikeObjectMath),
            };
            static PyNumberMethods intlike_as_number_math;

            typedef struct
            {
                PyObject_HEAD
                long ival;
            } IntLikeObjectNoOp;

            PyTypeObject IntLike_Type_NoOp = {
                PyVarObject_HEAD_INIT(NULL, 0)
                /*tp_name*/             "IntLikeNoOp",
                /*tp_basicsize*/        sizeof(IntLikeObjectNoOp),
            };
            """, more_init="""
            IntLike_Type.tp_flags |= Py_TPFLAGS_DEFAULT;
            IntLike_Type.tp_as_number = &intlike_as_number;
            intlike_as_number.nb_bool = intlike_nb_bool;
            intlike_as_number.nb_int = intlike_nb_int;
            PyType_Ready(&IntLike_Type);

            IntLike_Type_Math.tp_as_number = &intlike_as_number_math;
            IntLike_Type_Math.tp_flags |= Py_TPFLAGS_DEFAULT;
            intlike_as_number_math.nb_add = intlike_nb_add;
            intlike_as_number_math.nb_power = intlike_nb_pow;
            if (PyType_Ready(&IntLike_Type_Math) < 0) INITERROR;
            IntLike_Type_NoOp.tp_flags |= Py_TPFLAGS_DEFAULT;
            if (PyType_Ready(&IntLike_Type_NoOp) < 0) INITERROR;
            """)
        assert not bool(module.newInt(0))
        assert bool(module.newInt(1))
        raises(SystemError, bool, module.newInt(-1))
        raises(ValueError, bool, module.newInt(-42))
        val = module.check(10);
        assert val == 1

        a = module.newIntMath(1)
        b = module.newIntMath(2)
        c = 3
        d = module.newIntNoOp(4)
        assert (a + b) == 3
        assert (b + c) == 5
        assert (d + a) == 5
        assert pow(d,b) == 16

    def test_app_subclass_of_c_type(self):
        import sys
        module = self.import_module(name='foo')
        size = module.size_of_instances(module.fooType)
        class f1(object):
            pass
        class f2(module.fooType):
            pass
        class bar(f1, f2):
            pass
        class foo(f2, f1):
            pass

        x = foo()
        assert bar.__base__ is f2
        # On cpython, the size changes.
        if '__pypy__' in sys.builtin_module_names:
            assert module.size_of_instances(bar) == size
        else:
            assert module.size_of_instances(bar) >= size
        assert module.size_of_instances(foo) == module.size_of_instances(bar)

    def test_app_cant_subclass_two_types(self):
        import sys
        if sys.version_info < (2, 7, 9):
            skip("crashes on CPython (2.7.5 crashes, 2.7.9 is ok)")
        module = self.import_module(name='foo')
        try:
            class bar(module.fooType, module.UnicodeSubtype):
                pass
        except TypeError as e:
            import sys
            if '__pypy__' in sys.builtin_module_names:
                assert 'instance layout conflicts in multiple inheritance' in str(e)

            else:
                assert 'instance lay-out conflict' in str(e)
        else:
            raise AssertionError("did not get TypeError!")

    def test_tp_call_reverse(self):
        module = self.import_extension('foo', [
           ("new_obj_callrev", "METH_NOARGS",
            '''
                PyObject *obj;
                obj = PyObject_New(PyObject, &Foo_Type_CallRev);
                return obj;
            '''
            ),
           ("getMetaClass", "METH_NOARGS",
            '''
                Py_INCREF(&FooType_Type);
                return (PyObject *)&FooType_Type;
            '''
            ),
           ("get_type_mi1", "METH_NOARGS",
            '''
                Py_INCREF(&Foo_Type_MI1);
                return (PyObject *)&Foo_Type_MI1;
            '''
            ), ("forty_two", "METH_O",
            '''
                return PyInt_FromLong(42);
            '''
            ),
           ("new_obj_doc", "METH_NOARGS",
            '''
                PyObject *obj;
                obj = PyObject_New(PyObject, &Foo_Type_Doc);
                return obj;
            '''
            ),
           ("new_obj_subclass", "METH_NOARGS",
            '''
                PyObject *obj;
                obj = PyObject_New(PyObject, &Foo_Type_Subclass);
                return obj;
            '''
            ),
            ("has_tp_call", "METH_O",
             """
                return PyBool_FromLong((Py_TYPE(args)->tp_call != NULL));
             """
            )], prologue='''
            #if PY_MAJOR_VERSION > 2
            #define PyInt_FromLong PyLong_FromLong
            #endif
            static PyObject *
            my_tp_call(PyObject *self, PyObject *args, PyObject *kwds)
            {
                return PyLong_FromLong(42);
            }
            static PyTypeObject Foo_Type_CallRev = {
                PyVarObject_HEAD_INIT(NULL, 0)
                "foo.foo",
            };
            static PyTypeObject FooType_Type = {
                PyVarObject_HEAD_INIT(NULL, 0)
                "foo.Type",
            };
            static PyTypeObject Foo_Type_MI1 = {
                PyVarObject_HEAD_INIT(NULL, 0)
                "foo.foo",
            };
            static PyObject *dummy_new(PyTypeObject *t, PyObject *a,
                                       PyObject *k)
            {
                abort();   /* never actually called in CPython */
            }
            static PyTypeObject Foo_Type_Doc = {
                PyVarObject_HEAD_INIT(NULL, 0)
                "foo.foo",
                sizeof(PyObject),
            };
            static PyTypeObject Foo_Type_Subclass = {
                PyVarObject_HEAD_INIT(NULL, 0)
                "foo.foo",
            };
            static PyTypeObject Base_Type = {
                PyVarObject_HEAD_INIT(NULL, 0)
                "foo.base",
            };
            ''', more_init='''
                Foo_Type_CallRev.tp_flags = Py_TPFLAGS_DEFAULT;
                Foo_Type_CallRev.tp_call = &my_tp_call;
                if (PyType_Ready(&Foo_Type_CallRev) < 0) INITERROR;

                FooType_Type.tp_flags = Py_TPFLAGS_DEFAULT;
                FooType_Type.tp_base = &PyType_Type;
                if (PyType_Ready(&FooType_Type) < 0) INITERROR;

                Foo_Type_MI1.tp_base = (PyTypeObject *)PyExc_Exception;
                Foo_Type_MI1.tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE;
                Foo_Type_MI1.tp_new = dummy_new;
                if (PyType_Ready(&Foo_Type_MI1) < 0) INITERROR;

                Foo_Type_Doc.tp_flags = Py_TPFLAGS_DEFAULT;
                Foo_Type_Doc.tp_doc = "";
                if (PyType_Ready(&Foo_Type_Doc) < 0) INITERROR;

                /* Base_Type is never readied directly: PyType_Ready must
                   ready tp_base first, like CPython (seen with pywin32) */
                Base_Type.tp_flags = Py_TPFLAGS_DEFAULT;
                Foo_Type_Subclass.tp_base = &Base_Type;
                if (PyType_Ready(&Foo_Type_Subclass) < 0) INITERROR;
            ''')
        x = module.new_obj_callrev()
        assert x() == 42
        assert x(4, bar=5) == 42

        FooType = module.getMetaClass()
        if not self.runappdirect:
            self._check_type_object(FooType)

        # 2 vs 3 shenanigans to declare
        # class X(object, metaclass=FooType): pass
        X = FooType('X', (object,), {})

        X()

        Foo = module.get_type_mi1()
        class A(Foo, SyntaxError):
            pass
        assert A.__base__ is SyntaxError
        A(42)    # assert is not aborting

        class Bar(Exception):
            __new__ = module.forty_two

        class B(Bar, SyntaxError):
            pass

        assert B() == 42

        # aaaaa even more hackiness
        class C(A):
            pass
        C(42)   # assert is not aborting

        obj = module.new_obj_doc()
        assert type(obj).__doc__ is None

        # CPython allows static types to subclass base classes without
        # the Py_TPFLAGS_BASETYPE flag
        obj = module.new_obj_subclass()
        assert str(type(obj).mro()) == "[<class 'foo.foo'>, <class 'foo.base'>, <class 'object'>]"
        assert type(type(obj).__base__) is type
        # Make sure tp_call is not initialized
        class Cnocall: pass
        assert not module.has_tp_call(obj)
        assert module.has_tp_call(module.new_obj_subclass)
        assert not module.has_tp_call(Cnocall())

    def test_multiple_inheritance3(self):
        module = self.import_extension('foo', [
           ("new_obj_small_basicsize", "METH_NOARGS",
            '''
                /* Simulate pybind11: instance struct is PyObject_HEAD + one ptr,
                   which is << sizeof(PyHeapTypeObject). */
                typedef struct { PyObject_HEAD void *extra; } SmallInst;
                Py_ssize_t inst_size = (Py_ssize_t)sizeof(SmallInst);

                PyTypeObject *B1, *B2, *B12;
                B1  = (PyTypeObject*)PyType_Type.tp_alloc(&PyType_Type, 0);
                B2  = (PyTypeObject*)PyType_Type.tp_alloc(&PyType_Type, 0);
                B12 = (PyTypeObject*)PyType_Type.tp_alloc(&PyType_Type, 0);

                PyObject *n1  = PyUnicode_FromString("B1");
                PyObject *n2  = PyUnicode_FromString("B2");
                PyObject *n12 = PyUnicode_FromString("B12");

                B1->tp_name  = "B1";
                B2->tp_name  = "B2";
                B12->tp_name = "B12";

                B1->tp_basicsize  = inst_size;
                B2->tp_basicsize  = inst_size;
                B12->tp_basicsize = inst_size;

                ((PyHeapTypeObject*)B1)->ht_name  = n1;
                ((PyHeapTypeObject*)B2)->ht_name  = n2;
                ((PyHeapTypeObject*)B12)->ht_name = n12;
                ((PyHeapTypeObject*)B1)->ht_qualname  = n1;
                ((PyHeapTypeObject*)B2)->ht_qualname  = n2;
                ((PyHeapTypeObject*)B12)->ht_qualname = n12;

                B1->tp_flags  = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE | Py_TPFLAGS_HEAPTYPE;
                B2->tp_flags  = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE | Py_TPFLAGS_HEAPTYPE;
                B12->tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HEAPTYPE;

                B12->tp_base  = B1;
                B12->tp_bases = PyTuple_Pack(2, B1, B2);

                if (PyType_Ready(B1)  < 0) return NULL;
                if (PyType_Ready(B2)  < 0) return NULL;
                if (PyType_Ready(B12) < 0) return NULL;

                PyObject *obj = PyObject_New(PyObject, B12);
                return obj;
            '''
            ),
           ("get_bases", "METH_NOARGS",
            '''
                /* Simulate two independent pybind11-style types: both have the
                   same tp_basicsize (larger than PyObject but smaller than
                   PyHeapTypeObject), both inherit from the same base. */
                typedef struct { PyObject_HEAD void *holder; } PybindInst;
                Py_ssize_t inst_size = (Py_ssize_t)sizeof(PybindInst);

                /* Shared object base (analogous to pybind11_object). */
                PyTypeObject *ObjBase;
                ObjBase = (PyTypeObject*)PyType_Type.tp_alloc(&PyType_Type, 0);
                PyObject *nobj = PyUnicode_FromString("ObjBase");
                ObjBase->tp_name = "ObjBase";
                ObjBase->tp_basicsize = inst_size;
                ((PyHeapTypeObject*)ObjBase)->ht_name = nobj;
                ((PyHeapTypeObject*)ObjBase)->ht_qualname = nobj;
                ObjBase->tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE | Py_TPFLAGS_HEAPTYPE;
                if (PyType_Ready(ObjBase) < 0) return NULL;

                PyTypeObject *B1, *B2;
                B1 = (PyTypeObject*)PyType_Type.tp_alloc(&PyType_Type, 0);
                B2 = (PyTypeObject*)PyType_Type.tp_alloc(&PyType_Type, 0);

                PyObject *n1 = PyUnicode_FromString("B1");
                PyObject *n2 = PyUnicode_FromString("B2");
                B1->tp_name = "B1";
                B2->tp_name = "B2";
                B1->tp_basicsize = inst_size;
                B2->tp_basicsize = inst_size;
                ((PyHeapTypeObject*)B1)->ht_name = n1;
                ((PyHeapTypeObject*)B2)->ht_name = n2;
                ((PyHeapTypeObject*)B1)->ht_qualname = n1;
                ((PyHeapTypeObject*)B2)->ht_qualname = n2;
                B1->tp_base = ObjBase; Py_INCREF(ObjBase);
                B2->tp_base = ObjBase; Py_INCREF(ObjBase);
                B1->tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE | Py_TPFLAGS_HEAPTYPE;
                B2->tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE | Py_TPFLAGS_HEAPTYPE;
                if (PyType_Ready(B1) < 0) return NULL;
                if (PyType_Ready(B2) < 0) return NULL;

                return PyTuple_Pack(2, B1, B2);
            '''
            ),
           ("new_obj", "METH_NOARGS",
            '''
                PyObject *obj;
                PyTypeObject *Base1, *Base2, *Base12;
                Base1 =  (PyTypeObject*)PyType_Type.tp_alloc(&PyType_Type, 0);
                Base2 =  (PyTypeObject*)PyType_Type.tp_alloc(&PyType_Type, 0);
                Base12 =  (PyTypeObject*)PyType_Type.tp_alloc(&PyType_Type, 0);
                Base1->tp_name = "Base1";
                Base2->tp_name = "Base2";
                Base12->tp_name = "Base12";
                Base1->tp_basicsize = sizeof(PyHeapTypeObject);
                Base2->tp_basicsize = sizeof(PyHeapTypeObject);
                Base12->tp_basicsize = sizeof(PyHeapTypeObject);
                PyObject * dummyname = PyUnicode_FromString("dummy name");
                ((PyHeapTypeObject*)Base1)->ht_qualname = dummyname;
                ((PyHeapTypeObject*)Base2)->ht_qualname = dummyname;
                ((PyHeapTypeObject*)Base12)->ht_qualname = dummyname;
                ((PyHeapTypeObject*)Base1)->ht_name = PyUnicode_FromString("Base1");
                ((PyHeapTypeObject*)Base2)->ht_name = PyUnicode_FromString("Base2");
                ((PyHeapTypeObject*)Base12)->ht_name = PyUnicode_FromString("Base12");
                Base1->tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE | Py_TPFLAGS_HEAPTYPE;
                Base2->tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE | Py_TPFLAGS_HEAPTYPE;
                Base12->tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HEAPTYPE;
                Base12->tp_base = Base1;
                Base12->tp_bases = PyTuple_Pack(2, Base1, Base2);
                Base12->tp_doc = "The Base12 type or object";
                if (PyType_Ready(Base1) < 0) return NULL;
                if (PyType_Ready(Base2) < 0) return NULL;
                if (PyType_Ready(Base12) < 0) return NULL;
                obj = PyObject_New(PyObject, Base12);
                return obj;
            '''
            ),
            ("test_getslot", "METH_O",
            '''
                PyTypeObject *typ = (PyTypeObject *)PyObject_Type(args);
                if (! PyType_HasFeature(typ, Py_TPFLAGS_HEAPTYPE) ) {
                    return PyLong_FromLong(-1);
                }
                void * tp_bases = PyType_GetSlot(typ, Py_tp_bases);
                long eq = (tp_bases == (void*)typ->tp_bases);
                return PyLong_FromLong(eq);
            '''),
            ("test_tp_new", "METH_NOARGS",
            '''
               newfunc tp_new = PyType_GetSlot(&PyLong_Type, Py_tp_new);
               if (PyLong_Type.tp_new != tp_new) {
                   PyErr_SetString(PyExc_AssertionError, "mismatch: tp_new of long");
                   return NULL;
               }
               Py_RETURN_NONE;
            '''),
            ("test_nb_add", "METH_NOARGS",
            '''
               binaryfunc nb_add = PyType_GetSlot(&PyLong_Type, Py_nb_add);
               if (PyLong_Type.tp_as_number->nb_add != nb_add) {
                   PyErr_SetString(PyExc_AssertionError, "mismatch: nb_add of long");
                   return NULL;
               }
               Py_RETURN_NONE;
            '''),
            ("test_zero", "METH_NOARGS",
            '''
                binaryfunc nb_add = PyType_GetSlot(&PyLong_Type, 0);
                if (nb_add != NULL) {
                    PyErr_SetString(PyExc_AssertionError,
                             "PyType_GetSlot should not succeed");
                }
                return NULL;
            '''),
            ])
        obj = module.new_obj()
        assert 'Base12' in str(obj)
        assert type(obj).__doc__ == "The Base12 type or object"
        assert obj.__doc__ == "The Base12 type or object"
        assert module.test_getslot(obj) == 1
        module.test_tp_new()
        module.test_nb_add()
        with raises(SystemError):
            module.test_zero()

        # Regression test: two manually-allocated heap types whose tp_basicsize
        # is smaller than sizeof(PyHeapTypeObject) (as pybind11 does) must be
        # combinable in multiple inheritance when they share the same
        # tp_basicsize, because there is no actual instance-layout conflict.
        obj = module.new_obj_small_basicsize()
        assert 'B12' in str(obj)

        # Regression test: Python code must be able to create a class that
        # inherits from two cpytype bases that share the same solid base
        # (i.e. have equivalent layouts), as pybind11 does with Base1/Base2.
        # The previous fix (issue 5481) only covered the case where the new
        # type itself was a cpytype (created via PyType_Ready); this covers
        # the Python-level "class MI1(B1, B2):" case.
        B1, B2 = module.get_bases()
        # This must not raise "instance layout conflicts in multiple inheritance"
        class MI1(B1, B2):
            pass
        obj = MI1()
        assert isinstance(obj, B1)
        assert isinstance(obj, B2)

    def test_getattr_getattro(self):
        module = self.import_module(name='foo')
        assert module.gettype2.dcba == b'getattro:dcba'
        assert (type(module.gettype2).__getattribute__(module.gettype2, 'dcBA')
            == b'getattro:dcBA')
        assert module.gettype1.abcd == b'getattr:abcd'
        # GetType1 objects have a __getattribute__ method, but this
        # doesn't call tp_getattr at all, also on CPython
        raises(AttributeError, type(module.gettype1).__getattribute__,
                               module.gettype1, 'dcBA')
        # tp_getattro shows up as __getattribute__ only.  CPython's slotdef
        # for __getattr__/tp_getattro has a NULL wrapper, so no descriptor is
        # added, and a failed lookup calls tp_getattro exactly once instead of
        # calling it again through a __getattr__ fallback.
        assert '__getattribute__' in type(module.gettype2).__dict__
        assert '__getattr__' not in type(module.gettype2).__dict__
        before = module.gettype2_getattro_calls()
        raises(AttributeError, getattr, module.gettype2, 'missing')
        assert module.gettype2_getattro_calls() - before == 1
        # GetType3 also exposes its __getattr__ as a tp_methods entry, the way
        # Cython does, so the descriptor is there and carries the docstring.
        # tp_getattro still owns the protocol: it calls __getattr__ itself, and
        # the interpreter must not call it a second time.
        assert (type(module.gettype3).__dict__['__getattr__'].__doc__
                == "GetType3.__getattr__ docstring")
        before = module.gettype3_getattr_calls()
        raises(AttributeError, getattr, module.gettype3, 'missing')
        assert module.gettype3_getattr_calls() - before == 1

    def test_multiple_inheritance_tp_basicsize(self):
        module = self.import_module(name='issue2482')

        class PyBase(object):
            pass

        basesize = module.get_basicsize(PyBase)

        CBase = module.issue2482_object
        class A(CBase, PyBase):
            def __init__(self, i):
                CBase.__init__(self)
                PyBase.__init__(self)

        class B(PyBase, CBase):
            def __init__(self, i):
                PyBase.__init__(self)
                CBase.__init__(self)

        Asize = module.get_basicsize(A)
        Bsize = module.get_basicsize(B)
        assert Asize == Bsize
        assert Asize > basesize

    def test_getset(self):
        module = self.import_extension('foo', [
           ("get_instance", "METH_NOARGS",
            '''
                return PyObject_New(PyObject, &Foo_Type);
            '''
            ), ("get_number", "METH_NOARGS",
            '''
                return PyInt_FromLong(my_global_number);
            '''
            ),
            ("getset_type", "METH_NOARGS",
            """
            PyObject *ret = PyType_FromSpec(&test_spec);
            return ret;
            """),
            ("negative_dictoffset", "METH_NOARGS",
            """
                    return PyType_FromSpec(&HeapCTypeWithNegativeDict_spec);
            """),
            ('newexc', 'METH_NOARGS',
             """
                PyObject *YaraWarningError = PyErr_NewException("foo.YaraWarningError", PyExc_Exception, NULL);

                PyTypeObject *YaraWarningError_type = (PyTypeObject *) YaraWarningError;
                PyObject* descr = PyDescr_NewGetSet(YaraWarningError_type,
                                                    YaraWarningError_getsetters);
                if (PyDict_SetItem(YaraWarningError_type->tp_dict,
                                   PyDescr_NAME(descr), descr) < 0) {
                    Py_DECREF(descr);
                    return NULL;
                }
                return YaraWarningError;
            """),
            ], prologue='''
            #if PY_MAJOR_VERSION > 2
            #define PyInt_FromLong PyLong_FromLong
            #define PyInt_AsLong PyLong_AsLong
            #endif
            static long my_global_number;
            static PyTypeObject Foo_Type = {
                PyVarObject_HEAD_INIT(NULL, 0)
                "foo.foo",
            };
            static PyObject *bar_get(PyObject *foo, void *closure)
            {
                return PyInt_FromLong(1000 + (long)closure);
            }
            static PyObject *baz_get(PyObject *foo, void *closure)
            {
                return PyInt_FromLong(2000 + (long)closure);
            }
            static int baz_set(PyObject *foo, PyObject *x, void *closure)
            {
                if (x != NULL)
                    my_global_number = 3000 + (long)closure + PyInt_AsLong(x);
                else
                    my_global_number = 4000 + (long)closure;
                return 0;
            }
            static PyGetSetDef foo_getset[] = {
                { "bar", bar_get, NULL, "mybardoc", (void *)42 },
                { "baz", baz_get, baz_set, "mybazdoc", (void *)43 },
                { NULL }
            };

            typedef struct {
                PyObject_HEAD
            } Test;

            static int test_init(PyObject *self, PyObject *args, PyObject *kwd) { return 0; }
            static PyObject *test_getter(PyObject *self, void* payload) { return PyLong_FromLong(123); }

            static PyGetSetDef test_getset[] = {
                { "prop", test_getter, NULL, "A docstring", NULL },
                {NULL, NULL, NULL, NULL, NULL }
            };

            static PyType_Slot test_slots[] = {
                { Py_tp_init, test_init },
                { Py_tp_getset, test_getset },
                { 0, NULL }
            };

            static PyType_Spec test_spec = {
                .name = "Test",
                .flags = Py_TPFLAGS_DEFAULT,
                .slots = test_slots,
                .basicsize = (int) sizeof(Test),
                .itemsize = 0
            };

            #include <structmember.h>
            typedef struct {
                PyObject_HEAD
                PyObject *dict;
            } HeapCTypeWithDictObject;

            static void
            heapctypewithdict_dealloc(HeapCTypeWithDictObject* self)
            {

                PyTypeObject *tp = Py_TYPE(self);
                Py_XDECREF(self->dict);
                PyObject_Free(self);
                Py_DECREF(tp);
            }

            static PyGetSetDef heapctypewithdict_getsetlist[] = {
                {"__dict__", PyObject_GenericGetDict, PyObject_GenericSetDict},
                {NULL} /* Sentinel */
            };

            static struct PyMemberDef heapctypewithnegativedict_members[] = {
                {"dictobj", T_OBJECT, offsetof(HeapCTypeWithDictObject, dict)},
                {"__dictoffset__", T_PYSSIZET, -(Py_ssize_t)sizeof(void*), READONLY},
                {NULL} /* Sentinel */
            };

            static PyType_Slot HeapCTypeWithNegativeDict_slots[] = {
                {Py_tp_members, heapctypewithnegativedict_members},
                {Py_tp_getset, heapctypewithdict_getsetlist},
                {Py_tp_dealloc, heapctypewithdict_dealloc},
                {0, 0},
            };

            static PyType_Spec HeapCTypeWithNegativeDict_spec = {
                "_testcapi.HeapCTypeWithNegativeDict",
                sizeof(HeapCTypeWithDictObject),
                0,
                Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE,
                HeapCTypeWithNegativeDict_slots
            };

            static PyObject* YaraWarningError_getwarnings(PyObject *self, void* closure)
            {
              PyObject *args = PyObject_GetAttrString(self, "args");
              if (!args) {
                return NULL;
              }

              PyObject* ret = PyTuple_GetItem(args, 0);
              Py_XINCREF(ret);
              Py_XDECREF(args);
              return ret;
            }

            static PyGetSetDef YaraWarningError_getsetters[] = {
              {"warnings", YaraWarningError_getwarnings, NULL, NULL, NULL},
              {NULL}
            };
            ''', more_init = '''
                Foo_Type.tp_getset = foo_getset;
                Foo_Type.tp_flags = Py_TPFLAGS_DEFAULT;
                if (PyType_Ready(&Foo_Type) < 0) INITERROR;
            ''')
        foo = module.get_instance()
        assert foo.bar == 1042
        assert foo.bar == 1042
        assert foo.baz == 2043
        foo.baz = 50000
        assert module.get_number() == 53043
        e = raises(AttributeError, "foo.bar = 0")
        assert str(e.value).startswith("attribute 'bar' of '")
        assert str(e.value).endswith("foo' objects is not writable")
        del foo.baz
        assert module.get_number() == 4043
        raises(AttributeError, "del foo.bar")

        test = module.getset_type()
        assert test.prop.__doc__ == "A docstring"

        inst = module.negative_dictoffset()()
        inst.foo = 42
        assert inst.dictobj == inst.__dict__
        assert inst.dictobj == {"foo": 42}

        # Taken from the yara-python project
        errtype = module.newexc()
        err = errtype("abc")
        assert err.warnings == "abc"

    def test_vectorcall(self):
        module = self.import_extension('foo', [
            ("pyobject_vectorcall", "METH_VARARGS",
             '''
                PyObject *func, *func_args, *kwnames = NULL;
                PyObject **stack;
                Py_ssize_t nargs;

                if (!PyArg_ParseTuple(args, "OOO", &func, &func_args, &kwnames)) {
                    return NULL;
                }
                if (args == Py_None) {
                    stack = NULL;
                    nargs = 0;
                }
                else if (PyTuple_Check(args)) {
                    stack = ((PyTupleObject *)func_args)->ob_item;
                    nargs = PyTuple_GET_SIZE(func_args);
                }
                if (kwnames == Py_None) {
                    kwnames = NULL;
                }
                else if (PyTuple_Check(kwnames)) {
                    Py_ssize_t nkw = PyTuple_GET_SIZE(kwnames);
                    if (nargs < nkw) {
                        PyErr_SetString(PyExc_ValueError, "kwnames longer than args");
                        return NULL;
                    }
                    nargs -= nkw;
                }
                else {
                    PyErr_SetString(PyExc_TypeError, "kwnames must be None or a tuple");
                    return NULL;
                }
                return PyObject_Vectorcall(func, stack, nargs, kwnames);
            '''),
            ("pyvectorcall_call", "METH_VARARGS",
             # taken from _testcapimodule.c
             '''
                PyObject *func;
                PyObject *argstuple;
                PyObject *kwargs = NULL;

                if (!PyArg_ParseTuple(args, "OO|O", &func, &argstuple, &kwargs)) {
                    return NULL;
                }

                if (!PyTuple_Check(argstuple)) {
                    PyErr_SetString(PyExc_TypeError, "args must be a tuple");
                    return NULL;
                }
                if (kwargs != NULL && !PyDict_Check(kwargs)) {
                    PyErr_SetString(PyExc_TypeError, "kwargs must be a dict");
                    return NULL;
                }

                return PyVectorcall_Call(func, argstuple, kwargs);
             '''),
            ("test_fastcall", "METH_VARARGS",
             '''
                PyObject *func, *func_args = NULL;
                PyObject **stack;
                Py_ssize_t nargs;

                if (!PyArg_ParseTuple(args, "OO", &func, &func_args)) {
                    return NULL;
                }
                if (args == Py_None) {
                    stack = NULL;
                    nargs = 0;
                }
                else if (PyTuple_Check(args)) {
                    stack = ((PyTupleObject *)func_args)->ob_item;
                    nargs = PyTuple_GET_SIZE(func_args);
                }
                return _PyObject_FastCall(func, stack, nargs);
             '''),
            ("test_fastcalldict", "METH_VARARGS",
             '''
                PyObject *func, *func_args, *kwargs = NULL;
                PyObject **stack;
                Py_ssize_t nargs;

                if (!PyArg_ParseTuple(args, "OOO", &func, &func_args, &kwargs)) {
                    return NULL;
                }
                if (args == Py_None) {
                    stack = NULL;
                    nargs = 0;
                }
                else if (PyTuple_Check(args)) {
                    stack = ((PyTupleObject *)func_args)->ob_item;
                    nargs = PyTuple_GET_SIZE(func_args);
                }
                if (kwargs == Py_None) {
                    kwargs = NULL;
                }
                else if (!PyDict_Check(kwargs)) {
                    PyErr_SetString(PyExc_TypeError, "kwnames must be None or a dict");
                    return NULL;
                }
                return PyObject_VectorcallDict(func, stack, nargs, kwargs);
             '''),
            ("test_fastcalldict_offset", "METH_VARARGS",
             '''
                PyObject *func, *func_args, *kwargs = NULL;
                PyObject *buf[9];
                PyObject **stack = buf + 1;
                Py_ssize_t i, nargs;

                if (!PyArg_ParseTuple(args, "OOO", &func, &func_args, &kwargs)) {
                    return NULL;
                }
                if (!PyTuple_Check(func_args)) {
                    PyErr_SetString(PyExc_TypeError, "args must be a tuple");
                    return NULL;
                }
                nargs = PyTuple_GET_SIZE(func_args);
                if (nargs > 8) {
                    PyErr_SetString(PyExc_ValueError, "too many arguments");
                    return NULL;
                }
                /* the offset flag promises stack[-1] is scratch space, so
                   copy out of the tuple instead of pointing into it */
                buf[0] = NULL;
                for (i = 0; i < nargs; i++) {
                    stack[i] = PyTuple_GET_ITEM(func_args, i);
                }
                if (kwargs == Py_None) {
                    kwargs = NULL;
                }
                else if (!PyDict_Check(kwargs)) {
                    PyErr_SetString(PyExc_TypeError, "kwargs must be None or a dict");
                    return NULL;
                }
                return PyObject_VectorcallDict(func, stack,
                        (size_t)nargs | PY_VECTORCALL_ARGUMENTS_OFFSET, kwargs);
             '''),
            ],
            prologue="""
                #include <stddef.h>
                typedef struct {
                    PyObject_HEAD
                    vectorcallfunc vectorcall;
                } MethodDescriptorObject;

                static PyObject *
                MethodDescriptor_vectorcall(PyObject *callable, PyObject *const *args,
                                            size_t nargsf, PyObject *kwnames)
                {
                    /* True if using the vectorcall function in MethodDescriptorObject
                     * but False for MethodDescriptor2Object */
                    MethodDescriptorObject *md = (MethodDescriptorObject *)callable;
                    return PyBool_FromLong(md->vectorcall != NULL);
                }

                static PyObject *
                MethodDescriptor_new(PyTypeObject* type, PyObject* args, PyObject *kw)
                {
                    MethodDescriptorObject *op = (MethodDescriptorObject *)type->tp_alloc(type, 0);
                    op->vectorcall = MethodDescriptor_vectorcall;
                    return (PyObject *)op;
                }

                static PyObject *
                func_descr_get(PyObject *func, PyObject *obj, PyObject *type)
                {
                    if (obj == Py_None || obj == NULL) {
                        Py_INCREF(func);
                        return func;
                    }
                    return PyMethod_New(func, obj);
                }

                static PyObject *
                nop_descr_get(PyObject *func, PyObject *obj, PyObject *type)
                {
                    Py_INCREF(func);
                    return func;
                }

                static PyObject *
                call_return_args(PyObject *self, PyObject *args, PyObject *kwargs)
                {
                    Py_INCREF(args);
                    return args;
                }

                static PyTypeObject MethodDescriptorBase_Type = {
                    PyVarObject_HEAD_INIT(NULL, 0)
                    "MethodDescriptorBase",
                    sizeof(MethodDescriptorObject),
                    .tp_new = MethodDescriptor_new,
                    .tp_call = PyVectorcall_Call,
                    .tp_vectorcall_offset = offsetof(MethodDescriptorObject, vectorcall),
                    .tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE |
                                Py_TPFLAGS_METHOD_DESCRIPTOR | Py_TPFLAGS_HAVE_VECTORCALL,
                    .tp_descr_get = func_descr_get,
                };

                static PyTypeObject MethodDescriptorDerived_Type = {
                    PyVarObject_HEAD_INIT(NULL, 0)
                    "MethodDescriptorDerived",
                    .tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE,
                };

                typedef struct {
                    MethodDescriptorObject base;
                    vectorcallfunc vectorcall;
                } MethodDescriptor2Object;

                static PyObject *
                MethodDescriptor2_new(PyTypeObject* type, PyObject* args, PyObject *kw)
                {
                    MethodDescriptor2Object *op = PyObject_New(MethodDescriptor2Object, type);
                    op->base.vectorcall = NULL;
                    op->vectorcall = MethodDescriptor_vectorcall;
                    return (PyObject *)op;
                }

                static PyTypeObject MethodDescriptor2_Type = {
                    PyVarObject_HEAD_INIT(NULL, 0)
                    "MethodDescriptor2",
                    sizeof(MethodDescriptor2Object),
                    .tp_new = MethodDescriptor2_new,
                    .tp_call = PyVectorcall_Call,
                    .tp_vectorcall_offset = offsetof(MethodDescriptor2Object, vectorcall),
                    .tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE | Py_TPFLAGS_HAVE_VECTORCALL,
                };

                static PyTypeObject MethodDescriptorNopGet_Type = {
                    PyVarObject_HEAD_INIT(NULL, 0)
                    "MethodDescriptorNopGet",
                    .tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE,
                    .tp_call = call_return_args,
                    .tp_descr_get = nop_descr_get,
                };

            """,
            more_init="""
                if (PyType_Ready(&MethodDescriptorBase_Type) < 0)
                    INITERROR;
                Py_INCREF(&MethodDescriptorBase_Type);
                PyModule_AddObject(mod, "MethodDescriptorBase",
                                   (PyObject *)&MethodDescriptorBase_Type);
                MethodDescriptorDerived_Type.tp_base = &MethodDescriptorBase_Type;
                if (PyType_Ready(&MethodDescriptorDerived_Type) < 0)
                    INITERROR;
                Py_INCREF(&MethodDescriptorDerived_Type);
                PyModule_AddObject(mod, "MethodDescriptorDerived",
                                   (PyObject *)&MethodDescriptorDerived_Type);

                MethodDescriptor2_Type.tp_base = &MethodDescriptorBase_Type;
                if (PyType_Ready(&MethodDescriptor2_Type) < 0)
                    return NULL;
                Py_INCREF(&MethodDescriptor2_Type);
                PyModule_AddObject(mod, "MethodDescriptor2", (PyObject *)&MethodDescriptor2_Type);

                MethodDescriptorNopGet_Type.tp_base = &MethodDescriptorBase_Type;
                if (PyType_Ready(&MethodDescriptorNopGet_Type) < 0)
                    INITERROR;
                Py_INCREF(&MethodDescriptorNopGet_Type);
                PyModule_AddObject(mod, "MethodDescriptorNopGet",
                                   (PyObject *)&MethodDescriptorNopGet_Type);
            """)
        def pyfunc(arg1, arg2):
            return [arg1, arg2]

        def testfunction(self):
            """some doc"""
            return self

        def testfunction_kw(self, **kw):
            """some doc"""
            return self

        res = module.pyobject_vectorcall(pyfunc, (1, 2), None)
        assert res == [1, 2]
        res = module.pyobject_vectorcall(pyfunc, (1, 2), ("arg2", ))
        assert res == [1, 2]
        method = module.MethodDescriptorBase()
        res = module.pyobject_vectorcall(method, (0, ), None)
        assert res == True

        calls = [(len, (range(42),), {}, 42),
                 (list.append, ([], 0), {}, None),
                 ([].append, (0,), {}, None),
                 (sum, ([36],), {"start":6}, 42),
                 (testfunction, (42,), {}, 42),
                 (testfunction_kw, (42,), {"kw":None}, 42),
                 (module.MethodDescriptorBase(), (0,), {}, True),
                 (module.MethodDescriptorDerived(), (0,), {}, True),
                 (module.MethodDescriptor2(), (0,), {}, False)]

        from types import MethodType
        from functools import partial

        def vectorcall(func, *args, **kwargs):
            if kwargs:
                args = args + tuple(kwargs.values())
            kwnames = tuple(kwargs.keys())
            return module.pyobject_vectorcall(func, args, kwnames)

        for (func, args, kwargs, expected) in calls:
            if not kwargs:
                assert expected == module.pyvectorcall_call(func, args)
            assert expected == module.pyvectorcall_call(func, args, kwargs)

        # Add derived classes (which do not support vectorcall directly,
        # but do support all other ways of calling).

        class MethodDescriptorHeap(module.MethodDescriptorBase):
            pass

        class MethodDescriptorOverridden(module.MethodDescriptorBase):
            def __call__(self, n):
                return 'new'

        class SuperBase:
            def __call__(self, *args):
                return super().__call__(*args)

        class MethodDescriptorSuper(SuperBase, module.MethodDescriptorBase):
            def __call__(self, *args):
                return super().__call__(*args)

        calls += [
            (dict.update, ({},), {"key":True}, None),
            ({}.update, ({},), {"key":True}, None),
            (MethodDescriptorHeap(), (0,), {}, True),
            (MethodDescriptorOverridden(), (0,), {}, 'new'),
            (MethodDescriptorSuper(), (0,), {}, True),
        ]

        for (func, args, kwargs, expected) in calls:
            args1 = args[1:]
            meth = MethodType(func, args[0])
            wrapped = partial(func)
            if not kwargs:
                assert expected == func(*args)
                assert expected == module.pyobject_vectorcall(func, args, None)
                assert expected == meth(*args1)
                assert expected == wrapped(*args)
            assert expected == func(*args, **kwargs)
            assert expected == vectorcall(func, *args, **kwargs)
            assert expected == meth(*args1, **kwargs)
            assert expected == wrapped(*args, **kwargs)

        Py_TPFLAGS_HAVE_VECTORCALL = 1 << 11
        assert module.MethodDescriptor2.__flags__ & Py_TPFLAGS_HAVE_VECTORCALL

        # test_vectorcall_flag: derived static type should inherit Py_TPFLAGS_HAVE_VECTORCALL
        assert module.MethodDescriptorBase.__flags__ & Py_TPFLAGS_HAVE_VECTORCALL
        assert module.MethodDescriptorDerived.__flags__ & Py_TPFLAGS_HAVE_VECTORCALL

        # Mutable heap types should inherit Py_TPFLAGS_HAVE_VECTORCALL,
        # but should lose it when __call__ is overridden
        class MethodDescriptorHeap(module.MethodDescriptorBase):
            pass
        MethodDescriptorHeap()
        assert MethodDescriptorHeap.__flags__ & Py_TPFLAGS_HAVE_VECTORCALL
        MethodDescriptorHeap.__call__ = lambda *a: None
        assert not (MethodDescriptorHeap.__flags__ & Py_TPFLAGS_HAVE_VECTORCALL)

        # Mutable heap types should not inherit Py_TPFLAGS_HAVE_VECTORCALL if
        # they define __call__ directly
        class MethodDescriptorHeap2(module.MethodDescriptorBase):
            def __call__(self):
                pass
        assert not (MethodDescriptorHeap2.__flags__ & Py_TPFLAGS_HAVE_VECTORCALL)

        # test_method_descriptor_flag: Py_TPFLAGS_METHOD_DESCRIPTOR on C extension types
        Py_TPFLAGS_METHOD_DESCRIPTOR = 1 << 17
        assert module.MethodDescriptorBase.__flags__ & Py_TPFLAGS_METHOD_DESCRIPTOR
        assert module.MethodDescriptorDerived.__flags__ & Py_TPFLAGS_METHOD_DESCRIPTOR
        assert not (MethodDescriptorHeap.__flags__ & Py_TPFLAGS_METHOD_DESCRIPTOR)
        assert not (module.MethodDescriptorNopGet.__flags__ & Py_TPFLAGS_METHOD_DESCRIPTOR)

        res = module.test_fastcall(pyfunc, (1, 2))
        assert res == [1, 2]

        res = module.test_fastcalldict(pyfunc, (1, 2), None)
        assert res == [1, 2]
        res = module.test_fastcalldict(pyfunc, (1, 2), {})
        assert res == [1, 2]
        res = module.test_fastcalldict(pyfunc, (1, ), {"arg2": 2})
        assert res == [1, 2]

        # PY_VECTORCALL_ARGUMENTS_OFFSET must be masked off nargsf, not
        # counted as part of the argument count
        res = module.test_fastcalldict_offset(pyfunc, (1, 2), None)
        assert res == [1, 2]
        res = module.test_fastcalldict_offset(pyfunc, (1, 2), {})
        assert res == [1, 2]
        res = module.test_fastcalldict_offset(pyfunc, (1, ), {"arg2": 2})
        assert res == [1, 2]

    def test_vectorcall_flag_cascade_subclass(self):
        # Setting __call__ on a superclass should clear Py_TPFLAGS_HAVE_VECTORCALL
        # on it and on every subclass that didn't define its own tp_call/__call__ -
        # but not on subclasses that have their own vectorcall support.
        # This only checks the flag bookkeeping, not the actual call dispatch
        # (i.e. what calling the instances returns) - see test_vectorcall.
        module = self.import_extension('foo_vc_cascade', [
            ("make_vectorcall_class", "METH_VARARGS",
             '''
                PyObject *base_obj = NULL;
                PyTypeObject *base;
                PyType_Spec spec;
                if (!PyArg_ParseTuple(args, "|O", &base_obj))
                    return NULL;
                if (base_obj == NULL) {
                    base = &PyBaseObject_Type;
                } else if (!PyType_Check(base_obj)) {
                    PyErr_SetString(PyExc_TypeError, "expected a type");
                    return NULL;
                } else {
                    base = (PyTypeObject *)base_obj;
                }
                vectorcallclass_members[0].offset = base->tp_basicsize;
                spec.name = "foo_vc_cascade.VectorcallClass";
                spec.basicsize = (int)(base->tp_basicsize + sizeof(vectorcallfunc));
                spec.itemsize = 0;
                spec.flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HAVE_VECTORCALL |
                             Py_TPFLAGS_BASETYPE;
                spec.slots = vectorcallclass_slots;
                return PyType_FromSpecWithBases(&spec, (PyObject *)base);
             '''),
            ("has_vectorcall_flag", "METH_O",
             '''
                if (!PyType_Check(args)) {
                    PyErr_SetString(PyExc_TypeError, "expected a type");
                    return NULL;
                }
                return PyBool_FromLong(
                    PyType_HasFeature((PyTypeObject *)args, Py_TPFLAGS_HAVE_VECTORCALL));
             '''),
            ("pyobject_vectorcall", "METH_VARARGS",
             '''
                PyObject *func, *func_args;
                PyObject **stack;
                Py_ssize_t nargs;
                if (!PyArg_ParseTuple(args, "OO", &func, &func_args))
                    return NULL;
                if (!PyTuple_Check(func_args)) {
                    PyErr_SetString(PyExc_TypeError, "args must be a tuple");
                    return NULL;
                }
                stack = ((PyTupleObject *)func_args)->ob_item;
                nargs = PyTuple_GET_SIZE(func_args);
                return PyObject_Vectorcall(func, stack, nargs, NULL);
             '''),
            ],
            prologue='''
                #include <structmember.h>

                static PyObject *
                vectorcallclass_tpcall(PyObject *self, PyObject *args, PyObject *kwargs) {
                    return PyUnicode_FromString("tp_call");
                }

                static PyObject *
                vectorcallclass_vectorcall(PyObject *callable, PyObject *const *args,
                                            size_t nargsf, PyObject *kwnames) {
                    return PyUnicode_FromString("vectorcall");
                }

                static PyObject *
                vectorcallclass_set_vectorcall(PyObject *self, PyObject *type_obj) {
                    PyTypeObject *type;
                    if (!PyType_Check(type_obj)) {
                        PyErr_SetString(PyExc_TypeError, "expected a type");
                        return NULL;
                    }
                    type = (PyTypeObject *)type_obj;
                    if (!PyObject_TypeCheck(self, type)) {
                        PyErr_SetString(PyExc_TypeError, "expected instance of type");
                        return NULL;
                    }
                    if (!type->tp_vectorcall_offset) {
                        PyErr_SetString(PyExc_TypeError, "type has no vectorcall offset");
                        return NULL;
                    }
                    *(vectorcallfunc*)((char*)self + type->tp_vectorcall_offset) = (
                        vectorcallclass_vectorcall);
                    Py_RETURN_NONE;
                }

                static PyMethodDef vectorcallclass_methods[] = {
                    {"set_vectorcall", vectorcallclass_set_vectorcall, METH_O},
                    {NULL, NULL}
                };

                static PyMemberDef vectorcallclass_members[] = {
                    {"__vectorcalloffset__", T_PYSSIZET, 0, READONLY},
                    {NULL}
                };

                static PyType_Slot vectorcallclass_slots[] = {
                    {Py_tp_call, vectorcallclass_tpcall},
                    {Py_tp_members, vectorcallclass_members},
                    {Py_tp_methods, vectorcallclass_methods},
                    {0},
                };
            ''')

        SuperType = module.make_vectorcall_class()
        class DerivedType(SuperType):
            pass

        # Derived types with their own vectorcall support should be unaffected
        UnaffectedType1 = module.make_vectorcall_class(DerivedType)
        UnaffectedType2 = module.make_vectorcall_class(SuperType)

        assert issubclass(UnaffectedType1, DerivedType)
        assert issubclass(UnaffectedType2, SuperType)

        # Initial state: all four have the flag
        assert module.has_vectorcall_flag(SuperType)
        assert module.has_vectorcall_flag(DerivedType)
        assert module.has_vectorcall_flag(UnaffectedType1)
        assert module.has_vectorcall_flag(UnaffectedType2)

        # SuperType's tp_call and its actual (per-instance) vectorcall
        # function are different C functions - set_vectorcall() pokes the
        # vectorcall one directly into the instance without ever touching
        # tp_call. Both plain calls and the raw PyObject_Vectorcall C-API
        # entry point must prefer vectorcall over tp_call once it's set.
        instance = SuperType()
        assert instance() == "tp_call"
        assert module.pyobject_vectorcall(instance, ()) == "tp_call"
        instance.set_vectorcall(SuperType)
        assert instance() == "vectorcall"
        assert module.pyobject_vectorcall(instance, ()) == "vectorcall"

        # Setting __call__ on SuperType should clear the flag on SuperType and
        # DerivedType (which inherits tp_call unchanged), but not on the
        # Unaffected* types (which have their own vectorcall support)
        SuperType.__call__ = lambda self: "custom"
        assert not module.has_vectorcall_flag(SuperType)
        assert not module.has_vectorcall_flag(DerivedType)
        assert module.has_vectorcall_flag(UnaffectedType1)
        assert module.has_vectorcall_flag(UnaffectedType2)
        assert instance() == "custom"

    def test_dictoffset_struct_field_sync(self):
        # https://github.com/pypy/pypy/issues/5515 -- a tp_new that
        # explicitly zeroes the raw __dictoffset__ struct field (as CPython
        # extensions do to get lazy dict creation) must not desync it from
        # what PyObject_GenericGetDict/__dict__/_PyObject_GetDictPtr see.
        module = self.import_extension("foo", [
            ("get_custom_type", "METH_NOARGS",
            """
                    return PyType_FromSpec(&Custom_spec);
            """),
            ("investigate_dict", "METH_O",
            """
                    PyObject *dict1 = PyObject_GenericGetDict(args, NULL);
                    PyObject *dict2 = ((CustomObject *)args)->d;
                    Py_XINCREF(dict2);
                    PyObject *dict3 = PyObject_GetAttrString(args, "__dict__");
                    PyObject *dict4 = NULL;
                    PyObject **dict4p = _PyObject_GetDictPtr(args);
                    if (dict4p) {
                        dict4 = *dict4p;
                        Py_XINCREF(dict4);
                    }
                    if (!dict1 || !dict2 || !dict3 || !dict4) {
                        Py_XDECREF(dict1);
                        Py_XDECREF(dict2);
                        Py_XDECREF(dict3);
                        Py_XDECREF(dict4);
                        Py_RETURN_NONE;
                    }
                    return Py_BuildValue("(OOOO)", dict1, dict2, dict3, dict4);
            """),

            ], prologue="""
                #include <structmember.h>
                typedef struct {
                    PyObject_HEAD
                    PyObject *d;
                } CustomObject;

                static PyObject *
                Custom_new(PyTypeObject *type, PyObject *args, PyObject *kwds)
                {
                    CustomObject *self;
                    self = (CustomObject *) type->tp_alloc(type, 0);
                    if (self != NULL) {
                        self->d = NULL;
                    }
                    return (PyObject *) self;
                }

                static void
                Custom_dealloc(CustomObject *self)
                {
                    PyTypeObject *tp = Py_TYPE(self);
                    Py_XDECREF(self->d);
                    PyObject_Free(self);
                    Py_DECREF(tp);
                }

                static PyMemberDef Custom_members[] = {
                    {"__dictoffset__", T_PYSSIZET, offsetof(CustomObject, d),
                        READONLY, 0},
                    {NULL}
                };

                static PyGetSetDef Custom_getsets[] = {
                    {"__dict__", PyObject_GenericGetDict, PyObject_GenericSetDict},
                    {NULL}
                };

                static PyType_Slot Custom_slots[] = {
                    {Py_tp_members, Custom_members},
                    {Py_tp_getset, Custom_getsets},
                    {Py_tp_new, Custom_new},
                    {Py_tp_dealloc, Custom_dealloc},
                    {0, 0},
                };

                static PyType_Spec Custom_spec = {
                    "foo.Custom",
                    sizeof(CustomObject),
                    0,
                    Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE,
                    Custom_slots
                };
            """)
        w_custom_type = module.get_custom_type()
        inst = w_custom_type()
        result = module.investigate_dict(inst)
        assert result is not None
        dict1, dict2, dict3, dict4 = result
        assert dict1 is dict2
        assert dict1 is dict3
        assert dict1 is dict4
        assert isinstance(dict1, dict)

    def test_dictoffset_cycle_collected(self):
        # nanobind test27_dynamic_attr: attributes set from Python on
        # instances of a C type with a __dictoffset__ form a cycle that
        # must still be collectable
        module = self.import_extension("foo", [
            ("get_custom_type", "METH_NOARGS",
            """
                    return PyType_FromSpec(&Custom_spec);
            """),
            ("ndealloc", "METH_NOARGS",
            """
                    return PyLong_FromLong(ndealloc);
            """),
            ("ndealloc_bad", "METH_NOARGS",
            """
                    return PyLong_FromLong(ndealloc_bad);
            """),
            ("get_dict_ptr", "METH_O",
            """
                    PyObject **dp = _PyObject_GetDictPtr(args);
                    if (dp == NULL || *dp == NULL)
                        Py_RETURN_NONE;
                    return Py_NewRef(*dp);
            """),
            ], prologue="""
                #include <structmember.h>
                typedef struct {
                    PyObject_HEAD
                    PyObject *d;
                } CustomObject;
                static long ndealloc = 0;
                static long ndealloc_bad = 0;

                static PyMemberDef Custom_members[] = {
                    {"__dictoffset__", T_PYSSIZET, offsetof(CustomObject, d),
                        READONLY, 0},
                    {"dictobj", T_OBJECT, offsetof(CustomObject, d),
                        READONLY, 0},
                    {NULL}
                };

                static int
                Custom_traverse(CustomObject *self, visitproc visit, void *arg)
                {
                    Py_VISIT(self->d);
                    Py_VISIT(Py_TYPE(self));
                    return 0;
                }

                static int
                Custom_clear(CustomObject *self)
                {
                    Py_CLEAR(self->d);
                    return 0;
                }

                static void
                Custom_dealloc(CustomObject *self)
                {
                    PyTypeObject *tp = Py_TYPE(self);
                    PyObject **dp, *member;
                    ndealloc++;
                    PyObject_GC_UnTrack(self);
                    /* pybind11 reads the dict slot from tp_dealloc, when the
                       dict may exist only on the PyPy side */
                    dp = _PyObject_GetDictPtr((PyObject *)self);
                    if (dp != &self->d)
                        ndealloc_bad++;
                    member = PyMember_GetOne((const char *)self,
                                             &Custom_members[1]);
                    if (member != (self->d ? self->d : Py_None))
                        ndealloc_bad++;
                    Py_XDECREF(member);
                    Custom_clear(self);
                    tp->tp_free(self);
                    Py_DECREF(tp);
                }

                static PyGetSetDef Custom_getsets[] = {
                    {"__dict__", PyObject_GenericGetDict, PyObject_GenericSetDict},
                    {NULL}
                };

                static PyType_Slot Custom_slots[] = {
                    {Py_tp_members, Custom_members},
                    {Py_tp_getset, Custom_getsets},
                    {Py_tp_traverse, Custom_traverse},
                    {Py_tp_clear, Custom_clear},
                    {Py_tp_dealloc, Custom_dealloc},
                    {0, 0},
                };

                static PyType_Spec Custom_spec = {
                    "foo.Custom",
                    sizeof(CustomObject),
                    0,
                    Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE | Py_TPFLAGS_HAVE_GC,
                    Custom_slots
                };
            """)
        import sys, warnings
        Custom = module.get_custom_type()
        n = 10
        objs = [Custom() for i in range(n)]
        for i in range(n):
            objs[i].prev = objs[i - 1]
            objs[i].next = objs[(i + 1) % n]
            objs[i].self = objs[i]
        assert objs[3].next.prev is objs[3]
        before = module.ndealloc()
        del objs
        self.debug_collect()
        assert module.ndealloc() == before + n
        assert module.ndealloc_bad() == 0

        # once C code has looked at the dict slot, PyPy holds the dict from
        # the C struct and can no longer collect a cycle through it
        a = Custom()
        b = Custom()
        a.other = b
        b.other = a
        with warnings.catch_warnings(record=True) as log:
            warnings.simplefilter("always")
            d = module.get_dict_ptr(a)
        assert d is a.__dict__
        if sys.implementation.name == 'pypy':
            assert len(log) == 1
            assert log[0].category is ResourceWarning
            assert "Custom" in str(log[0].message)
        else:
            assert log == []
        del d
        before = module.ndealloc()
        del a, b
        self.debug_collect()
        if sys.implementation.name == 'pypy':
            assert module.ndealloc() == before
        else:
            assert module.ndealloc() == before + 2
        assert module.ndealloc_bad() == 0

    def test_managed_dict(self):
        # Cython sets Py_TPFLAGS_MANAGED_DICT without an explicit
        # __dictoffset__ member
        module = self.import_extension("foo", [
            ("get_managed_dict_type", "METH_NOARGS",
            """
                    return PyType_FromSpec(&ManagedDict_spec);
            """),
            ], prologue="""
                static PyType_Slot ManagedDict_slots[] = {
                    {0, 0},
                };

                static PyType_Spec ManagedDict_spec = {
                    "foo.ManagedDict",
                    sizeof(PyObject),
                    0,
                    Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE | Py_TPFLAGS_MANAGED_DICT,
                    ManagedDict_slots
                };
            """)
        w_managed_dict_type = module.get_managed_dict_type()
        inst = w_managed_dict_type()
        inst.foo = 42
        assert inst.foo == 42
        assert inst.__dict__ == {"foo": 42}

    def test_managed_weakref(self):
        # Same shape as Py_TPFLAGS_MANAGED_DICT: Cython sets
        # Py_TPFLAGS_MANAGED_WEAKREF without an explicit __weaklistoffset__
        # member.
        import weakref
        module = self.import_extension("foo", [
            ("get_managed_weakref_type", "METH_NOARGS",
            """
                    return PyType_FromSpec(&ManagedWeakref_spec);
            """),
            ], prologue="""
                static PyType_Slot ManagedWeakref_slots[] = {
                    {0, 0},
                };

                static PyType_Spec ManagedWeakref_spec = {
                    "foo.ManagedWeakref",
                    sizeof(PyObject),
                    0,
                    Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE | Py_TPFLAGS_MANAGED_WEAKREF,
                    ManagedWeakref_slots
                };
            """)
        w_managed_weakref_type = module.get_managed_weakref_type()
        inst = w_managed_weakref_type()
        ref = weakref.ref(inst)
        assert ref() is inst
        del inst
        self.debug_collect()  # will call gc.collect unless run untranslated
        assert ref() is None

    def test_managed_dict_negative_offset_clear(self):
        # Py_TPFLAGS_MANAGED_DICT combined with an explicit negative
        # __dictoffset__ member: CPython's own PyType_FromSpec never
        # generates this combination, but nothing stops an extension from
        # declaring it, and _PyObject_ClearManagedDict/_PyObject_VisitManagedDict
        # must still compute the right (tp_basicsize-adjusted) address for a
        # negative offset instead of corrupting memory before the object.
        # Cython's cyfunction tp_dealloc also calls _PyObject_ClearManagedDict
        # on the dying object, whether or not its dict was published to C.
        module = self.import_extension("foo", [
            ("get_type", "METH_NOARGS",
            """
                    return PyType_FromSpec(&NegOffset_spec);
            """),
            ("clear_managed_dict", "METH_O",
            """
                    _PyObject_ClearManagedDict(args);
                    Py_RETURN_NONE;
            """),
            ("publish_dict", "METH_O",
            """
                    PyObject **dictptr = _PyObject_GetDictPtr(args);
                    if (dictptr == NULL || *dictptr == NULL) {
                        PyErr_SetString(PyExc_AssertionError, "no dict");
                        return NULL;
                    }
                    Py_RETURN_NONE;
            """),
            ("dealloc_count", "METH_NOARGS",
            """
                    return PyLong_FromLong(dealloc_count);
            """),
            ], prologue="""
                #include <structmember.h>
                typedef struct {
                    PyObject_HEAD
                    PyObject *d;
                } NegOffsetObject;

                static long dealloc_count = 0;

                static void NegOffset_dealloc(PyObject *self) {
                    PyTypeObject *tp = Py_TYPE(self);
                    _PyObject_ClearManagedDict(self);
                    dealloc_count++;
                    tp->tp_free(self);
                    Py_DECREF(tp);
                }

                static struct PyMemberDef NegOffset_members[] = {
                    {"__dictoffset__", T_PYSSIZET,
                        -(Py_ssize_t)sizeof(void*), READONLY, 0},
                    {NULL}
                };

                static PyType_Slot NegOffset_slots[] = {
                    {Py_tp_dealloc, NegOffset_dealloc},
                    {Py_tp_members, NegOffset_members},
                    {0, 0},
                };

                static PyType_Spec NegOffset_spec = {
                    "foo.NegOffset",
                    sizeof(NegOffsetObject),
                    0,
                    Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE | Py_TPFLAGS_MANAGED_DICT,
                    NegOffset_slots
                };
            """)
        w_type = module.get_type()
        inst = w_type()
        inst.foo = 42
        assert inst.__dict__ == {"foo": 42}
        module.clear_managed_dict(inst)
        assert inst.__dict__ == {}

        published = w_type()
        published.foo = 42
        module.publish_dict(published)
        unpublished = w_type()
        unpublished.foo = 43
        d = unpublished.__dict__
        del inst, published, unpublished
        self.debug_collect()
        assert module.dealloc_count() == 3
        assert d == {"foo": 43}

    def test_unhashable(self):
        if not self.runappdirect:
            skip('pointer to function equality available'
                 ' only after translation')
        module = self.import_extension('foo', [
           ("new_obj", "METH_NOARGS",
            '''
                PyObject *obj;
                obj = PyObject_New(PyObject, &Foo_Type);
                return obj;
            '''
            )], prologue='''
            static PyTypeObject Foo_Type = {
                PyVarObject_HEAD_INIT(NULL, 0)
                "foo.foo",
            };
            ''', more_init = '''
                Foo_Type.tp_flags = Py_TPFLAGS_DEFAULT;
                Foo_Type.tp_hash = PyObject_HashNotImplemented;
                if (PyType_Ready(&Foo_Type) < 0) INITERROR;
            ''')
        obj = module.new_obj()
        raises(TypeError, hash, obj)
        assert type(obj).__dict__['__hash__'] is None
        # this is equivalent to
        from collections.abc import Hashable
        assert not isinstance(obj, Hashable)

    def test_heaptype_metaclass(self):
        # Taken from https://github.com/wjakob/pypy_issues at commit 03890103
        # Fixed so both cases pass in 769acaa69cfe, issue 4013_
        module = self.import_module(name='nanobind1', filename="nanobind1")
        # 2 vs 3 shenanigans to declare
        # class X(object, metaclass=module.metaclass): pass
        X = module.metaclass_good('X', (object,), {})
        x = X()

        X = module.metaclass_bad('X', (object,), {})
        x = X()

    def test_negative_basicsize_not_inherited(self):
        # a hand-built heap type with a base-relative (negative)
        # tp_basicsize, as nanobind's emulated PyType_FromMetaclass does
        import sys
        module = self.import_module(name='negative_basicsize',
                                    filename='negative_basicsize')
        if sys.implementation.name == 'pypy':
            # PyType_Ready resolves it like PyType_FromMetaclass (PEP 697)
            r = module.make_meta(168)
            Meta = r['meta']
            assert r['basicsize_before_ready'] == -168
            assert r['basicsize_after_ready'] == r['expected']
            assert Meta.__basicsize__ == r['expected']
            classes = [Meta('C%d' % i, (), {}) for i in range(20)]
            for C in classes:
                assert type(C) is Meta
                assert module.fill_check(C, 168) == -1
            for C in classes:
                assert C().__class__ is C
                assert module.fill_check(C, 168) == -1
            del classes
        else:
            # CPython keeps the value and fails when allocating
            r = module.make_meta(168)
            assert r['basicsize_after_ready'] == r['basicsize_before_ready'] == -168
            raises(MemoryError, r['meta'], 'C', (), {})

    def test_from_spec_checks(self):
        module = self.import_extension('foo_spec_checks', [
            ("repeated_slots", "METH_O",
             '''
                long variant = PyLong_AsLong(args);
                PyType_Slot slots_doc[] = {
                    {Py_tp_doc, "doc 1"}, {Py_tp_doc, "doc 2"}, {0, 0}};
                PyType_Slot slots_members[] = {
                    {Py_tp_members, spec_members},
                    {Py_tp_members, spec_members}, {0, 0}};
                PyType_Slot slots_doc_null[] = {
                    {Py_tp_doc, NULL}, {Py_tp_doc, "doc 2"}, {0, 0}};
                PyType_Spec spec = {"foo_spec_checks.Repeated",
                                    sizeof(PyObject), 0, Py_TPFLAGS_DEFAULT, NULL};
                if (variant == 0) spec.slots = slots_doc;
                else if (variant == 1) spec.slots = slots_members;
                else spec.slots = slots_doc_null;
                return PyType_FromSpec(&spec);
             '''),
            ("immutable_with_base", "METH_O",
             '''
                PyType_Slot slots[] = {{0, 0}};
                PyType_Spec spec = {"foo_spec_checks.Immutable",
                    (int)((PyTypeObject *)args)->tp_basicsize, 0,
                    Py_TPFLAGS_DEFAULT | Py_TPFLAGS_IMMUTABLETYPE, slots};
                return PyType_FromSpecWithBases(&spec, args);
             '''),
            ("make_metaclass", "METH_NOARGS",
             '''
                PyType_Slot slots[] = {{Py_tp_new, meta_new}, {0, 0}};
                PyType_Spec spec = {"foo_spec_checks.Meta",
                    sizeof(PyHeapTypeObject), sizeof(PyMemberDef),
                    Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE, slots};
                return PyType_FromSpecWithBases(&spec, (PyObject *)&PyType_Type);
             '''),
            ("with_metaclass", "METH_VARARGS",
             '''
                PyObject *meta, *use_frommetaclass;
                PyType_Slot slots[] = {{0, 0}};
                PyType_Spec spec = {"foo_spec_checks.Sub", sizeof(PyObject), 0,
                                    Py_TPFLAGS_DEFAULT, slots};
                if (!PyArg_ParseTuple(args, "OO", &meta, &use_frommetaclass))
                    return NULL;
                if (PyObject_IsTrue(use_frommetaclass))
                    return PyType_FromMetaclass((PyTypeObject *)meta, NULL,
                                                &spec, NULL);
                /* a base whose metaclass is 'meta' */
                PyObject *base = PyObject_CallFunction(meta, "s(O){}", "Base",
                                                       &PyBaseObject_Type);
                if (base == NULL)
                    return NULL;
                PyObject *res = PyType_FromSpecWithBases(&spec, base);
                Py_DECREF(base);
                return res;
             '''),
            ("float_subtype_refcnt_delta", "METH_NOARGS",
             '''
                PyType_Slot slots[] = {{Py_tp_new, sub_new},
                                       {Py_tp_dealloc, sub_dealloc}, {0, 0}};
                PyType_Spec spec = {"foo_spec_checks.FloatSub",
                    sizeof(PyFloatObject), 0, Py_TPFLAGS_DEFAULT, slots};
                PyObject *t = PyType_FromSpecWithBases(&spec,
                                                (PyObject *)&PyFloat_Type);
                if (t == NULL) return NULL;
                PyTypeObject *tp = (PyTypeObject *)t;
                Py_ssize_t before = Py_REFCNT(t);
                int i;
                for (i = 0; i < 8; i++) {
                    PyObject *o = tp->tp_alloc(tp, 0);
                    if (o == NULL) {
                        Py_DECREF(t);
                        return NULL;
                    }
                    Py_DECREF(o);
                }
                Py_ssize_t delta = Py_REFCNT(t) - before;
                Py_DECREF(t);
                return PyLong_FromSsize_t(delta);
             '''),
            ("uninherited_slots", "METH_NOARGS",
             '''
                /* slot ids that a subtype defining nothing does not get from
                   its base -- Cython reads tp_iternext this way for a
                   `for` loop over a cdef class */
                static const int ids[] = {Py_tp_call, Py_tp_descr_get,
                    Py_tp_descr_set, Py_tp_hash, Py_tp_iter, Py_tp_iternext,
                    Py_tp_repr, Py_tp_richcompare, Py_tp_str};
                PyObject *res = NULL, *bases = NULL, *child = NULL;
                PyObject *base = PyType_FromSpec(&slotty_spec);
                size_t i;
                if (base == NULL) return NULL;
                bases = PyTuple_Pack(1, base);
                if (bases == NULL) goto done;
                child = PyType_FromSpecWithBases(&child_spec, bases);
                if (child == NULL) goto done;
                res = PyList_New(0);
                if (res == NULL) goto done;
                for (i = 0; i < sizeof(ids) / sizeof(ids[0]); i++) {
                    if (PyType_GetSlot((PyTypeObject *)child, ids[i]) == NULL) {
                        PyObject *n = PyLong_FromLong(ids[i]);
                        if (n == NULL || PyList_Append(res, n) < 0) {
                            Py_XDECREF(n);
                            Py_CLEAR(res);
                            goto done;
                        }
                        Py_DECREF(n);
                    }
                }
              done:
                Py_XDECREF(child);
                Py_XDECREF(bases);
                Py_DECREF(base);
                return res;
             '''),
            ], prologue='''
            static PyMemberDef spec_members[] = {
                {"x", Py_T_INT, 0, Py_READONLY, NULL}, {NULL}};
            static PyObject *slotty_unary(PyObject *o)
            {
                Py_RETURN_NONE;
            }
            static PyObject *slotty_call(PyObject *o, PyObject *a, PyObject *k)
            {
                Py_RETURN_NONE;
            }
            static PyObject *slotty_descr_get(PyObject *o, PyObject *i,
                                              PyObject *t)
            {
                Py_RETURN_NONE;
            }
            static int slotty_descr_set(PyObject *o, PyObject *k, PyObject *v)
            {
                return 0;
            }
            static Py_hash_t slotty_hash(PyObject *o)
            {
                return 42;
            }
            static PyObject *slotty_richcmp(PyObject *a, PyObject *b, int op)
            {
                Py_RETURN_NONE;
            }
            static PyType_Slot slotty_slots[] = {
                {Py_tp_call, slotty_call},
                {Py_tp_descr_get, slotty_descr_get},
                {Py_tp_descr_set, slotty_descr_set},
                {Py_tp_hash, slotty_hash},
                {Py_tp_iter, slotty_unary},
                {Py_tp_iternext, slotty_unary},
                {Py_tp_repr, slotty_unary},
                {Py_tp_richcompare, slotty_richcmp},
                {Py_tp_str, slotty_unary},
                {0, 0}};
            static PyType_Spec slotty_spec = {
                "foo_spec_checks.Slotty", sizeof(PyObject), 0,
                Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE, slotty_slots};
            static PyType_Slot child_slots[] = {{0, 0}};
            static PyType_Spec child_spec = {
                "foo_spec_checks.SlottyChild", sizeof(PyObject), 0,
                Py_TPFLAGS_DEFAULT, child_slots};
            static PyObject *
            meta_new(PyTypeObject *t, PyObject *a, PyObject *k)
            {
                return PyType_Type.tp_new(t, a, k);
            }
            /* what Cython emits for `cdef class X(float)` under
               CYTHON_USE_TYPE_SPECS: tp_dealloc delegates to the base's and
               then undoes the heaptype incref of tp_alloc itself */
            static PyObject *
            sub_new(PyTypeObject *t, PyObject *a, PyObject *k)
            {
                return PyFloat_Type.tp_new(t, a, k);
            }
            static void
            sub_dealloc(PyObject *o)
            {
                PyObject *tp = (PyObject *)Py_TYPE(o);
                PyFloat_Type.tp_dealloc(o);
                Py_DECREF(tp);
            }
            ''')
        import warnings
        raises(SystemError, module.repeated_slots, 0)
        raises(SystemError, module.repeated_slots, 1)
        # a NULL first Py_tp_doc does not count
        assert module.repeated_slots(2).__doc__ == "doc 2"

        # all static types are immutable, heap types are not
        IMMUTABLETYPE = 1 << 8
        class Mutable:
            pass
        assert object.__flags__ & IMMUTABLETYPE
        assert int.__flags__ & IMMUTABLETYPE
        assert not Mutable.__flags__ & IMMUTABLETYPE
        with warnings.catch_warnings(record=True) as log:
            warnings.simplefilter("always")
            module.immutable_with_base(object)
            assert log == []
            Imm = module.immutable_with_base(Mutable)
            assert len(log) == 1
            assert log[0].category is DeprecationWarning
            assert "from mutable base Mutable" in str(log[0].message)
        assert Imm.__flags__ & IMMUTABLETYPE
        assert issubclass(Imm, Mutable)
        # attributes of the immutable heap type cannot be changed, those
        # of its mutable base can
        Mutable.meth = lambda self: 'original'
        inst = Imm()
        assert inst.meth() == 'original'
        e = raises(TypeError, setattr, Imm, 'meth', lambda self: 'overridden')
        assert "cannot set 'meth' attribute of immutable type" in str(e.value)
        raises(TypeError, delattr, Imm, 'meth')
        assert inst.meth() == 'original'
        Mutable.meth = lambda self: 'changed'
        assert inst.meth() == 'changed'
        assert Imm.__module__ == 'foo_spec_checks'

        Meta = module.make_metaclass()
        assert issubclass(Meta, type)
        raises(TypeError, module.with_metaclass, Meta, True)
        with warnings.catch_warnings(record=True) as log:
            warnings.simplefilter("always")
            Sub = module.with_metaclass(Meta, False)
            assert len(log) == 1
            assert log[0].category is DeprecationWarning
            assert "custom tp_new" in str(log[0].message)
        assert type(Sub) is Meta

        # the base dealloc must not also undo tp_alloc's heaptype incref,
        # or the type's refcount drifts down one per instance
        assert module.float_subtype_refcnt_delta() == 0

        # a subtype that defines no slots of its own inherits them all
        assert module.uninherited_slots() == []

    def test_pep697_type_data(self):
        import struct
        ptrsize = struct.calcsize('P')
        module = self.import_module(name='nanobind1', filename="nanobind1")
        T = module.pep697
        assert type(T) is module.pep697_meta
        t = T()
        t.value = 42
        t.d = 1.5
        offset, size, value, d = module.pep697_info(t)
        # type data sits right past the (aligned) PyObject header
        assert 2 * ptrsize <= offset <= 2 * ptrsize + 16
        # sizeof(pep697_data), which is {int, double}: 12 where double is
        # 4-aligned (32-bit x86), 16 elsewhere
        assert size >= struct.calcsize('id')
        assert (value, d) == (42, 1.5)
        # the member descriptors and PyObject_GetTypeData agree on the layout
        module.pep697_set(t, 7)
        assert t.value == 7
        assert t.d == 1.5

        # an app-level subclass adds a __dict__ without disturbing the
        # C-level type data
        class Sub(T):
            pass
        assert type(Sub) is module.pep697_meta
        s = Sub()
        s.value = 3
        s.d = -2.0
        s.x = "dict"
        assert module.pep697_info(s)[2:] == (3, -2.0)
        module.pep697_set(s, 8)
        assert (s.value, s.x) == (8, "dict")

        class Slotted(T):
            __slots__ = ('y',)
        sl = Slotted()
        sl.value = 11
        sl.y = 12
        assert module.pep697_info(sl)[2] == 11
        assert sl.y == 12

        # metaclass data lives past PyHeapTypeObject in each type object,
        # both for the C-created type and app-level subclasses
        moffset, type_basicsize, msize, _ = module.pep697_meta_info(T)
        assert type_basicsize <= moffset <= type_basicsize + 16
        assert msize >= 2 * ptrsize
        module.pep697_meta_set(T, 99)
        module.pep697_meta_set(Sub, 5)
        module.pep697_meta_set(Slotted, 6)
        assert module.pep697_meta_info(T)[3] == 99
        assert module.pep697_meta_info(Sub)[3] == 5
        assert module.pep697_meta_info(Slotted)[3] == 6
        raises(TypeError, module.pep697_meta_info, int)
        raises(TypeError, module.pep697_info, 1)

        # type.__basicsize__ and friends report the cpyext layout that
        # PyObject_GetTypeData works against
        assert T.__basicsize__ == offset + size
        assert T.__itemsize__ == 0
        assert T.__dictoffset__ == 0
        assert T.__weakrefoffset__ == 0
        assert module.pep697_meta.__basicsize__ == moffset + msize
        assert type.__basicsize__ == type_basicsize
        assert Sub.__basicsize__ >= T.__basicsize__
        # an app-level subclass adds a managed __dict__
        assert Sub.__dictoffset__ == -1
        import sys
        if sys.implementation.name == 'pypy':
            # instances of cpyext types always have a __dict__ on PyPy
            assert Slotted.__dictoffset__ == -1
        else:
            assert Slotted.__dictoffset__ == 0

        # a larger relative basicsize really is allocated: fill all of it
        # and read it back, on the C type and on app-level subclasses
        Big = module.pep697_big
        assert Big.__basicsize__ >= object.__basicsize__ + 200
        class BigSub(Big):
            pass
        class BigSlotted(Big):
            __slots__ = ('y',)
        for cls in (Big, BigSub, BigSlotted):
            objs = [cls() for i in range(50)]
            for o in objs:
                assert module.pep697_big_fill(o) >= 200
            if cls is BigSub:
                for o in objs:
                    o.x = "dict"
            elif cls is BigSlotted:
                for o in objs:
                    o.y = "slot"
            for o in objs:
                assert module.pep697_big_check(o) == -1

    def test_type_layout_attributes(self):
        import struct
        ptrsize = struct.calcsize('P')
        # PyObject is {ob_refcnt, ob_type}
        assert object.__basicsize__ == 2 * ptrsize
        assert object.__itemsize__ == 0
        assert object.__dictoffset__ == 0
        assert object.__weakrefoffset__ == 0
        # variable-size builtins
        assert bytes.__itemsize__ == 1
        assert tuple.__itemsize__ == ptrsize
        assert float.__itemsize__ == 0
        # type's items are PyMemberDef {name, type, offset, flags, doc}
        assert type.__itemsize__ == 5 * ptrsize
        # tp_dict lives inside PyTypeObject, past the PyVarObject header
        assert 3 * ptrsize < type.__dictoffset__ < type.__basicsize__
        # list and dict have C mirrors regardless of their strategy
        assert list.__basicsize__ > object.__basicsize__
        assert list.__itemsize__ == 0
        assert dict.__basicsize__ >= object.__basicsize__
        assert type.__weakrefoffset__ > 0
        class A:
            pass
        class S:
            __slots__ = ('x',)
        class W:
            __slots__ = ('__weakref__',)
        class D:
            __slots__ = ('__dict__',)
        class Sub(A):
            pass
        class SubS(S):
            __slots__ = ()
        # managed dict and weakref, at negative offsets
        assert A.__dictoffset__ == -1
        assert A.__weakrefoffset__ == -4 * ptrsize
        assert A.__basicsize__ >= object.__basicsize__
        assert S.__dictoffset__ == 0
        assert S.__weakrefoffset__ == 0
        assert S.__basicsize__ >= object.__basicsize__
        assert W.__dictoffset__ == 0
        assert W.__weakrefoffset__ == -4 * ptrsize
        assert D.__dictoffset__ == -1
        assert D.__weakrefoffset__ == 0
        assert Sub.__dictoffset__ == -1
        assert Sub.__weakrefoffset__ == -4 * ptrsize
        assert SubS.__dictoffset__ == 0
        assert SubS.__weakrefoffset__ == 0
        for name in ('__basicsize__', '__itemsize__', '__dictoffset__',
                     '__weakrefoffset__'):
            raises(TypeError, vars(type)[name].__get__, 42, int)

        # dataclasses uses the offsets to find inherited implicit slots
        import dataclasses
        @dataclasses.dataclass(slots=True, weakref_slot=True)
        class DC(A):
            pass
        assert DC.__slots__ == ()
        DC()

    def test_vectorcall2(self):
        # Taken from https://github.com/wjakob/pypy_issues at commit 03890103
        # py3.9+ only
        module = self.import_module(name='nanobind1', filename="nanobind1")
        c = module.callable()
        assert c() == 1234

        def f(value):
            assert value == 1234

        module.call(f)

    def test_nanobind2_module_attributes(self):
        # Taken from https://github.com/wjakob/pypy_issues at commit 89a8585
        import sys
        module = self.import_module(name='nanobind2', filename="nanobind2")

        f = module.func()
        if sys.version_info >= (3, 9) or sys.implementation.name == 'pypy':
            assert f.__module__   == "my_module"
        else:
            assert f.__module__   == "nanobind2"
        assert f.__name__ == "my_name"
        assert f.__qualname__ == "my_qualname"

    def test_nanobind2_vectorcall_method(self):
        # Taken from https://github.com/wjakob/pypy_issues at commit 89a8585
        module = self.import_module(name='nanobind2', filename="nanobind2")

        class A:
            def __init__(self):
                self.value = 0

            def my_method(self, *args, **kwargs):
                self.args = args
                self.kwargs = kwargs
                return "success"

        a = A()
        assert module.method_call(a) == "success"
        assert a.args == (1234,) and a.kwargs == {}
        assert module.method_call_kw(a) == "success"
        assert a.args == (1234,) and a.kwargs == {"foo" : "bar"}


        def unbound_method(*args, **kwargs):
            args_value.update(args)
            kwargs_value.update(kwargs)
            return "unbound"

        a.my_method = unbound_method
        kwargs_value = {}
        args_value = set()


        assert module.method_call(a) == "unbound"
        assert args_value == set([1234]) and kwargs_value == {}
        assert module.method_call_kw(a) == "unbound"
        assert args_value == set([1234]) and kwargs_value == {"foo" : "bar"}

    def test_subclass_from_spec(self):
        import sys
        module = self.import_extension("foo", [
            ("subclass_from_class", "METH_O",
            """
                static PyType_Slot HeapType_slots[] = {
                    {Py_tp_doc, "HeapType()\\n--\\n\\nA type with a signature"},
                    {0, 0},
                };


                static PyType_Spec HeapType_spec = {
                    "module.HeapType",
                    sizeof(PyObject),
                    0,
                    Py_TPFLAGS_DEFAULT,
                    HeapType_slots
                };

                return PyType_FromSpecWithBases(&HeapType_spec, args);
            """),
            ("get_qualname", "METH_O",
            """
                return PyType_GetQualName((PyTypeObject *)args);
            """),
            # issue 3318, make sure the name does not include the module
            ("get_type", "METH_NOARGS",
             """
                PyType_Slot CustomHeap_Type_slots[] = {
                    {0, 0},
                };

                PyType_Spec CustomHeap_Type_spec = {
                    "custom.CustomHeap",
                    0,
                    0,
                    Py_TPFLAGS_DEFAULT,
                    CustomHeap_Type_slots,
                };
                return PyType_FromSpec(&CustomHeap_Type_spec);
             """),
            ], prologue="""
            /* issue 4826: note type->tp_as_buffer is not set (not needed
               since O.__buffer__ does not exist) */
            PyObject *make_new_python_type(PyObject* scope,
                         const char *full_name, PyTypeObject *base) {
            PyHeapTypeObject *heap_type = (PyHeapTypeObject *)PyType_Type.tp_alloc(&PyType_Type, 0);
            heap_type->ht_name = PyUnicode_FromString(full_name);

            PyTypeObject *type = &heap_type->ht_type;
            type->tp_name = full_name;
            Py_INCREF(base);
            type->tp_base = base;
            type->tp_basicsize = 0;
            type->tp_as_number = &heap_type->as_number;
            type->tp_as_sequence = &heap_type->as_sequence;
            type->tp_as_mapping = &heap_type->as_mapping;
            type->tp_as_async = &heap_type->as_async;
            type->tp_flags |= Py_TPFLAGS_DEFAULT | Py_TPFLAGS_HEAPTYPE;
            type->tp_flags |= Py_TPFLAGS_BASETYPE | Py_TPFLAGS_DISALLOW_INSTANTIATION;
            PyType_Ready(type);
            PyObject_SetAttrString(scope, full_name, (PyObject*)type);
            return (PyObject *) type;
            }
            """, more_init="""
            /* No error checking */
            PyObject *op = make_new_python_type(mod, "O", &PyBaseObject_Type);
            PyObject *ap = make_new_python_type(mod, "A", (PyTypeObject *) op);
            PyObject *bp = make_new_python_type(mod, "B", (PyTypeObject *) op);
            PyObject *a_tuple_p = PyTuple_New(1);
            PyTuple_SetItem(a_tuple_p, 0, ap);
            PyObject_SetAttrString(bp, "__bases__", a_tuple_p);
        """)

        # bool cannot be a base class
        with raises(TypeError):
            module.subclass_from_class((bool,))

        if sys.implementation.name == 'pypy':
            inttype = module.subclass_from_class((int,))

            # the type does not set Py_TPFLAGS_BASETYPE, so cannot inherit
            with raises(TypeError):
                class int2(inttype):
                    pass

            # Make sure the flag passes to app-level
            assert isinstance(inttype(), int)

            assert module.get_qualname(inttype) == "HeapType"

        custom = module.get_type()
        assert custom.__name__ == "CustomHeap"

        assert module.B.__bases__ == (module.A,)
        e = raises(TypeError, module.B)
        assert str(e.value) == "cannot create 'B' instances"
        # a Python subclass reports its own tp_name, like CPython
        class SubB(module.B):
            pass
        e = raises(TypeError, SubB)
        assert str(e.value) == "cannot create 'SubB' instances"

    def test_multi_inherit_missing_basetype_flag(self):
        # Mirrors numpy gh-23737: combining a C type that does *not* set
        # Py_TPFLAGS_BASETYPE (like np.flexible, whose instance layout adds
        # no fields beyond PyObject) with an unrelated C type that *does*
        # and has a bigger instance layout (like ndarray) must still raise
        # "not an acceptable base type" for the first one. CPython's
        # best_base() checks every base in the tuple, not just the one
        # whose layout ends up winning -- find_best_base() must not let a
        # BASETYPE-ok winner with a bigger layout hide a non-BASETYPE,
        # same-size-as-object co-base.
        module = self.import_extension('foo_multi_basetype', [], prologue="""
            static PyTypeObject NoBase_Type = {
                PyVarObject_HEAD_INIT(NULL, 0)
                "foo_multi_basetype.NoBase",
                sizeof(PyObject),
                0,
            };
            typedef struct {
                PyObject_HEAD
                void *extra1, *extra2, *extra3, *extra4;
            } WithBaseObject;
            static PyTypeObject WithBase_Type = {
                PyVarObject_HEAD_INIT(NULL, 0)
                "foo_multi_basetype.WithBase",
                sizeof(WithBaseObject),
                0,
            };
            """, more_init="""
            NoBase_Type.tp_flags = Py_TPFLAGS_DEFAULT;
            NoBase_Type.tp_base = &PyBaseObject_Type;
            if (PyType_Ready(&NoBase_Type) < 0) INITERROR;
            PyModule_AddObject(mod, "NoBase", (PyObject *)&NoBase_Type);

            WithBase_Type.tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE;
            WithBase_Type.tp_base = &PyBaseObject_Type;
            if (PyType_Ready(&WithBase_Type) < 0) INITERROR;
            PyModule_AddObject(mod, "WithBase", (PyObject *)&WithBase_Type);
        """)
        # sanity: NoBase alone cannot be subclassed
        with raises(TypeError):
            class Y(module.NoBase):
                pass

        # combined with an unrelated, bigger-layout base that does allow
        # subclassing, NoBase's restriction must still apply
        with raises(TypeError):
            class Combined(module.NoBase, module.WithBase):
                pass

        # same, but with a *Python* subclass of WithBase as the second base
        # -- this is exactly numpy's gh-23737 shape:
        #   class X(np.flexible, np.ma.core.MaskedArray): pass
        # where MaskedArray is a Python subclass of the C type ndarray.
        class WithBaseSub(module.WithBase):
            pass
        with raises(TypeError):
            class Combined2(module.NoBase, WithBaseSub):
                pass

    def test_tp_new_mixin_before_ctype(self):
        # A C type with explicit tp_new (like Cython-generated types) must
        # still be called when a Python mixin appears BEFORE it in bases:
        #   class Mixed(PythonMixin, CType): ...
        # The bug: find_best_base() returns PythonMixin when both it and CType
        # share object's layout (tp_basicsize == sizeof(PyObject)), so
        # _find_which_tp_new_to_call() follows PythonMixin.__new__ ->
        # object.__new__ and raises TypeError on extra args.
        # See https://github.com/pypy/pypy/issues/5418
        module = self.import_extension('foo_tp_new_mixin', [
           ("get_type_before_ctype", "METH_NOARGS",
            '''
                Py_INCREF(&Foo_Type);
                return (PyObject *)&Foo_Type;
            '''),
           ("get_type_intermediate", "METH_NOARGS",
            '''
                Py_INCREF(&FooInterm_Type);
                return (PyObject *)&FooInterm_Type;
            '''),
           ("get_type_struct_backing", "METH_NOARGS",
            '''
                Py_INCREF(&FooStruct_Type);
                return (PyObject *)&FooStruct_Type;
            '''),
           ("get_type_from_spec", "METH_NOARGS",
            '''
                static PyType_Slot FooSpec_slots[] = {
                    {Py_tp_new,     FooSpec_new},
                    {Py_tp_dealloc, FooSpec_dealloc},
                    {0, 0}
                };
                static PyType_Spec FooSpec_spec = {
                    "foo_spec_mixin.FooSpec",
                    sizeof(FooSpecObject),
                    0,
                    Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE,
                    FooSpec_slots
                };
                PyObject *tp = PyType_FromSpecWithBases(&FooSpec_spec, NULL);
                return tp;
            ''')],
            prologue='''
            static PyObject *
            Foo_new(PyTypeObject *type, PyObject *args, PyObject *kwds) {
                /* tp_new that accepts any args, like Cython-generated types */
                return type->tp_alloc(type, 0);
            }
            static PyTypeObject Foo_Type = {
                PyVarObject_HEAD_INIT(NULL, 0)
                "foo_tp_new_mixin.Foo",  /* tp_name */
                sizeof(PyObject),        /* tp_basicsize: same as PyObject -> shares object layout */
                0,                       /* tp_itemsize */
                0,                       /* tp_dealloc */
                0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
                Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE,  /* tp_flags */
            };

            typedef struct {
                PyObject ob_base;
                int extra_field;
                int extra_field2;
            } FooIntermObject;

            static PyObject *
            FooInterm_new(PyTypeObject *type, PyObject *args, PyObject *kwds) {
                FooIntermObject *obj = (FooIntermObject *) type->tp_alloc(type, 0);
                if (!obj) return NULL;
                obj->extra_field = 42;
                obj->extra_field2 = 99;
                /* Trigger create_ref path like BlockValuesRefs_add_reference */
                PyObject *attr = PyUnicode_FromString("__class__");
                if (!attr) { Py_DECREF(obj); return NULL; }
                PyObject *cls = PyObject_GetAttr((PyObject*)obj, attr);
                Py_DECREF(attr);
                if (!cls) { Py_DECREF(obj); return NULL; }
                Py_DECREF(cls);
                return (PyObject*)obj;
            }
            static void
            FooInterm_dealloc(FooIntermObject *op) {
                Py_TYPE(op)->tp_free(op);
            }
            static PyTypeObject FooInterm_Type = {
                PyVarObject_HEAD_INIT(NULL, 0)
                "foo_tp_new_interm.FooInterm",  /* tp_name */
                sizeof(FooIntermObject),         /* tp_basicsize > sizeof(PyObject) */
                0,                               /* tp_itemsize */
                (destructor)FooInterm_dealloc,   /* tp_dealloc */
                0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
                Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE,
            };

            typedef struct {
                PyObject ob_base;
                int extra_field;
            } FooStructObject;

            static PyObject *
            FooStruct_new(PyTypeObject *type, PyObject *args, PyObject *kwds) {
                FooStructObject *obj = (FooStructObject *) type->tp_alloc(type, 0);
                if (!obj) return NULL;
                obj->extra_field = 42;
                /* Trigger cpyext_tp_getattro_object -> create_ref path */
                PyObject *attr = PyUnicode_FromString("__class__");
                if (!attr) { Py_DECREF(obj); return NULL; }
                PyObject *cls = PyObject_GetAttr((PyObject*)obj, attr);
                Py_DECREF(attr);
                if (!cls) { Py_DECREF(obj); return NULL; }
                Py_DECREF(cls);
                return (PyObject*)obj;
            }
            static void
            FooStruct_dealloc(FooStructObject *op) {
                Py_TYPE(op)->tp_free(op);
            }
            static PyTypeObject FooStruct_Type = {
                PyVarObject_HEAD_INIT(NULL, 0)
                "foo_tp_new_struct.FooStruct", /* tp_name */
                sizeof(FooStructObject),        /* tp_basicsize > sizeof(PyObject) */
                0,                              /* tp_itemsize */
                (destructor)FooStruct_dealloc,  /* tp_dealloc */
                0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0,
                Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE,
            };

            typedef struct {
                PyObject ob_base;
                int extra_field;
                int extra_field2;
            } FooSpecObject;

            static PyObject *
            FooSpec_new(PyTypeObject *type, PyObject *args, PyObject *kwds) {
                FooSpecObject *obj = (FooSpecObject *) type->tp_alloc(type, 0);
                if (!obj) return NULL;
                /* Write to extra fields; if tp_basicsize was not propagated
                   correctly these writes corrupt the malloc heap. */
                obj->extra_field  = 111;
                obj->extra_field2 = 222;
                /* Trigger cpyext_tp_getattro -> create_ref path */
                PyObject *attr = PyUnicode_FromString("__class__");
                if (!attr) { Py_DECREF(obj); return NULL; }
                PyObject *cls = PyObject_GetAttr((PyObject*)obj, attr);
                Py_DECREF(attr);
                if (!cls) { Py_DECREF(obj); return NULL; }
                Py_DECREF(cls);
                return (PyObject*)obj;
            }
            static void
            FooSpec_dealloc(FooSpecObject *op) {
                Py_TYPE(op)->tp_free(op);
            }
            ''',
            more_init='''
                Foo_Type.tp_new = Foo_new;
                if (PyType_Ready(&Foo_Type) < 0) INITERROR;
                FooInterm_Type.tp_new = FooInterm_new;
                if (PyType_Ready(&FooInterm_Type) < 0) INITERROR;
                FooStruct_Type.tp_new = FooStruct_new;
                if (PyType_Ready(&FooStruct_Type) < 0) INITERROR;
            ''')

        # A C type with explicit tp_new (like Cython-generated types) must
        # still be called when a Python mixin appears BEFORE it in bases:
        #   class Mixed(PythonMixin, CType): ...
        # The bug: find_best_base() returns PythonMixin when both it and CType
        # share object's layout (tp_basicsize == sizeof(PyObject)), so
        # _find_which_tp_new_to_call() follows PythonMixin.__new__ ->
        # object.__new__ and raises TypeError on extra args.
        # See https://github.com/pypy/pypy/issues/5418
        CBase = module.get_type_before_ctype()
        assert CBase.__new__ is not object.__new__

        class PythonMixin:
            pass

        class Mixed(PythonMixin, CBase):
            def __init__(self, value):
                self.value = value

        class SubMixed(Mixed):
            pass

        # Must call Foo_new (not object.__new__) even with extra args
        obj = Mixed(42)
        assert obj.value == 42
        obj2 = SubMixed(99)
        assert obj2.value == 99

        # Like the above but with an intermediate Python class between the
        # user's class and the C extension type, mimicking the pandas
        # hierarchy: NumpyBlock(BlockPython) where BlockPython(Mixin, CBase)
        # MRO: [NumpyBlock, BlockPython, Mixin, CBase, object]
        # This exercises the two-level recursion in _find_which_tp_new_to_call:
        #   NumpyBlock -> best_base=BlockPython -> lookup finds CBase.__new__
        #   -> recurse into BlockPython -> best_base=CBase -> terminate
        CBase = module.get_type_intermediate()
        assert CBase.__new__ is not object.__new__

        class Mixin:
            pass

        # Intermediate Python class (Block_Python analog)
        # MRO: [BlockPython, Mixin, CBase, object]
        class BlockPython(Mixin, CBase):
            pass

        # User's instantiated class (NumpyBlock analog)
        # MRO: [NumpyBlock, BlockPython, Mixin, CBase, object]
        class NumpyBlock(BlockPython):
            def __init__(self, value):
                self.value = value

        # CBase's tp_new must be called with type=NumpyBlock; if tp_basicsize
        # is not propagated correctly the two extra_field writes corrupt the heap
        obj = NumpyBlock(42)
        assert obj.value == 42
        obj2 = NumpyBlock(99)
        assert obj2.value == 99

        # Like the first case but with tp_basicsize > sizeof(PyObject).  When
        # the C type has its own layout (force_new_layout=True),
        # find_best_base() returns the C type rather than PythonMixin, so
        # _find_which_tp_new_to_call() takes the recursive branch (elif
        # is_tp_new_wrapper) instead of the "skip object.__new__" branch.
        #
        # The tp_new also calls PyObject_GetAttr on the freshly allocated
        # object, exercising the cpyext_tp_getattro_object -> create_ref path
        # that appears in the pandas crash trace.
        CBase = module.get_type_struct_backing()
        assert CBase.__new__ is not object.__new__

        class PythonMixin:
            pass

        class Mixed(PythonMixin, CBase):
            def __init__(self, value):
                self.value = value

        class SubMixed(Mixed):
            pass

        obj = Mixed(42)
        assert obj.value == 42
        obj2 = SubMixed(99)
        assert obj2.value == 99

        # Regression test for the PyType_FromModuleAndSpec / PyType_FromSpecWithBases
        # new_layout bug: when flag_heaptype=True (set by the spec API),
        # PyPy incorrectly uses sizeof(PyHeapTypeObject) as minsize, so a type
        # with basicsize < sizeof(PyHeapTypeObject) gets new_layout=False.
        # That makes find_best_base() prefer the Python mixin over the C type,
        # so Python subclasses inherit tp_basicsize=24 (object) instead of
        # the struct size, causing tp_alloc to under-allocate and writes to
        # extra fields corrupt the heap.
        #
        # Mirrors the pandas pattern:
        #   libinternals.Block  <- PyType_FromSpecWithBases (struct with extra fields)
        #   Block(PandasObject, libinternals.Block)  <- intermediate Python class
        #   NumpyBlock(Block)  <- user-instantiated subclass
        CBase = module.get_type_from_spec()
        # CBase was created via PyType_FromSpecWithBases - it carries
        # Py_TPFLAGS_HEAPTYPE; the bug triggers when building the Python
        # subclass hierarchy below.
        assert CBase.__new__ is not object.__new__

        class Mixin:
            pass

        # Intermediate Python class (pandas Block analog)
        class BlockPython(Mixin, CBase):
            pass

        # User class (pandas NumpyBlock analog)
        class NumpyBlock(BlockPython):
            def __init__(self, value):
                self.value = value

        # If tp_basicsize was not propagated, these writes corrupt malloc
        # metadata and either crash here or in a later allocation.
        obj = NumpyBlock(42)
        assert obj.value == 42
        obj2 = NumpyBlock(99)
        assert obj2.value == 99

    def test_multiple_inheritance_ctypes_with_weakref_or_dict(self):
        # taken from test_capi test_multiple_inheritance_ctypes_with_weakref_or_dict:
        # types created via PyType_FromSpec that carry tp_dictoffset or
        # tp_weaklistoffset should be combinable in multiple inheritance
        # without raising "instance layout conflicts".
        module = self.import_extension('foo_heapctype', [
            ("dictptr_is_null", "METH_O",
            """
                return PyBool_FromLong(_PyObject_GetDictPtr(args) == NULL);
            """),
            ("visit_managed_dict", "METH_O",
            """
                return PyLong_FromLong(
                    _PyObject_VisitManagedDict(args, count_visit, NULL));
            """),
            ("managed_flags", "METH_O",
            """
                unsigned long f = ((PyTypeObject *)args)->tp_flags;
                return PyLong_FromUnsignedLong(
                    f & (Py_TPFLAGS_MANAGED_DICT | Py_TPFLAGS_MANAGED_WEAKREF));
            """),
            ],
            prologue="""
                #include <structmember.h>

                static int count_visit(PyObject *o, void *arg) { return 1; }

                typedef struct {
                    PyObject_HEAD
                    PyObject *dict;
                } HeapCTypeWithDictObject;

                static void
                heapctypewithdict_dealloc(HeapCTypeWithDictObject* self)
                {
                    PyTypeObject *tp = Py_TYPE(self);
                    Py_XDECREF(self->dict);
                    PyObject_Free(self);
                    Py_DECREF(tp);
                }

                static PyGetSetDef heapctypewithdict_getsetlist[] = {
                    {"__dict__", PyObject_GenericGetDict, PyObject_GenericSetDict},
                    {NULL}
                };

                static struct PyMemberDef heapctypewithdict_members[] = {
                    {"dictobj", T_OBJECT, offsetof(HeapCTypeWithDictObject, dict)},
                    {"__dictoffset__", T_PYSSIZET,
                      offsetof(HeapCTypeWithDictObject, dict), READONLY},
                    {NULL}
                };

                static PyType_Slot HeapCTypeWithDict_slots[] = {
                    {Py_tp_members, heapctypewithdict_members},
                    {Py_tp_getset, heapctypewithdict_getsetlist},
                    {Py_tp_dealloc, heapctypewithdict_dealloc},
                    {0, 0},
                };

                static PyType_Spec HeapCTypeWithDict_spec = {
                    "foo_heapctype.HeapCTypeWithDict",
                    sizeof(HeapCTypeWithDictObject),
                    0,
                    Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE,
                    HeapCTypeWithDict_slots
                };

                static PyType_Spec HeapCTypeWithDict2_spec = {
                    "foo_heapctype.HeapCTypeWithDict2",
                    sizeof(HeapCTypeWithDictObject),
                    0,
                    Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE,
                    HeapCTypeWithDict_slots
                };

                typedef struct {
                    PyObject_HEAD
                    PyObject *weakreflist;
                } HeapCTypeWithWeakrefObject;

                static struct PyMemberDef heapctypewithweakref_members[] = {
                    {"weakreflist", T_OBJECT,
                      offsetof(HeapCTypeWithWeakrefObject, weakreflist)},
                    {"__weaklistoffset__", T_PYSSIZET,
                      offsetof(HeapCTypeWithWeakrefObject, weakreflist), READONLY},
                    {NULL}
                };

                static void
                heapctypewithweakref_dealloc(HeapCTypeWithWeakrefObject* self)
                {
                    PyTypeObject *tp = Py_TYPE(self);
                    if (self->weakreflist != NULL)
                        PyObject_ClearWeakRefs((PyObject *) self);
                    Py_XDECREF(self->weakreflist);
                    PyObject_Free(self);
                    Py_DECREF(tp);
                }

                static PyType_Slot HeapCTypeWithWeakref_slots[] = {
                    {Py_tp_members, heapctypewithweakref_members},
                    {Py_tp_dealloc, heapctypewithweakref_dealloc},
                    {0, 0},
                };

                static PyType_Spec HeapCTypeWithWeakref_spec = {
                    "foo_heapctype.HeapCTypeWithWeakref",
                    sizeof(HeapCTypeWithWeakrefObject),
                    0,
                    Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE,
                    HeapCTypeWithWeakref_slots
                };

                static PyType_Spec HeapCTypeWithWeakref2_spec = {
                    "foo_heapctype.HeapCTypeWithWeakref2",
                    sizeof(HeapCTypeWithWeakrefObject),
                    0,
                    Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE,
                    HeapCTypeWithWeakref_slots
                };
            """,
            more_init="""
                PyObject *t;
                #define ADD_TYPE(spec, name)                         \\
                    t = PyType_FromSpec(spec);                       \\
                    if (t == NULL) INITERROR;                        \\
                    PyModule_AddObject(mod, name, t);
                ADD_TYPE(&HeapCTypeWithDict_spec, "HeapCTypeWithDict");
                ADD_TYPE(&HeapCTypeWithDict2_spec, "HeapCTypeWithDict2");
                ADD_TYPE(&HeapCTypeWithWeakref_spec, "HeapCTypeWithWeakref");
                ADD_TYPE(&HeapCTypeWithWeakref2_spec, "HeapCTypeWithWeakref2");
                #undef ADD_TYPE
            """)
        class Both1(module.HeapCTypeWithWeakref, module.HeapCTypeWithDict):
            pass
        class Both2(module.HeapCTypeWithDict, module.HeapCTypeWithWeakref):
            pass
        for cls in (module.HeapCTypeWithDict, module.HeapCTypeWithDict2,
                    module.HeapCTypeWithWeakref, module.HeapCTypeWithWeakref2):
            for cls2 in (module.HeapCTypeWithDict, module.HeapCTypeWithDict2,
                         module.HeapCTypeWithWeakref, module.HeapCTypeWithWeakref2):
                if cls is not cls2:
                    class S(cls, cls2):
                        pass
            class B1(Both1, cls):
                pass
            class B2(Both2, cls):
                pass

        # app-level subclasses inherit a C base's real slot offsets ...
        import struct
        ptrsize = struct.calcsize('P')
        class SubDict(module.HeapCTypeWithDict):
            pass
        class SubWeakref(module.HeapCTypeWithWeakref):
            pass
        assert SubDict.__dictoffset__ == module.HeapCTypeWithDict.__dictoffset__ > 0
        assert SubDict.__weakrefoffset__ == -4 * ptrsize
        assert SubWeakref.__weakrefoffset__ == module.HeapCTypeWithWeakref.__weakrefoffset__ > 0
        assert SubWeakref.__dictoffset__ == -1
        assert module.managed_flags(SubDict) == (1 << 3)
        assert module.managed_flags(SubWeakref) == (1 << 4)
        sd = SubDict()
        sd.x = 1
        assert not module.dictptr_is_null(sd)
        # ... while plain app-level classes get the managed sentinels,
        # which C never dereferences
        class A:
            pass
        class S:
            __slots__ = ()
        a = A()
        a.x = 1
        assert module.dictptr_is_null(a)
        assert module.dictptr_is_null(S())
        assert module.visit_managed_dict(a) == 0
        assert module.managed_flags(A) == (1 << 3) | (1 << 4)
        assert module.managed_flags(S) == 0
        assert module.managed_flags(object) == 0

    def test_have_gc_flag_inherited(self):
        # Regression test for issue 5556: Py_TPFLAGS_HAVE_GC (together with
        # tp_traverse/tp_clear) must be inherited by a subtype that doesn't
        # define its own tp_traverse/tp_clear.
        module = self.import_extension('foo_5556', [
            ("get_type", "METH_NOARGS", """
                return PyType_FromSpec(&Repro_spec);
             """),
            ("is_gc", "METH_O", """
                return PyBool_FromLong(PyType_IS_GC((PyTypeObject *)args));
             """)],
            prologue="""
            static int
            Repro_traverse(PyObject *self, visitproc visit, void *arg)
            {
                return 0;
            }

            static PyType_Slot Repro_slots[] = {
                {Py_tp_traverse, Repro_traverse},
                {0, 0}
            };

            static PyType_Spec Repro_spec = {
                "foo_5556.Repro",
                sizeof(PyObject),
                0,
                Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE | Py_TPFLAGS_HAVE_GC,
                Repro_slots
            };
            """)
        Repro = module.get_type()
        assert module.is_gc(Repro)

        class Sub(Repro):
            pass
        assert module.is_gc(Sub)

    def test_static_type_collection_flags(self):
        # mimics what Cython emits for @cython.collection_type("sequence"|
        # "mapping") on a static type (CYTHON_USE_TYPE_SPECS=0, see
        # cython/cython#5030): the Py_TPFLAGS_SEQUENCE / Py_TPFLAGS_MAPPING
        # bit is the only thing that marks the type, and it is set before
        # PyType_Ready. Like Cython's memoryview classes, both types here
        # also implement the *other* protocol, so the flag has to win over
        # the slot-based guess in W_PyCTypeObject.__init__.
        module = self.import_extension('foo_collection_flags', [], prologue="""
            static Py_ssize_t collection_length(PyObject *self)
            {
                return 0;
            }
            static PyObject *collection_subscript(PyObject *self, PyObject *k)
            {
                Py_RETURN_NONE;
            }
            static PyObject *collection_item(PyObject *self, Py_ssize_t i)
            {
                Py_RETURN_NONE;
            }

            /* a sequence-flagged type that only has mp_subscript */
            static PyMappingMethods seq_as_mapping = {
                collection_length,
                collection_subscript,
                0,
            };
            static PyTypeObject Seq_Type = {
                PyVarObject_HEAD_INIT(NULL, 0)
                "foo_collection_flags.Seq",
                sizeof(PyObject),
                0,
            };

            /* a mapping-flagged type that only has sq_item */
            static PySequenceMethods map_as_sequence = {
                collection_length,
                0,
                0,
                collection_item,
                0,
            };
            static PyTypeObject Map_Type = {
                PyVarObject_HEAD_INIT(NULL, 0)
                "foo_collection_flags.Map",
                sizeof(PyObject),
                0,
            };
            """, more_init="""
            Seq_Type.tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE |
                                Py_TPFLAGS_SEQUENCE;
            Seq_Type.tp_base = &PyBaseObject_Type;
            Seq_Type.tp_new = PyType_GenericNew;
            Seq_Type.tp_as_mapping = &seq_as_mapping;
            if (PyType_Ready(&Seq_Type) < 0) INITERROR;
            PyModule_AddObject(mod, "Seq", (PyObject *)&Seq_Type);

            Map_Type.tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE |
                                Py_TPFLAGS_MAPPING;
            Map_Type.tp_base = &PyBaseObject_Type;
            Map_Type.tp_new = PyType_GenericNew;
            Map_Type.tp_as_sequence = &map_as_sequence;
            if (PyType_Ready(&Map_Type) < 0) INITERROR;
            PyModule_AddObject(mod, "Map", (PyObject *)&Map_Type);
        """)
        # match/case is not py2 syntax, and this file is imported by the
        # host interpreter when running untranslated
        ns = {}
        exec("""if 1:
            def classify(obj):
                match obj:
                    case {}:
                        return "mapping"
                    case [*_]:
                        return "sequence"
                    case _:
                        return "other"
        """, ns)
        classify = ns["classify"]

        Py_TPFLAGS_SEQUENCE = 1 << 5
        Py_TPFLAGS_MAPPING = 1 << 6
        assert module.Seq.__flags__ & Py_TPFLAGS_SEQUENCE
        assert not module.Seq.__flags__ & Py_TPFLAGS_MAPPING
        assert module.Map.__flags__ & Py_TPFLAGS_MAPPING
        assert not module.Map.__flags__ & Py_TPFLAGS_SEQUENCE

        assert classify(module.Seq()) == "sequence"
        assert classify(module.Map()) == "mapping"

        # like Cython's undecorated memoryview subclasses, a plain subclass
        # inherits the flag
        class SeqSub(module.Seq):
            pass
        class MapSub(module.Map):
            pass
        assert classify(SeqSub()) == "sequence"
        assert classify(MapSub()) == "mapping"

    # messes with leak detection, leave at the end of the tests
    def test_nanobind2_tp_traverse(self):
        # Taken from https://github.com/wjakob/pypy_issues at commit 89a8585
        import gc
        import sys
        if sys.implementation.name == 'pypy':
            skip("tp_traverse not yet implemented in PyPy")
        module = self.import_module(name='nanobind2', filename="nanobind2")
        # Create an unreferenced cycle
        a = module.wrapper()
        a.nested = a
        del a
        for i in range(5):
            gc.collect()
        gl = module.global_list
        assert gl == ['wrapper tp_init called.',
                      'wrapper tp_traverse called.',
                      'wrapper tp_traverse called.',
                      'wrapper tp_clear called.',
                      'wrapper tp_dealloc called.',
                     ]

    def test_nanobind2_module_attributes(self):
        # Taken from https://github.com/wjakob/pypy_issues at commit 89a8585
        import sys
        module = self.import_module(name='nanobind2', filename="nanobind2")

        f = module.func()
        if sys.version_info >= (3, 9) or sys.implementation.name == 'pypy':
            assert f.__module__   == "my_module"
        else:
            assert f.__module__   == "nanobind2"
        assert f.__name__ == "my_name"
        assert f.__qualname__ == "my_qualname"

    def test_nanobind2_vectorcall_method(self):
        # Taken from https://github.com/wjakob/pypy_issues at commit 89a8585
        module = self.import_module(name='nanobind2', filename="nanobind2")

        class A:
            def __init__(self):
                self.value = 0

            def my_method(self, *args, **kwargs):
                self.args = args
                self.kwargs = kwargs
                return "success"

        a = A()
        assert module.method_call(a) == "success"
        assert a.args == (1234,) and a.kwargs == {}
        assert module.method_call_kw(a) == "success"
        assert a.args == (1234,) and a.kwargs == {"foo" : "bar"}


        def unbound_method(*args, **kwargs):
            args_value.update(args)
            kwargs_value.update(kwargs)
            return "unbound"

        a.my_method = unbound_method
        kwargs_value = {}
        args_value = set()


        assert module.method_call(a) == "unbound"
        assert args_value == set([1234]) and kwargs_value == {}
        assert module.method_call_kw(a) == "unbound"
        assert args_value == set([1234]) and kwargs_value == {"foo" : "bar"}

