from rpython.rlib.unroll import unrolling_iterable
from rpython.rlib import jit, rawrefcount
from rpython.rlib.objectmodel import specialize, we_are_translated, keepalive_until_here
from rpython.rtyper.lltypesystem import rffi, lltype
from rpython.rlib.rarithmetic import widen

from pypy.interpreter.baseobjspace import DescrMismatch
from pypy.interpreter.error import oefmt
from pypy.interpreter.typedef import GetSetProperty, TypeDef, interp_attrproperty
from pypy.interpreter.gateway import interp2app
from pypy.module.__builtin__.abstractinst import abstract_issubclass_w
from pypy.module.cpyext import structmemberdefs
from pypy.module.cpyext.api import (
    cpython_api, cpython_struct, bootstrap_function, Py_ssize_t,
    slot_function, generic_cpy_call, METH_VARARGS, METH_KEYWORDS, CANNOT_FAIL,
    build_type_checkers_flags, cts, parse_dir, PyTypeObject,
    PyTypeObjectPtr, Py_buffer, generic_cpy_call_dont_convert_result,
    Py_TPFLAGS_HEAPTYPE, Py_TPFLAGS_READY, Py_TPFLAGS_READYING,
    Py_TPFLAGS_LONG_SUBCLASS, Py_TPFLAGS_LIST_SUBCLASS,
    Py_TPFLAGS_TUPLE_SUBCLASS, Py_TPFLAGS_UNICODE_SUBCLASS,
    Py_TPFLAGS_DICT_SUBCLASS, Py_TPFLAGS_BASE_EXC_SUBCLASS,
    Py_TPFLAGS_TYPE_SUBCLASS,
    Py_TPFLAGS_BYTES_SUBCLASS, Py_TPFLAGS_BASETYPE, Py_TPFLAGS_DISALLOW_INSTANTIATION,
    Py_TPFLAGS_HAVE_VECTORCALL, Py_TPFLAGS_METHOD_DESCRIPTOR, Py_TPFLAGS_IMMUTABLETYPE,
    Py_TPFLAGS_HAVE_GC, Py_TPFLAGS_ITEMS_AT_END, Py_RELATIVE_OFFSET,
    ALIGNOF_MAX_ALIGN_T, Py_TPFLAGS_MANAGED_DICT, Py_TPFLAGS_MANAGED_WEAKREF,
    MANAGED_DICT_OFFSET, MANAGED_WEAKREF_OFFSET,
    PyObject, PyVarObject,
    )

from rpython.tool.cparser import CTypeSpace
from pypy.module.cpyext.methodobject import (W_PyCClassMethodObject,
    PyCFunction, PyMethodDef,
    W_PyCMethodObject, W_PyCFunctionObject, W_PyCWrapperObject)
from pypy.module.cpyext.modsupport import convert_method_defs
from pypy.module.cpyext.pyobject import (
    make_ref, from_ref, get_typedescr, make_typedescr,
    track_reference, track_static_reference, decref, as_pyobj, incref,
    pyobj_raw_alloc, CPyExtDictTerminator)
from pypy.module.cpyext.slotdefs import (
    slotdefs_for_tp_slots, slotdefs_for_wrappers, slotdefs_for_wrappers_reversed,
    get_slot_tp_function,
    llslot)
from pypy.module.cpyext.state import State
from pypy.module.cpyext.structmember import PyMember_GetOne, PyMember_SetOne
from pypy.module.cpyext.typeobjectdefs import (
    PyGetSetDef, PyMemberDef, PyMappingMethods,
    PyNumberMethods, PySequenceMethods, PyBufferProcs)
from pypy.module.cpyext.unicodeobject import PyUnicode_AsUTF8
from pypy.objspace.std.typeobject import (W_TypeObject, find_best_base,
    extract_doc, extract_txtsig, _calculate_metaclass, PATMA_SEQUENCE,
    PATMA_MAPPING)


#WARN_ABOUT_MISSING_SLOT_FUNCTIONS = False

PyType_Check, PyType_CheckExact = build_type_checkers_flags("Type")

PyHeapTypeObject = cts.gettype('PyHeapTypeObject *')

cts.parse_header(parse_dir / "typeslots.h")


class W_GetSetPropertyEx(GetSetProperty):
    def __init__(self, getset, w_type):
        self.getset = getset
        self.w_type = w_type
        doc = fset = fget = fdel = None
        if getset.c_doc:
            doc = rffi.constcharp2str(getset.c_doc)
        if getset.c_get:
            fget = GettersAndSetters.getter.im_func
        if getset.c_set:
            fset = GettersAndSetters.setter.im_func
            fdel = GettersAndSetters.deleter.im_func
        GetSetProperty.__init__(self, fget, fset, fdel, doc,
                                cls=None, use_closure=True,
                                tag="cpyext_1")
        self.name = rffi.constcharp2str(getset.c_name)

    def readonly_attribute(self, space):   # overwritten
        raise oefmt(space.w_AttributeError,
            "attribute '%s' of '%N' objects is not writable",
            self.name, self.w_type)


@cpython_api([PyTypeObjectPtr, lltype.Ptr(PyGetSetDef)], PyObject, result_is_ll=True, abi3=True)
def PyDescr_NewGetSet(space, w_type, getset):
    # Note the arguments are reversed
    w_descr = W_GetSetPropertyEx(getset, w_type)
    return make_ref(space, w_descr, w_type)

def make_GetSet(space, getsetprop):
    py_getsetdef = lltype.malloc(PyGetSetDef, flavor='raw')
    doc = getsetprop.doc
    if doc:
        py_getsetdef.c_doc = rffi.cast(rffi.CONST_CCHARP, rffi.str2charp(doc))
    else:
        py_getsetdef.c_doc = rffi.cast(rffi.CONST_CCHARP, 0)
    py_getsetdef.c_name = rffi.cast(rffi.CONST_CCHARP,
                                    rffi.str2charp(getsetprop.getname(space)))
    # XXX FIXME - actually assign these !!!
    py_getsetdef.c_get = cts.cast('getter', 0)
    py_getsetdef.c_set = cts.cast('setter', 0)
    py_getsetdef.c_closure = cts.cast('void*', 0)
    return py_getsetdef


class W_MemberDescr(GetSetProperty):
    name = 'member_descriptor'
    def __init__(self, member, w_type):
        self.member = member
        self.name = rffi.constcharp2str(member.c_name)
        self.w_type = w_type
        flags = rffi.cast(lltype.Signed, member.c_flags)
        doc = set = None
        if member.c_doc:
            doc = rffi.constcharp2str(member.c_doc)
        get = GettersAndSetters.member_getter.im_func
        del_ = GettersAndSetters.member_delete.im_func
        if not (flags & structmemberdefs.READONLY):
            set = GettersAndSetters.member_setter.im_func
        GetSetProperty.__init__(self, get, set, del_, doc,
                                cls=None, use_closure=True,
                                tag="cpyext_2")

# change the typedef name
W_MemberDescr.typedef = TypeDef(
    "member_descriptor",
    __get__ = interp2app(GetSetProperty.descr_property_get),
    __set__ = interp2app(GetSetProperty.descr_property_set),
    __delete__ = interp2app(GetSetProperty.descr_property_del),
    __name__ = interp_attrproperty('name', cls=GetSetProperty,
        wrapfn="newtext_or_none"),
    __objclass__ = GetSetProperty(GetSetProperty.descr_get_objclass),
    __doc__ = interp_attrproperty('doc', cls=GetSetProperty,
        wrapfn="newtext_or_none"),
    )
assert not W_MemberDescr.typedef.acceptable_as_base_class  # no __new__

@bootstrap_function
def init_memberdescrobject(space):
    make_typedescr(W_MemberDescr.typedef,
                   basestruct=cts.gettype('PyMemberDescrObject'),
                   attach=memberdescr_attach,
                   realize=memberdescr_realize,
                   dealloc=descr_dealloc,
                   )
    make_typedescr(W_GetSetPropertyEx.typedef,
                   basestruct=cts.gettype('PyGetSetDescrObject'),
                   attach=getsetdescr_attach,
                   dealloc=descr_dealloc,
                   )
    make_typedescr(W_PyCClassMethodObject.typedef,
                   basestruct=cts.gettype('PyMethodDescrObject'),
                   attach=methoddescr_attach,
                   realize=classmethoddescr_realize,
                   dealloc=descr_dealloc,
                   )
    make_typedescr(W_PyCMethodObject.typedef,
                   basestruct=cts.gettype('PyMethodDescrObject'),
                   attach=methoddescr_attach,
                   realize=methoddescr_realize,
                   dealloc=descr_dealloc,
                   )
    make_typedescr(W_PyCWrapperObject.typedef,
                   basestruct=cts.gettype('PyWrapperDescrObject'),
                   attach=wrapperdescr_attach,
                   realize=wrapperdescr_realize,
                   dealloc=wrapper_dealloc,
                   )

def init_descr(space, py_obj, w_type, name):
    """Initialises the common fields in a PyDescrObject

    Arguments:
        py_obj: PyObject* pointer to a PyDescrObject
        w_type: W_TypeObject
        c_name: char*
    """
    py_descr = cts.cast('PyDescrObject*', py_obj)
    py_descr.c_d_type = cts.cast(
        'PyTypeObject*', make_ref(space, w_type))
    py_descr.c_d_name = make_ref(space, space.newtext(name))

@slot_function([PyObject], lltype.Void)
def descr_dealloc(space, py_obj):
    from pypy.module.cpyext.object import _dealloc
    py_descr = cts.cast('PyDescrObject*', py_obj)
    decref(space, py_descr.c_d_type)
    decref(space, py_descr.c_d_name)
    _dealloc(space, py_obj)

def memberdescr_attach(space, py_obj, w_obj, w_userdata=None):
    """
    Fills a newly allocated PyMemberDescrObject with the given W_MemberDescr
    object. The values must not be modified.
    """
    py_memberdescr = cts.cast('PyMemberDescrObject*', py_obj)
    assert isinstance(w_obj, W_MemberDescr)
    py_memberdescr.c_d_member = w_obj.member
    init_descr(space, py_obj, w_obj.w_type, w_obj.name)

def memberdescr_realize(space, obj):
    # XXX NOT TESTED When is this ever called?
    member = cts.cast('PyMemberDef*', obj)
    w_type = from_ref(space, rffi.cast(PyObject, obj.c_ob_type))
    w_obj = space.allocate_instance(W_MemberDescr, w_type)
    w_obj.__init__(member, w_type)
    track_reference(space, obj, w_obj)
    return w_obj

def getsetdescr_attach(space, py_obj, w_obj, w_userdata=None):
    """
    Fills a newly allocated PyGetSetDescrObject with the given W_GetSetPropertyEx
    object. The values must not be modified.
    """
    py_getsetdescr = cts.cast('PyGetSetDescrObject*', py_obj)
    if not isinstance(w_obj, W_GetSetPropertyEx):
        assert isinstance(w_obj, GetSetProperty)
        py_getsetdef = make_GetSet(space, w_obj)
        if w_userdata is None:
            # Not reached via a type's tp_dict (see dict_attach), e.g. the
            # getset descriptors of getset_descriptor itself, or one found
            # through gc.get_objects(). Fall back to the owning class.
            if w_obj.w_objclass is not None:
                w_userdata = w_obj.w_objclass
            elif w_obj.reqcls is not None:
                w_userdata = space.gettypeobject(w_obj.reqcls.typedef)
            else:
                w_userdata = space.w_object
        assert space.isinstance_w(w_userdata, space.w_type)
        w_obj = W_GetSetPropertyEx(py_getsetdef, w_userdata)
        # now w_obj.getset is py_getsetdef, which was freshly allocated
        # XXX how is this ever released?
    assert isinstance(w_obj, W_GetSetPropertyEx)
    py_getsetdescr.c_d_getset = w_obj.getset
    init_descr(space, py_obj, w_obj.w_type, w_obj.name)

