from rpython.rtyper.lltypesystem import rffi, lltype
from pypy.module.cpyext.api import (
    cpython_api, bootstrap_function, PyObjectFields, cpython_struct,
    CANNOT_FAIL, slot_function)
from pypy.module.cpyext.pyobject import (
    PyObject, decref, make_ref, from_ref, track_reference, as_pyobj,
    make_typedescr, get_typedescr)
from pypy.module.cpyext.state import State
from pypy.module.cpyext.pystate import PyThreadState
from pypy.module.cpyext.funcobject import PyCodeObject
from pypy.interpreter.error import oefmt
from pypy.interpreter.pyframe import PyFrame
from pypy.interpreter.pycode import PyCode
from pypy.interpreter.pytraceback import PyTraceback

PyFrameObjectStruct = lltype.ForwardReference()
PyFrameObject = lltype.Ptr(PyFrameObjectStruct)
PyFrameObjectFields = (PyObjectFields +
    (("f_code", PyCodeObject),
     ("f_globals", PyObject),
     ("f_locals", PyObject),
     ("f_lineno", rffi.INT),
     ("f_back", PyFrameObject),
     ))
cpython_struct("PyFrameObject", PyFrameObjectFields, PyFrameObjectStruct)

@bootstrap_function
def init_frameobject(space):
    make_typedescr(PyFrame.typedef,
                   basestruct=PyFrameObject.TO,
                   attach=frame_attach,
                   dealloc=frame_dealloc,
                   realize=frame_realize)

def frame_attach(space, py_obj, w_obj, w_userdata=None):
    "Fills a newly allocated PyFrameObject with a frame object"
    frame = space.interp_w(PyFrame, w_obj)
    py_frame = rffi.cast(PyFrameObject, py_obj)
    py_frame.c_f_code = rffi.cast(PyCodeObject, make_ref(space, frame.pycode))
    py_frame.c_f_globals = make_ref(space, frame.get_w_globals())
    py_frame.c_f_locals = make_ref(space, frame.get_w_locals())
    # f_back is filled lazily by PyFrame_GetBack().  Converting it here would
    # recurse through the whole frame chain, which overflows the stack when
    # e.g. PyErr_Fetch() converts a traceback deep in a recursion.
    py_frame.c_f_back = rffi.cast(PyFrameObject, 0)
    # TODO: reads d.f_lineno directly, which can be stale when f_trace is set
    # but no trace call has fired yet; should use frame.get_last_lineno() instead
    rffi.setintfield(py_frame, 'c_f_lineno', frame.getorcreatedebug().f_lineno)

@slot_function([PyObject], lltype.Void)
def frame_dealloc(space, py_obj):
    py_frame = rffi.cast(PyFrameObject, py_obj)
    py_code = rffi.cast(PyObject, py_frame.c_f_code)
    decref(space, py_code)
    decref(space, py_frame.c_f_globals)
    decref(space, py_frame.c_f_locals)
    decref(space, py_frame.c_f_back)
    from pypy.module.cpyext.object import _dealloc
    _dealloc(space, py_obj)

def frame_realize(space, py_obj):
    """
    Creates the frame in the interpreter. The PyFrameObject structure must not
    be modified after this call.
    """
    py_frame = rffi.cast(PyFrameObject, py_obj)
    py_code = rffi.cast(PyObject, py_frame.c_f_code)
    w_code = from_ref(space, py_code)
    code = space.interp_w(PyCode, w_code)
    w_globals = from_ref(space, py_frame.c_f_globals)

    frame = space.FrameClass(space, code, w_globals, outer_func=None)
    d = frame.getorcreatedebug()
    d.f_lineno = rffi.getintfield(py_frame, 'c_f_lineno')
    track_reference(space, py_obj, frame)
    return frame

@cpython_api([PyThreadState, PyCodeObject, PyObject, PyObject], PyFrameObject,
             result_is_ll=True)
def PyFrame_New(space, tstate, w_code, w_globals, w_locals):
    typedescr = get_typedescr(PyFrame.typedef)
    py_obj = typedescr.allocate(space, space.gettypeobject(PyFrame.typedef))
    py_frame = rffi.cast(PyFrameObject, py_obj)
    space.interp_w(PyCode, w_code) # sanity check
    py_frame.c_f_code = rffi.cast(PyCodeObject, make_ref(space, w_code))
    py_frame.c_f_globals = make_ref(space, w_globals)
    py_frame.c_f_locals = make_ref(space, w_locals)
    return py_frame

