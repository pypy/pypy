import sys
import traceback
from pytest import raises

from tputil import make_proxy


def get_traceback(func):
    try:
        func()
    except ValueError:
        return sys.exc_info()[2].tb_next

def raise_inner():
    raise ValueError

def raise_outer():
    raise_inner()


def test_replace_tb_next():
    tb = get_traceback(raise_outer)
    other_tb = get_traceback(raise_inner)
    operations = []

    def controller(operation):
        operations.append((operation.opname, operation.args))
        return other_tb
    proxy = make_proxy(controller, obj=tb)
    assert operations == [('__getattribute__', ('tb_next',))]
    assert proxy.tb_frame is tb.tb_frame
    assert proxy.tb_lineno == tb.tb_lineno
    assert proxy.tb_next is other_tb
    assert tb.tb_next is not other_tb

def test_raise():
    tb = get_traceback(raise_outer)
    proxy = make_proxy(lambda operation: None, obj=tb)
    try:
        raise ValueError, None, proxy
    except ValueError:
        entries = traceback.extract_tb(sys.exc_info()[2])
    assert entries[-1][2] == 'raise_outer'

def test_not_a_traceback():
    with raises(TypeError):
        make_proxy(lambda operation: None, obj=[])
