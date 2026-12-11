#encoding: utf-8
import pytest
import sys
from hypothesis import given, strategies, settings, example

from rpython.rlib import rutf8, runicode
from rpython.rlib.unicodedata import unicodedb_12_1_0
from rpython.tool import twothree
from rpython.tool.twothree import PY3, bytes2str, str2bytes


def _encode_utf8(u):
    if PY3:
        return bytes2str(u.encode('utf-8', 'surrogatepass'))
    return u.encode('utf-8')


def _decode_utf8(s):
    if PY3:
        return str2bytes(s).decode('utf-8', 'surrogatepass')
    return s.decode('utf-8')


@given(strategies.characters(), strategies.booleans())
def test_unichr_as_utf8(c, allow_surrogates):
    i = ord(c)
    if not allow_surrogates and 0xD800 <= i <= 0xDFFF:
        with pytest.raises(rutf8.OutOfRange):
            rutf8.unichr_as_utf8(i, allow_surrogates)
    else:
        u = rutf8.unichr_as_utf8(i, allow_surrogates)
        assert u == _encode_utf8(c)

@given(strategies.binary())
def test_check_ascii(s):
    raised = False
    try:
        s.decode('ascii')
    except UnicodeDecodeError as e:
        raised = True
    try:
        rutf8.check_ascii(bytes2str(s))
    except rutf8.CheckError:
        assert raised
    else:
        assert not raised

@given(strategies.binary(), strategies.booleans())
@example(b'\xf1\x80\x80\x80', False)
def test_check_utf8(s, allow_surrogates):
    _test_check_utf8(bytes2str(s), allow_surrogates)

@given(strategies.text(), strategies.booleans())
def test_check_utf8_valid(u, allow_surrogates):
    _test_check_utf8(_encode_utf8(u), allow_surrogates)

@given(strategies.binary(), strategies.text(), strategies.binary())
def test_check_utf8_slice(a, b, c):
    a = bytes2str(a)
    c = bytes2str(c)
    start = len(a)
    b_utf8 = _encode_utf8(b)
    end = start + len(b_utf8)
    assert rutf8.check_utf8(a + b_utf8 + c, False, start, end) == len(b)

def _has_surrogates(s):
    for u in _decode_utf8(s):
        if 0xD800 <= ord(u) <= 0xDFFF:
            return True
    return False

def _test_check_utf8(s, allow_surrogates):
    if PY3:
        try:
            u = str2bytes(s).decode('utf-8', 'surrogatepass' if allow_surrogates else 'strict')
            valid = True
        except UnicodeDecodeError as e:
            valid = False
    else:
        try:
            u, _ = runicode.str_decode_utf_8(s, len(s), None, final=True,
                                             allow_surrogates=allow_surrogates)
            valid = True
        except UnicodeDecodeError as e:
            valid = False
    length = rutf8._check_utf8(s, allow_surrogates, 0, len(s))
    if length < 0:
        assert not valid
        assert ~(length) == e.start
    else:
        assert valid
        if sys.maxunicode == 0x10FFFF or not _has_surrogates(s):
            assert length == len(u)

@given(strategies.characters())
def test_next_pos(uni):
    skips = []
    for elem in uni:
        skips.append(len(_encode_utf8(elem)))
    pos = 0
    i = 0
    utf8 = _encode_utf8(uni)
    while pos < len(utf8):
        new_pos = rutf8.next_codepoint_pos(utf8, pos)
        assert new_pos - pos == skips[i]
        i += 1
        pos = new_pos

def test_check_newline_utf8():
    for i in range(sys.maxunicode):
        if runicode.unicodedb.islinebreak(i):
            assert rutf8.islinebreak(_encode_utf8(twothree.unichr(i)), 0)
        else:
            assert not rutf8.islinebreak(_encode_utf8(twothree.unichr(i)), 0)

def test_isspace_utf8():
    for i in range(sys.maxunicode):
        if runicode.unicodedb.isspace(i):
            assert rutf8.isspace(_encode_utf8(twothree.unichr(i)), 0)
        else:
            assert not rutf8.isspace(_encode_utf8(twothree.unichr(i)), 0)

@given(strategies.characters(), strategies.text())
def test_utf8_in_chars(ch, txt):
    response = rutf8.utf8_in_chars(_encode_utf8(ch), 0, _encode_utf8(txt))
    r = (ch in txt)
    assert r == response

@given(strategies.text(), strategies.integers(min_value=0),
                          strategies.integers(min_value=0))
def test_codepoints_in_utf8(u, start, len1):
    end = start + len1
    if end > len(u):
        extra = end - len(u)
    else:
        extra = 0
    count = rutf8.codepoints_in_utf8(_encode_utf8(u),
                                     len(_encode_utf8(u[:start])),
                                     len(_encode_utf8(u[:end])) + extra)
    assert count == len(u[start:end])

@given(strategies.text())
def test_utf8_index_storage(u):
    u_utf8 = _encode_utf8(u)
    index = rutf8.create_utf8_index_storage(u_utf8, len(u))
    for i, item in enumerate(u):
        assert (rutf8.codepoint_at_index(u_utf8, index, i) ==
                ord(item))

