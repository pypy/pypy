"""runs without RPython, also with CPython 2 or 3:

    python -m pytest rpython/rlib/rvmprof/test/test_profile_reader.py
"""

from __future__ import print_function

import os
import struct
import subprocess
import sys
import tempfile

import pytest


READER_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           'profile_reader.py')
if sys.version_info[0] >= 3:
    import importlib.util
    spec = importlib.util.spec_from_file_location('standalone_profile_reader',
                                                  READER_PATH)
    reader = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(reader)
else:
    import imp
    reader = imp.load_source('standalone_profile_reader', READER_PATH)


class Fixture(object):

    def __init__(self, word_size, version=8, mode=0):
        self.word_size = word_size
        self.version = version
        self.mode = mode
        self.header = b''.join(self.word(n) for n in (0, 3, 0, 1000, 0))
        self.header += b'\x05' + struct.pack('!h', version)
        if version >= 4:
            self.header += struct.pack('B', mode)
        self.header += b'\x06python'

    def word(self, value):
        return struct.pack('<l' if self.word_size == 4 else '<q', value)

    def string(self, value):
        return self.word(len(value)) + value

    def start(self, span_id, timestamp, name=b'section', thread=7):
        return (b'\x09\x00' + struct.pack('<q', timestamp) +
                self.word(span_id) + self.word(thread) + self.string(name))

    def stop(self, span_id, timestamp, thread=7):
        # No string length follows a stop, even when it ends the file.
        return (b'\x09\x01' + struct.pack('<q', timestamp) +
                self.word(span_id) + self.word(thread))

    def sample(self, timestamp, thread=1, trace=(20, 10), memory=123):
        data = (b'\x01' + self.word(1) + self.word(len(trace)) +
                b''.join(self.word(addr) for addr in trace))
        if self.version >= 1:
            data += self.word(thread)
        if self.mode & reader.PROFILE_MEMORY or self.version == 3:
            data += self.word(memory)
        if self.version >= 7:
            data += struct.pack('<q', timestamp)
        return data

    def names(self):
        return b''.join(b'\x02' + self.word(addr) + self.string(name)
                        for addr, name in
                        [(10, b'py:<module>:1:fixture'),
                         (20, b'py:work:2:fixture'),
                         (30, b'py:other:3:fixture')])

    def parse(self, records=b''):
        return reader._Parser(self.header + records,
                              reader.DEFAULT_MAX_SAMPLE_GAP).parse()


