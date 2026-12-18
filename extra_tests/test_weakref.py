import gc
import weakref
import pytest


class Object(object):
    def __init__(self, arg):
        self.arg = arg

    def __repr__(self):
        return "<Object %r>" % self.arg

    def __eq__(self, other):
        if isinstance(other, Object):
            return self.arg == other.arg
        return NotImplemented

    def __ne__(self, other):
        if isinstance(other, Object):
            return self.arg != other.arg
        return NotImplemented

    def __hash__(self):
        return hash(self.arg)


def gc_collect():
    gc.collect()
    gc.collect()
    gc.collect()


def test_weak_keyed_replace_equal_key():
    # PyPy issue #2146: replacing an equal key must replace the old
    # weakref key so GC of an older equal key cannot delete the entry.
    d = weakref.WeakKeyDictionary()
    for i in range(100):
        k = Object(0)
        d[k] = i
    gc_collect()
    assert len(d) == 1
    assert k in d
    assert d[k] == 99

    d = weakref.WeakKeyDictionary()
    for i in range(100):
        k = Object(0)
        d.update({k: i})
    gc_collect()
    assert len(d) == 1
    assert k in d
    assert d[k] == 99


def test_weak_keyed_replace_equal_key_callback(capsys):
    d = weakref.WeakKeyDictionary()
    k1 = Object(0)
    k2 = Object(0)
    d[k1] = 1
    d[k2] = 2
    capsys.readouterr()
    del k1
    gc_collect()
    assert capsys.readouterr()[1] == ''
    assert len(d) == 1
    assert k2 in d
    assert d[k2] == 2

    # Keep the replaced weakref alive so its callback is guaranteed to
    # fire when the old key is collected.
    d = weakref.WeakKeyDictionary()
    k1 = Object(0)
    k2 = Object(0)
    d[k1] = 1
    old_refs = d.keyrefs()
    d[k2] = 2
    capsys.readouterr()
    del k1
    gc_collect()
    assert capsys.readouterr()[1] == ''
    assert old_refs[0]() is None
    assert len(d) == 1
    assert k2 in d
    assert d[k2] == 2

    # Same replacement via update(), while setdefault() keeps live key.
    k3 = Object(0)
    old_refs = d.keyrefs()
    d.update({k3: 3})
    capsys.readouterr()
    del k2
    gc_collect()
    assert capsys.readouterr()[1] == ''
    assert old_refs[0]() is None
    assert d.setdefault(Object(0), 999) == 3
    gc_collect()
    assert len(d) == 1
    assert k3 in d
    assert d[k3] == 3

    # Same-key replacement & final cleanup.
    d = weakref.WeakKeyDictionary()
    k = Object(0)
    d[k] = 1
    d[k] = 2
    gc_collect()
    assert d[k] == 2
    del k
    gc_collect()
    assert len(d) == 0


def test_weak_keyed_bad_keys_setitem_and_update():
    class Unhashable(object):
        __hash__ = None

    d = weakref.WeakKeyDictionary()
    for bad in (13, [1], set(), Unhashable()):
        with pytest.raises(TypeError):
            d[bad] = 1
        with pytest.raises(TypeError):
            d.update([(bad, 1)])
    assert len(d) == 0
