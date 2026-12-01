import hashlib
import os
import sys
import time
import py
from pypy import pypydir

# In -A mode each test runs in its own subprocess (see
# pypy/tool/pytest/apptest.py:run_with_python), and pytest's output
# capturing swallows stdout/stderr of passing tests. So profiling data
# is appended as one line per call to the file named by this env var,
# instead of printed, so it survives across subprocesses.
_PROFILE_LOG = os.environ.get('CPYEXT_PROFILE_COMPILE')

def _profile_log(kind, modname, elapsed):
    with open(_PROFILE_LOG, 'a') as f:
        f.write('%s %s %.4f %d\n' % (kind, modname, elapsed, os.getpid()))

if os.name != 'nt':
    so_ext = 'so'
else:
    so_ext = 'dll'

def _native_str(s):
    # py2 host: app-level snippets arrive as unicode and may hold non-ascii
    # characters (a non-ascii filename in a string literal). The C source
    # templates are byte strings, so mixing the two would use the ascii codec.
    if not isinstance(s, str):
        return s.encode('utf-8')
    return s

def _utf8(s):
    """The bytes to hash or to write out, whichever string type the host uses.
    """
    s = _native_str(s)
    if not isinstance(s, bytes):
        s = s.encode('utf-8')
    return s

# Process-lifetime cache of compiled extension modules, keyed by a hash of
# their source content and compile/link flags. Helps repeat compiles within
# a single test and -A mode, which has no higher-level cache of its own.
_compiled_module_cache = {}

def _compile_cache_key(modname, include_dirs, compile_extra, link_extra,
        libraries, source_files, source_strings):
    h = hashlib.sha256()
    h.update(_utf8(modname))
    include_dirs = sorted(str(d) for d in include_dirs)
    for part in (include_dirs, compile_extra or [], link_extra or [],
            libraries or []):
        for item in part:
            h.update(_utf8(str(item)))
    if source_strings:
        for s in source_strings:
            h.update(_utf8(s))
    else:
        for fname in source_files:
            with open(str(fname), 'rb') as f:
                h.update(f.read())
    return h.hexdigest()

HERE = py.path.local(pypydir) / 'module' / 'cpyext' / 'test'

class SystemCompilationInfo(object):
    """Bundles all the generic information required to compile extensions.

    Note: here, 'system' means OS + target interpreter + test config + ...
    """
    def __init__(self, builddir_base, include_extra=None, compile_extra=None,
            link_extra=None, extra_libs=None, ext=None):
        self.builddir_base = builddir_base
        self.include_extra = include_extra or []
        self.compile_extra = compile_extra
        self.link_extra = link_extra
        self.extra_libs = extra_libs
        self.ext = ext

    def get_builddir(self, name):
        builddir = py.path.local.make_numbered_dir(
            rootdir=py.path.local(self.builddir_base),
            prefix=name + '-',
            keep=0)  # keep everything
        return builddir

    def compile_extension_module(self, name, include_dirs=None,
            source_files=None, source_strings=None):
        """
        Build an extension module and return the filename of the resulting
        native code file.

        name is the name of the module, possibly including dots if it is a
        module inside a package.
        """
        include_dirs = include_dirs or []
        modname = name.split('.')[-1]
        all_include_dirs = self.include_extra + include_dirs
        cache_key = _compile_cache_key(
            modname, all_include_dirs, self.compile_extra, self.link_extra,
            self.extra_libs, source_files, source_strings)
        cached = _compiled_module_cache.get(cache_key)
        if cached is not None and os.path.exists(cached):
            if _PROFILE_LOG:
                _profile_log('hit', modname, 0.0)
            return cached
        if _PROFILE_LOG:
            start = time.time()
        dirname = self.get_builddir(name=modname)
        if source_strings:
            assert not source_files
            files = convert_sources_to_files(source_strings, dirname)
            source_files = files
        result = self.build_module(
            modname, dirname, source_files, all_include_dirs)
        if _PROFILE_LOG:
            _profile_log('miss', modname, time.time() - start)
        _compiled_module_cache[cache_key] = result
        return result

    def build_module(self, modname, dirname, source_files, include_dirs):
        soname = c_compile(source_files, outputfilename=str(dirname / modname),
            compile_extra=self.compile_extra,
            link_extra=self.link_extra,
            include_dirs=include_dirs,
            libraries=self.extra_libs)
        pydname = soname.new(purebasename=modname, ext=self.ext)
        soname.rename(pydname)
        return str(pydname)

    def import_module(self, name, init=None, body='', filename=None,
                      include_dirs=None, PY_SSIZE_T_CLEAN=False, use_imp=False):
        """
        init specifies the overall template of the module.

        if init is None, the module source will be loaded from a file in this
        test directory, give a name given by the filename parameter.

        if filename is None, the module name will be used to construct the
        filename.
        """
        if body or init:
            if init is None:
                init = "return PyModule_Create(&moduledef);"
        if init is not None:
            code = make_source(name, init, body, PY_SSIZE_T_CLEAN)
            kwds = dict(source_strings=[code])
        else:
            assert not PY_SSIZE_T_CLEAN
            if filename is None:
                filename = name
            filename = HERE / (filename + ".c")
            kwds = dict(source_files=[filename])
        mod = self.compile_extension_module(
            name, include_dirs=include_dirs, **kwds)
        return self.load_module(mod, name, use_imp)

    def import_extension(self, modname, functions, prologue="",
            include_dirs=None, more_init="", PY_SSIZE_T_CLEAN=False):
        prologue = _native_str(prologue)
        more_init = _native_str(more_init)
        body = prologue + make_methods(functions, modname)
        init = """PyObject *mod = PyModule_Create(&moduledef);
               """
        if more_init:
            init += """#define INITERROR return NULL
                    """
            init += more_init
        init += "\nreturn mod;"
        return self.import_module(
            name=modname, init=init, body=body, include_dirs=include_dirs,
            PY_SSIZE_T_CLEAN=PY_SSIZE_T_CLEAN)