def methoddescr_attach(space, py_obj, w_obj, w_userdata=None):
    py_methoddescr = cts.cast('PyMethodDescrObject*', py_obj)
    assert isinstance(w_obj, W_PyCFunctionObject)
    py_methoddescr.c_d_method = w_obj.ml
    init_descr(space, py_obj, w_obj.w_objclass, w_obj.name)

def classmethoddescr_realize(space, obj):
    # XXX NOT TESTED When is this ever called?
    method = rffi.cast(lltype.Ptr(PyMethodDef), obj)
    w_type = from_ref(space, rffi.cast(PyObject, obj.c_ob_type))
    w_obj = space.allocate_instance(W_PyCClassMethodObject, w_type)
    assert isinstance(w_type, W_TypeObject)
    w_obj.__init__(space, method, w_type, w_type.qualname)
    track_reference(space, obj, w_obj)
    return w_obj

def methoddescr_realize(space, obj):
    # XXX NOT TESTED When is this ever called?
    method = rffi.cast(lltype.Ptr(PyMethodDef), obj)
    w_type = from_ref(space, rffi.cast(PyObject, obj.c_ob_type))
    w_obj = space.allocate_instance(W_PyCMethodObject, w_type)
    assert isinstance(w_type, W_TypeObject)
    w_obj.__init__(space, method, None, None, w_type, w_type.qualname)
    track_reference(space, obj, w_obj)
    return w_obj

def wrapperdescr_attach(space, py_obj, w_obj, w_userdata=None): 
    assert isinstance(w_obj, W_PyCWrapperObject)
    py_methoddescr = cts.cast('PyWrapperDescrObject*', py_obj)
    init_descr(space, py_obj, w_obj.w_objclass, w_obj.getname(space))
    py_methoddescr.c_d_wrapped = w_obj.get_func_to_call()
    # CPython starts from the d_base, since this is the basic structure
    # filled in by the slotdef macros in Objects/typeobject.c
    # We only need it for compatibility, so we leave it all 0.
    # see the way wrapperbase is modified in test/specmethdocstring.c,
    # which adds a docstring to the slot function via d_base.doc
    py_methoddescr.c_d_base = lltype.malloc(cts.gettype('struct wrapperbase'),
                                zero=True, flavor='raw', track_allocation=False)

def wrapperdescr_realize(space, obj):
    raise oefmt(space.w_RuntimeError,
        "cannot yet create a Python wrapper_descriptor from a C "
        "PyWrapperDescrObject. Please report this to PyPy")

@slot_function([PyObject], lltype.Void)
def wrapper_dealloc(space, py_obj):
    from pypy.module.cpyext.object import _dealloc
    py_descr = cts.cast('PyDescrObject*', py_obj)
    if py_descr:
        decref(space, py_descr.c_d_type)
        decref(space, py_descr.c_d_name)
        py_wrapperdescr = cts.cast('PyWrapperDescrObject*', py_obj)
        if py_wrapperdescr.c_d_base:
            lltype.free(py_wrapperdescr.c_d_base, flavor="raw", track_allocation=False)
            py_wrapperdescr.c_d_base = rffi.cast(cts.gettype('struct wrapperbase*'), 0)
    _dealloc(space, py_obj)

def convert_getset_defs(space, dict_w, getsets, w_type):
    getsets = rffi.cast(rffi.CArrayPtr(PyGetSetDef), getsets)
    if getsets:
        i = -1
        while True:
            i = i + 1
            getset = getsets[i]
            name = getset.c_name
            if not name:
                break
            name = rffi.constcharp2str(name)
            w_descr = W_GetSetPropertyEx(getset, w_type)
            dict_w[name] = w_descr

def convert_member_defs(space, dict_w, members, w_type):
    members = rffi.cast(rffi.CArrayPtr(PyMemberDef), members)
    if members:
        i = 0
        while True:
            member = members[i]
            cname = member.c_name
            if not cname:
                break
            name = rffi.constcharp2str(cname)
            w_descr = W_MemberDescr(member, w_type)
            dict_w[name] = w_descr
            i += 1

WARN_MISSING_SLOTS = False
missing_slots={}
def warn_missing_slot(space, method_name, slot_name, w_type):
    if WARN_MISSING_SLOTS and not we_are_translated():
        if slot_name not in missing_slots:
            missing_slots[slot_name] = w_type.getname(space)
            print "missing slot %r/%r, discovered on %r" % (
                method_name, slot_name, w_type.getname(space))

def update_all_slots(space, w_type, pto):
    # fill slots in pto
    for method_name, slot_name, slot_names, slot_apifunc in slotdefs_for_tp_slots:
        slot_func_helper = None
        w_descr = w_type.dict_w.get(method_name, None)
        if w_descr:
            # use the slot_apifunc (userslots) to lookup at runtime
            pass
        elif method_name == "__call__":
            # 'inherit' from tp_base, but not __call__
            continue
        elif len(slot_names) ==1:
            slot_func_helper = getattr(pto.c_tp_base, slot_names[0])
        else:
            struct = getattr(pto.c_tp_base, slot_names[0])
            if struct:
                slot_func_helper = getattr(struct, slot_names[1])

        if not slot_func_helper:
            if not slot_apifunc:
                warn_missing_slot(space, method_name, slot_name, w_type)
                continue
            if not w_descr:
                continue
            slot_func_helper = slot_apifunc.get_llhelper(space)
        fill_slot(space, pto, w_type, slot_names, slot_func_helper)

def update_all_slots_builtin(space, w_type, pto):
    typedef = w_type.layout.typedef
    for method_name, slot_name, slot_names, slot_apifunc in slotdefs_for_tp_slots:
        slot_apifunc = get_slot_tp_function(space, typedef, slot_name, method_name)
        if not slot_apifunc:
            warn_missing_slot(space, method_name, slot_name, w_type)
            continue
        slot_llfunc = slot_apifunc.get_llhelper(space)
        fill_slot(space, pto, w_type, slot_names, slot_llfunc)

@specialize.arg(3)
def fill_slot(space, pto, w_type, slot_names, slot_func_helper):
    # XXX special case wrapper-functions and use a "specific" slot func
    if len(slot_names) == 1:
        setattr(pto, slot_names[0], slot_func_helper)
    elif ((w_type is space.w_list or w_type is space.w_tuple) and
            slot_names[0] == 'c_tp_as_number'):
        # XXX hack - how can we generalize this? The problem is method
        # names like __mul__ map to more than one slot, and we have no
        # convenient way to indicate which slots CPython have filled
        #
        # We need at least this special case since Numpy checks that
        # (list, tuple) do __not__ fill tp_as_number
        pass
    elif ((space.issubtype_w(w_type, space.w_bytes) or
            space.issubtype_w(w_type, space.w_unicode)) and
            slot_names[0] == 'c_tp_as_number'):
        # like above but for any str type
        pass
    else:
        assert len(slot_names) == 2
        struct = getattr(pto, slot_names[0])
        if not struct:
            #assert not space.config.translating
            assert not widen(pto.c_tp_flags) & Py_TPFLAGS_HEAPTYPE
            if slot_names[0] == 'c_tp_as_number':
                STRUCT_TYPE = PyNumberMethods
            elif slot_names[0] == 'c_tp_as_sequence':
                STRUCT_TYPE = PySequenceMethods
            elif slot_names[0] == 'c_tp_as_buffer':
                STRUCT_TYPE = PyBufferProcs
            elif slot_names[0] == 'c_tp_as_mapping':
                STRUCT_TYPE = PyMappingMethods
            else:
                raise AssertionError(
                    "Structure not allocated: %s" % (slot_names[0],))
            struct = lltype.malloc(STRUCT_TYPE, flavor='raw', zero=True)
            setattr(pto, slot_names[0], struct)

        setattr(struct, slot_names[1], slot_func_helper)

def _add_operators(space, w_type, dict_w, pto, type_name):
    from pypy.module.cpyext.object import PyObject_HashNotImplemented
    hash_not_impl = llslot(space, PyObject_HashNotImplemented)
    for method_name, slot_names, wrapper_class, doc in slotdefs_for_wrappers:
        if method_name in dict_w:
            continue
        if len(slot_names) == 1:
            func = getattr(pto, slot_names[0])
            if slot_names[0] == 'c_tp_hash':
                # two special cases where __hash__ is explicitly set to None
                # (which leads to an unhashable type):
                # 1) tp_hash == PyObject_HashNotImplemented
                # 2) tp_hash == NULL and tp_richcompare not NULL
                if hash_not_impl == func or (
                        not func and pto.c_tp_richcompare):
                    dict_w[method_name] = space.w_None
                    continue
        else:
            assert len(slot_names) == 2
            struct = getattr(pto, slot_names[0])
            if not struct:
                continue
            func = getattr(struct, slot_names[1])
        func_voidp = rffi.cast(rffi.VOIDP, func)
        if not func:
            continue
        if wrapper_class is None:
            continue

        assert issubclass(wrapper_class, W_PyCWrapperObject)

        w_obj = wrapper_class(space, w_type, method_name, doc, func_voidp, type_name)
        dict_w[method_name] = w_obj

def _tp_name(pto):
    # CPython spells these messages with tp_name, which is dotted for a C type
    # and bare for a Python class; make_ref() fills c_tp_name either way.
    if pto.c_tp_name:
        return rffi.constcharp2str(pto.c_tp_name)
    return "?"

def _fnaddr(fn):
    # compare slots by address: reading the same C function pointer field
    # twice does not give the same object untranslated
    return rffi.cast(lltype.Signed, fn)

def _is_c_tp_new(space, pto):
    """True if pto's tp_new comes from C rather than from applevel code."""
    if not pto.c_tp_new:
        return False
    w_type = from_ref(space, rffi.cast(PyObject, pto))
    return isinstance(w_type, W_TypeObject) and w_type.is_cpytype()

