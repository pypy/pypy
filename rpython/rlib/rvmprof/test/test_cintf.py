import sys
import pytest
from rpython.tool.udir import udir
from rpython.rlib.rvmprof import cintf


@pytest.mark.skipif(not sys.platform.startswith('linux'),
                    reason="config.h is only written on linux")
def test_configure_libbacktrace_linux_replaces_config_h(monkeypatch):
    # Tests that run in parallel call configure_libbacktrace_linux() while
    # others compile libbacktrace.  A compiler that has opened config.h must
    # go on reading the complete file, so config.h has to be replaced, not
    # truncated and written again.
    backtrace = udir.ensure('configure_libbacktrace_linux', dir=1)
    for name in ['config-x86_32.h', 'config-x86_64.h']:
        cintf.BACKTRACE.join(name).copy(backtrace.join(name))
    monkeypatch.setattr(cintf, 'BACKTRACE', backtrace)
    config = backtrace.join('config.h')
    config.write('/* the previous config.h */\n')
    with open(str(config), 'rb') as f:      # as a compiler reading it
        cintf.configure_libbacktrace_linux()
        data = f.read()
    assert data == '/* the previous config.h */\n'
    bits = 32 if sys.maxsize == 2**31-1 else 64
    assert config.read() == backtrace.join('config-x86_%d.h' % bits).read()
    assert sorted(p.basename for p in backtrace.listdir()) == [
        'config-x86_32.h', 'config-x86_64.h', 'config.h']