@cpython_api([PyFrameObject], rffi.INT_real, error=-1, abi3=True)
def PyTraceBack_Here(space, w_frame):
    from pypy.interpreter.pytraceback import record_application_traceback
    state = space.fromcache(State)
    if state.get_exception() is None:
        return -1
    frame = space.interp_w(PyFrame, w_frame)
    record_application_traceback(space, state.get_exception(), frame, 0)
    return 0

@cpython_api([PyObject], rffi.INT_real, error=CANNOT_FAIL, export=False)
def PyTraceBack_Check(space, w_obj):
    return isinstance(w_obj, PyTraceback)

@cpython_api([PyFrameObject], PyCodeObject, abi3=True)
def PyFrame_GetCode(space, w_frame):
    frame = space.interp_w(PyFrame, w_frame)
    return frame.getcode()

@cpython_api([PyFrameObject], PyFrameObject)
def PyFrame_GetBack(space, w_frame):
    frame = space.interp_w(PyFrame, w_frame)
    f_back = frame.get_f_back()
    # fill (or refresh) the f_back field of the C struct, see frame_attach()
    py_frame = rffi.cast(PyFrameObject, as_pyobj(space, w_frame))
    py_old = rffi.cast(PyObject, py_frame.c_f_back)
    py_frame.c_f_back = rffi.cast(PyFrameObject, make_ref(space, f_back))
    decref(space, py_old)
    return f_back

@cpython_api([PyFrameObject], PyObject)
def PyFrame_GetGlobals(space, w_frame):
    frame = space.interp_w(PyFrame, w_frame)
    return frame.get_w_globals()

@cpython_api([PyFrameObject], PyObject)
def PyFrame_GetLocals(space, w_frame):
    frame = space.interp_w(PyFrame, w_frame)
    return frame.get_w_locals()

@cpython_api([PyFrameObject, PyObject], PyObject)
def PyFrame_GetVar(space, w_frame, w_name):
    frame = space.interp_w(PyFrame, w_frame)
    if not space.isinstance_w(w_name, space.w_unicode):
        raise oefmt(space.w_TypeError, "name must be str, not %T", w_name)
    w_value = space.finditem(frame.getdictscope(), w_name)
    if w_value is None:
        raise oefmt(space.w_NameError, "variable %R does not exist", w_name)
    return w_value

@cpython_api([PyFrameObject, rffi.CONST_CCHARP], PyObject)
def PyFrame_GetVarString(space, w_frame, name):
    return PyFrame_GetVar(space, w_frame, space.newtext(rffi.constcharp2str(name)))

@cpython_api([PyFrameObject], PyObject)
def PyFrame_GetGenerator(space, w_frame):
    frame = space.interp_w(PyFrame, w_frame)
    return frame.get_generator()

@cpython_api([PyFrameObject], PyObject)
def PyFrame_GetBuiltins(space, w_frame):
    frame = space.interp_w(PyFrame, w_frame)
    return frame.fget_f_builtins(space)

@cpython_api([PyFrameObject], rffi.INT_real, error=-1)
def PyFrame_GetLasti(space, w_frame):
    frame = space.interp_w(PyFrame, w_frame)
    w_lasti = frame.fget_f_lasti(space)
    return space.int_w(w_lasti)

@cpython_api([PyFrameObject], rffi.INT_real, error=-1, abi3=True)
def PyFrame_GetLineNumber(space, w_frame):
    frame = space.interp_w(PyFrame, w_frame)
    return frame.get_last_lineno()

@cpython_api([PyThreadState], PyFrameObject, abi3=True)
def PyThreadState_GetFrame(space, tstate):
    ec = space.getexecutioncontext()
    caller = ec.gettopframe_nohidden()
    return caller

# PyPy has no separate _PyInterpreterFrame struct (see include/frameobject.h),
# so these behave identically to the PyFrame_Get* functions above.
@cpython_api([PyFrameObject], PyCodeObject)
def PyUnstable_InterpreterFrame_GetCode(space, w_frame):
    frame = space.interp_w(PyFrame, w_frame)
    return frame.getcode()

@cpython_api([PyFrameObject], rffi.INT_real, error=-1)
def PyUnstable_InterpreterFrame_GetLasti(space, w_frame):
    frame = space.interp_w(PyFrame, w_frame)
    w_lasti = frame.fget_f_lasti(space)
    return space.int_w(w_lasti)

@cpython_api([PyFrameObject], rffi.INT_real, error=-1)
def PyUnstable_InterpreterFrame_GetLine(space, w_frame):
    frame = space.interp_w(PyFrame, w_frame)
    return frame.get_last_lineno()
