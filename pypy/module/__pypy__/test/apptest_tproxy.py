import sys
import traceback
from types import CodeType, FrameType, TracebackType
from pytest import raises

from __pypy__ import tproxy


class Namespace(object):
    def __init__(self, **attrs):
        self.__dict__.update(attrs)

    def controller(self, operation, name):
        assert operation == '__getattribute__'
        return getattr(self, name)


def make_traceback(filename, name, lineno, tb_next=None):
    code = Namespace(co_filename=filename, co_name=name)
    frame = Namespace(f_code=tproxy(CodeType, code.controller),
                      f_globals={'__name__': 'somemodule'})
    tb = Namespace(tb_frame=tproxy(FrameType, frame.controller),
                   tb_lineno=lineno, tb_next=tb_next)
    return tproxy(TracebackType, tb.controller)


def test_traceback():
    inner = make_traceback('inner.py', 'f', 7)
    outer = make_traceback('outer.py', 'g', 3, inner)
    assert type(outer) is TracebackType
    assert outer.tb_next is inner
    assert outer.tb_frame.f_globals['__name__'] == 'somemodule'
    assert traceback.extract_tb(outer) == [('outer.py', 3, 'g', None),
                                           ('inner.py', 7, 'f', None)]

def test_raise():
    tb = make_traceback('inner.py', 'f', 7)
    try:
        raise ValueError, None, tb
    except ValueError:
        entries = traceback.extract_tb(sys.exc_info()[2])
    assert entries[-1] == ('inner.py', 7, 'f', None)

def test_other_type():
    with raises(TypeError):
        tproxy(list, lambda operation, name: None)