class TestProfileReader(object):

    def assert_bad(self, fixture, records, message):
        with pytest.raises(ValueError) as caught:
            fixture.parse(records)
        assert message in str(caught.value)

    def test_version_constants(self):
        assert reader.VERSION_SPAN == 8
        assert reader.MARKER_SPAN == b'\x09'

    def test_v7_and_v8_identical_sample_layout(self):
        for size in (4, 8):
            for version in (7, 8):
                f = Fixture(size, version, reader.PROFILE_MEMORY |
                            reader.PROFILE_REAL_TIME)
                timestamp = 2 ** 40
                prof = f.parse(f.names() + f.sample(timestamp) +
                               f.sample(timestamp + 2000000, thread=1))
                assert prof.version == version
                assert prof.interp_name == 'python'
                assert prof.profiles == [([10, 20], 1.0, 1, 123),
                                         ([10, 20], 2.0, 1, 123)]
                assert prof.sample_times == [timestamp, timestamp + 2000000]
                assert prof.spans == {}
                assert prof.n_samples == 2
                assert prof.expected_samples == 3.0
                assert prof.get_lost_fraction() == 1.0 - 2.0 / 3
                tree = prof.get_tree()
                assert tree.name == 'py:<module>:1:fixture'
                assert tree.count == 3.0
                assert tree.children[20].name == 'py:work:2:fixture'
                assert tree.children[20].count == 3.0

    def test_v9_rejected(self):
        for size in (4, 8):
            self.assert_bad(Fixture(size, 9), b'', 'newer than this reader')

    def test_v7_rejects_spans(self):
        for size in (4, 8):
            f = Fixture(size, 7)
            self.assert_bad(f, f.start(1, 10), 'require profile version 8')
            self.assert_bad(f, f.stop(1, 20), 'require profile version 8')

    def test_span_serialization_utf8_and_native_long(self):
        for size in (4, 8):
            f = Fixture(size)
            span_id = 2 ** 30 if size == 4 else 2 ** 40
            label = u'caf\u00e9 \u65e5\u672c'
            start, stop = 2 ** 42, 2 ** 42 + 123
            start_record = f.start(span_id, start, label.encode('utf-8'))
            stop_record = f.stop(span_id, stop)
            assert len(start_record) == (2 + 8 + 3 * size +
                                         len(label.encode('utf-8')))
            assert len(stop_record) == 2 + 8 + 2 * size
            prof = f.parse(start_record + stop_record)
            span = prof.spans[span_id]
            assert ((span.id, span.thread_id, span.name, span.start,
                     span.stop) == (span_id, 7, label, start, stop))
            assert prof.samples_for_span(span_id) == []
            with pytest.raises(ValueError):
                prof.get_tree(span_id)

    def test_empty_label_and_zero_duration(self):
        for size in (4, 8):
            f = Fixture(size)
            prof = f.parse(f.start(1, 0, b'') + f.sample(0) + f.stop(1, 0))
            assert prof.spans[1].name == ''
            assert prof.samples_for_span(1) == []

    def test_nested_overlapping_and_repeated_labels(self):
        for size in (4, 8):
            f = Fixture(size)
            records = (f.start(1, 10, b'same') + f.start(2, 20, b'same') +
                       f.start(3, 25, b'overlap') + f.stop(2, 30) +
                       f.stop(1, 40) + f.stop(3, 50))
            times = [9, 10, 20, 25, 30, 39, 40, 49, 50]
            records += b''.join(f.sample(t, thread=i % 2 + 1)
                                for i, t in enumerate(times))
            prof = f.parse(records)
            for span_id, expected in [(1, [10, 20, 25, 30, 39]),
                                      (2, [20, 25]),
                                      (3, [25, 30, 39, 40, 49])]:
                selected = prof.samples_for_span(span_id)
                assert selected == [p for p, t in
                                    zip(prof.profiles, times) if t in expected]
                assert set(p[2] for p in selected) == set([1, 2])
            assert len(prof.spans) == 3
            assert prof.spans[1] is not prof.spans[2]

    def test_stop_before_start_and_samples_out_of_order(self):
        for size in (4, 8):
            f = Fixture(size)
            prof = f.parse(f.names() + f.stop(7, 30) +
                           f.sample(30, 3) + f.sample(20, 2) +
                           f.start(7, 10) + f.sample(9, 1) + f.sample(10, 4))
            assert prof.sample_times == [30, 20, 9, 10]
            assert prof.samples_for_span(7) == [prof.profiles[1],
                                                prof.profiles[3]]
            assert prof.get_tree(7).count == 2
            assert prof.get_tree().count == 4

    def test_span_tree_functions_and_preserved_weights(self):
        for size in (4, 8):
            f = Fixture(size)
            prof = f.parse(f.names() + f.sample(0, trace=(30, 10)) +
                           f.start(1, 1000000) + f.sample(2000000) +
                           f.stop(1, 2000001))
            assert prof.samples_for_span(1) == [([10, 20], 2.0, 1, 0)]
            assert prof.get_tree(1).count == 2.0
            assert set(prof.get_tree(1).children) == set([20])
            assert set(prof.get_tree().children) == set([20, 30])

    def test_incomplete_spans_and_unknown_id(self):
        for size in (4, 8):
            f = Fixture(size)
            prof = f.parse(f.start(1, 0) + f.stop(2, 100) + f.sample(50))
            assert (prof.spans[1].start, prof.spans[1].stop) == (0, None)
            assert (prof.spans[2].name, prof.spans[2].start,
                    prof.spans[2].stop) == (None, None, 100)
            for span_id in (1, 2):
                with pytest.raises(ValueError) as caught:
                    prof.samples_for_span(span_id)
                assert 'incomplete' in str(caught.value)
                with pytest.raises(ValueError):
                    prof.get_tree(span_id)
            with pytest.raises(KeyError):
                prof.samples_for_span(3)

    def test_duplicate_events_in_either_order(self):
        for size in (4, 8):
            f = Fixture(size)
            for prefix in (b'', f.stop(1, 20)):
                self.assert_bad(f, prefix + f.start(1, 0) + f.start(1, 1),
                                'duplicate start')
            for prefix in (b'', f.start(1, 0)):
                self.assert_bad(f, prefix + f.stop(1, 20) + f.stop(1, 21),
                                'duplicate stop')

    def test_invalid_subtype_and_ids(self):
        for size in (4, 8):
            f = Fixture(size)
            for subtype in (2, 255):
                self.assert_bad(f, b'\x09' + struct.pack('B', subtype),
                                'invalid span event subtype')
            for span_id in (0, -1):
                self.assert_bad(f, f.start(span_id, 10), 'must be positive')
                self.assert_bad(f, f.stop(span_id, 10), 'must be positive')

    def test_inconsistent_timestamps_in_either_order(self):
        for size in (4, 8):
            f = Fixture(size)
            start, stop = f.start(1, 20), f.stop(1, 19)
            self.assert_bad(f, start + stop, 'stops before it starts')
            self.assert_bad(f, stop + start, 'stops before it starts')

    def test_signed_timestamps(self):
        for size in (4, 8):
            f = Fixture(size)
            prof = f.parse(f.stop(1, -1) + f.start(1, -3) +
                           f.sample(-3) + f.sample(-2) + f.sample(-1))
            assert prof.samples_for_span(1) == prof.profiles[:2]

    def test_negative_name_length_and_invalid_utf8(self):
        for size in (4, 8):
            f = Fixture(size)
            prefix = b'\x09\x00' + struct.pack('<q', 0) + f.word(1) + f.word(7)
            self.assert_bad(f, prefix + f.word(-1), 'negative length')
            prof = f.parse(f.start(1, 0, b'a\xff'))
            assert prof.spans[1].name == u'a\ufffd'

    def test_truncated_span_and_sample_records(self):
        for size in (4, 8):
            f = Fixture(size)
            for record in (f.start(1, 1, b'abc'), f.stop(1, 2), f.sample(1)):
                for cut in range(1, len(record)):
                    self.assert_bad(f, record[:cut], 'truncated')

    def test_truncated_headers_and_trailers(self):
        for size in (4, 8):
            f = Fixture(size)
            for cut in range(5 * size):
                with pytest.raises(ValueError):
                    reader._Parser(f.header[:cut], 1.0).parse()
            for cut in range(5 * size + 1, len(f.header)):
                with pytest.raises(ValueError):
                    reader._Parser(f.header[:cut], 1.0).parse()
            trailer = b'\x03' + b'\x00' * 24
            for cut in range(1, len(trailer)):
                self.assert_bad(f, trailer[:cut], 'truncated')
            assert f.parse(trailer).n_samples == 0

    def test_other_malformed_records(self):
        for size in (4, 8):
            f = Fixture(size)
            self.assert_bad(f, b'\xff', 'unknown marker')
            self.assert_bad(f, f.header[5 * size:], 'multiple headers')
            self.assert_bad(f, b'\x01' + f.word(0), 'sample count')
            for depth in (-1, 2 ** 16 + 1):
                self.assert_bad(f, b'\x01' + f.word(1) + f.word(depth),
                                'stack trace depth')
            self.assert_bad(f, b'\x02' + f.word(10) + f.word(-1),
                            'negative length')

    def test_older_profiles_have_none_sample_times(self):
        for size in (4, 8):
            f = Fixture(size, 6)
            prof = f.parse(f.sample(123))
            assert prof.sample_times == [None]
            assert prof.profiles == [([10, 20], 1, 1, 0)]

    def test_rpython_modes_lines_metadata_and_tree_filter(self):
        for size in (4, 8):
            f = Fixture(size, mode=reader.PROFILE_RPYTHON)
            prof = f.parse(f.names() + f.sample(0, trace=(3, 20, 1, 10)))
            assert isinstance(prof.profiles[0][0][1], reader.JittedCode)
            assert prof.get_tree().children[20].name == 'py:work:2:fixture'
            f = Fixture(size, mode=reader.PROFILE_LINES)
            prof = f.parse(f.names() + f.sample(0, trace=(42, 20, 7, 10)))
            tree = prof.get_tree()
            assert tree.lines == {7: 1}
            assert tree.children[20].lines == {42: 1}
            f = Fixture(size)
            prof = f.parse(b'\x07' + f.string(b'key') + f.string(b'value') +
                           b'\x06' + b'\x00' * 24)
            assert prof.meta == {'key': 'value'}
            # Exercise the one-child descent, which used Python 2 dict indexing.
            prof = f.parse(f.sample(0))
            assert prof.get_tree().addr == 10

    def test_cli_and_read_profile(self):
        f = Fixture(8)
        data = (f.header + f.names() + f.stop(1, 20) +
                f.start(1, 10, u'caf\u00e9'.encode('utf-8')) +
                f.sample(10) + f.sample(20) +
                f.start(2, 30, b'unfinished') + f.stop(3, 40) +
                f.start(4, 50, b'empty') + f.stop(4, 60))
        fd, filename = tempfile.mkstemp(suffix='.vmprof')
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(data)
            assert reader.read_profile(filename).n_samples == 2
            env = os.environ.copy()
            env['PYTHONIOENCODING'] = 'utf-8'
            output = subprocess.check_output([sys.executable, READER_PATH,
                                              filename], env=env).decode('utf-8')
            assert u'Span 1 caf\u00e9: duration=10 ns' in output
            assert 'samples=1' in output
            assert 'py:work:2:fixture' in output
            assert 'weighted samples' in output
            assert 'not exact section durations' in output
            assert 'Span 2 unfinished: incomplete' in output
            assert 'Span 3 <missing start>: incomplete' in output
            assert 'Span 4 empty: duration=10 ns' in output
            assert 'no stack samples' in output
        finally:
            os.unlink(filename)
