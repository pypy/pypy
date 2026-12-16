import pytest
import sys
if sys.platform == 'win32':
    #This module does not exist in windows
    pytest.skip('no curses on windows', allow_module_level=True)

try:
    import _curses_cffi
except ImportError:
    pytest.skip("needs the cffi _curses from lib_pypy/_curses_build.py",
                allow_module_level=True)

import _curses


lib = _curses.lib


def test_color_content(monkeypatch):
    def color_content(color, r, g, b):
        r[0], g[0], b[0] = 42, 43, 44
        return lib.OK
    monkeypatch.setattr(_curses, '_ensure_initialised_color', lambda: None)
    monkeypatch.setattr(_curses, '_COLOR_CONTENT_FUNC', color_content)
    monkeypatch.setattr(_curses, 'color_converter', lambda color: color)

    assert _curses.color_content(0) == (42, 43, 44)


def test_setupterm(monkeypatch):
    class make_setupterm:
        OK = lib.OK
        ERR = lib.ERR
        def __init__(self, err_no):
            self.err_no = err_no
        def setupterm(self, term, fd, err):
            err[0] = self.err_no
            return lib.ERR

    monkeypatch.setattr(_curses, '_initialised_setupterm', False)
    monkeypatch.setattr(_curses, 'lib', make_setupterm(0))

    with pytest.raises(Exception) as exc_info:
        _curses.setupterm()

    assert "could not find terminal" in exc_info.value.args[0]

    monkeypatch.setattr(_curses, 'lib', make_setupterm(-1))

    with pytest.raises(Exception) as exc_info:
        _curses.setupterm()

    assert "could not find terminfo database" in exc_info.value.args[0]

    monkeypatch.setattr(_curses, 'lib', make_setupterm(42))

    with pytest.raises(Exception) as exc_info:
        _curses.setupterm()

    assert "unknown error" in exc_info.value.args[0]
