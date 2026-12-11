"""pytest plugin to translate the RPython functions of test modules as they
are written, without pytest's assertion rewriting.

Enable it with "pytest_plugins = 'rpython.tool.pytest.assertrewrite'" in
the top-level conftest.py.
"""
import pytest

from rpython.flowspace import hostdecoder


def pytest_configure(config):
    hostdecoder.code_filter = unrewritten_code


_unrewritten_modules = {}

def unrewritten_code(code):
    """Return the code object equivalent to 'code' that the module would
    contain without pytest's assertion rewriting."""
    if '@pytest_ar' not in code.co_names:
        return code
    filename = code.co_filename
    try:
        index = _unrewritten_modules[filename]
    except KeyError:
        with open(filename, 'rb') as f:
            source = f.read()
        index = {}
        todo = [compile(source, filename, 'exec', dont_inherit=True)]
        while todo:
            c = todo.pop()
            key = (c.co_name, c.co_firstlineno)
            index[key] = c if key not in index else None
            todo.extend(x for x in c.co_consts if isinstance(x, type(c)))
        _unrewritten_modules[filename] = index
    result = index.get((code.co_name, code.co_firstlineno))
    if (result is None or result.co_freevars != code.co_freevars or
            result.co_argcount != code.co_argcount):
        pytest.fail(
            "cannot find the code of %s (%s:%d) without pytest's assert "
            "rewriting" % (code.co_name, filename, code.co_firstlineno))
    return result
