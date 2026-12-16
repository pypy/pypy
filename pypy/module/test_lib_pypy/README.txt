This directory holds the tests for the pure Python modules in lib_pypy that
are shadowed by a builtin module in a normal translation (_md5, _sha,
_collections).  They need an untranslated run to import the lib_pypy version.

All other lib_pypy tests live in ./extra_tests, put new ones there.
