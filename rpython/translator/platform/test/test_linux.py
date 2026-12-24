""" File containing linux platform tests
"""

import py, sys
if not sys.platform.startswith('linux'):
    py.test.skip("Linux only", allow_module_level=True)

from rpython.tool.udir import udir
from rpython.translator.platform import host
from rpython.translator.platform.freebsd import Freebsd
from rpython.translator.platform.linux import Linux
from rpython.translator.tool.cbuild import ExternalCompilationInfo

def readelf(option, path):
    res = host.execute('readelf', [option, '-W', str(path)])
    assert res.returncode == 0
    return res.out

def is_position_independent(path):
    return 'DYN' in readelf('-h', path)

def has_full_relro(path):
    return ('GNU_RELRO' in readelf('-l', path) and
            'BIND_NOW' in readelf('-d', path))

class TestLinkFlags(object):

    def gen_makefile(self, platform, name, shared):
        tmpdir = udir.join('link_flags_' + name).ensure(dir=1)
        cfile = tmpdir.join('answer.c')
        cfile.write(r'''
        #include <stdio.h>
        __attribute__((visibility("default")))
        int %s(int argc, char *argv[])
        {
            printf("42\n");
            return 0;
        }
        ''' % ('pypy_main_startup' if shared else 'main'))
        mk = platform.gen_makefile([cfile], ExternalCompilationInfo(),
                                   path=tmpdir, exe_name=tmpdir.join('answer'),
                                   shared=shared)
        mk.write()
        return mk

    def build(self, platform, name, shared):
        mk = self.gen_makefile(platform, name, shared)
        platform.execute_makefile(mk)
        res = platform.execute(mk.exe_name)
        assert res.returncode == 0
        assert res.out == '42\n'
        return mk

    def test_shared(self):
        mk = self.build(Linux(), 'shared', shared=True)
        assert is_position_independent(mk.exe_name)
        assert has_full_relro(mk.exe_name)
        assert has_full_relro(mk.so_name)

    def test_not_shared(self):
        mk = self.build(Linux(), 'not_shared', shared=False)
        assert has_full_relro(mk.exe_name)

    def test_relro_does_not_depend_on_the_default_of_the_linker(self):
        mk = self.gen_makefile(Linux(), 'explicit', shared=True)
        makefile = mk.makefile_dir.join('Makefile').read()
        assert makefile.count('-Wl,-z,relro,-z,now') == 2

    def test_user_flags_win(self):
        platform = Linux()
        platform.link_flags += ('-Wl,-z,lazy',)
        mk = self.build(platform, 'user_flags', shared=True)
        assert not has_full_relro(mk.exe_name)
        assert not has_full_relro(mk.so_name)

    def test_other_platforms_keep_their_flags(self):
        mk = self.gen_makefile(Freebsd(), 'freebsd', shared=True)
        makefile = mk.makefile_dir.join('Makefile').read()
        assert '-pie' not in makefile
        assert '-z,relro' not in makefile
