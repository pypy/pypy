
from rpython.tool.twothree import StringIO
from rpython.config import support
import os, sys, py

cpuinfo = """
processor\t: 0

processor\t: 1
vendor_id\t: GenuineIntel
cpu family\t: 6
model\t\t: 37
model name\t: Intel(R) Core(TM) i7 CPU       L 620  @ 2.00GHz
stepping\t: 2

processor\t: 2
vendor_id\t: GenuineIntel
cpu family\t: 6
model\t\t: 37
model name\t: Intel(R) Core(TM) i7 CPU       L 620  @ 2.00GHz
stepping\t: 2

processor\t: 3
vendor_id\t: GenuineIntel
cpu family\t: 6
model\t\t: 37
model name\t: Intel(R) Core(TM) i7 CPU       L 620  @ 2.00GHz
stepping\t: 2
cpu MHz\t\t: 1199.000
cache size\t: 4096 KB
physical id\t: 0
siblings\t: 4
"""

class FakeEnviron:
    def __init__(self, value):
        self._value = value
    def get(self, varname):
        assert varname == 'MAKEFLAGS'
        return self._value

def test_cpuinfo_linux():
    if not sys.platform.startswith('linux'):
        py.test.skip("linux only")
    saved = os.environ
    try:
        os.environ = FakeEnviron(None)
        assert support.detect_number_of_processors(StringIO(cpuinfo)) == 3
        assert support.detect_number_of_processors('random crap that does not exist') == 1
        os.environ = FakeEnviron('-j2')
        assert support.detect_number_of_processors(StringIO(cpuinfo)) == 1
    finally:
        os.environ = saved

def test_cpuinfo_sysctl():
    saved_platform = sys.platform
    saved_func = support.sysctl_get_cpu_count
    saved_environ = os.environ
    calls = []
    def count(cmd, name='hw.ncpu'):
        calls.append((cmd, name))
        return 42
    cases = [
        ('darwin', ('/usr/sbin/sysctl', 'hw.ncpu')),
        ('freebsd13', ('/sbin/sysctl', 'hw.ncpu')),
        ('openbsd7', ('/sbin/sysctl', 'hw.ncpuonline')),
    ]
    try:
        support.sysctl_get_cpu_count = count
        for platform, expected in cases:
            del calls[:]
            sys.platform = platform
            os.environ = FakeEnviron(None)
            assert support.detect_number_of_processors() == 42
            assert calls == [expected]
            os.environ = FakeEnviron('-j2')
            assert support.detect_number_of_processors() == 1
            assert calls == [expected]
    finally:
        sys.platform = saved_platform
        os.environ = saved_environ
        support.sysctl_get_cpu_count = saved_func

def test_sysctl_get_cpu_count_mocked():
    saved_popen = support.subprocess.Popen
    calls = []
    current = [None]

    class FakeProc(object):
        def __init__(self, output):
            self._output = output
        def communicate(self):
            return (self._output, None)

    def fake_popen(args, stdout):
        calls.append((args, stdout))
        outcome = current[0]
        if isinstance(outcome, Exception):
            raise outcome
        return FakeProc(outcome)

    cases = [
        (('/sbin/sysctl', 'hw.ncpuonline'), b'8\n', 8,
         ['/sbin/sysctl', '-n', 'hw.ncpuonline']),
        (('/sbin/sysctl',), b'invalid\n', 1,
         ['/sbin/sysctl', '-n', 'hw.ncpu']),
        (('/sbin/sysctl',), b'', 1,
         ['/sbin/sysctl', '-n', 'hw.ncpu']),
        (('/sbin/sysctl', 'hw.ncpu'), OSError('missing'), 1,
         ['/sbin/sysctl', '-n', 'hw.ncpu']),
    ]
    try:
        support.subprocess.Popen = fake_popen
        for call_args, outcome, expected_count, expected_cmd in cases:
            del calls[:]
            current[0] = outcome
            assert support.sysctl_get_cpu_count(*call_args) == expected_count
            assert calls == [(expected_cmd, support.subprocess.PIPE)]
    finally:
        support.subprocess.Popen = saved_popen

def test_sysctl_get_cpu_count():
    if (sys.platform != 'darwin' and
            not sys.platform.startswith('freebsd') and
            not sys.platform.startswith('openbsd')):
        py.test.skip('mac and bsd only')
    cmd = '/usr/sbin/sysctl' if sys.platform == 'darwin' else '/sbin/sysctl'
    name = 'hw.ncpuonline' if sys.platform.startswith('openbsd') else 'hw.ncpu'
    assert support.sysctl_get_cpu_count(cmd, name) > 0 # hopefully
    assert support.sysctl_get_cpu_count(cmd, "false") == 1