class ExtensionCompiler(SystemCompilationInfo):
    """Extension compiler for appdirect mode"""
    def build_module(self, modname, dirname, source_files, include_dirs):
        # distutils is gone in 3.12, so drive the compiler directly instead
        try:
            from pypy_tools._cffi_compile import compile_shared
        except ImportError:
            # CPython appdirect test
            from lib_pypy.pypy_tools._cffi_compile import compile_shared
        return compile_shared(
            [str(f) for f in source_files], modname, str(dirname),
            include_dirs=[str(d) for d in include_dirs],
            libraries=self.extra_libs,
            extra_compile_args=self.compile_extra,
            extra_link_args=self.link_extra)

    def load_module(space, mod, name, use_imp=False):
        from importlib import machinery
        from importlib._bootstrap import _load
        loader = machinery.ExtensionFileLoader(name, mod)
        spec = machinery.ModuleSpec(name=name, loader=loader, origin=mod)
        return _load(spec)

def convert_sources_to_files(sources, dirname):
    files = []
    for i, source in enumerate(sources):
        filename = dirname / ('source_%d.c' % i)
        # Write UTF-8 explicitly: a source may contain non-ASCII characters
        # (e.g. a non-ascii filename in a string literal).  Text-mode write of
        # a unicode source encodes with the host's default codec, which is
        # ASCII on some buildbots (win, macos) and raises UnicodeEncodeError.
        with filename.open('wb') as f:
            f.write(_utf8(source))
        files.append(filename)
    return files


def make_methods(functions, modname):
    methods_table = []
    codes = []
    modname = _native_str(modname)
    for funcname, flags, code in functions:
        funcname = _native_str(funcname)
        flags = _native_str(flags)
        code = _native_str(code)
        cfuncname = "%s_%s" % (modname, funcname)
        if 'METH_FASTCALL' in flags and 'METH_KEYWORDS' in flags:
            signature = ('(PyObject *self, PyObject *const *args, '
                         'Py_ssize_t len_args, PyObject *kwnames)')
        elif 'METH_KEYWORDS' in flags:
            signature = '(PyObject *self, PyObject *args, PyObject *kwargs)'
        elif 'METH_FASTCALL' in flags:
            signature = ('(PyObject *self, PyObject *const *args, '
                         'Py_ssize_t len_args)')
        else:
            signature = '(PyObject *self, PyObject *args)'
        methods_table.append(
            "{\"%s\", (PyCFunction)%s, %s}," % (funcname, cfuncname, flags))
        func_code = """
        static PyObject* {cfuncname}{signature}
        {{
        {code}
        }}
        """.format(cfuncname=cfuncname, signature=signature, code=code)
        codes.append(func_code)

    body = "\n".join(codes) + """
    static PyMethodDef methods[] = {
    %(methods)s
    { NULL }
    };
    static struct PyModuleDef moduledef = {
        PyModuleDef_HEAD_INIT,
        "%(modname)s",  /* m_name */
        NULL,           /* m_doc */
        -1,             /* m_size */
        methods,        /* m_methods */
    };
    """ % dict(methods='\n'.join(methods_table), modname=modname)
    return body