@given(strategies.text(min_size=63))
@example(u'x' * 64 * 5)
@example(u'x' * (64 * 5 - 1))
def test_codepoint_position_at_index(u):
    u_utf8 = _encode_utf8(u)
    index = rutf8.create_utf8_index_storage(u_utf8, len(u))
    for i in range(len(u) + 1):
        assert (rutf8.codepoint_position_at_index(u_utf8, index, i) ==
                len(_encode_utf8(u[:i])))

@given(strategies.text(min_size=63))
@example(u'x' * 64 * 5)
@example(u'x' * (64 * 5 - 1))
@example(u'ä' + u'x«' * 1000 + u'–' + u'y' * 100)
def test_codepoint_index_at_byte_position(u):
    b = _encode_utf8(u)
    storage = rutf8.create_utf8_index_storage(b, len(u))
    for i in range(len(u) + 1):
        bytepos = len(_encode_utf8(u[:i]))
        assert rutf8.codepoint_index_at_byte_position(
                       b, storage, bytepos, len(u)) == i

@given(strategies.text(min_size=63))
def test_codepoint_position_at_index_inverse(u):
    b = _encode_utf8(u)
    storage = rutf8.create_utf8_index_storage(b, len(u))
    for i in range(len(u) + 1):
        bytepos = rutf8.codepoint_position_at_index(b, storage, i)
        assert rutf8.codepoint_index_at_byte_position(
                       b, storage, bytepos, len(u)) == i


repr_func = rutf8.make_utf8_escape_function(prefix='u', pass_printable=False,
                                            quotes=True)

@given(strategies.text())
def test_repr(u):
    expected = 'u' + ascii(u) if PY3 else repr(u)
    assert expected == repr_func(_encode_utf8(u))

@given(strategies.lists(strategies.characters()))
@example([u'\ud800', u'\udc00'])
def test_surrogate_in_utf8(unichars):
    uni = ''.join([_encode_utf8(u) for u in unichars])
    result = rutf8.surrogate_in_utf8(uni) >= 0
    expected = any(uch for uch in unichars if u'\ud800' <= uch <= u'\udfff')
    assert result == expected


def test_utf8_string_builder():
    s = rutf8.Utf8StringBuilder()
    s.append("foo")
    s.append_char("x")
    assert s.getlength() == 4
    assert s.build() == "foox"
    s.append(_encode_utf8(u"\u1234"))
    assert s.getlength() == 5
    assert _decode_utf8(s.build()) == u"foox\u1234"
    s.append("foo")
    s.append_char("x")
    assert s.getlength() == 9
    assert _decode_utf8(s.build()) == u"foox\u1234foox"

    s = rutf8.Utf8StringBuilder()
    s.append_code(0x1234)
    assert _decode_utf8(s.build()) == u"\u1234"
    assert s.getlength() == 1
    s.append_code(0xD800)
    assert s.getlength() == 2

    s = rutf8.Utf8StringBuilder()
    s.append_utf8("abc", 3)
    assert s.getlength() == 3
    assert _decode_utf8(s.build()) == u"abc"

    s.append_utf8(_encode_utf8(u"\u1234"), 1)
    assert _decode_utf8(s.build()) == u"abc\u1234"
    assert s.getlength() == 4

    s.append_code(0xD800)
    assert s.getlength() == 5

    s.append_utf8_slice(_encode_utf8(u"äöüß"), 2, 6, 2)
    assert s.getlength() == 7
    assert _decode_utf8(s.build()) == u"abc\u1234\ud800öü"

def test_utf8_string_builder_bad_code():
    s = rutf8.Utf8StringBuilder()
    with pytest.raises(rutf8.OutOfRange):
        s.append_code(0x110000)
    assert s.build() == ''
    assert s.getlength() == 0

@given(strategies.text())
def test_utf8_iterator(arg):
    u = rutf8.Utf8StringIterator(_encode_utf8(arg))
    l = []
    for c in u:
        l.append(twothree.unichr(c))
    assert list(arg) == l

@given(strategies.text())
def test_utf8_iterator_pos(arg):
    utf8s = _encode_utf8(arg)
    u = rutf8.Utf8StringPosIterator(utf8s)
    l = []
    i = 0
    for c, pos in u:
        l.append(twothree.unichr(c))
        assert c == rutf8.codepoint_at_pos(utf8s, pos)
        assert pos == i
        i = rutf8.next_codepoint_pos(utf8s, i)
    assert list(arg) == l


@given(strategies.text(), strategies.integers(0xd800, 0xdfff))
def test_has_surrogates(arg, surrogate):
    b = _encode_utf8(arg + twothree.unichr(surrogate) + arg)
    assert not rutf8.has_surrogates(_encode_utf8(arg))
    assert rutf8.has_surrogates(_encode_utf8(twothree.unichr(surrogate)))
    assert rutf8.has_surrogates(b)

def test_has_surrogate_xed_no_surrogate():
    u = twothree.unichr(55217) + twothree.unichr(54990)
    b = _encode_utf8(u)
    assert b.startswith("\xed")
    assert not rutf8.has_surrogates(b)

printable_repr_func = rutf8.make_utf8_escape_function(pass_printable=True,
                                                      quotes=True,
                                                      unicodedb=unicodedb_12_1_0)

def test_printable_repr_func():
    s = _encode_utf8(u'\U0001f42a')
    assert printable_repr_func(s) == "'" + s + "'"

