import pytest
from ctypes import *

@pytest.mark.pypy_only
def test_nested():
    class ANON_S(Structure):
        _fields_ = [("a", c_int)]

    class ANON_U(Union):
        _fields_ = [("_", ANON_S),
                    ("b", c_int)]
        _anonymous_ = ["_"]

    class Y(Structure):
        _fields_ = [("x", c_int),
                    ("_", ANON_U),
                    ("y", c_int)]
        _anonymous_ = ["_"]

    assert Y.x.offset == 0
    assert Y.a.offset == sizeof(c_int)
    assert Y.b.offset == sizeof(c_int)
    assert Y._.offset == sizeof(c_int)
    assert Y.y.offset == sizeof(c_int) * 2

    assert Y._names_ == ['x', 'a', 'b', 'y']

def test_anonymous_fields_on_instance():
    # this is about the *instance-level* access of anonymous fields,
    # which you'd guess is the most common, but used not to work
    # (issue #2230)

    class B(Structure):
        _fields_ = [("x", c_int), ("y", c_int), ("z", c_int)]
    class A(Structure):
        _anonymous_ = ["b"]
        _fields_ = [("b", B)]

    a = A()
    a.x = 5
    assert a.x == 5
    assert a.b.x == 5
    a.b.x += 1
    assert a.x == 6

    class C(Structure):
        _anonymous_ = ["a"]
        _fields_ = [("v", c_int), ("a", A)]

    c = C()
    c.v = 3
    c.y = -8
    assert c.v == 3
    assert c.y == c.a.y == c.a.b.y == -8
    assert not hasattr(c, 'b')


def test_anonymous_field_positional_init():
    # issues #2957: positional initializers map to _fields_, not to the
    # fields flattened out of the anonymous structure
    class A(Structure):
        _fields_ = [("c", c_uint32), ("d", c_uint32)]
    class B(Structure):
        _anonymous_ = ("a",)
        _fields_ = [("first", c_uint8), ("a", A)]

    b = B(2, A(3, 4))
    assert (b.first, b.c, b.d) == (2, 3, 4)
    assert (b.a.c, b.a.d) == (3, 4)
    with pytest.raises(TypeError):
        B(2, A(3, 4), 5)


def test_anonymous_declared_in_base_class():
    # issue #2958
    class A(Structure):
        _fields_ = [("c", c_uint32), ("d", c_uint32)]
    class Base(Structure):
        _anonymous_ = ("a",)
    class B(Base):
        _fields_ = [("first", c_uint8), ("a", A)]

    b = B(2, A(3, 4))
    assert (b.first, b.c, b.d) == (2, 3, 4)


def test_anonymous_in_base_class_names_missing_field():
    class Base(Structure):
        _anonymous_ = ("nothere",)
    with pytest.raises(AttributeError):
        class B(Base):
            _fields_ = [("a", c_int)]


def test_anonymous_union_positional_init():
    class U(Union):
        _fields_ = [("a", c_int), ("b", c_float)]
    class S(Structure):
        _anonymous_ = ("u",)
        _fields_ = [("u", U), ("z", c_int)]

    s = S(U(3), 4)
    assert (s.a, s.z) == (3, 4)
