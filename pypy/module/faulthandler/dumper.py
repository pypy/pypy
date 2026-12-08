from rpython.rtyper.lltypesystem import lltype, rffi
from rpython.rlib import rgc
from rpython.rlib.rvmprof import traceback

from pypy.interpreter.pycode import PyCode
from pypy.module.faulthandler.cintf import pypy_faulthandler_write
from pypy.module.faulthandler.cintf import pypy_faulthandler_write_uint


MAX_STRING_LENGTH = 500

global_buf = lltype.malloc(rffi.CCHARP.TO, MAX_STRING_LENGTH + 1, flavor='raw',
                           immortal=True, zero=True)

def _const(s):
    return rffi.str2charp(s, track_allocation=False)

# literals are written from prebuilt C strings: copying them through
# _dump() makes gcc emit bogus -Warray-bounds warnings once it is inlined
S_FILE_UNKNOWN = _const("  File ???")
S_FILE = _const('  File "')
S_LINE = _const('", line ')
S_IN = _const(" in ")
S_JITTED = _const(" [jitted]")
S_JIT_INLINED = _const(" [jit inlined]")
S_NEWLINE = _const("\n")

def _dump(fd, s):
    assert isinstance(s, str)
    l = len(s)
    truncated = l > MAX_STRING_LENGTH
    if truncated:
        l = MAX_STRING_LENGTH
    i = 0
    while i < l:
        global_buf[i] = s[i]
        i += 1
    global_buf[l] = '\x00'
    pypy_faulthandler_write(fd, global_buf)
    if truncated:
        # like CPython's dump_ascii, but not a recursive _dump() call: that
        # adds a stack check which fails on the signal handler's altstack
        global_buf[0] = '.'
        global_buf[1] = '.'
        global_buf[2] = '.'
        global_buf[3] = '\x00'
        pypy_faulthandler_write(fd, global_buf)

def _dump_nonneg_int(fd, i):
    pypy_faulthandler_write_uint(fd, rffi.cast(lltype.Unsigned, i),
                                 rffi.cast(rffi.INT, 1))


def dump_code(pycode, loc, fd):
    if pycode is not None and pycode.hidden_applevel:
        # PyPy change
        return
    if pycode is None:
        pypy_faulthandler_write(fd, S_FILE_UNKNOWN)
    else:
        pypy_faulthandler_write(fd, S_FILE)
        _dump(fd, pycode.co_filename)
        pypy_faulthandler_write(fd, S_LINE)
        _dump_nonneg_int(fd, pycode.co_firstlineno)
        pypy_faulthandler_write(fd, S_IN)
        _dump(fd, pycode.co_name)
    if loc == traceback.LOC_JITTED:
        pypy_faulthandler_write(fd, S_JITTED)
    elif loc == traceback.LOC_JITTED_INLINED:
        pypy_faulthandler_write(fd, S_JIT_INLINED)
    pypy_faulthandler_write(fd, S_NEWLINE)


@rgc.no_collect
def _dump_callback(fd, array_p, array_length):
    """We are as careful as we can reasonably be here (i.e. not 100%,
    but hopefully close enough).  In particular, this is written as
    RPython but shouldn't allocate anything.
    """
    traceback.walk_traceback(PyCode, dump_code, fd, array_p, array_length)
