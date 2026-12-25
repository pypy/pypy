import sys
from types import CodeType, FrameType, TracebackType
from _pickle_support import traceback_new


class Forwarder(object):
    def __init__(self, controller):
        self._controller = controller

    def __getattr__(self, name):
        return self._controller('__getattribute__', name)


def tproxy(type, controller):
    """tproxy(TracebackType, controller) -> traceback

    What remains of transparent proxies: tblib 1.x, also vendored by gevent,
    uses them on PyPy to rebuild a pickled traceback.

    Return a new traceback whose tb_frame, tb_lineno and tb_next are those
    returned by controller('__getattribute__', name). Only f_code and
    f_globals are read from tb_frame, and co_filename and co_name from
    f_code. For these two objects, tproxy(FrameType, controller) and
    tproxy(CodeType, controller) return an object that forwards attribute
    reads to the controller.
    """
    if type is FrameType or type is CodeType:
        return Forwarder(controller)
    if type is not TracebackType:
        raise TypeError("'%s' object could not be wrapped" % (type.__name__,))
    frame = controller('__getattribute__', 'tb_frame')
    lineno = controller('__getattribute__', 'tb_lineno')
    tb_next = controller('__getattribute__', 'tb_next')
    code = frame.f_code
    # a traceback needs a real frame: get one by running code on the right
    # line
    stub = compile('\n' * (lineno - 1) +
                   '__tproxy_frames.append(__tproxy_getframe())',
                   code.co_filename, 'exec')
    stub = CodeType(0, stub.co_nlocals, stub.co_stacksize, stub.co_flags,
                    stub.co_code, stub.co_consts, stub.co_names,
                    stub.co_varnames, code.co_filename, code.co_name,
                    stub.co_firstlineno, stub.co_lnotab)
    frames = []
    globals = dict(frame.f_globals, __tproxy_frames=frames,
                   __tproxy_getframe=sys._getframe)
    exec stub in globals, {}
    result = traceback_new()
    result.__setstate__((frames[0], frames[0].f_lasti, tb_next))
    return result
