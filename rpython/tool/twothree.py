"""Helpers for code that has to run on both Python 2 and Python 3.

Everything in here exists because there is no single spelling that works on
both versions.  Where a common spelling *does* exist - and it usually does -
use it directly instead of adding a helper: a version check at a call site is
a fork of the source in miniature, and this module exists so that there is
exactly one place where such a check lives.

Deliberately has no dependencies outside the standard library, because the
translation toolchain has to keep working during bootstrapping.
"""

import inspect
import sys

PY2 = (sys.version_info[0] == 2)
PY3 = not PY2

if PY2:
    import __builtin__ as builtins
    from cStringIO import StringIO as BytesIO

    long_type = builtins.long
    int_types = (int, builtins.long)
    unicode_type = builtins.unicode
    basestring_type = builtins.basestring
    buffer_type = builtins.buffer
    unichr = builtins.unichr
    xrange = builtins.xrange
    raw_input = builtins.raw_input
    cmp = builtins.cmp
    reload = builtins.reload

    def str2bytes(s):
        return s

    def bytes2str(b):
        return b
else:
    import builtins
    from importlib import reload
    from io import BytesIO

    long_type = int
    int_types = (int,)

    class _NoUnicode(object):
        """Stands in for the Python 2 'unicode' type, which has no
        counterpart on Python 3: RPython strings are 'str' there.  No object
        is ever an instance of it, so isinstance() checks against it are
        simply false, and it cannot be instantiated."""
        def __new__(cls, *args, **kwds):
            raise TypeError("there is no 'unicode' type on Python 3")

    unicode_type = _NoUnicode
    basestring_type = str
    buffer_type = memoryview
    def unichr(i):
        return chr(i)
    xrange = range
    raw_input = input

    def cmp(a, b):
        return (a > b) - (a < b)

    def str2bytes(s):
        return s.encode('latin-1')

    def bytes2str(b):
        return b.decode('latin-1')

str2bytes.__doc__ = """\
Convert an RPython-level 'str' to the host's byte string.

RPython strings are byte strings; on Python 3 they are represented as 'str'
whose characters are all in range(256).  Use this only where such a string
crosses into the host OS, binary I/O or C.
"""

bytes2str.__doc__ = """\
Inverse of str2bytes(): turn host bytes into an RPython-level 'str'.
"""


def getargspec(func):
    """Python 2/3 wrapper returning (args, varargs, keywords, defaults)."""
    if PY2:
        return inspect.getargspec(func)
    spec = inspect.getfullargspec(func)
    return spec.args, spec.varargs, spec.varkw, spec.defaults


def get_im_class(meth):
    """Return the class that Python 2 calls 'meth.im_class', or None.

    For a bound method that is the class of its '__self__'.  Python 3 has
    no unbound methods: 'Class.meth' is the plain function, so the class is
    recovered as the class whose namespace holds that function object.  On
    Python 3 that is the class that defines it, not a subclass it may have
    been looked up through.  None for anything that is not stored as a
    method in a class (module-level functions, staticmethods, functions
    whose class does not exist yet because its body is still executing).
    """
    if PY2:
        return getattr(meth, 'im_class', None)
    if inspect.ismethod(meth):
        return type(meth.__self__)
    if not inspect.isfunction(meth):
        return None
    path = meth.__qualname__.split('.')[:-1]
    if path and '<locals>' not in path:
        # fast path: follow the qualified name from the defining module
        cls = sys.modules.get(meth.__module__)
        if cls is not None:
            for name in path:
                cls = getattr(cls, name, None)
            if (isinstance(cls, type) and
                    any(value is meth for value in vars(cls).values())):
                return cls
    # local classes, and functions built elsewhere and stored in a class
    import gc
    found = []
    for namespace in gc.get_referrers(meth):
        if not isinstance(namespace, dict):
            continue
        for cls in gc.get_referrers(namespace):
            if (isinstance(cls, type) and cls not in found and
                    any(value is meth for value in vars(cls).values())):
                found.append(cls)
    if len(found) == 1:
        return found[0]
    return None


def with_metaclass(meta, *bases):
    """Create a base class with metaclass 'meta', for use as

        class C(with_metaclass(Meta, Base)):
            ...

    which is the one spelling that means the same as '__metaclass__ = Meta'
    on Python 2 and 'metaclass=Meta' on Python 3.  The temporary class only
    exists to hijack the creation of C: C itself is built by 'meta' directly
    from 'bases', so the temporary class does not show up in its __mro__.
    """
    class metaclass(type):
        def __new__(cls, name, this_bases, d):
            return meta(name, bases, d)

        @classmethod
        def __prepare__(cls, name, this_bases):
            # only called on Python 3
            return meta.__prepare__(name, bases)
    return type.__new__(metaclass, 'temporary_class', (), {})

try:
    # a str buffer on either version: a byte string on Python 2, text on 3
    from cStringIO import StringIO
except ImportError:
    from io import StringIO

try:
    from collections.abc import MutableMapping
except ImportError:
    from collections import MutableMapping

try:
    import thread
except ImportError:
    try:
        import _thread as thread
    except ImportError:
        import dummy_thread as thread

try:
    from itertools import zip_longest
except ImportError:
    from itertools import izip_longest as zip_longest

try:
    intern = sys.intern
except AttributeError:
    intern = builtins.intern

if PY2:
    # 'raise tp, value, tb' is a syntax error on Python 3 and there is no way
    # to write the three-argument form so that both parsers accept it, so it
    # has to be hidden behind exec.
    exec("""def reraise(tp, value, tb=None):
    raise tp, value, tb
""")
else:
    def reraise(tp, value, tb=None):
        if value is None:
            value = tp()
        if value.__traceback__ is not tb:
            raise value.with_traceback(tb)
        raise value

reraise.__doc__ = """\
Re-raise an exception with an explicit traceback.

Equivalent to the Python 2 'raise tp, value, tb' statement.  Use it only
where the traceback of the original exception has to be preserved across a
re-raise; a plain 'raise' inside an except block already does that and needs
no helper.
"""
