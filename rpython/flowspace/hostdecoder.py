"""
The decoder for the bytecode of the host Python.
"""
from rpython.flowspace.decode_py27 import Py2Decoder as HostDecoder

# Optional function mapping a host code object to the one to decode
# instead, see rpython/tool/pytest/assertrewrite.py
code_filter = None


def decode_code(code):
    """Decode a host code object into a FlowCode."""
    if code_filter is not None:
        code = code_filter(code)
    return HostDecoder(code).decode()
