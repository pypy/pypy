import pytest
syslog = pytest.importorskip('syslog')

# XXX very minimal test

def test_syslog():
    assert hasattr(syslog, 'LOG_ALERT')


class I:
    def __init__(self, v):
        self.v = v

    def __index__(self):
        return self.v


class Both:
    # __index__ and __int__ disagree: __index__ must win
    def __index__(self):
        return 3

    def __int__(self):
        return 5


def test_log_mask_upto_index():
    # integer-like objects are accepted, like in CPython (issue 5714)
    assert syslog.LOG_MASK(I(3)) == syslog.LOG_MASK(3) == 8
    assert syslog.LOG_UPTO(I(4)) == syslog.LOG_UPTO(4) == 31
    assert syslog.LOG_MASK(Both()) == 8
    assert syslog.LOG_UPTO(Both()) == 15
    with pytest.raises(TypeError):
        syslog.LOG_MASK(3.0)
    with pytest.raises(TypeError):
        syslog.LOG_UPTO(3.0)