@slot_function([PyObject, PyObject, PyObject], PyObject)
def tp_new_wrapper(space, self, w_args, w_kwds):
    self_pytype = rffi.cast(PyTypeObjectPtr, self)
    tp_new = self_pytype.c_tp_new
    type_name = _tp_name(self_pytype)
    w_self_type = from_ref(space, self)
    assert isinstance(w_self_type, W_TypeObject)

    args_w = space.fixedview(w_args)
    if len(args_w) < 1:
        raise oefmt(space.w_TypeError,
                    "%s.__new__(): not enough arguments", type_name)
    w_subtype = args_w[0]
    if not isinstance(w_subtype, W_TypeObject):
        # without this, the cast below hands the C tp_new something that is
        # not a type at all and it dereferences it as one
        raise oefmt(space.w_TypeError,
                    "%s.__new__(X): X is not a type object (%T)",
                    type_name, w_subtype)
    w_args = space.newtuple(args_w[1:])
    subtype = rffi.cast(PyTypeObjectPtr, make_ref(space, w_subtype))
    try:
        subtype_name = _tp_name(subtype)
        if not w_subtype.issubtype(w_self_type):
            raise oefmt(space.w_TypeError,
                        "%s.__new__(%s): %s is not a subtype of %s",
                        type_name, subtype_name, subtype_name, type_name)
        # Check that the user doesn't do something silly and unsafe like
        # object.__new__(dict).  To do this, we check that the most
        # derived base that's not a heap type is this type.  CPython skips
        # the types whose tp_new is slot_tp_new; here that means the ones
        # defined at applevel, whose tp_new is a thunk generated per typedef.
        # CPython also refuses C.__new__(D) when D's tp_new is a different C
        # function ("is not safe, use D.__new__()").  Not implemented here:
        # CPython finds the most derived base whose tp_new is a real C
        # function by comparing against slot_tp_new, and an applevel class's
        # tp_new is a thunk generated per typedef, so there is no single
        # pointer to compare against.  Comparing layouts instead does not
        # work either: cpyext shares one layout typedef between C types of
        # different tp_basicsize.
        w_obj = generic_cpy_call(space, tp_new, subtype, w_args, w_kwds)
    finally:
        decref(space, subtype)
    return w_obj

@specialize.memo()
def get_new_method_def(space):
    state = space.fromcache(State)
    if state.new_method_def:
        return state.new_method_def
    ptr = lltype.malloc(PyMethodDef, flavor="raw", zero=True,
                        immortal=True)
    ptr.c_ml_name = rffi.cast(rffi.CONST_CCHARP, rffi.str2charp("__new__"))
    lltype.render_immortal(ptr.c_ml_name)
    rffi.setintfield(ptr, 'c_ml_flags', METH_VARARGS | METH_KEYWORDS)
    ptr.c_ml_doc = rffi.cast(rffi.CONST_CCHARP, rffi.str2charp(
        "Create and return a new object.  "
        "See help(type) for accurate signature."))
    lltype.render_immortal(ptr.c_ml_doc)
    state.new_method_def = ptr
    return ptr

def setup_new_method_def(space):
    ptr = get_new_method_def(space)
    ptr.c_ml_meth = rffi.cast(PyCFunction, llslot(space, tp_new_wrapper))

@jit.dont_look_inside
def is_tp_new_wrapper(space, ml):
    return ml.c_ml_meth == rffi.cast(PyCFunction, llslot(space, tp_new_wrapper))

def add_tp_new_wrapper(space, dict_w, pto):
    if "__new__" in dict_w:
        return
    pyo = rffi.cast(PyObject, pto)
    dict_w["__new__"] = W_PyCFunctionObject(space, get_new_method_def(space),
                                          from_ref(space, pyo), None)

def add_disallow_new(space, dict_w, pto):
    from typeobjectdefs import newfunc
    dict_w["__new__"] = space.lookup(space.w_DisallowNew, '__new__')
    pto.c_tp_new = rffi.cast(newfunc, 0)

def inherit_special(space, pto, w_obj, base_pto):
    # if tp_basicsize is zero or too low, we copy it from the base
    if pto.c_tp_basicsize < base_pto.c_tp_basicsize:
        pto.c_tp_basicsize = base_pto.c_tp_basicsize
    # tp_itemsize is set elsewhere

    #/* Setup fast subclass flags */
    flags = widen(pto.c_tp_flags)
    if space.issubtype_w(w_obj, space.w_BaseException):
        flags |= Py_TPFLAGS_BASE_EXC_SUBCLASS
    elif space.issubtype_w(w_obj, space.w_type):
        flags |= Py_TPFLAGS_TYPE_SUBCLASS
    elif space.issubtype_w(w_obj, space.w_int):
        flags |= Py_TPFLAGS_LONG_SUBCLASS
    elif space.issubtype_w(w_obj, space.w_bytes):
        flags |= Py_TPFLAGS_BYTES_SUBCLASS
    elif space.issubtype_w(w_obj, space.w_unicode):
        flags |= Py_TPFLAGS_UNICODE_SUBCLASS
    elif space.issubtype_w(w_obj, space.w_tuple):
        flags |= Py_TPFLAGS_TUPLE_SUBCLASS
    elif space.issubtype_w(w_obj, space.w_list):
        flags |= Py_TPFLAGS_LIST_SUBCLASS
    elif space.issubtype_w(w_obj, space.w_dict):
        flags |= Py_TPFLAGS_DICT_SUBCLASS

    # Inherit Py_TPFLAGS_METHOD_DESCRIPTOR for non-heap static types,
    # but only when tp_descr_get is also inherited (not overridden).
    if not (flags & Py_TPFLAGS_HEAPTYPE):
        if widen(base_pto.c_tp_flags) & Py_TPFLAGS_METHOD_DESCRIPTOR:
            if not pto.c_tp_descr_get or pto.c_tp_descr_get == base_pto.c_tp_descr_get:
                flags |= Py_TPFLAGS_METHOD_DESCRIPTOR

    # Inherit Py_TPFLAGS_HAVE_VECTORCALL (heap or non-heap) for types that do
    # not override tp_vectorcall_offset or tp_call.
    # Note: inherit_slots runs after inherit_special, so a zero offset here
    # means "not overridden" and will be inherited from base.
    if widen(base_pto.c_tp_flags) & Py_TPFLAGS_HAVE_VECTORCALL:
        same_offset = (pto.c_tp_vectorcall_offset == 0 or
                       pto.c_tp_vectorcall_offset == base_pto.c_tp_vectorcall_offset)
        if (same_offset
                and (not pto.c_tp_call or pto.c_tp_call == base_pto.c_tp_call)
                and _cpyext_call_resolves_concretely(space, w_obj)):
            flags |= Py_TPFLAGS_HAVE_VECTORCALL

    if widen(base_pto.c_tp_flags) & Py_TPFLAGS_ITEMS_AT_END:
        flags |= Py_TPFLAGS_ITEMS_AT_END

    pto.c_tp_flags = rffi.cast(rffi.ULONG, flags)

def check_descr(space, w_self, w_type):
    if not space.isinstance_w(w_self, w_type):
        raise DescrMismatch()

class GettersAndSetters:
    def getter(self, space, w_self):
        assert isinstance(self, W_GetSetPropertyEx)
        check_descr(space, w_self, self.w_type)
        return generic_cpy_call(
            space, self.getset.c_get, w_self,
            self.getset.c_closure)

    def setter(self, space, w_self, w_value):
        assert isinstance(self, W_GetSetPropertyEx)
        check_descr(space, w_self, self.w_type)
        res = generic_cpy_call(
            space, self.getset.c_set, w_self, w_value,
            self.getset.c_closure)
        if rffi.cast(lltype.Signed, res) < 0:
            state = space.fromcache(State)
            state.check_and_raise_exception()

    def deleter(self, space, w_self):
        assert isinstance(self, W_GetSetPropertyEx)
        check_descr(space, w_self, self.w_type)
        res = generic_cpy_call(
            space, self.getset.c_set, w_self, None,
            self.getset.c_closure)
        if rffi.cast(lltype.Signed, res) < 0:
            state = space.fromcache(State)
            state.check_and_raise_exception()

    def member_getter(self, space, w_self):
        assert isinstance(self, W_MemberDescr)
        check_descr(space, w_self, self.w_type)
        pyref = make_ref(space, w_self)
        try:
            return PyMember_GetOne(
                space, rffi.cast(rffi.CCHARP, pyref), self.member)
        finally:
            decref(space, pyref)

    def member_delete(self, space, w_self):
        assert isinstance(self, W_MemberDescr)
        check_descr(space, w_self, self.w_type)
        pyref = make_ref(space, w_self)
        try:
            PyMember_SetOne(
                space, rffi.cast(rffi.CCHARP, pyref), self.member, None)
        finally:
            decref(space, pyref)

    def member_setter(self, space, w_self, w_value):
        assert isinstance(self, W_MemberDescr)
        check_descr(space, w_self, self.w_type)
        pyref = make_ref(space, w_self)
        try:
            PyMember_SetOne(
                space, rffi.cast(rffi.CCHARP, pyref), self.member, w_value)
        finally:
            decref(space, pyref)

def get_type_name(name):
    # This is a refactored copy of W_TypeObject.getname()
    # we cannot use self.getname since the self is not fully initialized
    dot = name.rfind('.')
    if dot >= 0:
        result = name[dot+1:]
    else:
        result = name
    return result



class W_PyCTypeObject(W_TypeObject):
    _cpyext_dictoffset = 0
    _cpyext_dict_warned = False

    @jit.dont_look_inside
    def __init__(self, space, pto):
        bases_w = space.fixedview(from_ref(space, pto.c_tp_bases))
        dict_w = {}

        flags = widen(pto.c_tp_flags)
        flag_heaptype = flags & Py_TPFLAGS_HEAPTYPE
        if pto.c_tp_name:
            name = rffi.constcharp2str(pto.c_tp_name)
        else:
            name = space.text_w(from_ref(space, rffi.cast(PyHeapTypeObject, pto).c_ht_name))
        type_name = get_type_name(name)
        _add_operators(space, self, dict_w, pto, type_name)
        convert_method_defs(space, dict_w, pto.c_tp_methods, self, type_name=type_name)
        convert_getset_defs(space, dict_w, pto.c_tp_getset, self)
        convert_member_defs(space, dict_w, pto.c_tp_members, self)

        if pto.c_tp_doc:
            raw_doc = rffi.constcharp2str(pto.c_tp_doc)
            dict_w['__doc__'] = space.newtext_or_none(extract_doc(raw_doc, name))
        if flags & Py_TPFLAGS_DISALLOW_INSTANTIATION:
            add_disallow_new(space, dict_w, pto)
        elif pto.c_tp_new:
            add_tp_new_wrapper(space, dict_w, pto)

        w_dict = from_ref(space, pto.c_tp_dict)
        if w_dict is not None:
            dictkeys_w = space.listview(w_dict)
            for w_key in dictkeys_w:
                key = space.text_w(w_key)
                dict_w[key] = space.getitem(w_dict, w_key)

        # Manual heaptypes (allocated via PyType_Type.tp_alloc, then PyType_Ready)
        # set tp_basicsize = sizeof(PyHeapTypeObject).  For those, new_layout is
        # True only when the type adds fields *beyond* PyHeapTypeObject.
        #
        # Spec-created types (PyType_FromSpecWithBases / PyType_FromModuleAndSpec)
        # also carry Py_TPFLAGS_HEAPTYPE but their tp_basicsize is the *instance*
        # struct size, which is always smaller than sizeof(PyHeapTypeObject).
        # Using sizeof(PyHeapTypeObject) as minsize for those types incorrectly
        # gives new_layout=False, causing find_best_base() to prefer any Python
        # type over a C type, giving a too-small minsize
        #
        # Distinguish the two cases by the magnitude of tp_basicsize:
        if flag_heaptype and (pto.c_tp_basicsize >=
                              rffi.sizeof(PyHeapTypeObject.TO)):
            minsize = rffi.sizeof(PyHeapTypeObject.TO)
        else:
            minsize = rffi.sizeof(PyObject.TO)
        extra = pto.c_tp_basicsize - minsize
        if pto.c_tp_dictoffset > 0:
            extra -= rffi.sizeof(rffi.VOIDP)
        if pto.c_tp_weaklistoffset > 0:
            extra -= rffi.sizeof(rffi.VOIDP)
        new_layout = (extra > 0 or pto.c_tp_itemsize > 0)
        dictoffset = pto.c_tp_dictoffset
        if dictoffset < 0:
            dictoffset += pto.c_tp_basicsize
        self._cpyext_dictoffset = dictoffset
        self.flag_cpytype = True
        W_TypeObject.__init__(self, space, name,
            bases_w or [space.w_object], dict_w, force_new_layout=new_layout,
            is_heaptype=flag_heaptype)
        if flag_heaptype and flags & Py_TPFLAGS_IMMUTABLETYPE:
            self.flag_immutable = True

        # if a sequence or a mapping, then set the flag to force it
        if pto.c_tp_as_sequence and pto.c_tp_as_sequence.c_sq_item:
            self.flag_map_or_seq = 'S'
        elif pto.c_tp_as_mapping and pto.c_tp_as_mapping.c_mp_subscript:
            self.flag_map_or_seq = 'M'
        if pto.c_tp_doc:
            rawdoc = rffi.constcharp2str(pto.c_tp_doc)
            self.w_doc = space.newtext_or_none(extract_doc(rawdoc, name))
            self.text_signature = extract_txtsig(rawdoc, name)

    def getname(self, space):
        # self.name is tp_name, which is module-qualified for static and
        # spec-created types
        return get_type_name(self.name)

    def get_terminator(self, space, typedef):
        if self._cpyext_dictoffset:
            return CPyExtDictTerminator(space, self, self._cpyext_dictoffset)
        return W_TypeObject.get_terminator(self, space, typedef)

    def _cpyext_attach_pyobj(self, space, py_obj):
        self._cpy_ref = py_obj
        rawrefcount.create_link_pyobj(self, py_obj)

    def get_flags(self):
        flags = W_TypeObject.get_flags(self)
        # Add cpyext-specific flags
        flags |= widen(rffi.cast(PyTypeObjectPtr, make_ref(self.space, self)).c_tp_flags)
        return flags

    def acceptable_as_base_class(self, space):
        if not self.layout.typedef.acceptable_as_base_class:
            return False
        pyref = make_ref(space, self)
        pto = rffi.cast(PyTypeObjectPtr, pyref)
        acceptable_as_base_class = bool(widen(pto.c_tp_flags) & Py_TPFLAGS_BASETYPE)
        decref(space, pyref)
        return acceptable_as_base_class

