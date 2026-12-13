# encoding: utf-8
import random
import unicodedata

import py
import pytest
from rpython.tool import twothree

from rpython.rlib.unicodedata import (
    unicodedb_3_2_0, unicodedb_5_2_0,
    unicodedb_11_0_0, unicodedb_12_1_0, unicodedb_13_0_0,
    unicodedb_14_0_0, unicodedb_15_0_0)


BUNDLED_UNICODEDBS = {
    '5.2.0': unicodedb_5_2_0,
    '11.0.0': unicodedb_11_0_0,
    '12.1.0': unicodedb_12_1_0,
    '13.0.0': unicodedb_13_0_0,
    '14.0.0': unicodedb_14_0_0,
    '15.0.0': unicodedb_15_0_0,
}


def _get_host_unicodedb():
    version = unicodedata.unidata_version
    db = BUNDLED_UNICODEDBS.get(version)
    if db is None:
        pytest.skip("host unicodedata is %s, not a bundled version" % version)
    return db


class TestUnicodeData(object):
    def test_all_charnames_2bytes(self):
        db = _get_host_unicodedb()

        for i in range(65536):
            chr = twothree.unichr(i)
            try:
                name = unicodedata.name(chr)
            except ValueError:
                py.test.raises(KeyError, db.name, ord(chr))
            else:
                assert db.name(ord(chr)) == name
                assert db.lookup(name) == ord(chr)

    def test_isprintable(self):
        assert unicodedb_5_2_0.isprintable(ord(' '))
        assert unicodedb_5_2_0.isprintable(ord('a'))
        assert not unicodedb_5_2_0.isprintable(127)
        assert unicodedb_5_2_0.isprintable(0x00010346)  # GOTHIC LETTER FAIHU
        assert unicodedb_5_2_0.isprintable(0xfffd)  # REPLACEMENT CHARACTER
        assert unicodedb_5_2_0.isprintable(0xfffd)  # REPLACEMENT CHARACTER
        assert not unicodedb_5_2_0.isprintable(0xd800)  # SURROGATE
        assert not unicodedb_5_2_0.isprintable(0xE0020)  # TAG SPACE

    def test_identifier(self):
        assert unicodedb_5_2_0.isxidstart(ord('A'))
        assert not unicodedb_5_2_0.isxidstart(ord('_'))
        assert not unicodedb_5_2_0.isxidstart(ord('0'))
        assert not unicodedb_5_2_0.isxidstart(ord('('))
        assert unicodedb_5_2_0.isxidcontinue(ord('A'))
        assert unicodedb_5_2_0.isxidcontinue(ord('_'))
        assert unicodedb_5_2_0.isxidcontinue(ord('0'))
        assert not unicodedb_5_2_0.isxidcontinue(ord('('))
        oc = ord(u'日')
        assert unicodedb_5_2_0.isxidstart(oc)

    def test_compare_functions(self):
        db = _get_host_unicodedb()
        def getX(fun, code):
            try:
                return getattr(db, fun)(code)
            except KeyError:
                return -1

        for code in range(0x10000):
            char = twothree.unichr(code)
            assert unicodedata.digit(char, -1) == getX('digit', code)
            assert unicodedata.numeric(char, -1) == getX('numeric', code)
            assert unicodedata.decimal(char, -1) == getX('decimal', code)
            assert unicodedata.category(char) == db.category(code)
            assert unicodedata.bidirectional(char) == db.bidirectional(code)
            assert unicodedata.decomposition(char) == db.decomposition(code)
            assert unicodedata.mirrored(char) == db.mirrored(code)
            assert unicodedata.combining(char) == db.combining(code)
            # east_asian_width has a different default for unassigned
            # characters on cpython (unicode says it should be 'N', CPython
            # returns 'F')
            n1 = None
            try:
                n1 = unicodedata.name(char)
            except ValueError:
                pass
            else:
                assert unicodedata.east_asian_width(char) == db.east_asian_width(code)

    def test_compare_methods(self):
        db = _get_host_unicodedb()
        for code in range(0x10000):
            char = twothree.unichr(code)
            assert char.isalnum() == db.isalnum(code)
            assert char.isalpha() == db.isalpha(code)
            assert char.isdecimal() == db.isdecimal(code)
            assert char.isdigit() == db.isdigit(code)
            assert char.islower() == db.islower(code)
            assert char.isnumeric() == db.isnumeric(code)
            assert char.isspace() == db.isspace(code), hex(code)
            assert char.istitle() == (db.isupper(code) or db.istitle(code)), code
            assert char.isupper() == db.isupper(code)

            assert char.lower() == twothree.unichr(db.tolower(code))
            assert char.upper() == twothree.unichr(db.toupper(code))
            assert char.title() == twothree.unichr(db.totitle(code)), hex(code)

    def test_unicodedb_functions_and_methods(self):
        # Host-independent checks covering all function/method helpers on both
        # 5.2.0 and 15.0.0 databases so Python 3.14 always exercises them.
        samples = [
            (0x41, dict(
                digit=None, numeric=None, decimal=None,
                category='Lu', bidirectional='L', decomposition='',
                mirrored=False, combining=0, east_asian_width='Na',
                isalnum=True, isalpha=True, isdecimal=False, isdigit=False,
                islower=False, isnumeric=False, isspace=False, istitle=False,
                isupper=True, tolower=0x61, toupper=0x41, totitle=0x41,
            )),
            (0x61, dict(
                digit=None, numeric=None, decimal=None,
                category='Ll', bidirectional='L', decomposition='',
                mirrored=False, combining=0, east_asian_width='Na',
                isalnum=True, isalpha=True, isdecimal=False, isdigit=False,
                islower=True, isnumeric=False, isspace=False, istitle=False,
                isupper=False, tolower=0x61, toupper=0x41, totitle=0x41,
            )),
            (0x35, dict(
                digit=5, numeric=5.0, decimal=5,
                category='Nd', bidirectional='EN', decomposition='',
                mirrored=False, combining=0, east_asian_width='Na',
                isalnum=True, isalpha=False, isdecimal=True, isdigit=True,
                islower=False, isnumeric=True, isspace=False, istitle=False,
                isupper=False, tolower=0x35, toupper=0x35, totitle=0x35,
            )),
            (0x20, dict(
                digit=None, numeric=None, decimal=None,
                category='Zs', bidirectional='WS', decomposition='',
                mirrored=False, combining=0, east_asian_width='Na',
                isalnum=False, isalpha=False, isdecimal=False, isdigit=False,
                islower=False, isnumeric=False, isspace=True, istitle=False,
                isupper=False, tolower=0x20, toupper=0x20, totitle=0x20,
            )),
            (0x28, dict(
                digit=None, numeric=None, decimal=None,
                category='Ps', bidirectional='ON', decomposition='',
                mirrored=True, combining=0, east_asian_width='Na',
                isalnum=False, isalpha=False, isdecimal=False, isdigit=False,
                islower=False, isnumeric=False, isspace=False, istitle=False,
                isupper=False, tolower=0x28, toupper=0x28, totitle=0x28,
            )),
            (0x01C5, dict(
                digit=None, numeric=None, decimal=None,
                category='Lt', bidirectional='L',
                decomposition='<compat> 0044 017E',
                mirrored=False, combining=0, east_asian_width='N',
                isalnum=True, isalpha=True, isdecimal=False, isdigit=False,
                islower=False, isnumeric=False, isspace=False, istitle=True,
                isupper=False, tolower=0x01C6, toupper=0x01C4, totitle=0x01C5,
            )),
            (0x00BD, dict(
                digit=None, numeric=0.5, decimal=None,
                category='No', bidirectional='ON',
                decomposition='<fraction> 0031 2044 0032',
                mirrored=False, combining=0, east_asian_width='A',
                isalnum=True, isalpha=False, isdecimal=False, isdigit=False,
                islower=False, isnumeric=True, isspace=False, istitle=False,
                isupper=False, tolower=0x00BD, toupper=0x00BD, totitle=0x00BD,
            )),
            (0x00B2, dict(
                digit=2, numeric=2.0, decimal=None,
                category='No', bidirectional='EN',
                decomposition='<super> 0032',
                mirrored=False, combining=0, east_asian_width='A',
                isalnum=True, isalpha=False, isdecimal=False, isdigit=True,
                islower=False, isnumeric=True, isspace=False, istitle=False,
                isupper=False, tolower=0x00B2, toupper=0x00B2, totitle=0x00B2,
            )),
            (0x0301, dict(
                digit=None, numeric=None, decimal=None,
                category='Mn', bidirectional='NSM', decomposition='',
                mirrored=False, combining=230, east_asian_width='A',
                isalnum=False, isalpha=False, isdecimal=False, isdigit=False,
                islower=False, isnumeric=False, isspace=False, istitle=False,
                isupper=False, tolower=0x0301, toupper=0x0301, totitle=0x0301,
            )),
            (0x00E9, dict(
                digit=None, numeric=None, decimal=None,
                category='Ll', bidirectional='L', decomposition='0065 0301',
                mirrored=False, combining=0, east_asian_width='A',
                isalnum=True, isalpha=True, isdecimal=False, isdigit=False,
                islower=True, isnumeric=False, isspace=False, istitle=False,
                isupper=False, tolower=0x00E9, toupper=0x00C9, totitle=0x00C9,
            )),
            (0xFF21, dict(
                digit=None, numeric=None, decimal=None,
                category='Lu', bidirectional='L', decomposition='<wide> 0041',
                mirrored=False, combining=0, east_asian_width='F',
                isalnum=True, isalpha=True, isdecimal=False, isdigit=False,
                islower=False, isnumeric=False, isspace=False, istitle=False,
                isupper=True, tolower=0xFF41, toupper=0xFF21, totitle=0xFF21,
            )),
            (0x05D0, dict(
                digit=None, numeric=None, decimal=None,
                category='Lo', bidirectional='R', decomposition='',
                mirrored=False, combining=0, east_asian_width='N',
                isalnum=True, isalpha=True, isdecimal=False, isdigit=False,
                islower=False, isnumeric=False, isspace=False, istitle=False,
                isupper=False, tolower=0x05D0, toupper=0x05D0, totitle=0x05D0,
            )),
            (0x65E5, dict(
                digit=None, numeric=None, decimal=None,
                category='Lo', bidirectional='L', decomposition='',
                mirrored=False, combining=0, east_asian_width='W',
                isalnum=True, isalpha=True, isdecimal=False, isdigit=False,
                islower=False, isnumeric=False, isspace=False, istitle=False,
                isupper=False, tolower=0x65E5, toupper=0x65E5, totitle=0x65E5,
            )),
        ]
        for db in (unicodedb_5_2_0, unicodedb_15_0_0):
            for code, expected in samples:
                for fn in ('digit', 'numeric', 'decimal'):
                    if expected[fn] is None:
                        pytest.raises(KeyError, getattr(db, fn), code)
                    else:
                        assert getattr(db, fn)(code) == expected[fn]
                for fn in ('category', 'bidirectional', 'decomposition',
                           'mirrored', 'combining', 'east_asian_width',
                           'isalnum', 'isalpha', 'isdecimal', 'isdigit',
                           'islower', 'isnumeric', 'isspace', 'istitle',
                           'isupper', 'tolower', 'toupper', 'totitle'):
                    assert getattr(db, fn)(code) == expected[fn]
        assert unicodedb_5_2_0.toupper(0x025C) == 0x025C
        assert unicodedb_15_0_0.toupper(0x025C) == 0xA7AB
        assert unicodedb_5_2_0.category(0x1E4F9) == 'Cn'
        assert unicodedb_15_0_0.category(0x1E4F9) == 'Nd'
        assert unicodedb_15_0_0.isdecimal(0x1E4F9)
        assert unicodedb_15_0_0.isdigit(0x1E4F9)
        assert unicodedb_15_0_0.isnumeric(0x1E4F9)

    def test_hangul_difference_520(self):
        assert unicodedb_5_2_0.name(40874) == 'CJK UNIFIED IDEOGRAPH-9FAA'

    def test_differences(self):
        assert unicodedb_5_2_0.name(9187) == 'BENZENE RING WITH CIRCLE'
        assert unicodedb_5_2_0.lookup('BENZENE RING WITH CIRCLE') == 9187
        py.test.raises(KeyError, unicodedb_3_2_0.lookup, 'BENZENE RING WITH CIRCLE')
        py.test.raises(KeyError, unicodedb_3_2_0.name, 9187)

    def test_casefolding(self):
        assert unicodedb_5_2_0.casefold_lookup(42592) == [42592]
        # 1010 has been remove between 3.2.0 and 5.2.0
        assert unicodedb_3_2_0.casefold_lookup(1010) == [963]
        assert unicodedb_5_2_0.casefold_lookup(1010) == [1010]
        # 7838 has been added in 5.2.0
        assert unicodedb_3_2_0.casefold_lookup(7838) == [7838]
        assert unicodedb_5_2_0.casefold_lookup(7838) == [115, 115]
        # Only lookup who cannot be resolved by `lower` are stored in database
        assert unicodedb_3_2_0.casefold_lookup(ord('E')) == [ord('e')]

    def test_canon_decomposition(self):
        assert unicodedb_3_2_0.compat_decomposition(296) == [73, 771]
        assert unicodedb_3_2_0.canon_decomposition(296) == [73, 771]
        assert unicodedb_3_2_0.compat_decomposition(32) == []
        assert unicodedb_3_2_0.canon_decomposition(32) == []

    def test_composition(self):
        # e + circumflex
        assert unicodedb_3_2_0.composition(ord('e'), 770) == 0xea
        with pytest.raises(KeyError):
            unicodedb_3_2_0.composition(ord('e'), ord('e'))

    def test_alias(self):
        with pytest.raises(KeyError):
            unicodedb_5_2_0.lookup("LATIN SMALL LETTER GHA")
        unicodedb_5_2_0.lookup("LATIN SMALL LETTER OI")
        assert unicodedb_5_2_0.name(0x01a3) == "LATIN SMALL LETTER OI"
        assert unicodedb_5_2_0.lookup_with_alias("LATIN SMALL LETTER GHA") == 0x01a3

