# those tests only work after transation with the new _structseq changes, since
# _structseq is frozen in
import pytest

import sys
from _structseq import structseqtype, structseqfield

class foo(metaclass=structseqtype):
    f1 = structseqfield(0, "a")
    f2 = structseqfield(1, "b")
    f3 = structseqfield(2, "c")

    f5 = structseqfield(4, "nonconsecutive")
    f6 = structseqfield(5, "nonconsecutive2", default=lambda self: -15)

def test_structseqtype():
    t = foo((1, 2, 3))
    assert isinstance(t, tuple)
    assert t.f1 == 1
    assert t.f2 == 2
    assert t.f3 == 3
    assert t.f5 is None

    t = foo((1, 2, 3, 4))
    assert t.f1 == 1
    assert t.f2 == 2
    assert t.f3 == 3
    assert t.f5 == 4
    assert t.f6 == -15
    assert tuple(t) == (1, 2, 3) # only positional

    t = foo((1, 2, 3), dict(f5=4))
    assert t.f1 == 1
    assert t.f2 == 2
    assert t.f3 == 3
    assert t.f5 == 4
    assert t.f6 == -15
    assert tuple(t) == (1, 2, 3) # only positional

    t = foo((1, 2, 3, 4, 5))
    assert t.f1 == 1
    assert t.f2 == 2
    assert t.f3 == 3
    assert t.f5 == 4
    assert t.f6 == 5
    assert tuple(t) == (1, 2, 3)

    t = foo((1, 2, 3), dict(f5=4, f6=12))
    assert t.f1 == 1
    assert t.f2 == 2
    assert t.f3 == 3
    assert t.f5 == 4
    assert t.f6 == 12
    assert tuple(t) == (1, 2, 3)

    t = foo((1, 2, 3, 4), dict(f6=12))
    assert t.f1 == 1
    assert t.f2 == 2
    assert t.f3 == 3
    assert t.f5 == 4
    assert t.f6 == 12
    assert tuple(t) == (1, 2, 3)

    with pytest.raises(TypeError):
        foo((1, ))
    with pytest.raises(TypeError):
        foo((1, ) * 6)
    with pytest.raises(TypeError):
        foo((1, 2, 3, 4), dict(f5=5))


def test_dict_extra_keys_ignored():
    t = foo((1, 2, 3), dict(a=2))
    assert not hasattr(t, 'a') # follow CPython

def test_dict_mapdict():
    import __pypy__
    t = foo((1, 2, 3, 4), dict(f6=12))
    assert __pypy__.strategy(t.__dict__) == 'MapDictStrategy'

def test_dict_structseqfield_immutable():
    import __pypy__
    assert __pypy__.strategy(foo.f5).count("immutable") == 5

def test_default_only_nonpositional():
    with pytest.raises(AssertionError):
        class foo(metaclass=structseqtype):
            f1 = structseqfield(0, "a", default=lambda self: 0)


def test_trace_get():
    l = []
    def trace(frame, event, *args):
        l.append((frame, event, ) + args)
        return trace

    t = foo((1, 2, 3))
    sys.settrace(trace)
    assert t.f1 == 1
    sys.settrace(None)
    assert l == []


def get_mydata():
    class mydata(metaclass=structseqtype):
        st_mode  = structseqfield(0, "protection bits")
        st_ino   = structseqfield(1)
        st_dev   = structseqfield(2)
        st_nlink = structseqfield(3)
        st_uid   = structseqfield(4)
        st_gid   = structseqfield(5)
        st_size  = structseqfield(6)
        _st_atime_as_int = structseqfield(7)
        _st_mtime_as_int = structseqfield(8)
        _st_ctime_as_int = structseqfield(9)
        # skip to higher numbers for fields not part of the sequence.
        # the numbers are only used to ordering
        st_rdev  = structseqfield(50, "device type (if inode device)")
        st_atime = structseqfield(57,
                                  default=lambda self: self._st_atime_as_int)
        st_mtime = structseqfield(58,
                                  default=lambda self: self._st_mtime_as_int)
        st_ctime = structseqfield(59,
                                  default=lambda self: self._st_ctime_as_int)
    return mydata


def get_small():
    class small(metaclass=structseqtype):
        one  = structseqfield(0, "one")
    return small


def test_class():
    mydata = get_mydata()
    assert mydata.st_mode.__doc__ == "protection bits"
    assert mydata.n_fields == 14
    assert mydata.n_sequence_fields == 10
    assert mydata.n_unnamed_fields == 3


def test_mydata():
    mydata = get_mydata()
    x = mydata(range(100, 111))
    assert x.n_sequence_fields == type(x).n_sequence_fields == 10
    assert x.n_fields == type(x).n_fields == 14
    assert x.st_mode  == 100
    assert x.st_size  == 106
    assert x.st_ctime == 109    # copied by the default=lambda...
    assert x.st_rdev  == 110
    assert len(x)     == 10
    assert list(x)    == list(range(100, 110))
    assert x + (5,)   == tuple(range(100, 110)) + (5,)
    assert x[4:12:2]  == (104, 106, 108)
    assert 104 in x
    assert 110 not in x


def test_default_None():
    mydata = get_mydata()
    x = mydata(range(100, 110))
    assert x.st_rdev is None


def test_constructor():
    mydata = get_mydata()
    x = mydata(range(100, 111), {'st_mtime': 12.25})
    assert x[8] == 108
    assert x.st_mtime == 12.25


def test_compare_like_tuple():
    mydata = get_mydata()
    x = mydata(range(100, 111))
    y = mydata(list(range(100, 110)) + [555])
    assert x == tuple(range(100, 110))
    assert x == y    # blame CPython
    assert hash(x) == hash(y) == hash(tuple(range(100, 110)))


def test_pickle():
    import pickle
    import sys
    import types
    sys.modules['mod'] = mod = types.ModuleType('mod')
    try:
        mod.mydata = mydata = get_mydata()
        mydata.__module__ = 'mod'
        mydata.__qualname__ = 'mydata'
        x = mydata(range(100, 111))
        s = pickle.dumps(x)
        y = pickle.loads(s)
        assert x == y
        assert x.st_rdev == y.st_rdev == 110
    finally:
        del sys.modules['mod']


def test_readonly():
    mydata = get_mydata()
    x = mydata(range(100, 113))
    pytest.raises((TypeError, AttributeError), setattr, x, "st_mode", 1)
    pytest.raises((TypeError, AttributeError), setattr, x, "st_mtime", 1)
    pytest.raises((TypeError, AttributeError), setattr, x, "st_rdev", 1)


def test_no_extra_assignments():
    mydata = get_mydata()
    x = mydata(range(100, 113))
    pytest.raises((TypeError, AttributeError), setattr, x, "some_random_attribute", 1)


def test_dict_argument():
    mydata = get_mydata()
    with pytest.raises(TypeError) as data:
        mydata(range(100, 113), dict=None)
    assert "mydata() takes a dict as second arg, if any"


def test_small():
    small = get_small()
    # strange, but for CPython compatibility, a structseq with one field
    # accepts a non-sequence single value and
    # if given a tuple, puts the whole tuple into the field
    x = small(0)
    assert x[0] == 0
    x = small((0, 0, 0))
    assert x[0] == (0, 0, 0)


def test_match_margs():
    small = get_small()
    assert small.__match_args__ == ('one', )