@bootstrap_function
def init_typeobject(space):
    make_typedescr(space.w_type.layout.typedef,
                   basestruct=PyHeapTypeObject.TO,
                   alloc=type_alloc,
                   attach=type_attach,
                   realize=type_realize,
                   dealloc=type_dealloc)

@slot_function([PyObject], lltype.Void)
def type_dealloc(space, obj):
    from pypy.module.cpyext.object import _dealloc
    obj_pto = rffi.cast(PyTypeObjectPtr, obj)
    base_pyo = rffi.cast(PyObject, obj_pto.c_tp_base)
    decref(space, obj_pto.c_tp_bases)
    decref(space, obj_pto.c_tp_mro)
    decref(space, obj_pto.c_tp_cache) # let's do it like cpython
    decref(space, obj_pto.c_tp_dict)
    if widen(obj_pto.c_tp_flags) & Py_TPFLAGS_HEAPTYPE:
        # TODO release tp_doc?
        heaptype = rffi.cast(PyHeapTypeObject, obj)
        decref(space, heaptype.c_ht_name)
        decref(space, heaptype.c_ht_qualname)
        decref(space, base_pyo)
        _dealloc(space, obj)


# CCC port it to C
def type_alloc(typedescr, space, w_metatype, itemsize=0):
    metatype = rffi.cast(PyTypeObjectPtr, make_ref(space, w_metatype))
    # Don't increase refcount for non-heaptypes
    if metatype:
        flags = widen(metatype.c_tp_flags)
        if not flags & Py_TPFLAGS_HEAPTYPE:
            decref(space, metatype)

    # Follow the logic in _PyObject_VAR_SIZE, allocate at least 1 itemsize
    # see test_heaptype_metaclass, the metaclass_bad type has tp_itemsize
    # instead of tp_basicsize
    basicsize = max(rffi.sizeof(PyHeapTypeObject.TO), metatype.c_tp_basicsize)
    extra_size = metatype.c_tp_itemsize
    # reserves the hidden ob_pypy_link prefix; the prefix is zeroed by the alloc
    heaptype = pyobj_raw_alloc(basicsize + extra_size)
    heaptype = rffi.cast(PyHeapTypeObject, heaptype)
    pto = heaptype.c_ht_type
    # Mark the existence of the prefix field
    rffi.cast(PyObject, pto).c_ob_refcnt = rawrefcount.REFCNT_FROM_PYPY + 1
    rffi.cast(PyObject, pto).c_ob_type = metatype
    pto.c_tp_flags = rffi.cast(rffi.ULONG, widen(pto.c_tp_flags) | Py_TPFLAGS_HEAPTYPE)
    pto.c_tp_as_async = heaptype.c_as_async
    pto.c_tp_as_number = heaptype.c_as_number
    pto.c_tp_as_sequence = heaptype.c_as_sequence
    pto.c_tp_as_mapping = heaptype.c_as_mapping
    pto.c_tp_as_buffer = heaptype.c_as_buffer
    pto.c_tp_basicsize = -1 # hopefully this makes malloc bail out
    pto.c_tp_itemsize = 0

    return rffi.cast(PyObject, heaptype)

def _set_dict_and_weaklist_offsets(space, w_type, pto):
    # inherit a base's nonzero offset, else a type that adds a __dict__ or
    # __weakref__ gets the managed sentinel (never dereferenced, see
    # cpyext_dict_slot)
    base = pto.c_tp_base
    flags = widen(pto.c_tp_flags)
    if not pto.c_tp_dictoffset:
        if base and base.c_tp_dictoffset:
            pto.c_tp_dictoffset = base.c_tp_dictoffset
            flags |= widen(base.c_tp_flags) & Py_TPFLAGS_MANAGED_DICT
        elif w_type.hasdict:
            pto.c_tp_dictoffset = MANAGED_DICT_OFFSET
            flags |= Py_TPFLAGS_MANAGED_DICT
    if not pto.c_tp_weaklistoffset:
        if base and base.c_tp_weaklistoffset:
            pto.c_tp_weaklistoffset = base.c_tp_weaklistoffset
            flags |= widen(base.c_tp_flags) & Py_TPFLAGS_MANAGED_WEAKREF
        elif w_type.weakrefable:
            pto.c_tp_weaklistoffset = MANAGED_WEAKREF_OFFSET
            flags |= Py_TPFLAGS_MANAGED_WEAKREF
    pto.c_tp_flags = rffi.cast(rffi.ULONG, flags)

def type_attach(space, py_obj, w_type, w_userdata=None):
    """
    Fills a newly allocated PyTypeObject from an existing type.
    """
    assert isinstance(w_type, W_TypeObject)

    pto = rffi.cast(PyTypeObjectPtr, py_obj)

    typedescr = get_typedescr(w_type.layout.typedef)

    if space.issubtype_w(w_type, space.w_bytes):
        pto.c_tp_itemsize = 1
    elif space.issubtype_w(w_type, space.w_tuple):
        pto.c_tp_itemsize = rffi.sizeof(PyObject)
    elif space.is_w(w_type, space.w_type):
        pto.c_tp_itemsize = rffi.sizeof(PyMemberDef)
        # the PyMemberDef items of a heap type follow tp_basicsize, so
        # PEP 697 extension of 'type' is allowed (as on CPython)
        pto.c_tp_flags = rffi.cast(rffi.ULONG,
            widen(pto.c_tp_flags) | Py_TPFLAGS_ITEMS_AT_END)
        # as on CPython; limited-API code reads type.__dictoffset__ to
        # reach tp_dict of a type object
        pto.c_tp_dictoffset = rffi.offsetof(PyTypeObject, 'c_tp_dict')
        pto.c_tp_weaklistoffset = rffi.offsetof(PyTypeObject, 'c_tp_weaklist')

    state = space.fromcache(State)
    pto.c_tp_free = state.C.PyObject_Free
    pto.c_tp_alloc = state.C.PyType_GenericAlloc
    builder = state.builder
    if w_type.layout.typedef.acceptable_as_base_class:
        pto.c_tp_flags = rffi.cast(rffi.ULONG, widen(pto.c_tp_flags) | Py_TPFLAGS_BASETYPE)
    if ((widen(pto.c_tp_flags) & Py_TPFLAGS_HEAPTYPE) != 0
            and builder.cpyext_type_init is None):
            # this ^^^ is not None only during startup of cpyext.  At that
            # point we might get into troubles by doing make_ref() when
            # things are not initialized yet.  So in this case, simply use
            # str2charp() and "leak" the string.
        heaptype = cts.cast('PyHeapTypeObject*', pto)
        w_typename = space.getattr(w_type, space.newtext('__name__'))
        w_qualname = space.getattr(w_type, space.newtext('__qualname__'))
        heaptype.c_ht_name = make_ref(space, w_typename)
        heaptype.c_ht_qualname = make_ref(space, w_qualname)
        utf8 = PyUnicode_AsUTF8(space, heaptype.c_ht_name)
        pto.c_tp_name = cts.cast('const char *', utf8)
    else:
        pto.c_tp_name = cts.cast('const char*', rffi.str2charp(w_type.name))
    # uninitialized fields:
    # c_tp_print
    # XXX implement
    # c_tp_compare and more?
    w_base = best_base(space, w_type.bases_w)
    pto.c_tp_base = rffi.cast(PyTypeObjectPtr, make_ref(space, w_base))

    # dealloc
    base_dealloc = lltype.nullptr(PyTypeObject.c_tp_dealloc.TO)
    if pto.c_tp_base:
        base_dealloc = pto.c_tp_base.c_tp_dealloc
    if space.gettypeobject(w_type.layout.typedef) is w_type:
        # only for the exact type, like 'space.w_tuple' or 'space.w_list'
        pto.c_tp_dealloc = typedescr.get_dealloc(space)
    elif not widen(pto.c_tp_flags) & Py_TPFLAGS_HEAPTYPE:
        # a built-in subtype, sharing the layout of a base: like CPython's
        # inherit_slots for a static type, copy the base's concrete dealloc.
        # Nothing increfs a static type, so no decref is owed
        if base_dealloc:
            pto.c_tp_dealloc = base_dealloc
        else:
            pto.c_tp_dealloc = state.C._PyPy_object_dealloc
    elif (not base_dealloc or
          base_dealloc == typedescr.get_dealloc(space) or
          base_dealloc == typedescr.get_subtype_dealloc(space) or
          base_dealloc == state.C._PyPy_subtype_dealloc):
        # a heap subtype whose bases down to the layout typedef are all PyPy
        # types: the dealloc to run is known here, so install it instead of
        # the search. It owns the heaptype decref, as CPython's
        # subtype_dealloc does
        pto.c_tp_dealloc = typedescr.get_subtype_dealloc(space)
    else:
        # for all subtypes, use base's dealloc (requires sorting in attach_all)
        pto.c_tp_dealloc = pto.c_tp_base.c_tp_dealloc
        if not pto.c_tp_dealloc:
            # strange, but happens (ABCMeta)
            pto.c_tp_dealloc = state.C._PyPy_subtype_dealloc

    if builder.cpyext_type_init is not None:
        builder.cpyext_type_init.append((pto, w_type))
    else:
        finish_type_1(space, pto, w_type.bases_w)
        finish_type_2(space, pto, w_type)

    pto.c_tp_basicsize = rffi.sizeof(typedescr.basestruct)
    if space.issubtype_w(w_type, space.w_list):
        # Make sure Py_SIZE() can cast the PyListObject to PyVarObject
        pto.c_tp_basicsize = max(pto.c_tp_basicsize, rffi.sizeof(PyVarObject.TO))
    if pto.c_tp_base:
        if pto.c_tp_base.c_tp_basicsize > pto.c_tp_basicsize:
            pto.c_tp_basicsize = pto.c_tp_base.c_tp_basicsize
        # Do not override pto.c_tp_itemsize here, it is done elsewhere
    _set_dict_and_weaklist_offsets(space, w_type, pto)
    if w_type.is_heaptype():
        update_all_slots(space, w_type, pto)
    else:
        update_all_slots_builtin(space, w_type, pto)

    # XXX generlize this pattern for various slot functions implemented in C
    if space.is_w(w_type, space.w_tuple):
        pto.c_tp_new = state.C.tuple_new

    if not pto.c_tp_new:
        base_object_pyo = make_ref(space, space.w_object)
        base_object_pto = rffi.cast(PyTypeObjectPtr, base_object_pyo)
        flags = widen(pto.c_tp_flags)
        if pto.c_tp_base != base_object_pto or flags & Py_TPFLAGS_HEAPTYPE:
                pto.c_tp_new = pto.c_tp_base.c_tp_new
        decref(space, base_object_pyo)
    pto.c_tp_flags = rffi.cast(rffi.ULONG, widen(pto.c_tp_flags) | Py_TPFLAGS_READY)
    return pto