class TestUnicodeData1100(object):
    def test_some_additions(self):
        additions = {
            ord(u"\u20B9"): 'INDIAN RUPEE SIGN',
            # u'\U0001F37A'
            127866: 'BEER MUG',
            # u'\U0001F37B'
            127867: 'CLINKING BEER MUGS',
            # u"\U0001F0AD"
            127149: 'PLAYING CARD QUEEN OF SPADES',
            # u"\U0002B740"
            177984: "CJK UNIFIED IDEOGRAPH-2B740",
            }
        for un, name in additions.items():
            assert unicodedb_11_0_0.name(un) == name
            assert unicodedb_11_0_0.isprintable(un)

    def test_special_casing(self):
        assert unicodedb_11_0_0.tolower_full(ord('A')) == [ord('a')]
        # The German es-zed is special--the normal mapping is to SS.
        assert unicodedb_11_0_0.tolower_full(ord(u'\xdf')) == [0xdf]
        assert unicodedb_11_0_0.toupper_full(ord(u'\xdf')) == list(map(ord, 'SS'))
        assert unicodedb_11_0_0.totitle_full(ord(u'\xdf')) == list(map(ord, 'Ss'))

    def test_islower(self):
        assert unicodedb_11_0_0.islower(0x2177)

    def test_changed_in_version_8(self):
        assert unicodedb_5_2_0.toupper_full(0x025C) == [0x025C]
        assert unicodedb_11_0_0.toupper_full(0x025C) == [0xA7AB]

    def test_casefold(self):
        # when there is no special casefolding rule,
        # tolower_full() is returned instead
        assert unicodedb_11_0_0.casefold_lookup(0x1000) == unicodedb_11_0_0.tolower_full(0x1000)
        assert unicodedb_11_0_0.casefold_lookup(0x0061) == unicodedb_11_0_0.tolower_full(0x0061)
        assert unicodedb_11_0_0.casefold_lookup(0x0041) == unicodedb_11_0_0.tolower_full(0x0041)
        # a case where casefold() != lower()
        assert unicodedb_11_0_0.casefold_lookup(0x00DF) == [ord('s'), ord('s')]
        # returns the argument itself, and not None, in rare cases
        # where tolower_full() would return something different
        assert unicodedb_11_0_0.casefold_lookup(0x13A0) == [0x13A0]

        assert unicodedb_11_0_0.casefold_lookup(223) == [115, 115]
        assert unicodedb_11_0_0.casefold_lookup(976) == [946]

    def test_changed_in_version_11(self):
        unicodedb_11_0_0.name(0x1f970) == 'SMILING FACE WITH SMILING EYES AND THREE HEARTS'

