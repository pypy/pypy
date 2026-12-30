import pytest

def test_crash():
    # this used to crash but was fixed in 991642901c20
    # see issue #4031
    k = 15
    m = 3
    
    for a in range(k + 1):
        for b in range(k + 1):
            for c in range(min(m, k) + 1):
                for d in range(min(m, k) + 1):
                    continue
    return


def test_property_immutability_bug():
    class A(object):
        @property
        def x(self):
            return 23


    def f():
        res = 0
        for i in range(10000):
            res += A().x
        return res

    res = f()
    assert res == 10000 * 23

    A.x.__init__(lambda self: 24)

    res = f()
    assert res == 10000 * 24

def test_gigantic_trace_limit():
    import pypyjit
    try:
        pypyjit.set_param(trace_limit=100000)
    finally:
        pypyjit.set_param("default")

def test_thread_ident_in_local_variable():
    # the JIT used to crash when compiling this loop
    try:
        from _thread import get_ident
    except ImportError:
        from thread import get_ident # Python 2
    def f(n):
        t = 0
        c = 0
        i = 0
        while i < n:
            if t == 5:
                c += 1
            t = get_ident()
            i += 1
        return t, c
    assert f(100000) == (get_ident(), 0)

def test_aliased_virtuals():
    # a bridge passed the same virtual object twice to a loop that expected
    # two different ones, which gave a wrong result
    class A(object):
        def __init__(self, x):
            self.x = x
    def f(n):
        a = A(1)
        b = A(2)
        res = 0
        while n > 0:
            a.x += 1
            res += b.x
            if n % 10 == 0:
                a = A(a.x)
                b = a
            else:
                a = A(a.x)
                b = A(b.x)
            n -= 1
        return res
    assert f(100000) == 4999700009

try:
    import _cffi_backend
except ImportError:
    _cffi_backend = None
else:
    # these need to be globals of a module, to be constants for the JIT.
    # otherwise the test below doesn't trigger the bug
    INT = _cffi_backend.new_primitive_type("int")
    INTP = _cffi_backend.new_pointer_type(INT)
    ARRAYP = _cffi_backend.new_pointer_type(
        _cffi_backend.new_array_type(INTP, 4))
    keepalive = [None]

@pytest.mark.skipif("_cffi_backend is None")
def test_raw_pointer_passed_to_loop_expecting_int():
    # used to segfault while compiling a bridge
    def f(n):
        base = _cffi_backend.newp(ARRAYP)
        q = _cffi_backend.cast(INTP, base)
        q[1] = 3
        q = q + 1
        res = 0
        while n > 0:
            res += q[0]
            if n % 37 == 5:
                new = _cffi_backend.newp(ARRAYP)
                keepalive[0] = new
                q = _cffi_backend.cast(INTP, new)
                q[0] = n % 7
            else:
                q = q + 0
            n -= 1
        return res
    assert f(100000) == 300008

def test_speculative_string_index_out_of_bounds():
    # the short preamble reads s[i] before the guard that checks i. If both are
    # constant that read was done by the JIT, with an index out of bounds.
    # The many comparisons with y are needed to trigger the problem.
    def f(n, s, i, y, x0, x1, x2, x3, x4, x5, x6, x7, x8, x9,
          x10, x11, x12, x13, x14, x15, x16, x17, x18, x19):
        res = 0
        while n > 0:
            if n % 37 != 4:
                if s[i] == "b": res += 1
            else:
                s = "xbcdefgh"
                i = 1
            if x0 >= y: res += 1
            if x1 >= y: res += 1
            if x2 >= y: res += 1
            if x3 >= y: res += 1
            if x4 >= y: res += 1
            if x5 >= y: res += 1
            if x6 >= y: res += 1
            if x7 >= y: res += 1
            if x8 >= y: res += 1
            if x9 >= y: res += 1
            if x10 >= y: res += 1
            if x11 >= y: res += 1
            if x12 >= y: res += 1
            if x13 >= y: res += 1
            if x14 >= y: res += 1
            if x15 >= y: res += 1
            if x16 >= y: res += 1
            if x17 >= y: res += 1
            if x18 >= y: res += 1
            if x19 >= y: res += 1
            if n % 37 == 5:
                s = "abc"
                i = 10 ** 12
            n -= 1
        return res
    assert f(100000, "a" + str(1) + "b", 2, 10, *range(20)) == 1097297

def test_promote_float_negative_zero():
    # guard_value on floats used to treat 0.0 and -0.0 as equal
    __pypy__ = pytest.importorskip("__pypy__")
    from math import copysign
    promote = __pypy__._promote
    def f(n, lst):
        negative = 0
        while n > 0:
            x = lst[n % len(lst)]
            promote(x)
            if copysign(1.0, x) < 0.0:
                negative += 1
            n -= 1
        return negative
    assert f(100000, [0.0] * 50 + [-0.0]) == 1960
