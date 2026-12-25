"""
What remains of the support for transparent proxies: Jinja2 2.x uses
make_proxy() on PyPy to replace the tb_next of a traceback.
"""
from types import TracebackType
from _pickle_support import traceback_new


def make_proxy(controller, type=None, obj=None):
    """Return a copy of the traceback 'obj' whose tb_next is the result of
    calling 'controller' with a ProxyOperation that reads tb_next.
    """
    if not isinstance(obj, TracebackType):
        raise TypeError("only tracebacks can be proxied")
    tb_next = controller(ProxyOperation('__getattribute__', ('tb_next',)))
    tb = traceback_new()
    tb.__setstate__((obj.tb_frame, obj.tb_lasti, tb_next))
    return tb


class ProxyOperation(object):
    def __init__(self, opname, args):
        self.opname = opname
        self.args = args