@pytest.mark.parametrize('db', [
    unicodedb_5_2_0, unicodedb_11_0_0])
def test_turkish_i(db):
    assert db.tolower_full(0x0130) == [0x69, 0x307]

def test_era_reiwa():
    assert unicodedb_12_1_0.name(0x32ff) == 'SQUARE ERA NAME REIWA'

def test_unicode13():
    assert unicodedb_13_0_0.name(0x1fa97) == 'ACCORDION'
    assert unicodedb_13_0_0.name(0xd04) == 'MALAYALAM LETTER VEDIC ANUSVARA'

def test_unicode13_composition():
    # some random checks to see that stuff didn't completely break
    s = """
65 777 7842
65 772 256
69 803 7864
69 785 518
73 775 304
73 774 300
73 816 7724
75 807 310
76 769 313
79 795 416
79 772 332
79 770 212
79 779 336
85 770 219
85 771 360
89 776 376
97 778 229
97 803 7841
105 816 7725
105 776 239
110 769 324
111 808 491
117 769 250
119 776 7813
212 777 7892
416 769 7898
491 772 493
913 788 7945
953 776 970
1069 776 1260
1140 783 1142
1610 1620 1574
6929 6965 6930
7945 837 8073
8805 824 8817
8827 824 8833
69938 69927 69935"""
    l = []
    for line in s.strip().splitlines():
        a, b, x = line.split()
        l.append((int(a), int(b), int(x)))

    for a, b, x in l:
        assert unicodedb_13_0_0.composition(a, b) == x


