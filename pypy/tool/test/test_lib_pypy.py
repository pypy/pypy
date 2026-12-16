import py
from pypy.tool import lib_pypy

def test_lib_pypy_exists():
    dirname = lib_pypy.LIB_PYPY
    assert dirname.check(dir=1)

def test_lib_python_exists():
    assert lib_pypy.LIB_PYTHON.check(dir=1)

def test_import_from_lib_pypy():
    _md5 = lib_pypy.import_from_lib_pypy('_md5')
    assert type(_md5) is type(lib_pypy)
    assert _md5.__name__ == 'lib_pypy._md5'
    assert hasattr(_md5, 'md5')