def make_source(name, init, body, PY_SSIZE_T_CLEAN):
    name = _native_str(name)
    init = _native_str(init)
    body = _native_str(body)
    code = """
    %(PY_SSIZE_T_CLEAN)s
    #include <Python.h>

    %(body)s

    PyMODINIT_FUNC
    PyInit_%(name)s(void) {
    %(init)s
    }
    """ % dict(
        name=name, init=init, body=body,
        PY_SSIZE_T_CLEAN='#define PY_SSIZE_T_CLEAN'
            if PY_SSIZE_T_CLEAN else '')
    return code


def c_compile(cfilenames, outputfilename,
        compile_extra=None, link_extra=None,
        include_dirs=None, libraries=None, library_dirs=None):
    compile_extra = compile_extra or []
    link_extra = link_extra or []
    include_dirs = include_dirs or []
    libraries = libraries or []
    library_dirs = library_dirs or []
    if sys.platform == 'darwin':
        # support Fink & Darwinports
        for s in ('/sw/', '/opt/local/'):
            if (s + 'include' not in include_dirs
                    and os.path.exists(s + 'include')):
                include_dirs.append(s + 'include')
            if s + 'lib' not in library_dirs and os.path.exists(s + 'lib'):
                library_dirs.append(s + 'lib')

    outputfilename = py.path.local(outputfilename).new(ext=so_ext)
    saved_environ = os.environ.copy()
    try:
        _build(
            cfilenames, outputfilename,
            compile_extra, link_extra,
            include_dirs, libraries, library_dirs)
    finally:
        # workaround for a distutils bugs where some env vars can
        # become longer and longer every time it is used
        for key, value in saved_environ.items():
            if os.environ.get(key) != value:
                os.environ[key] = value
    return outputfilename

def _make_capturing_spawn(orig_spawn):
    # put the compiler's stdout/stderr into the exception on failure
    import tempfile
    from distutils.errors import DistutilsExecError

    def spawn(cmd):
        sys.stdout.flush()
        sys.stderr.flush()
        tmp = tempfile.TemporaryFile()
        saved = [os.dup(1), os.dup(2)]
        try:
            os.dup2(tmp.fileno(), 1)
            os.dup2(tmp.fileno(), 2)
            try:
                orig_spawn(cmd)
            finally:
                os.dup2(saved[0], 1)
                os.dup2(saved[1], 2)
                tmp.seek(0)
                output = tmp.read()
        except DistutilsExecError as e:
            raise DistutilsExecError('%s\n%s\noutput:\n%s' % (
                e, ' '.join(cmd), output))
        finally:
            os.close(saved[0])
            os.close(saved[1])
            tmp.close()
        if output:
            sys.stdout.write(output)
    return spawn

def _build(cfilenames, outputfilename, compile_extra, link_extra,
        include_dirs, libraries, library_dirs):
    try:
        # monkeypatch distutils for some versions of msvc compiler
        import setuptools
    except ImportError:
        # XXX if this fails and is required,
        #     we must call pypy -mensurepip after translation
        pass
    from distutils.ccompiler import new_compiler
    from distutils import sysconfig

    # XXX for Darwin running old versions of CPython 2.7.x
    sysconfig.get_config_vars()

    compiler = new_compiler(force=1)
    sysconfig.customize_compiler(compiler)  # XXX
    compiler.spawn = _make_capturing_spawn(compiler.spawn)
    objects = []
    for cfile in cfilenames:
        cfile = py.path.local(cfile)
        old = cfile.dirpath().chdir()
        try:
            res = compiler.compile([cfile.basename],
                include_dirs=include_dirs, extra_preargs=compile_extra)
            assert len(res) == 1
            cobjfile = py.path.local(res[0])
            assert cobjfile.check()
            objects.append(str(cobjfile))
        finally:
            old.chdir()

    compiler.link_shared_object(
        objects, str(outputfilename),
        libraries=libraries,
        extra_preargs=link_extra,
        library_dirs=library_dirs)

def get_so_suffix():
    from importlib import machinery
    extensions = getattr(machinery, "EXTENSION_SUFFIXES", [])
    if extensions:
        return extensions[0]
    else:
        raise RuntimeError("This interpreter does not define a filename "
            "suffix for C extensions!")

def get_sys_info_app(base_dir):
    import sysconfig
    if sys.platform == 'win32':
        compile_extra = ["/we4013", "/std:c11"]
        link_extra = ["/LIBPATH:" + os.path.join(sys.exec_prefix, 'libs')]
    elif sys.platform.startswith('linux'):
        compile_extra = [
            "-O0", "-g", "-Werror=implicit-function-declaration", "-fPIC"]
        link_extra = None
    else:
        compile_extra = link_extra = None
        pass
    return ExtensionCompiler(
        builddir_base=base_dir,
        include_extra=[sysconfig.get_paths()['include']],
        compile_extra=compile_extra,
        link_extra=link_extra,
        ext=get_so_suffix())
