"""
The decoder for the bytecode of the host Python.
"""
import sys

if sys.version_info[0] == 2:
    from rpython.flowspace.decode_py27 import Py2Decoder as HostDecoder
elif sys.version_info[:2] == (3, 14):
    from rpython.flowspace.decode_py314 import Py314Decoder as HostDecoder
else:
    raise ImportError("unsupported Python version for flowspace decoder: %s.%s"
                      % sys.version_info[:2])


def decode_code(code):
    """Decode a host code object into a FlowCode."""
    return HostDecoder(code).decode()