def cpyext_vectorcall_call_changed(space, w_type):
    """Called right after '__call__' was set or deleted directly on w_type
    (i.e. w_type.dict_w already reflects the change). Mirrors CPython's
    update_one_slot/update_subclasses: recomputes Py_TPFLAGS_HAVE_VECTORCALL
    for w_type and every transitive subclass that already has a
    materialized cpyext PyTypeObject.

    A cpyext type's own concrete tp_call is exposed as a '__call__' entry
    that _add_operators put directly into its dict_w (a W_PyCWrapperObject
    wrapping the C function pointer) - this is indistinguishable from a
    "real" override by mere presence in dict_w, so the two cases can't be
    told apart just by checking "is '__call__' in my own dict_w". Instead,
    resolve '__call__' the same way a call would (MRO lookup via .lookup()):
    if that still finds a W_PyCWrapperObject, some concrete C tp_call is
    still in effect (whether it's this type's own or inherited unchanged
    from a closer-in-MRO ancestor) and vectorcall eligibility is left as-is;
    otherwise the effective call now goes through the generic per-instance
    slot_tp_call dispatch and the flag must be cleared. Using MRO lookup
    (rather than raw dict_w checks) means a subclass that shadows '__call__'
    with its own concrete wrapper - and thus everything below it - is
    naturally left untouched even though we still recurse into it.
    """
    assert isinstance(w_type, W_TypeObject)
    if not space.config.objspace.usemodules.cpyext:
        return
    _cpyext_vectorcall_recompute_one(space, w_type)
    for w_sub in w_type.get_subclasses():
        cpyext_vectorcall_call_changed(space, w_sub)

def _realized_pto(space, w_type):
    # type.__basicsize__ and friends are read by C extensions (the limited
    # API has no other way to learn a type's layout), so they must report
    # the layout of the cpyext PyTypeObject, materializing it if needed.
    # This may be the very first use of cpyext in the process.
    space.fromcache(State).make_sure_cpyext_is_imported()
    pto = rffi.cast(PyTypeObjectPtr, as_pyobj(space, w_type))
    keepalive_until_here(w_type)
    return pto

def type_basicsize(space, w_type):
    return _realized_pto(space, w_type).c_tp_basicsize

def type_itemsize(space, w_type):
    return _realized_pto(space, w_type).c_tp_itemsize

def type_dictoffset(space, w_type):
    return _realized_pto(space, w_type).c_tp_dictoffset

def type_weaklistoffset(space, w_type):
    return _realized_pto(space, w_type).c_tp_weaklistoffset

def cpyext_have_vectorcall_flag(space, w_type):
    """Non-forcing peek at Py_TPFLAGS_HAVE_VECTORCALL for w_type.__flags__.
    Only reports the flag if w_type already has a materialized cpyext
    PyTypeObject (e.g. from an instantiation or another C-API call) -
    never materializes one just to answer this, since a pto built from a
    not-yet-fully-set-up type would be permanently wrong (ptos are cached
    for the object's lifetime), and forcing it on every __flags__ read
    would be a surprising, unrequested side effect."""
    pto = rffi.cast(PyTypeObjectPtr, w_type._cpyext_as_pyobj(space))
    if not pto:
        return 0
    return widen(pto.c_tp_flags) & Py_TPFLAGS_HAVE_VECTORCALL

def _cpyext_call_resolves_concretely(space, w_type):
    """True if '__call__' resolves (via MRO lookup) to a cpyext slot
    wrapper for a concrete C function - i.e. some tp_call is genuinely in
    effect, whether w_type's own or inherited unchanged from a closer-in-
    MRO ancestor. False if it resolves to a real Python-level override (or
    nothing), meaning vectorcall must not be granted/kept: a plain C-level
    "tp_call is 0-or-unchanged from base" check can't tell these apart,
    since a heap type with its own Python '__call__' doesn't get a distinct
    tp_call pointer of its own - see cpyext_vectorcall_call_changed."""
    from pypy.module.cpyext.methodobject import W_PyCWrapperObject
    w_call = w_type.lookup('__call__')
    return isinstance(w_call, W_PyCWrapperObject) and w_call.method_name == '__call__'

def _cpyext_vectorcall_recompute_one(space, w_type):
    pto = rffi.cast(PyTypeObjectPtr, w_type._cpyext_as_pyobj(space))
    if not pto:
        return
    flags = widen(pto.c_tp_flags)
    if not (flags & Py_TPFLAGS_HAVE_VECTORCALL):
        return
    if _cpyext_call_resolves_concretely(space, w_type):
        return
    pto.c_tp_flags = rffi.cast(rffi.ULONG, flags & ~Py_TPFLAGS_HAVE_VECTORCALL)

def type_reattach(space, w_type):
    """Called when the w_type base class or bases has been changed, need to
    re-assign many c slots
    """

    pto = rffi.cast(PyTypeObjectPtr, w_type._cpyext_as_pyobj(space))
    w_base = best_base(space, w_type.bases_w)
    pto.c_tp_base = rffi.cast(PyTypeObjectPtr, make_ref(space, w_base))
    finish_type_1(space, pto, w_type.bases_w)
    finish_type_2(space, pto, w_type)

    typedescr = get_typedescr(w_type.layout.typedef)
    pto.c_tp_basicsize = rffi.sizeof(typedescr.basestruct)
    if pto.c_tp_base:
        if pto.c_tp_base.c_tp_basicsize > pto.c_tp_basicsize:
            pto.c_tp_basicsize = pto.c_tp_base.c_tp_basicsize
        if pto.c_tp_itemsize < pto.c_tp_base.c_tp_itemsize:
            pto.c_tp_itemsize = pto.c_tp_base.c_tp_itemsize

    if w_type.is_heaptype():
        update_all_slots(space, w_type, pto)
    else:
        update_all_slots_builtin(space, w_type, pto)

def py_type_ready(space, pto):
    if widen(pto.c_tp_flags) & Py_TPFLAGS_READY:
        return
    type_realize(space, rffi.cast(PyObject, pto))

@cpython_api([PyTypeObjectPtr], rffi.INT_real, error=-1, abi3=True)
def PyType_Ready(space, pto):
    py_type_ready(space, pto)
    return 0

def type_realize(space, py_obj):
    pto = rffi.cast(PyTypeObjectPtr, py_obj)
    flags = widen(pto.c_tp_flags)
    assert flags & Py_TPFLAGS_READY == 0
    assert flags & Py_TPFLAGS_READYING == 0
    pto.c_tp_flags = rffi.cast(rffi.ULONG, flags | Py_TPFLAGS_READYING)
    try:
        w_obj = _type_realize(space, py_obj)
    finally:
        pto.c_tp_flags = rffi.cast(rffi.ULONG, widen(pto.c_tp_flags) & ~Py_TPFLAGS_READYING)
    pto.c_tp_flags = rffi.cast(rffi.ULONG, widen(pto.c_tp_flags) | Py_TPFLAGS_READY)
    return w_obj

def solid_base(space, w_type):
    typedef = w_type.layout.typedef
    return space.gettypeobject(typedef)

def best_base(space, bases_w):
    if not bases_w:
        return None
    return find_best_base(bases_w)

num_names = unrolling_iterable(("c_nb_add", "c_nb_subtract", "c_nb_multiply",
            "c_nb_divmod", "c_nb_power", "c_nb_negative", "c_nb_positive",
            "c_nb_absolute", "c_nb_bool", "c_nb_invert", "c_nb_lshift",
            "c_nb_rshift", "c_nb_and", "c_nb_xor", "c_nb_or", "c_nb_int",
            "c_nb_float", "c_nb_inplace_add", "c_nb_inplace_subtract",
            "c_nb_inplace_multiply", "c_nb_inplace_remainder",
            "c_nb_inplace_power", "c_nb_inplace_lshift", "c_nb_inplace_rshift",
            "c_nb_inplace_and", "c_nb_inplace_xor", "c_nb_inplace_or",
            "c_nb_true_divide", "c_nb_floor_divide",
            "c_nb_inplace_true_divide", "c_nb_inplace_floor_divide",
            "c_nb_index", "c_nb_matrix_multiply", "c_nb_remainder",
            "c_nb_inplace_matrix_multiply"))
def copynum(pto, base):
    for nb in num_names:
        if not getattr(pto.c_tp_as_number, nb):
            setattr(pto.c_tp_as_number, nb, getattr(base.c_tp_as_number, nb))

async_names = unrolling_iterable(["c_am_await", "c_am_aiter", "c_am_anext"])
def copyasync(pto, base):
    for nb in async_names:
        if not getattr(pto.c_tp_as_async, nb):
            setattr(pto.c_tp_as_async, nb, getattr(base.c_tp_as_async, nb))

seq_names = unrolling_iterable(["c_sq_length", "c_sq_concat", "c_sq_repeat", "c_sq_item",
               "c_sq_ass_item", "c_sq_contains", "c_sq_inplace_concat",
               "c_sq_inplace_repeat"])
def copyseq(pto, base):
    for nb in seq_names:
        if not getattr(pto.c_tp_as_sequence, nb):
            setattr(pto.c_tp_as_sequence, nb, getattr(base.c_tp_as_sequence, nb))