def test_named_sequence():
    with pytest.raises(KeyError):
        unicodedb_13_0_0.lookup("KEYCAP DIGIT FIVE", with_named_sequence=False)
    assert unicodedb_13_0_0.lookup("KEYCAP DIGIT FIVE", with_named_sequence=True)
    code = unicodedb_13_0_0.lookup("KEYCAP DIGIT FIVE", with_named_sequence=True)
    assert unicodedb_13_0_0.lookup_named_sequence(code) == '5\xef\xb8\x8f\xe2\x83\xa3'
    assert unicodedb_13_0_0.lookup_named_sequence_length(code) == 3

def test_cjk_13_missing_range_bug():
    assert unicodedb_13_0_0.name(0x30000) == 'CJK UNIFIED IDEOGRAPH-30000'
    assert unicodedb_13_0_0.name(0x3134a) == 'CJK UNIFIED IDEOGRAPH-3134A'
    assert unicodedb_13_0_0.name(0x3104f) == 'CJK UNIFIED IDEOGRAPH-3104F'

def test_unicode14():
    assert unicodedb_14_0_0.name(0x1e290) == 'TOTO LETTER PA'
    assert unicodedb_14_0_0.name(0x1FAC3) == 'PREGNANT MAN'

def test_unicode15():
    assert unicodedb_15_0_0.name(0x11f04) == 'KAWI LETTER A'
    assert unicodedb_15_0_0.isxidstart(0x11f04)
    assert unicodedb_15_0_0.isxidcontinue(0x11f04)

    assert unicodedb_15_0_0.name(0x1e4f9) == 'NAG MUNDARI DIGIT NINE'
    assert unicodedb_15_0_0.decimal(0x1e4f9) == 9
    assert unicodedb_15_0_0.digit(0x1e4f9) == 9
    assert unicodedb_15_0_0.numeric(0x1e4f9) == 9.0

    assert unicodedb_15_0_0.combining(0x10efd) == 220
    assert unicodedb_15_0_0.compat_decomposition(0x1e06d) == [0x04b1]

def test_unicode15_cjk_extension_h():
    with pytest.raises(KeyError):
        unicodedb_15_0_0.name(0x3134b)
    assert unicodedb_15_0_0.name(0x31350) == \
        'CJK UNIFIED IDEOGRAPH-31350'
    assert unicodedb_15_0_0.name(0x323af) == \
        'CJK UNIFIED IDEOGRAPH-323AF'
    with pytest.raises(KeyError):
        unicodedb_15_0_0.name(0x323b0)

def test_cjk_14_new_chars():
    assert unicodedb_14_0_0.name(0x9ffd) == 'CJK UNIFIED IDEOGRAPH-9FFD'
    assert unicodedb_14_0_0.name(0x2b735) == 'CJK UNIFIED IDEOGRAPH-2B735'
