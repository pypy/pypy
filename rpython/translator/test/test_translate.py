import sys
import py
import pytest

from rpython.translator.driver import TranslationDriver
from rpython.translator.goal import translate
from rpython.translator.platform import platform


def _setup_shared_env(basedir, monkeypatch, exe_name, so_name):
    """Create a dummy interpreter binary and shared library and patch lookups."""
    running_exe = basedir.join(exe_name)
    running_exe.write('exe')
    loaded_so = basedir.join(so_name)
    loaded_so.write('so')
    monkeypatch.setattr(sys, 'executable', str(running_exe))
    seen = []

    def fake_get_loaded(basename):
        seen.append(basename)
        return loaded_so

    monkeypatch.setattr(translate, 'get_loaded_shared_library', fake_get_loaded)
    return loaded_so, seen


def test_overwrite_running_exe(tmpdir, monkeypatch):
    exe = tmpdir.join('pypy-c')
    exe.write('exe')
    monkeypatch.setattr(sys, 'executable', str(exe))
    drv = TranslationDriver(exe_name='pypy-c')
    with tmpdir.as_cwd():
        with pytest.raises(AssertionError) as excinfo:
            translate.check_not_overwriting_interpreter(drv)
    assert 'Output file' in str(excinfo.value)


def test_overwrite_loaded_shared_lib_renamed_exe(tmpdir, monkeypatch):
    so_name = 'libpypy-c.' + platform.so_ext
    _, seen = _setup_shared_env(tmpdir, monkeypatch, 'pypy-c-old', so_name)
    drv = TranslationDriver(exe_name='pypy-c',
                            overrides={'translation.shared': True})
    with tmpdir.as_cwd():
        with pytest.raises(AssertionError) as excinfo:
            translate.check_not_overwriting_interpreter(drv)
    assert seen == [so_name]
    assert so_name in str(excinfo.value)


def test_renamed_exe_without_shared_allowed(tmpdir, monkeypatch):
    so_name = 'libpypy-c.' + platform.so_ext
    _setup_shared_env(tmpdir, monkeypatch, 'pypy-c-old', so_name)
    drv = TranslationDriver(exe_name='pypy-c',
                            overrides={'translation.shared': False})
    with tmpdir.as_cwd():
        translate.check_not_overwriting_interpreter(drv)


def test_different_output_name_with_shared_allowed(tmpdir, monkeypatch):
    so_name = 'libpypy-c.' + platform.so_ext
    _setup_shared_env(tmpdir, monkeypatch, 'pypy-c-old', so_name)
    drv = TranslationDriver(exe_name='other-c',
                            overrides={'translation.shared': True})
    with tmpdir.as_cwd():
        translate.check_not_overwriting_interpreter(drv)


def test_dotted_posix_exe_name_collision(tmpdir, monkeypatch):
    monkeypatch.setattr(sys, 'platform', 'linux2')
    exe = tmpdir.join('pypy3.11-c')
    exe.write('exe')
    monkeypatch.setattr(sys, 'executable', str(exe))
    drv = TranslationDriver(exe_name='pypy3.11-c')
    with tmpdir.as_cwd():
        with pytest.raises(AssertionError) as excinfo:
            translate.check_not_overwriting_interpreter(drv)
    assert 'Output file' in str(excinfo.value)

    so_name = 'libpypy3.11-c.' + platform.so_ext
    _, seen = _setup_shared_env(tmpdir, monkeypatch, 'pypy3.11-c-old', so_name)
    drv_shared = TranslationDriver(exe_name='pypy3.11-c',
                                   overrides={'translation.shared': True})
    with tmpdir.as_cwd():
        with pytest.raises(AssertionError) as excinfo:
            translate.check_not_overwriting_interpreter(drv_shared)
    assert seen == [so_name]
    assert so_name in str(excinfo.value)


def test_other_dir_output_collides_with_cwd_shared_lib(tmpdir, monkeypatch):
    cwd_dir = tmpdir.mkdir('cwd')
    out_dir = tmpdir.mkdir('other')
    so_name = 'libpypy-c.' + platform.so_ext
    loaded_so, _ = _setup_shared_env(cwd_dir, monkeypatch, 'pypy-c-old', so_name)
    drv = TranslationDriver(exe_name=str(out_dir.join('pypy-c')),
                            overrides={'translation.shared': True})
    with cwd_dir.as_cwd():
        with pytest.raises(AssertionError) as excinfo:
            translate.check_not_overwriting_interpreter(drv)
    assert str(loaded_so) in str(excinfo.value)


def test_win32_exe_normalization(tmpdir, monkeypatch):
    monkeypatch.setattr(sys, 'platform', 'win32')
    for exe_file, names in (
        ('pypy-c.exe', ('pypy-c', 'pypy-c.exe', 'pypy-c.EXE')),
        ('pypy3.11-c.exe', ('pypy3.11-c', 'pypy3.11-c.exe')),
    ):
        exe = tmpdir.join(exe_file)
        exe.write('exe')
        monkeypatch.setattr(sys, 'executable', str(exe))
        with tmpdir.as_cwd():
            for name in names:
                drv = TranslationDriver(exe_name=name)
                with pytest.raises(AssertionError) as excinfo:
                    translate.check_not_overwriting_interpreter(drv)
                assert 'Output file' in str(excinfo.value)


def test_get_loaded_shared_library_running_interpreter():
    res = translate.get_loaded_shared_library('libpypy-c.so')
    if not hasattr(sys, 'pypy_version_info'):
        assert res is None
    elif res is not None:
        assert isinstance(res, py.path.local)
        assert res.exists()
        assert res.basename.startswith('libpypy') or res.samefile(sys.executable)
