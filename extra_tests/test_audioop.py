import pytest
import audioop


@pytest.mark.parametrize('call', [
    lambda d: audioop.tostereo(d, 2, 1, 1),
    lambda d: audioop.add(d, d, 2),
    lambda d: audioop.ratecv(d, 2, 1, 8000, 8000, None),
    lambda d: audioop.lin2adpcm(d, 2, None),
    lambda d: audioop.adpcm2lin(d, 2, None),
])
def test_bytearray_resize_after_call(call):
    # issue 5589: the ffi.from_buffer() export must be released when the
    # call returns, otherwise resizing the bytearray raises BufferError
    data = bytearray(b'\x01\x02\x03\x04\x05\x06\x07\x08')
    call(data)
    del data[4:]
    assert data == b'\x01\x02\x03\x04'


class I:
    def __init__(self, v):
        self.v = v

    def __index__(self):
        return self.v


class Both:
    # __index__ must be used, never __int__
    def __init__(self, v):
        self.v = v

    def __index__(self):
        return self.v

    def __int__(self):
        raise AssertionError("__int__ must not be used")


class IntOnly:
    def __init__(self, v):
        self.v = v

    def __int__(self):
        return self.v


DATA = bytes(range(24))

# (function, valid arguments, positions of the integer arguments)
INT_ARGS = [
    ('getsample', (DATA, 2, 0), (1, 2)),
    ('max', (DATA, 2), (1,)),
    ('minmax', (DATA, 2), (1,)),
    ('avg', (DATA, 2), (1,)),
    ('rms', (DATA, 2), (1,)),
    ('avgpp', (DATA, 2), (1,)),
    ('maxpp', (DATA, 2), (1,)),
    ('cross', (DATA, 2), (1,)),
    ('mul', (DATA, 2, 1.0), (1,)),
    ('tomono', (DATA, 2, 0.5, 0.5), (1,)),
    ('tostereo', (DATA, 2, 1.0, 1.0), (1,)),
    ('add', (DATA, DATA, 2), (2,)),
    ('bias', (DATA, 2, 1), (1, 2)),
    ('reverse', (DATA, 2), (1,)),
    ('byteswap', (DATA, 2), (1,)),
    ('lin2lin', (DATA, 2, 4), (1, 2)),
    ('ratecv', (DATA, 2, 1, 8000, 8000, None, 1, 0), (1, 2, 3, 4, 6, 7)),
    ('lin2ulaw', (DATA, 2), (1,)),
    ('ulaw2lin', (DATA, 2), (1,)),
    ('lin2alaw', (DATA, 2), (1,)),
    ('alaw2lin', (DATA, 2), (1,)),
    ('lin2adpcm', (DATA, 2, None), (1,)),
    ('adpcm2lin', (DATA, 2, None), (1,)),
    ('findmax', (DATA, 2), (1,)),
]


@pytest.mark.parametrize('name, args, positions', INT_ARGS)
def test_integer_arguments_index(name, args, positions):
    # integer-like objects are accepted, like in CPython (issue 5714)
    func = getattr(audioop, name)
    expected = func(*args)
    for pos in positions:
        for wrap in (I, Both):
            wrapped = list(args)
            wrapped[pos] = wrap(args[pos])
            assert func(*wrapped) == expected


@pytest.mark.parametrize('name, args, positions', INT_ARGS)
def test_integer_arguments_rejected(name, args, positions):
    func = getattr(audioop, name)
    for pos in positions:
        for bad in (float(args[pos]), IntOnly(args[pos])):
            wrapped = list(args)
            wrapped[pos] = bad
            with pytest.raises(TypeError):
                func(*wrapped)
