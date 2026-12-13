import pytest

from rpython.tool import twothree
from rpython.tool.pairtype import extendabletype, pair, pairtype


def test_int_types():
    assert isinstance(2 ** 100, twothree.int_types)
    assert isinstance(twothree.long_type(5), twothree.int_types)
    assert twothree.long_type(5) == 5
    assert not isinstance(5.0, twothree.int_types)


def test_unicode_type():
    if twothree.PY2:
        assert twothree.unicode_type is type(u'')
    else:
        assert not isinstance('x', twothree.unicode_type)
        assert not isinstance(b'x', twothree.unicode_type)
        with pytest.raises(TypeError):
            twothree.unicode_type('x')


def test_unichr():
    if twothree.PY3:
        assert twothree.unichr is not chr
    assert twothree.unichr(0x1234) == u'\u1234'
    assert ord(twothree.unichr(0x12346)) == 0x12346


def test_str2bytes_bytes2str():
    s = ''.join([chr(i) for i in range(256)])
    b = twothree.str2bytes(s)
    assert isinstance(b, bytes)
    assert len(b) == 256
    assert twothree.bytes2str(b) == s
    assert isinstance(twothree.bytes2str(b), str)


def test_cmp():
    assert twothree.cmp(1, 2) == -1
    assert twothree.cmp(2, 2) == 0
    assert twothree.cmp((3, 'a'), (2, 'b')) == 1


def test_reload(tmpdir, monkeypatch):
    import sys
    modfile = tmpdir.join('twothree_reload_target.py')
    modfile.write('X = 1\n')
    monkeypatch.syspath_prepend(str(tmpdir))
    import twothree_reload_target
    try:
        assert twothree_reload_target.X == 1
        twothree_reload_target.X = 2
        assert twothree.reload(twothree_reload_target) is twothree_reload_target
        assert twothree_reload_target.X == 1
    finally:
        sys.modules.pop('twothree_reload_target', None)


def test_getargspec():
    def f(a, b=1, *args, **kw):
        pass
    assert twothree.getargspec(f) == (['a', 'b'], 'args', 'kw', (1,))


def test_bytesio():
    f = twothree.BytesIO()
    f.write(twothree.str2bytes('abc\xff'))
    assert f.getvalue() == twothree.str2bytes('abc\xff')


def test_with_metaclass():
    class Meta(type):
        pass

    class Base(object):
        def f(self):
            return 42

    class C(twothree.with_metaclass(Meta, Base)):
        x = 5

    assert type(C) is Meta
    assert C.__mro__ == (C, Base, object)
    assert C.x == 5
    assert C().f() == 42


def test_with_metaclass_extendabletype():
    class A(twothree.with_metaclass(extendabletype, object)):
        pass

    assert type(A) is extendabletype
    assert A.__mro__ == (A, object)

    class __extend__(A):
        def g(self):
            return 'extended'

    assert A().g() == 'extended'
    assert A.__name__ == 'A'

    class __extend__(pairtype(A, A)):
        def h(args):
            return 'pair'

    assert pair(A(), A()).h() == 'pair'


def test_get_im_class():
    class C(object):
        def m(self):
            pass

        @staticmethod
        def sm():
            pass

    def plain():
        pass

    assert twothree.get_im_class(C.m) is C
    assert twothree.get_im_class(C().m) is C
    assert twothree.get_im_class(C.sm) is None
    assert twothree.get_im_class(plain) is None
    assert twothree.get_im_class(len) is None
    # PyPy 2 exposes str.join as an unbound method with im_class == str; CPython 2/3 return None
    assert twothree.get_im_class(str.join) is getattr(str.join, 'im_class', None)

    def make_m():
        def m(self):
            pass
        return m

    class D(object):
        m = make_m()

    assert twothree.get_im_class(D.m) is D

    ns = {}
    exec("def exec_m(self):\n    pass\n", ns)
    E = type('E', (object,), ns)
    assert twothree.get_im_class(E.exec_m) is E

    ns2 = {}
    exec("class F(object):\n    def m(self):\n        pass\n", ns2)
    F = ns2['F']
    assert twothree.get_im_class(F.m) is F
