import pytest

from dotviewer.msgstruct import *


@pytest.mark.parametrize('args', [
    ('A',),
    ('B', 123, "hello", -128, -129),
    ('C', "x" * 12345 + "y"),
    ('D',  2147483647,  2147483648,  2147483649,  2147483647000),
    ('E', -2147483647, -2147483648, -2147483649, -2147483647000),
    ('F',) + tuple(range(9999)),
])
def test_message(args):
    encoded = message(*args)
    assert decodemessage(encoded[:-1]) == (None, encoded[:-1])
    assert decodemessage(encoded) == (args, '')
    assert decodemessage(encoded + 'FooBar') == (args, 'FooBar')
