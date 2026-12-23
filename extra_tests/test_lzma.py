import pytest

import os

lzma = pytest.importorskip('lzma')


def test_compressor():
    compressor = lzma.LZMACompressor(
        check=lzma.CHECK_CRC64,
        filters=[
            {"id": lzma.FILTER_X86},
            {"id": lzma.FILTER_LZMA2, "preset": lzma.PRESET_DEFAULT},
        ],
    )

    compressor.compress(b"hello world")


def _partially_fed_decompressor():
    blob = lzma.compress(bytes(range(256)) * 400)
    d = lzma.LZMADecompressor()
    for offset in range(0, 200, 7):
        d.decompress(blob[offset:offset + 7], max_length=1)
    return d


def test_decompressor_input_buffer_free_branch():
    from _lzma import ffi
    d = _partially_fed_decompressor()
    assert d._input_buffer != ffi.NULL
    d.lzs.avail_in = d._input_buffer_size + 1
    d.post_decompress_avail_data()
    assert d._input_buffer != ffi.NULL
    assert d._input_buffer_size == d.lzs.avail_in
    d.clear_input_buffer()
    assert d._input_buffer == ffi.NULL
    d.clear_input_buffer()


def test_decompressor_clear_input_buffer_threads():
    import threading
    from _lzma import ffi
    for _ in range(50):
        d = _partially_fed_decompressor()
        assert d._input_buffer != ffi.NULL
        threads = [threading.Thread(target=d.clear_input_buffer)
                   for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        assert d._input_buffer == ffi.NULL


class I:
    def __init__(self, v):
        self.v = v

    def __index__(self):
        return self.v


class Both:
    # __index__ must be used, never __int__
    def __index__(self):
        return lzma.FORMAT_XZ

    def __int__(self):
        raise AssertionError("__int__ must not be used")


class IntOnly:
    def __int__(self):
        return lzma.FORMAT_XZ


RAW = [{"id": lzma.FILTER_LZMA2, "preset": 1}]


def test_format_index():
    # integer-like objects are accepted, like in CPython (issue 5714)
    expected = lzma.compress(b"x")
    assert lzma.compress(b"x", I(lzma.FORMAT_XZ)) == expected
    assert lzma.compress(b"x", Both()) == expected
    # format is parsed before it is compared with the other arguments
    comp = lzma.LZMACompressor(I(lzma.FORMAT_XZ), lzma.CHECK_CRC32)
    assert lzma.decompress(comp.compress(b"x") + comp.flush()) == b"x"
    xz = lzma.compress(b"abcdef")
    assert lzma.LZMADecompressor(I(lzma.FORMAT_AUTO)).decompress(xz) == b"abcdef"
    raw = lzma.compress(b"hello", lzma.FORMAT_RAW, filters=RAW)
    dec = lzma.LZMADecompressor(I(lzma.FORMAT_RAW), filters=RAW)
    assert dec.decompress(raw) == b"hello"
    with pytest.raises(ValueError):
        lzma.LZMADecompressor(I(lzma.FORMAT_RAW), memlimit=1000, filters=RAW)


def test_max_length_index():
    xz = lzma.compress(b"abcdef")
    assert lzma.LZMADecompressor().decompress(xz, I(3)) == b"abc"


def test_format_index_rejects():
    for bad in (1.0, IntOnly()):
        with pytest.raises(TypeError):
            lzma.compress(b"x", bad)
        with pytest.raises(TypeError):
            lzma.LZMADecompressor(bad)
    with pytest.raises(TypeError):
        lzma.LZMADecompressor().decompress(lzma.compress(b"x"), 1.0)


def test_decompressor_releases_stream_at_eof(monkeypatch):
    # the native decoder state is freed as soon as the stream ends,
    # without waiting for the GC (issue 5330)
    import _lzma
    blob = lzma.compress(b"foobar" * 1291)
    released = []
    orig = _lzma._release_lzma_stream

    def release(st):
        released.append(st)
        orig(st)

    monkeypatch.setattr(_lzma, '_release_lzma_stream', release)
    d = lzma.LZMADecompressor()
    d.decompress(blob[:-4])
    assert not d.eof
    assert released == []
    d.decompress(blob[-4:] + b"extra")
    assert d.eof
    assert len(released) == 1
    assert d.unused_data == b"extra"
    assert d.check == lzma.CHECK_CRC64
    with pytest.raises(EOFError):
        d.decompress(b"")
    assert len(released) == 1