map_names = unrolling_iterable(["c_mp_length", "c_mp_subscript", "c_mp_ass_subscript"])
def copymap(pto, base):
    for nb in map_names:
        if not getattr(pto.c_tp_as_mapping, nb):
            setattr(pto.c_tp_as_mapping, nb, getattr(base.c_tp_as_mapping, nb))

def inherit_slots(space, pto, w_base):
    base_pyo = make_ref(space, w_base)
    try:
        base = rffi.cast(PyTypeObjectPtr, base_pyo)
        if not pto.c_tp_dealloc:
            pto.c_tp_dealloc = base.c_tp_dealloc
        if not pto.c_tp_init:
            pto.c_tp_init = base.c_tp_init
        if not pto.c_tp_alloc:
            pto.c_tp_alloc = base.c_tp_alloc
        if not pto.c_tp_new:
            pto.c_tp_new = base.c_tp_new
        # Py_TPFLAGS_HAVE_GC is inherited together with tp_traverse and
        # tp_clear, only if the subtype defines neither of them.
        if (not widen(pto.c_tp_flags) & Py_TPFLAGS_HAVE_GC and
                widen(base.c_tp_flags) & Py_TPFLAGS_HAVE_GC and
                not pto.c_tp_traverse and not pto.c_tp_clear):
            pto.c_tp_flags = rffi.cast(rffi.ULONG,
                                        widen(pto.c_tp_flags) | Py_TPFLAGS_HAVE_GC)
            pto.c_tp_traverse = base.c_tp_traverse
            pto.c_tp_clear = base.c_tp_clear
        if not pto.c_tp_free:
            pto.c_tp_free = base.c_tp_free
        if not pto.c_tp_setattro:
            pto.c_tp_setattro = base.c_tp_setattro
        if not pto.c_tp_getattro:
            pto.c_tp_getattro = base.c_tp_getattro
        if not pto.c_tp_as_buffer:
            pto.c_tp_as_buffer = base.c_tp_as_buffer
        if base.c_tp_as_buffer:
            # inherit base.c_tp_as_buffer functions not inherited from w_type
            pto_as = pto.c_tp_as_buffer
            base_as = base.c_tp_as_buffer
            if not pto_as.c_bf_getbuffer:
                pto_as.c_bf_getbuffer = base_as.c_bf_getbuffer
            if not pto_as.c_bf_releasebuffer:
                pto_as.c_bf_releasebuffer = base_as.c_bf_releasebuffer
        if pto.c_tp_vectorcall_offset == 0:
            pto.c_tp_vectorcall_offset = base.c_tp_vectorcall_offset
        if not pto.c_tp_repr:
            pto.c_tp_repr = base.c_tp_repr
        if not pto.c_tp_str:
            pto.c_tp_str = base.c_tp_str
        if not pto.c_tp_call:
            pto.c_tp_call = base.c_tp_call
        if not pto.c_tp_iter:
            pto.c_tp_iter = base.c_tp_iter
        if not pto.c_tp_iternext:
            pto.c_tp_iternext = base.c_tp_iternext
        if not pto.c_tp_descr_get:
            pto.c_tp_descr_get = base.c_tp_descr_get
        if not pto.c_tp_descr_set:
            pto.c_tp_descr_set = base.c_tp_descr_set
        # like CPython, the comparison slots are inherited as a pair, only
        # when the subtype overrides neither
        if not pto.c_tp_richcompare and not pto.c_tp_hash:
            pto.c_tp_richcompare = base.c_tp_richcompare
            pto.c_tp_hash = base.c_tp_hash

        if not pto.c_tp_as_number:
            pto.c_tp_as_number = base.c_tp_as_number
        elif base.c_tp_as_number:
            copynum(pto, base)

        if not pto.c_tp_as_async:
            pto.c_tp_as_async = base.c_tp_as_async
        elif base.c_tp_as_async:
            copyasync(pto, base)

        if not pto.c_tp_as_sequence:
            pto.c_tp_as_sequence = base.c_tp_as_sequence
        elif base.c_tp_as_sequence:
            copyseq(pto, base)

        if not pto.c_tp_as_mapping:
            pto.c_tp_as_mapping = base.c_tp_as_mapping
        elif base.c_tp_as_mapping:
            copymap(pto, base)

    finally:
        decref(space, base_pyo)

def _type_realize(space, py_obj):
    """
    Creates an interpreter type from a PyTypeObject structure.
    """
    # missing:
    # unsupported:
    # tp_mro, tp_subclasses
    py_type = rffi.cast(PyTypeObjectPtr, py_obj)

    if not py_type.c_tp_base:
        # borrowed reference, but w_object is unlikely to disappear
        base = as_pyobj(space, space.w_object)
        py_type.c_tp_base = rffi.cast(PyTypeObjectPtr, base)

    # Like CPython's PyType_Ready, ready tp_base first: from_ref() below can't
    # realize a static base whose ob_type is still NULL.
    base_pto = py_type.c_tp_base
    if not widen(base_pto.c_tp_flags) & Py_TPFLAGS_READY:
        type_realize(space, rffi.cast(PyObject, base_pto))

    basicsize = widen(py_type.c_tp_basicsize)
    if basicsize < 0:
        # PEP 697 base-relative size, as nanobind's emulated
        # PyType_FromMetaclass stores into tp_basicsize before PyType_Ready
        if (base_pto.c_tp_itemsize and
                not (widen(base_pto.c_tp_flags) & Py_TPFLAGS_ITEMS_AT_END) and
                not (widen(py_type.c_tp_flags) & Py_TPFLAGS_ITEMS_AT_END)):
            raise oefmt(space.w_SystemError,
                "Cannot extend variable-size class without "
                "Py_TPFLAGS_ITEMS_AT_END.")
        py_type.c_tp_basicsize = (_align_up(widen(base_pto.c_tp_basicsize)) +
                                  _align_up(-basicsize))

    if py_type.c_tp_itemsize == 0:
        w_base = from_ref(space, rffi.cast(PyObject, py_type.c_tp_base))
        if space.is_w(w_base, space.w_bytes):
            py_type.c_tp_itemsize = 1
        elif space.is_w(w_base, space.w_tuple):
            py_type.c_tp_itemsize = rffi.sizeof(PyObject)
        elif space.is_w(w_base, space.w_type):
            py_type.c_tp_itemsize = rffi.sizeof(PyMemberDef)

    finish_type_1(space, py_type)
    ob_type = rffi.cast(PyObject, py_type).c_ob_type

    if ob_type:
        w_metatype = from_ref(space, rffi.cast(PyObject, ob_type))
    else:
        # Somehow the tp_base type is created with no ob_type, notably
        # PyString_Type and PyBaseString_Type
        # While this is a hack, cpython does it as well.
        w_metatype = space.w_type

    # Static types are bare structs with no prefix and are never freed; map them
    # out-of-band as immortal statics.  Heap types are prefixed and owned.
    is_heaptype = bool(widen(py_type.c_tp_flags) & Py_TPFLAGS_HEAPTYPE)
    if is_heaptype:
        w_obj = rawrefcount.to_obj(W_PyCTypeObject, py_obj)
    else:
        w_obj = space.fromcache(State).static_py2w.get(
            rffi.cast(lltype.Signed, py_obj), None)
    if w_obj is None:
        w_obj = space.allocate_instance(W_PyCTypeObject, w_metatype)
        if is_heaptype:
            track_reference(space, py_obj, w_obj)
        else:
            track_static_reference(space, py_obj, w_obj)
    else:
        assert isinstance(w_obj, W_PyCTypeObject)
    # __init__ wraps all slotdefs functions from py_type via _add_operators
    w_obj.__init__(space, py_type)
    w_obj.ready()

    finish_type_2(space, py_type, w_obj)
    return w_obj

def finish_type_1(space, pto, bases_w=None):
    """
    Sets up tp_bases, necessary before creating the interpreter type.
    """
    base = pto.c_tp_base
    base_pyo = rffi.cast(PyObject, base)
    if base and not widen(base.c_tp_flags) & Py_TPFLAGS_READY:
        type_realize(space, base_pyo)
    pto_pyobj = rffi.cast(PyObject, pto)
    if base and not pto_pyobj.c_ob_type: # will be filled later
        pto_pyobj.c_ob_type = rffi.cast(PyObject, base).c_ob_type
    if not pto.c_tp_bases:
        if bases_w is None:
            if not base:
                bases_w = []
            else:
                bases_w = [from_ref(space, base_pyo)]
        is_heaptype = bool(widen(pto.c_tp_flags) & Py_TPFLAGS_HEAPTYPE)
        pto.c_tp_bases = make_ref(space, space.newtuple(bases_w),
                                  immortal=not is_heaptype)

def finish_type_2(space, pto, w_obj):
    """
    Sets up other attributes, when the interpreter type has been created.
    """
    pto.c_tp_mro = make_ref(space, space.newtuple(w_obj.mro_w))
    flags = widen(pto.c_tp_flags)
    if not flags & Py_TPFLAGS_HEAPTYPE:
        # like PyType_Ready: all static types are immutable
        pto.c_tp_flags = rffi.cast(rffi.ULONG, flags | Py_TPFLAGS_IMMUTABLETYPE)
    # only set when a bit is present, so that subclasses without one of their
    # own still inherit the base's value in copy_flags_from_bases()
    if flags & PATMA_SEQUENCE:
        w_obj.flag_patma_collection = "S"
    elif flags & PATMA_MAPPING:
        w_obj.flag_patma_collection = "M"
    base = pto.c_tp_base
    if base:
        inherit_special(space, pto, w_obj, base)
    for w_base in space.fixedview(from_ref(space, pto.c_tp_bases)):
        if isinstance(w_base, W_TypeObject):
            inherit_slots(space, pto, w_base)
        #else:
        #   w_base is a W_ClassObject, ignore it

    if not pto.c_tp_setattro:
        from pypy.module.cpyext.object import PyObject_GenericSetAttr
        pto.c_tp_setattro = llslot(space, PyObject_GenericSetAttr)

    if not pto.c_tp_getattro:
        from pypy.module.cpyext.object import PyObject_GenericGetAttr
        pto.c_tp_getattro = llslot(space, PyObject_GenericGetAttr)

    if w_obj.is_cpytype():
        decref(space, pto.c_tp_dict)
    w_dict = w_obj.getdict(space)
    # pass in the w_obj to convert any values that are
    # unbound GetSetProperty into bound PyGetSetDescrObject
    pto.c_tp_dict = make_ref(space, w_dict, w_obj)

def _parse_typeslots():
    slots_hdr = CTypeSpace()
    slots_hdr.parse_header(parse_dir / "typeslots.h")
    prefix2member = {
        'tp': "ht_type",
        'am': "as_async",
        'nb': "as_number",
        'mp': "as_mapping",
        'sq': "as_sequence",
        'bf': "as_buffer"}

    TABLE = []
    HTO = cts.gettype('PyHeapTypeObject')
    slots_len = 0
    for name, num in slots_hdr.macros.items():
        assert isinstance(num, int)
        assert name.startswith('Py_')
        name = name[3:]
        membername = 'c_' + prefix2member[name[:2]]
        slotname = 'c_' + name
        TARGET = HTO._flds[membername]._flds[slotname]
        TABLE.append((num, membername, slotname, TARGET))
        slots_len += 1
    return unrolling_iterable(TABLE), slots_len
