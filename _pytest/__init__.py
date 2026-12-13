__all__ = ["__version__"]

import os as _os, sys as _sys
_v = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), 'vendored_packages')
if _sys.version_info[0] >= 3:
    # keep the vendored py2 'typing' backport from shadowing the stdlib one,
    # even in child processes that inherit vendored_packages on sys.path/PYTHONPATH
    _v_real = _os.path.realpath(_v)
    _orig_path = _sys.path[:]
    _sys.path[:] = [p for p in _orig_path if _os.path.realpath(p or '.') != _v_real]
    try:
        import typing
    finally:
        _sys.path[:] = _orig_path
    del _v_real, _orig_path
if _os.path.isdir(_v) and _v not in _sys.path:
    _sys.path.insert(0, _v)
del _os, _sys, _v

try:
    from ._version import version as __version__
except ImportError:
    # broken installation, we don't even try
    # unknown only works because we do poor mans version compare
    __version__ = "unknown"
