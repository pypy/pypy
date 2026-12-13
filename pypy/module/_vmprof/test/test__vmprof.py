import pytest
import sys
from rpython.rlib import rvmprof
from rpython.tool.udir import udir

class AppTestVMProf(object):
    spaceconfig = {'usemodules': ['_vmprof', 'struct', 'thread']}

    def setup_class(cls):
        cls.w_tmpfilename = cls.space.wrap(str(udir.join('test__vmprof.1')))
        cls.w_tmpfilename2 = cls.space.wrap(str(udir.join('test__vmprof.2')))
        cls.w_plain = cls.space.wrap(not cls.runappdirect and
            '__pypy__' not in sys.builtin_module_names)

    def test_import_vmprof(self):
        tmpfile = open(self.tmpfilename, 'wb')
        tmpfileno = tmpfile.fileno()
        tmpfile2 = open(self.tmpfilename2, 'wb')
        tmpfileno2 = tmpfile2.fileno()

        import struct, sys, gc

        WORD = struct.calcsize('l')

        def count(s):
            i = 0
            count = 0
            i += 5 * WORD # header
            assert s[i    ] == '\x05'    # MARKER_HEADER
            assert s[i + 1] == '\x00'    # 0
            assert s[i + 2] == '\x08'    # VERSION_SPAN
            assert s[i + 3] == '\x08'    # PROFILE_RPYTHON
            assert s[i + 4] == chr(4)    # len('pypy')
            assert s[i + 5: i + 9] == 'pypy'
            i += 9
            while i < len(s):
                if s[i] == '\x03':
                    break
                elif s[i] == '\x01':
                    i += 1
                    _, size = struct.unpack("ll", s[i:i + 2 * WORD])
                    i += 2 * WORD + size * struct.calcsize("P")
                    i += WORD    # thread id
                    i += 8       # sample timestamp
                elif s[i] == '\x02':
                    i += 1
                    _, size = struct.unpack("ll", s[i:i + 2 * WORD])
                    count += 1
                    i += 2 * WORD + size
                elif s[i] == '\x06':
                    print(s[i:i+24])
                    i += 1+8+8+8
                elif s[i] == '\x07':
                    i += 1
                    # skip string
                    size, = struct.unpack("l", s[i:i + WORD])
                    i += WORD+size
                    # skip string
                    size, = struct.unpack("l", s[i:i + WORD])
                    i += WORD+size
                elif s[i] == '\x09':
                    subtype = ord(s[i + 1])
                    i += 2 + 8 + 2 * WORD
                    if subtype == 0:
                        size, = struct.unpack("l", s[i:i + WORD])
                        i += WORD + size
                    else:
                        assert subtype == 1
                else:
                    raise AssertionError(ord(s[i]))
            return count

        import _vmprof
        gc.collect()  # try to make the weakref list deterministic
        gc.collect()  # by freeing all dead code objects
        _vmprof.enable(tmpfileno, 0.01, 0, 0, 0, 0)
        _vmprof.disable()
        s = open(self.tmpfilename, 'rb').read()
        no_of_codes = count(s)
        assert no_of_codes > 10
        d = {}

        exec """def foo():
            pass
        """ in d

        gc.collect()
        gc.collect()
        _vmprof.enable(tmpfileno2, 0.01, 0, 0, 0, 0)

        exec """def foo2():
            pass
        """ in d

        _vmprof.disable()
        s = open(self.tmpfilename2, 'rb').read()
        no_of_codes2 = count(s)
        assert "py:foo:" in s
        assert "py:foo2:" in s
        assert no_of_codes2 >= no_of_codes + 2 # some extra codes from tests

    def test_enable_ovf(self):
        import _vmprof
        raises(_vmprof.VMProfError, _vmprof.enable, 2, 0, 0, 0, 0, 0)
        raises(_vmprof.VMProfError, _vmprof.enable, 2, -2.5, 0, 0, 0, 0)
        raises(_vmprof.VMProfError, _vmprof.enable, 2, 1e300, 0, 0, 0, 0)
        raises(_vmprof.VMProfError, _vmprof.enable, 2, 1e300 * 1e300, 0, 0, 0, 0)
        NaN = (1e300*1e300) / (1e300*1e300)
        raises(_vmprof.VMProfError, _vmprof.enable, 2, NaN, 0, 0, 0, 0)

    def test_spans(self):
        import _vmprof
        with open(self.tmpfilename, 'wb') as tmpfile:
            _vmprof.enable(tmpfile.fileno(), 0.01, 0, 0, 0, 0)
            try:
                outer = _vmprof.start_span('same')
                inner = _vmprof.start_span('same')
                assert (outer, inner) == (1, 2)
                assert _vmprof.stop_span(inner) is None
                _vmprof.stop_span(outer)
            finally:
                _vmprof.disable()

    def test_span_errors(self):
        import _vmprof
        assert _vmprof.start_span('disabled') == 0
        _vmprof.stop_span(1)
        with open(self.tmpfilename, 'wb') as tmpfile:
            _vmprof.enable(tmpfile.fileno(), 0.01, 0, 0, 0, 0)
            try:
                raises(TypeError, _vmprof.start_span, 42)
            finally:
                _vmprof.disable()

    def test_span_records(self):
        import _vmprof
        import struct
        import thread

        with open(self.tmpfilename, 'wb') as tmpfile:
            _vmprof.enable(tmpfile.fileno(), 0.01, 0, 0, 0, 0)
            try:
                outer = _vmprof.start_span(u'caf\xe9')
                inner = _vmprof.start_span(u'caf\xe9')
                _vmprof.stop_span(inner)
                _vmprof.stop_span(outer)
                # longer than fits into one buffer, gets cut
                long_span = _vmprof.start_span(u'z' * 10000)
                _vmprof.stop_span(long_span)
            finally:
                _vmprof.disable()
        with open(self.tmpfilename, 'rb') as tmpfile:
            data = tmpfile.read()

        # Parse record boundaries, so an unwanted name on a stop cannot hide.
        WORD = struct.calcsize('l')
        def word(pos):
            return struct.unpack('l', data[pos:pos + WORD])[0]

        i = 5 * WORD
        assert data[i:i + 3] == '\x05\x00\x08'
        assert data[i + 3] == '\x08'  # PROFILE_RPYTHON, no memory/native
        i += 5 + ord(data[i + 4])
        events = []
        while i < len(data):
            marker = data[i]
            i += 1
            if marker == '\x09':
                subtype = ord(data[i])
                timestamp, = struct.unpack('q', data[i + 1:i + 9])
                span_id = word(i + 9)
                thread_id = word(i + 9 + WORD)
                i += 9 + 2 * WORD
                assert subtype in (0, 1)
                assert span_id > 0
                assert timestamp >= 0
                assert thread_id == thread.get_ident()
                name = None
                if subtype == 0:
                    size = word(i)
                    i += WORD
                    name = data[i:i + size]
                    i += size
                events.append((subtype, timestamp, span_id, name))
            elif marker == '\x01':
                size = word(i + WORD)
                i += 2 * WORD + size * struct.calcsize('P') + WORD + 8
            elif marker == '\x02':
                size = word(i + WORD)
                i += 2 * WORD + size
            elif marker == '\x06':
                i += 24
            elif marker == '\x07':
                for unused in range(2):
                    size = word(i)
                    i += WORD + size
            elif marker == '\x03':
                i += 24  # final time and zone
                break
            else:
                raise AssertionError(ord(marker))
        assert i == len(data)
        name = u'caf\xe9'.encode('utf-8')
        assert [(kind, span_id, label) for kind, ts, span_id, label in events] == [
            (0, outer, name), (0, inner, name),
            (1, inner, None), (1, outer, None),
            (0, long_span, 'z' * (8192 - 8 - 2 - 8 - 3 * struct.calcsize('l'))),
            (1, long_span, None)]
        assert outer != inner
        assert events[0][1] <= events[1][1] <= events[2][1] <= events[3][1]

    def test_is_enabled(self):
        import _vmprof
        tmpfile = open(self.tmpfilename, 'wb')
        assert _vmprof.is_enabled() is False
        _vmprof.enable(tmpfile.fileno(), 0.01, 0, 0, 0, 0)
        assert _vmprof.is_enabled() is True
        _vmprof.disable()
        assert _vmprof.is_enabled() is False

    @pytest.mark.xfail(sys.platform.startswith('freebsd'), reason = "not implemented")
    def test_get_profile_path(self):
        import _vmprof
        with open(self.tmpfilename, "wb") as tmpfile:
            assert _vmprof.get_profile_path() is None
            _vmprof.enable(tmpfile.fileno(), 0.01, 0, 0, 0, 0)
            path = _vmprof.get_profile_path()
            _vmprof.disable()

        if path != tmpfile.name:
            with open(path, "rb") as fd1:
                with open(self.tmpfilename, "rb") as fd2:
                    assert fd1.read() == fd2.read()

        assert _vmprof.get_profile_path() is None

    def test_stop_sampling(self):
        if not self.plain:
            skip("unreliable test except on CPython without -A")
        import os
        import _vmprof
        tmpfile = open(self.tmpfilename, 'wb')
        native = 1
        def f():
            import sys
            import math
            j = sys.maxsize
            for i in range(500):
                j = math.sqrt(j)
        _vmprof.enable(tmpfile.fileno(), 0.01, 0, native, 0, 0)
        # get_vmprof_stack() always returns 0 here!
        # see vmprof_common.c and assume RPYTHON_LL2CTYPES is defined!
        f()
        fileno = _vmprof.stop_sampling()
        pos = os.lseek(fileno, 0, os.SEEK_CUR)
        f()
        pos2 = os.lseek(fileno, 0, os.SEEK_CUR)
        assert pos == pos2
        _vmprof.start_sampling()
        f()
        fileno = _vmprof.stop_sampling()
        pos3 = os.lseek(fileno, 0, os.SEEK_CUR)
        assert pos3 > pos
        _vmprof.disable()