SLOT_TABLE, slots_len = _parse_typeslots()

def fill_ht_slot(ht, slotnum, ptr):
    for num, membername, slotname, TARGET in SLOT_TABLE:
        if num == slotnum:
            setattr(getattr(ht, membername), slotname, rffi.cast(TARGET, ptr))

def get_slot_by_num(typ, slotnum):
    isheaptype = widen(typ.c_tp_flags) & Py_TPFLAGS_HEAPTYPE
    ht = rffi.cast(PyHeapTypeObject, typ)
    for num, membername, slotname, TARGET in SLOT_TABLE:
        if num == slotnum:
            if membername == 'c_as_number' and typ.c_tp_as_number:
                return rffi.cast(rffi.VOIDP, getattr(typ.c_tp_as_number, slotname))
            elif membername == 'c_as_mapping' and typ.c_tp_as_mapping:
                return rffi.cast(rffi.VOIDP, getattr(typ.c_tp_as_mapping, slotname))
            elif membername == 'c_as_sequnce' and typ.c_tp_as_sequnce:
                return rffi.cast(rffi.VOIDP, getattr(typ.c_tp_as_sequnce, slotname))
            elif membername == 'c_as_async' and typ.c_tp_as_async:
                return rffi.cast(rffi.VOIDP, getattr(typ.c_tp_as_async, slotname))
            elif membername == 'c_as_buffer' and typ.c_tp_as_buffer:
                return rffi.cast(rffi.VOIDP, getattr(typ.c_tp_as_buffer, slotname))
            # Some of the slots are only available for heap types
            elif membername != "c_ht_type" and not isheaptype:
                return rffi.cast(rffi.VOIDP, 0)
                # raise oefmt(space.w_SystemError, "Bad internal call!")
            return rffi.cast(rffi.VOIDP, getattr(getattr(ht, membername), slotname))
    return rffi.cast(rffi.VOIDP, 0)

@cts.decl("""PyObject *
    PyType_FromSpecWithBases(PyType_Spec *spec, PyObject *bases)""",
    result_is_ll=True, abi3=True)
def PyType_FromSpecWithBases(space, spec, bases):
    return _PyType_FromMetaclass_impl(space, lltype.nullptr(PyTypeObjectPtr.TO),
                                      lltype.nullptr(PyObject.TO), spec, bases,
                                      allow_tp_new=True)

@cts.decl("""PyObject *
    PyType_FromMetaclass(PyTypeObject * metaclass, PyObject * module, PyType_Spec *spec, PyObject *bases)""",
    result_is_ll=True, abi3=True)
def PyType_FromMetaclass(space, metaclass, module, spec, bases):
    return _PyType_FromMetaclass_impl(space, metaclass, module, spec, bases,
                                      allow_tp_new=False)


@cts.decl("""PyObject *
    PyType_FromModuleAndSpec(PyObject *module, PyType_Spec *spec, PyObject *bases)""",
    result_is_ll=True, abi3=True)
def PyType_FromModuleAndSpec(space, module, spec, bases):
    return _PyType_FromMetaclass_impl(space, lltype.nullptr(PyTypeObjectPtr.TO),
                                      module, spec, bases, allow_tp_new=True)

def _align_up(size):
    return (size + ALIGNOF_MAX_ALIGN_T - 1) & ~(ALIGNOF_MAX_ALIGN_T - 1)

def _set_type_dict_entry(w_type, name, w_value):
    # like PyDict_SetItem(tp_dict): no immutability check
    w_type.dict_w[name] = w_value
    w_type.mutated(name)

def _PyType_FromMetaclass_impl(space, metaclass, module, spec, bases,
                               allow_tp_new):
    state = space.fromcache(State)
    p_type = cts.cast('PyTypeObject*', make_ref(space, space.w_type))
    slotdefs = rffi.cast(rffi.CArrayPtr(cts.gettype('PyType_Slot')), spec.c_slots)
    specname = rffi.constcharp2str(spec.c_name)
    dotpos = specname.rfind('.')
    if dotpos < 0:
        name = specname
        modname = None
    else:
        name = specname[dotpos + 1:]
        modname = specname[:dotpos]
    # XXX Traverse the slots, look for errors, raise them before allocating the
    # type. Also:
    # - set nmembers since the alloc should allow size to hold them
    #   and then set typ.tp_member to point to them
    # - calculate tp_doc if Py_tp_doc is used
    nmembers = weaklistoffset = dictoffset = vectorcalloffset = 0;
    tp_doc = None
    tp_txtsig = None
    module_from_spec = False
    have_doc = False
    i = 0
    while True:
        slotdef = slotdefs[i]
        slot = rffi.cast(lltype.Signed, slotdef.c_slot)
        if slot == 0:
            break
        if slot < 0:  # or slot > len(slotoffsets):
            raise oefmt(space.w_RuntimeError, "invalid slot offset")
        if slot == cts.macros['Py_tp_members']:
            if nmembers != 0:
                raise oefmt(space.w_SystemError,
                            "Multiple Py_tp_member slots are not supported")
            members = rffi.cast(rffi.CArrayPtr(PyMemberDef), slotdef.c_pfunc)
            if members:
                while True:
                    member = members[nmembers]
                    cname = member.c_name
                    nmembers += 1  # make sure nmembers includes the null finalizer
                    if not cname:
                        break
                    m_name = rffi.constcharp2str(cname)
                    if widen(member.c_flags) & Py_RELATIVE_OFFSET:
                        if widen(spec.c_basicsize) > 0:
                            raise oefmt(space.w_SystemError,
                                "With Py_RELATIVE_OFFSET, basicsize must be "
                                "negative.")
                        if (member.c_offset < 0 or
                                member.c_offset >= -widen(spec.c_basicsize)):
                            raise oefmt(space.w_SystemError,
                                "Member offset out of range (0..-basicsize)")
                    if m_name == "__weaklistoffset__":
                        assert widen(member.c_type) == structmemberdefs.T_PYSSIZET
                        assert widen(member.c_flags) == structmemberdefs.READONLY
                        weaklistoffset = member.c_offset
                    elif m_name == "__dictoffset__":
                        assert widen(member.c_type) == structmemberdefs.T_PYSSIZET
                        assert widen(member.c_flags) == structmemberdefs.READONLY
                        dictoffset = member.c_offset
                    elif m_name == "__vectorcalloffset__":
                        assert widen(member.c_type) == structmemberdefs.T_PYSSIZET
                        assert widen(member.c_flags) == structmemberdefs.READONLY
                        vectorcalloffset = member.c_offset
                    elif m_name == "__module__":
                        module_from_spec = True

        elif slot == cts.macros['Py_tp_doc']:
            # like CPython: a second Py_tp_doc is only an error if the
            # first one was non-NULL
            if have_doc:
                raise oefmt(space.w_SystemError,
                            "Multiple Py_tp_doc slots are not supported.")
            if slotdef.c_pfunc:
                have_doc = True
                from_pfunc = rffi.charp2str(cts.cast("char *", slotdef.c_pfunc))
                # Remove the signature if any from the docstring
                tp_doc = extract_doc(from_pfunc, name)
                tp_txtsig = extract_txtsig(from_pfunc, name)
            else:
                tp_doc = None
                tp_txtsig = None
        i += 1
    if not spec.c_name:
        raise oefmt(space.w_SystemError,
                        "Type spec does not define the name field.");

    if not bases:
        w_base = space.w_object
        bases_w = []
        i = 0
        while True:
            slotdef = slotdefs[i]
            slotnum = rffi.cast(lltype.Signed, slotdef.c_slot)
            if slotnum == 0:
                break
            elif slotnum == cts.macros['Py_tp_base']:
                w_base = from_ref(space, cts.cast('PyObject*', slotdef.c_pfunc))
            elif slotnum == cts.macros['Py_tp_bases']:
                bases = cts.cast('PyObject*', slotdef.c_pfunc)
                bases_w = space.fixedview(from_ref(space, bases))
            i += 1
        if not bases_w:
            bases_w = [w_base]
    else:
        w_bases = from_ref(space, bases)
        if not space.isinstance_w(w_bases, space.w_tuple):
            bases_w = [w_bases]
        else:
            bases_w = space.fixedview(w_bases)
    if widen(spec.c_flags) & Py_TPFLAGS_IMMUTABLETYPE:
        for w_b in bases_w:
            b = cts.cast('PyTypeObject*', as_pyobj(space, w_b))
            if not widen(b.c_tp_flags) & Py_TPFLAGS_IMMUTABLETYPE:
                space.warn(space.newtext(
                    "Creating immutable type %s from mutable base %s is "
                    "deprecated, and slated to be disallowed in Python 3.14."
                    % (specname, rffi.constcharp2str(b.c_tp_name))),
                    space.w_DeprecationWarning)
            keepalive_until_here(w_b)
    # Calculate the metaclass
    if metaclass:
        w_metaclass = from_ref(space, cts.cast('PyObject*', metaclass))
    else:
        w_metaclass = space.w_type
    w_metaclass = _calculate_metaclass(space, w_metaclass, bases_w)
    if not space.isinstance_w(w_metaclass, space.w_type):
        raise oefmt(space.w_TypeError,
            "Metaclass '%R' is not an a subclass of 'type'.",
            w_metaclass)
    metaclass_p = as_pyobj(space, w_metaclass)
    metaclass_pto = cts.cast('PyTypeObject*', metaclass_p)
    typetype_pto = cts.cast('PyTypeObject*', as_pyobj(space, space.w_type))
    if (metaclass_pto.c_tp_new and (metaclass_pto.c_tp_new != typetype_pto.c_tp_new)):
        if allow_tp_new:
            # the pre-3.12 entry points still accept this, with a warning
            space.warn(space.newtext(
                "Type %s uses PyType_Spec with a metaclass that has custom "
                "tp_new. This is deprecated and will no longer be allowed in "
                "Python 3.14." % specname), space.w_DeprecationWarning)
        else:
            raise oefmt(space.w_TypeError,
                "Metaclasses with custom tp_new are not supported.")
    keepalive_until_here(w_metaclass)
    w_base = best_base(space, bases_w)
    base = cts.cast('PyTypeObject*', make_ref(space, w_base))
    if False: # not widen(base.c_tp_flags) & Py_TPFLAGS_BASETYPE:
        # CPython allows this, but disallows inheriting from
        # python, see W_PyCTypeObject.acceptable_as_base_class
        raise oefmt(space.w_TypeError,
            "type '%s' is not an acceptable base type",
            rffi.constcharp2str(base.c_tp_name))

    # PEP 697: basicsize 0 inherits, basicsize < 0 extends the base
    basicsize = widen(spec.c_basicsize)
    type_data_offset = basicsize
    if basicsize == 0:
        basicsize = base.c_tp_basicsize
    elif basicsize < 0:
        type_data_offset = _align_up(base.c_tp_basicsize)
        basicsize = type_data_offset + _align_up(-widen(spec.c_basicsize))
        if (base.c_tp_itemsize and
                not (widen(base.c_tp_flags) & Py_TPFLAGS_ITEMS_AT_END) and
                not (widen(spec.c_flags) & Py_TPFLAGS_ITEMS_AT_END)):
            raise oefmt(space.w_SystemError,
                "Cannot extend variable-size class without "
                "Py_TPFLAGS_ITEMS_AT_END.")
    itemsize = widen(spec.c_itemsize)
    if itemsize == 0:
        itemsize = base.c_tp_itemsize

    metaclass_pto = cts.cast('PyTypeObject*', metaclass_p)
    res = generic_cpy_call_dont_convert_result(space, metaclass_pto.c_tp_alloc, metaclass_pto, nmembers)
    if not res:
        # Error is already set
        return lltype.nullptr(PyObject.TO)
    res = cts.cast('PyHeapTypeObject *', res)
    typ = res.c_ht_type
    typ.c_tp_flags = rffi.cast(rffi.ULONG, widen(spec.c_flags) | Py_TPFLAGS_HEAPTYPE)
    res.c_ht_name = make_ref(space, space.newtext(name))
    res.c_ht_qualname = make_ref(space, space.newtext(name))
    incref(space, res.c_ht_qualname)
    # spec (and spec.c_name) may be freed by the caller right after this
    # function returns, so tp_name needs its own persistent copy.
    typ.c_tp_name = cts.cast('const char*',
                              rffi.str2charp(specname, track_allocation=False))
    if module:
        incref(space, module)
        res.c_ht_module = module
    # Initialize essential fields
    typ.c_tp_as_async = res.c_as_async
    typ.c_tp_as_number = res.c_as_number
    typ.c_tp_as_sequence = res.c_as_sequence
    typ.c_tp_as_mapping = res.c_as_mapping
    typ.c_tp_as_buffer = res.c_as_buffer
    # `bases` is the raw argument as passed in by the caller, which may be
    # a single type rather than a tuple (CPython accepts both) -- but
    # tp_bases must always be a tuple, so use the already-normalized
    # bases_w here instead of assigning `bases` directly.
    is_heaptype = bool(widen(typ.c_tp_flags) & Py_TPFLAGS_HEAPTYPE)
    typ.c_tp_bases = make_ref(space, space.newtuple(bases_w),
                               immortal=not is_heaptype)
    typ.c_tp_base = base
    typ.c_tp_basicsize = basicsize
    typ.c_tp_itemsize = itemsize
    if tp_doc is not None:
        typ.c_tp_doc = rffi.str2constcharp(tp_doc, track_allocation=False)

    i = 0
    while True:
        slotdef = slotdefs[i]
        slot = rffi.cast(lltype.Signed, slotdef.c_slot)
        if slot == 0:
            break
        if slot < 0:  # or slot > len(slotoffsets):
            raise oefmt(space.w_RuntimeError, "invalid slot offset")
        elif slot in (cts.macros['Py_tp_base'], cts.macros['Py_tp_bases'], cts.macros['Py_tp_doc']):
            pass
            # Processed above
        elif slot == cts.macros['Py_tp_members']:
            # Move the member defs to the heap type itself, including the
            # {0,0,0} finalizer
            ob_type = rffi.cast(PyObject, typ).c_ob_type
            length =  ob_type.c_tp_itemsize * nmembers
            # loc = PyHeapType_GETMEMBERS(typ)
            loc = rffi.ptradd(cts.cast("char *", typ), ob_type.c_tp_basicsize)  
            const_pfunc = rffi.cast(rffi.CONST_VOIDP, slotdef.c_pfunc)
            rffi.c_memcpy(loc, const_pfunc, length)
            typ.c_tp_members = cts.cast("PyMemberDef *", loc)
            members = rffi.cast(rffi.CArrayPtr(PyMemberDef), loc)
            for j in range(nmembers - 1):
                member = members[j]
                flags = widen(member.c_flags)
                if flags & Py_RELATIVE_OFFSET:
                    member.c_flags = rffi.cast(rffi.INT_real,
                                               flags & ~Py_RELATIVE_OFFSET)
                    member.c_offset += type_data_offset
        else:
            fill_ht_slot(res, slot, slotdef.c_pfunc)
        i += 1

    if not typ.c_tp_dealloc:
        typ.c_tp_dealloc = state.C._PyPy_subtype_dealloc

    if vectorcalloffset:
        typ.c_tp_vectorcall_offset = vectorcalloffset
    if weaklistoffset:
        typ.c_tp_weaklistoffset = weaklistoffset
    if dictoffset:
        typ.c_tp_dictoffset = dictoffset
    
    py_type_ready(space, typ)

    res_obj = cts.cast('PyObject*', res)
    w_type = from_ref(space, res_obj)
    if tp_txtsig is not None:
        assert isinstance(w_type, W_PyCTypeObject)
        w_type.text_signature = tp_txtsig
    assert isinstance(w_type, W_TypeObject)
    if not module_from_spec and modname is not None:
        _set_type_dict_entry(w_type, '__module__', space.newtext(modname))
    # Convert getsets
    if typ.c_tp_getset:
        getsets = rffi.cast(rffi.CArrayPtr(PyGetSetDef), typ.c_tp_getset)
        i = -1
        while True:
            i = i + 1
            getset = getsets[i]
            name = getset.c_name
            if not name:
                break
            name = rffi.constcharp2str(name)
            w_descr = W_GetSetPropertyEx(getset, w_type)
            _set_type_dict_entry(w_type, name, w_descr)
    if dictoffset:
        # Link the PyDictObject and w_type.__dict__
        # See also create_ref
        try:
            w_dict = space.getattr(w_type, space.newtext("__dict__"))
        except:
            dictref = make_ref(space, space.w_None)
        else:
            dictref = make_ref(space, w_dict)
        if dictoffset < 0:
            dictoffset += typ.c_tp_basicsize
        loc = rffi.ptradd(cts.cast("char *", typ), dictoffset)
        dictloc = cts.cast("PyObject **", loc)[0]
        dictloc = dictref
    return res_obj

@cpython_api([PyTypeObjectPtr, rffi.INT_real], rffi.VOIDP, error=rffi.cast(rffi.VOIDP, 0), abi3=True)
def PyType_GetSlot(space, typ, slot):
    """ Use the Py_tp* macros in typeslots.h to return a slot function
    """
    slot = widen(slot)
    if slot <=0 or slot >= slots_len:
        raise oefmt(space.w_SystemError, "Bad internal call!")
    return get_slot_by_num(typ, slot)

@cpython_api([PyTypeObjectPtr, PyObject], PyObject, error=CANNOT_FAIL,
             result_borrowed=True)
def _PyType_Lookup(space, type, w_name):
    """Internal API to look for a name through the MRO.
    This returns a borrowed reference, and doesn't set an exception!"""
    w_type = from_ref(space, rffi.cast(PyObject, type))
    assert isinstance(w_type, W_TypeObject)

    if not space.isinstance_w(w_name, space.w_text):
        return None
    name = space.text_w(w_name)
    w_obj = w_type.lookup(name)
    # this assumes that w_obj is not dynamically created, but will stay alive
    # until w_type is modified or dies.  Assuming this, we return a borrowed ref
    return w_obj

def resync_slot_wrappers(space, w_type, pto):
    """Bring dict_w's slot-driven dunder entries (__new__, __hash__,
    __repr__, the nb_*/sq_* wrappers, ...) back in sync with the
    *current* values in the C struct.

    C code that mutates a type's slots after creation -- a legitimate,
    documented pattern (see e.g. numpy's dtypemeta.c's legacy-dtype
    setup, which overwrites tp_new post-hoc) -- and then calls
    PyType_Modified() expects that mutation to become visible.

    Only slots that genuinely differ from the type's own base are
    reflected. Some slots (tp_init, tp_alloc, tp_dealloc, ...) are
    quietly auto-inherited from the base by inherit_slots() *after* the
    type's dict_w was first populated (see finish_type_1/finish_type_2
    ordering); reflecting that already-inherited value here would wrap
    it in a *new*, distinct wrapper object -- e.g. shadowing a type's
    correctly-inherited object.__init__ with a look-alike cpyext
    wrapper, breaking identity checks like CPython's cooperative
    __init__ check (descr__init__ compares by object identity). Only a
    value that differs from the current base's own value represents a
    real, intentional override worth exposing.
    """
    from pypy.module.cpyext.object import PyObject_HashNotImplemented
    flags = widen(pto.c_tp_flags)
    if flags & Py_TPFLAGS_HEAPTYPE:
        type_name = space.text_w(
            from_ref(space, rffi.cast(PyHeapTypeObject, pto).c_ht_name))
    else:
        type_name = get_type_name(rffi.constcharp2str(pto.c_tp_name))

    base = pto.c_tp_base
    hash_not_impl = llslot(space, PyObject_HashNotImplemented)
    for method_name, slot_names, wrapper_class, doc in slotdefs_for_wrappers_reversed:
        if wrapper_class is None:
            continue
        if len(slot_names) == 1:
            func = getattr(pto, slot_names[0])
            if slot_names[0] == 'c_tp_hash' and func == hash_not_impl:
                w_type.dict_w[method_name] = space.w_None
                continue
            inherited_unchanged = bool(base) and func == getattr(base, slot_names[0])
        else:
            assert len(slot_names) == 2
            struct = getattr(pto, slot_names[0])
            if not struct:
                continue
            func = getattr(struct, slot_names[1])
            inherited_unchanged = False
            if base:
                base_struct = getattr(base, slot_names[0])
                if base_struct:
                    inherited_unchanged = func == getattr(base_struct, slot_names[1])
        if not func:
            continue
        if inherited_unchanged:
            continue
        func_voidp = rffi.cast(rffi.VOIDP, func)
        w_existing = w_type.dict_w.get(method_name, None)
        if isinstance(w_existing, W_PyCWrapperObject):
            if (w_existing.w_objclass is w_type and
                    w_existing.get_func_to_call() == func_voidp):
                # An extension may have attached state, so keep exactly that
                # wrapper
                continue
        elif w_existing is not None:
            # Not a slot wrapper
            continue
        w_type.dict_w[method_name] = wrapper_class(
            space, w_type, method_name, doc, func_voidp, type_name)

    if flags & Py_TPFLAGS_DISALLOW_INSTANTIATION:
        w_type.dict_w["__new__"] = space.lookup(space.w_DisallowNew, '__new__')
    elif pto.c_tp_new:
        pyo = rffi.cast(PyObject, pto)
        w_type.dict_w["__new__"] = W_PyCFunctionObject(
            space, get_new_method_def(space), from_ref(space, pyo), None)

@cpython_api([PyTypeObjectPtr], lltype.Void, abi3=True)
def PyType_Modified(space, w_obj):
    """Invalidate the internal lookup cache for the type and all of its
    subtypes.  This function must be called after any manual
    modification of the attributes or base classes of the type.

    PyPy extension: also resync the slots
    """
    # Invalidate the type cache in case of a builtin type.
    if not isinstance(w_obj, W_TypeObject):
        return
    if w_obj.is_cpytype():
        pto = cts.cast('PyTypeObject*', as_pyobj(space, w_obj))
        resync_slot_wrappers(space, w_obj, pto)
        w_obj.mutated(None)

@cpython_api([PyObject, PyObject], PyObject, header='genericaliasobject.h', abi3=True)
def Py_GenericAlias(space, w_cls, w_item):
    from pypy.objspace.std.util import generic_alias_class_getitem
    return generic_alias_class_getitem(space, w_cls, w_item)
