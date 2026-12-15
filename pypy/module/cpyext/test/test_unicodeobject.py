# encoding: utf-8
import pytest
from pypy.module.cpyext.test.test_api import BaseApiTest, raises_w
from pypy.module.cpyext.test.test_cpyext import AppTestCpythonExtensionBase
from pypy.module.cpyext.unicodeobject import (
    Py_UNICODE, PyUnicodeObject, _new_compact_unicode)
from pypy.module.cpyext.api import (PyObjectP, PyObject, 
                           Py_CLEANUP_SUPPORTED, INTP_real)
from pypy.module.cpyext.pyobject import decref, from_ref
from rpython.rtyper.lltypesystem import rffi, lltype
import sys, py
from pypy.module.cpyext.unicodeobject import *

class AppTestUnicodeObject(AppTestCpythonExtensionBase):
    def test_unicodeobject_basic(self):
        module = self.import_extension('foo', [
            ("get_hello1", "METH_NOARGS",
             """
                 return PyUnicode_FromStringAndSize(
                     "Hello world<should not be included>", 11);
             """),
            ("test_GetLength", "METH_NOARGS",
             """
                 PyObject* s = PyUnicode_FromString("Hello world");
                 int result = 0;

                 if(PyUnicode_GetLength(s) != 11) {
                     result = -PyUnicode_GetLength(s);
                 }
                 Py_DECREF(s);
                 return PyLong_FromLong(result);
             """),
             ("test_is_unicode", "METH_VARARGS",
             """
                return PyBool_FromLong(PyUnicode_Check(PyTuple_GetItem(args, 0)));
             """),
             ("test_append", "METH_VARARGS",
             """
                PyObject *ret = PyTuple_GetItem(args, 0);
                PyUnicode_Append(&ret, PyTuple_GetItem(args, 1));
                return ret;
             """),
             ("test_appenddel", "METH_VARARGS",
             """
                PyObject *s = PyUnicode_FromString("Hello world");
                PyObject *ret = PyTuple_GetItem(args, 0);
                PyUnicode_AppendAndDel(&ret, s);
                // No need to decref s, it is done for us.
                return ret;
             """),
             ("test_TONUMERIC", "METH_O",
             """
                Py_UCS4 *ucs4 = PyUnicode_AsUCS4Copy(args);
                if (ucs4 == NULL) return NULL;
                double result = _PyUnicode_ToNumeric(ucs4[0]);
                return PyFloat_FromDouble(result);
            """),
            ('strlen', "METH_O",
             """
                PyObject* s = PyObject_Str(args);
                return PyLong_FromLong(PyUnicode_GetLength(s));
             """),
            ("test_intern_inplace", "METH_O",
             '''
                 PyObject *s = args;
                 Py_INCREF(s);
                 PyUnicode_InternInPlace(&s);
                 return s;
             '''
             ),
            ("unsafe_len", "METH_O",
             """
                Py_ssize_t size = PyUnicode_GET_LENGTH(args);
                return PyLong_FromSsize_t(size);
             """),
            ("itemsize", "METH_NOARGS",
            """
                PyObject* o = PyUnicode_FromString("");
                int ret = o->ob_type->tp_itemsize;
                if (ret < 0) {
                    return NULL;
                }
                return PyLong_FromLong(ret);
            """),
            ("from_object", "METH_O",
             """
                return PyUnicode_FromObject(args);
             """),
            ("contains", "METH_VARARGS",
            """
                PyObject *arg1 = PyTuple_GetItem(args, 0);
                PyObject *arg2 = PyTuple_GetItem(args, 1);
                int ret = PyUnicode_Contains(arg1, arg2);
                if (ret < 0) {
                    return NULL;
                }
                return PyLong_FromLong(ret);
            """),
             ("utf8", "METH_O",
             """
                Py_ssize_t size;
                char *utf8 = PyUnicode_AsUTF8AndSize(args, &size);
                return PyBytes_FromStringAndSize(utf8, size);
             """),
             ("unicode", "METH_O",
             """
                Py_ssize_t size = PyUnicode_GetLength(args);
                wchar_t *buf = PyMem_Malloc((size + 1) * sizeof(wchar_t));
                PyObject *result;
                if (buf == NULL)
                    return PyErr_NoMemory();
                size = PyUnicode_AsWideChar(args, buf, size + 1);
                if (size < 0) {
                    PyMem_Free(buf);
                    return NULL;
                }
                result = PyUnicode_FromWideChar(buf, size);
                PyMem_Free(buf);
                return result;
             """),
            ])
        assert module.get_hello1() == u'Hello world'
        assert module.test_GetLength() == 0

        assert module.test_is_unicode(u"")
        assert not module.test_is_unicode(())
        a = u"a"
        assert module.test_append(a, u"b") == u"ab"
        assert module.test_appenddel(a) ==  a + u"Hello world"
        assert module.test_TONUMERIC('6') == 6.0
        assert module.test_TONUMERIC('A') == -1.0

        assert module.strlen(True) == 4
        assert module.strlen('a' * 40) == 40

        # This does not test much, but at least the refcounts are checked.
        assert module.test_intern_inplace('s') == 's'

        assert module.unsafe_len(u"abc") == 3
        assert module.unsafe_len(u"café") == 4
        assert module.unsafe_len(u'aАbБcСdД') == 8
        assert module.unsafe_len(u"café\U0001F4A9") == 5

        # the C-level length of a subclass comes from the characters it
        # holds, not from __len__
        class len_override(str):
            def __len__(self):
                return 10
        assert module.unsafe_len(len_override(u"abcdef")) == 6

        itemsize = module.itemsize()
        assert itemsize == 0

        class my_str(str): pass
        assert module.from_object('abc') == 'abc'
        res = module.from_object(my_str('abc'))
        assert type(res) is str
        assert res == 'abc'
        raises(TypeError, module.from_object, b'abc')
        raises(TypeError, module.from_object, 42)

        import sys
        s = u"abcabcabc"
        assert module.contains(s, u"a") == 1
        assert module.contains(s, u"e") == 0
        try:
            module.contains(s, 1)
        except TypeError:
            pass
        else:
            assert False
        try:
            module.contains(1, u"a")
        except TypeError:
            pass
        else:
            assert False
        if sys.version_info < (3, 0):
            assert module.contains(b'abcdef', b'e') == 1
        else:
            try:
                module.contains(b'abcdef', b'e')
            except TypeError:
                pass
            else:
                assert False

        assert module.utf8('xyz') == b'xyz'
        assert module.utf8('café') == 'café'.encode('utf-8')
        assert module.unicode('np') == 'np'
        assert module.unicode('café') == u'café'

    def test_unicode_buffer_init(self):
        module = self.import_extension('foo', [
            ("getunicode", "METH_NOARGS",
             """
                 PyObject *s;

                 s = PyUnicode_New(4, 0xe9);
                 if (s == NULL)
                    return NULL;
                 if (PyUnicode_WriteChar(s, 0, 'a') < 0) return NULL;
                 if (PyUnicode_WriteChar(s, 1, 0xe9) < 0) return NULL;
                 if (PyUnicode_WriteChar(s, 2, 0x00) < 0) return NULL;
                 if (PyUnicode_WriteChar(s, 3, 'c') < 0) return NULL;
                 return s;
             """),
            ])
        s = module.getunicode()
        assert len(s) == 4
        assert s == u'a\xe9\x00c'

    def test_default_encoded_string(self):
        import sys
        module = self.import_extension('foo', [
            ("test_default_encoded_string", "METH_O",
             '''
                PyObject* result = PyUnicode_AsEncodedString(args, NULL, "replace");
                Py_INCREF(result);
                return result;
             '''
             ),
            ])
        res = module.test_default_encoded_string(u"xyz")
        assert res == b'xyz'
        res = module.test_default_encoded_string(u"caf\xe9")
        assert res == u"caf\xe9".encode(sys.getdefaultencoding(), 'replace')

    def test_unicode_macros(self):
        """The PyUnicode_* macros cast, and calls expecting that build."""
        module = self.import_extension('foo', [
             ("test_ISWHITESPACE", "METH_O",
             """
                Py_UCS4 *ucs4 = PyUnicode_AsUCS4Copy(args);
                if (ucs4 == NULL) return NULL;
                int result = _PyUnicode_IsWhitespace(ucs4[0]);
                return PyLong_FromLong(result);
             """),
             ("test_ISLINEBREAK", "METH_O",
             """
                Py_UCS4 *ucs4 = PyUnicode_AsUCS4Copy(args);
                if (ucs4 == NULL) return NULL;
                int result = Py_UNICODE_ISLINEBREAK(ucs4[0]);
                return PyLong_FromLong(result);
             """),
            ])
        for char in [0x09, 0x0a, 0x0b, 0x0c, 0x0d, 0x1c, 0x1d, 0x1e, 0x1f,
                     0x20, 0x85, 0xa0, 0x1680, 0x2000, 0x2001, 0x2002,
                     0x2003, 0x2004, 0x2005, 0x2006, 0x2007, 0x2008,
                     0x2009, 0x200a,
                     #0x200b is in Other_Default_Ignorable_Code_Point in 4.1.0
                     0x2028, 0x2029, 0x202f, 0x205f, 0x3000]:
            assert module.test_ISWHITESPACE(chr(char)) == 1
        assert module.test_ISWHITESPACE('a') == 0
        for char in [0x0a, 0x0d, 0x1c, 0x1d, 0x1e, 0x85, 0x2028, 0x2029]:
            assert module.test_ISLINEBREAK(chr(char))

    def test_format_obj(self):
        module = self.import_extension('foo', [
            ("test_unicode_format_v", "METH_VARARGS",
             '''
                 return helper("bla %d ble %s\\n",
                        PyLong_AsLong(PyTuple_GetItem(args, 0)),
                        _PyUnicode_AsString(PyTuple_GetItem(args, 1)));
             '''
             ),
            ("test_unicode_format", "METH_VARARGS",
             '''
                 return PyUnicode_FromFormat("bla %d ble %s\\n",
                        PyLong_AsLong(PyTuple_GetItem(args, 0)),
                        _PyUnicode_AsString(PyTuple_GetItem(args, 1)));
             '''
             ),
            ("probe", "METH_O",
             """
                PyObject *formatted = PyUnicode_FromFormat("<%U>", args);
                int ready = PyUnicode_IS_READY(formatted);
                Py_ssize_t macro = PyUnicode_GET_LENGTH(formatted);
                Py_ssize_t function = PyUnicode_GetLength(formatted);
                Py_DECREF(formatted);
                return Py_BuildValue("(inn)", ready, macro, function);
             """),
            ("format_obj", "METH_VARARGS",
            """
                char *fmt = PyUnicode_AsUTF8(PyTuple_GetItem(args, 0));
                return PyUnicode_FromFormat(fmt, PyTuple_GetItem(args, 1));
            """),
            ("format_d_str", "METH_VARARGS",
            """
                char *fmt = PyUnicode_AsUTF8(PyTuple_GetItem(args, 0));
                if (PyObject_Size(args) != 3) {
                    PyErr_SetString(PyExc_RuntimeError, "bad args");
                    return NULL;
                }
                long d = PyLong_AsLong(PyTuple_GetItem(args, 1));
                char *s2 = PyUnicode_AsUTF8(PyTuple_GetItem(args, 2));
                return PyUnicode_FromFormat(fmt, d, s2);
            """),
            ("format_str_str", "METH_VARARGS",
            """
                char *fmt = PyUnicode_AsUTF8(PyTuple_GetItem(args, 0));
                if (PyObject_Size(args) != 3) {
                    PyErr_SetString(PyExc_RuntimeError, "bad args");
                    return NULL;
                }
                char *s1 = PyUnicode_AsUTF8(PyTuple_GetItem(args, 1));
                char *s2 = PyUnicode_AsUTF8(PyTuple_GetItem(args, 2));
                return PyUnicode_FromFormat(fmt, s1, s2);
            """),
            ("format_parsing", "METH_NOARGS",
            """
                /* From getargs.c */
                char *fmt = "%.150s%s takes %s %d argument%s (%ld given)";
                return PyUnicode_FromFormat(fmt, "add", "()", "exactly", 2, "s", 1L);
            """),
            ("format_ll_str", "METH_VARARGS",
            """
                char *fmt = PyUnicode_AsUTF8(PyTuple_GetItem(args, 0));
                if (PyObject_Size(args) != 3) {
                    PyErr_SetString(PyExc_RuntimeError, "bad args");
                    return NULL;
                }
                long long d = PyLong_AsLongLong(PyTuple_GetItem(args, 1));
                char *s2 = PyUnicode_AsUTF8(PyTuple_GetItem(args, 2));
                return PyUnicode_FromFormat(fmt, d, s2);
            """),
            ("format_check", "METH_NOARGS",
            """
                PyObject *result;
                PyObject *unicode = PyUnicode_FromString("None");
#define CHECK2(FORMAT, EXPECTED, ARG1, ARG2)                            \\
                result = PyUnicode_FromFormat(FORMAT, ARG1, ARG2);      \\
                if (EXPECTED == NULL) {                                 \\
                    if (result != NULL ||                               \\
                            !PyErr_ExceptionMatches(PyExc_SystemError)) { \\
                        Py_XDECREF(result);                             \\
                        PyErr_Format(PyExc_AssertionError,              \\
                            "SystemError not raised: %s", FORMAT);      \\
                        goto fail;                                      \\
                    }                                                   \\
                    PyErr_Clear();                                      \\
                }                                                       \\
                else if (result == NULL)                                \\
                    goto fail;                                          \\
                else if (PyUnicode_CompareWithASCIIString(result, EXPECTED)) { \\
                    PyErr_Format(PyExc_AssertionError,                  \\
                        "failed at \\"%s\\" expected \\"%s\\" got \\"%s\\"", \\
                        FORMAT, EXPECTED, PyUnicode_AsUTF8(result));    \\
                    goto fail;                                          \\
                }                                                       \\
                Py_XDECREF(result)
#define CHECK1(FORMAT, EXPECTED, ARG) CHECK2(FORMAT, EXPECTED, ARG, 0)
#define CHECK0(FORMAT, EXPECTED) CHECK2(FORMAT, EXPECTED, 0, 0)
                CHECK2("%u %? %u", NULL, 1, 2);
                CHECK0("%%", "%");
                CHECK0("%0%", NULL);
                CHECK0("%.2%", NULL);
                CHECK1("%c", "c", 'c');
                CHECK1("%2c", NULL, 'c');
                CHECK1("%.2c", NULL, 'c');
                CHECK1("%d", "123", (int)123);
                CHECK1("%i", "-123", (int)-123);
                CHECK1("%u", "123", (unsigned int)123);
                CHECK1("%x", "7b", (unsigned int)123);
                CHECK1("%X", "7B", (unsigned int)123);
                CHECK1("%o", "173", (unsigned int)123);
                CHECK1("%ld", "-123", (long)-123);
                CHECK1("%lu", "123", (unsigned long)123);
                CHECK1("%lld", "-123", (long long)-123);
                CHECK1("%llx", "7b", (unsigned long long)123);
                CHECK1("%zd", "-123", (Py_ssize_t)-123);
                CHECK1("%zu", "123", (size_t)123);
                CHECK1("%td", "123", (ptrdiff_t)123);
                CHECK1("%jd", "-123", (intmax_t)-123);
                CHECK1("%5d", "  123", (int)123);
                CHECK1("%5d", " -123", (int)-123);
                CHECK1("%-5d", "123  ", (int)123);
                CHECK1("%05d", "00123", (int)123);
                CHECK1("%05d", "-0123", (int)-123);
                CHECK1("%.5d", "00123", (int)123);
                CHECK1("%.5d", "-00123", (int)-123);
                CHECK1("%7.5d", "  00123", (int)123);
                CHECK1("%07.5d", "0000123", (int)123);
                CHECK1("%.7d", "0000123", (int)123);
                CHECK1("%.0d", "0", (int)0);
                CHECK1("%5.0d", "    0", (int)0);
                CHECK1("%s", "None", "None");
                CHECK1("%ls", "None", L"None");
                CHECK1("%U", "None", unicode);
                CHECK1("%A", "None", Py_None);
                CHECK1("%S", "None", Py_None);
                CHECK1("%R", "None", Py_None);
                CHECK2("%V", "None", unicode, "ignored");
                CHECK2("%V", "None", NULL, "None");
                CHECK2("%lV", "None", NULL, L"None");
                CHECK1("%5s", " None", "None");
                CHECK1("%-5s", "None ", "None");
                CHECK1("%.1s", "N", "None");
                CHECK1("%.1ls", "N", L"None");
                CHECK1("%.1U", "N", unicode);
                CHECK1("%.1R", "N", Py_None);
                CHECK1("%5.1s", "    N", "None");
                CHECK1("%-5.1V", "N    ", unicode);
                CHECK1("%ls", "c", L"c");
                CHECK1("%zs", NULL, "a");
                CHECK1("%ld", "123", (long)123);
                Py_DECREF(unicode);
                Py_RETURN_NONE;
            fail:
                Py_DECREF(unicode);
                return NULL;
#undef CHECK0
#undef CHECK1
#undef CHECK2
            """),
            ("format_p", "METH_O",
            """
                return PyUnicode_FromFormat("%p", args);
            """),
            ], prologue='''
            #include <stddef.h>
            #include <stdint.h>
            PyObject* helper(char* fmt, ...)
            {
              va_list va;
              PyObject* res;
              va_start(va, fmt);
              res = PyUnicode_FromFormatV(fmt, va);
              va_end(va);
              return res;
            }
            ''')
        assert module.format_check() is None
        assert module.format_p(None).startswith("0x")
        assert module.format_obj("<%U>", "\udc80") == "<\udc80>"
        assert module.format_obj("<%R>", "\u1234\udc80") == "<%r>" % ("\u1234\udc80",)
        assert module.format_obj("<%.1U>", "\u1234\udc80") == "<\u1234>"
        res = module.test_unicode_format_v(1, "xyz")
        assert res == "bla 1 ble xyz\n"

        res = module.test_unicode_format(1, "xyz")
        assert res == "bla 1 ble xyz\n"

        # issue 5524: PyUnicode_FromFormat must return a canonical (ready)
        # string, so the buffer macros agree with the function API
        ready, macro, function = module.probe("abcdef")
        assert function == 8
        assert macro == 8
        assert ready == 1

        assert module.format_obj("formatting 100R '%.100R'", 1.0) == "formatting 100R '1.0'"
        assert module.format_d_str("id:%d, name:%s", 12, "abc") == "id:12, name:abc"
        ret = module.format_str_str("%.200s%s takes no arguments", "abc", "def")
        assert ret == "abcdef takes no arguments"
        ret = module.format_parsing()
        print(ret)
        assert ret == "add() takes exactly 2 arguments (1 given)";

        s = module.format_ll_str("id:%lli %s", 12, "abc")
        assert s == "id:12 abc"

    def test_fromkind(self):
        module = self.import_extension('foo', [
            ('from_ucs1', 'METH_O',
             """
             char* p;
             Py_ssize_t size;
             if (PyBytes_AsStringAndSize(args, &p, &size) < 0)
                return NULL;
             return PyUnicode_FromKindAndData(PyUnicode_1BYTE_KIND, p, size);
             """),
            ('from_ucs2', 'METH_O',
             """
             char* p;
             Py_ssize_t size;
             if (PyBytes_AsStringAndSize(args, &p, &size) < 0)
                return NULL;
             return PyUnicode_FromKindAndData(PyUnicode_2BYTE_KIND, p, size/2);
             """),
            ('from_ucs4', 'METH_O',
             """
             char* p;
             Py_ssize_t size;
             if (PyBytes_AsStringAndSize(args, &p, &size) < 0)
                return NULL;
             return PyUnicode_FromKindAndData(PyUnicode_4BYTE_KIND, p, size/4);
             """)])
        res = module.from_ucs1(b'spam')
        assert res == 'spam'
        s = "späm"
        b = s.encode('utf-16')[2:]  # Skip the BOM
        s2 = module.from_ucs2(b)
        assert module.from_ucs2(b) == s
        s = "x\N{PILE OF POO}x"
        b = s.encode('utf-32')[4:]  # Skip the BOM
        assert module.from_ucs4(b) == s
        # Issue 3165
        b = b'\x00\xd8\x00\x00'
        for func, ret in zip([module.from_ucs4, module.from_ucs2],
                        [['0xd800'], ['0xd800', '0x0']]):
            s = func(b)
            assert isinstance(s, str)
            h = [hex(ord(x)) for x in s]
            assert h == ret, '%s, %s' %(h, ret)

        # issue 5525: 2BYTE_KIND must copy the UCS-2 code units verbatim,
        # not UTF-16 decode them (no BOM handling, no byte swapping, no
        # surrogate pairing)
        import struct
        def ucs2(units):
            data = b''.join(struct.pack('=H', u) for u in units)
            s = module.from_ucs2(data)
            return [hex(ord(c)) for c in s]
        assert ucs2([0xFEFF, 0x0061]) == ['0xfeff', '0x61']
        assert ucs2([0xFFFE, 0x0061]) == ['0xfffe', '0x61']
        assert ucs2([0xD83D, 0xDE00]) == ['0xd83d', '0xde00']

    def test_substring(self):
        module = self.import_extension('foo', [
            ("slice_start", "METH_VARARGS",
             '''
             PyObject* text;
             Py_ssize_t start, length;
             if (!PyArg_ParseTuple(args, "On", &text, &start))
                return NULL;
             if (PyUnicode_READY(text) == -1) return NULL;
             if (!PyUnicode_1BYTE_DATA(text)) {
                // Don't segfault, just fail the test.
                Py_RETURN_NONE;
             }
             length = PyUnicode_GET_LENGTH(text);
             if (start > length) return PyLong_FromSsize_t(start);
             return PyUnicode_FromKindAndData(PyUnicode_KIND(text),
                 PyUnicode_1BYTE_DATA(text) + start*PyUnicode_KIND(text),
                 length-start);
             '''),
            ("compare", "METH_VARARGS",
             '''
             PyObject *uni;
             const char* s;
             int res;

             if (!PyArg_ParseTuple(args, "Uy", &uni, &s))
                 return NULL;

             res = PyUnicode_CompareWithASCIIString(uni, s);
             return PyLong_FromLong(res);
             '''),
            ("to_tuple", "METH_O",
            """
                int i, len = PyUnicode_GET_LENGTH(args);
                enum PyUnicode_Kind kind = PyUnicode_KIND(args);
                PyObject *retval = PyTuple_New(len);
                uint8_t * c = NULL;
                uint16_t * k = NULL;
                uint32_t * u = NULL;

                switch (kind) {
                    case PyUnicode_1BYTE_KIND:
                        c = PyUnicode_DATA(args);
                        for(i=0; i<len; i++)
                            PyTuple_SetItem(retval, i, PyLong_FromLong(c[i]));
                        break;
                    case PyUnicode_2BYTE_KIND:
                        k = PyUnicode_DATA(args);
                        for(i=0; i<len; i++)
                            PyTuple_SetItem(retval, i, PyLong_FromLong(k[i]));
                        break;
                    case PyUnicode_4BYTE_KIND:
                        u = PyUnicode_DATA(args);
                        for(i=0; i<len; i++)
                            PyTuple_SetItem(retval, i, PyLong_FromLong(u[i]));
                        break;
                    default:
                        Py_DECREF(retval);
                        PyErr_SetString(PyExc_RuntimeError, "unknown kind");
                        return NULL;
                        break;
                }
                return retval;
            """),
            ("is_compact_ascii", "METH_O",
            """
                int ret = PyUnicode_IS_COMPACT_ASCII(args);
                return PyLong_FromLong(ret);
            """),
            ("get_compact_data", "METH_O",
            """
                char * val = _PyUnicode_COMPACT_DATA(args);
                int len = PyUnicode_GET_LENGTH(args);
                return PyUnicode_FromStringAndSize(val, len);
            """),
            ])
        s = u'aАbБcСdД'
        assert module.slice_start(s, 2) == 'bБcСdД'
        # s = u'xx\N{PILE OF POO}'
        s = u'xx\U0001F4A9'
        assert module.slice_start(s, 2) == u'\U0001F4A9'

        assert module.compare("abc", b"abc") == 0
        assert module.compare("abd", b"abc") == 1
        assert module.compare("abb", b"abc") == -1
        assert module.compare("caf\xe9", b"caf\xe9") == 0
        assert module.compare("abc", b"ab") == 1
        assert module.compare("ab\0", b"ab") == 1
        assert module.compare("ab", b"abc") == -1
        assert module.compare("", b"abc") == -1
        assert module.compare("abc", b"") == 1

        for s in [u'000\x80', u'abc', u'späm', u'abcdefghij' *5 + 'z']:
            print(module.to_tuple(s), tuple([ord(x) for x in s]))
            assert module.to_tuple(s) == tuple([ord(x) for x in s])

        assert module.is_compact_ascii('abc')
        assert not module.is_compact_ascii(u'000\x80')
        assert module.get_compact_data('abc') == 'abc'

    def test_aswidecharstring(self):
        module = self.import_extension('foo', [
            ("aswidecharstring", "METH_O",
             '''
             PyObject *result;
             Py_ssize_t size;
             wchar_t *buffer;

             buffer = PyUnicode_AsWideCharString(args, &size);
             if (buffer == NULL)
                 return NULL;

             result = PyUnicode_FromWideChar(buffer, size + 1);
             PyMem_Free(buffer);
             if (result == NULL)
                 return NULL;
             return Py_BuildValue("(Nn)", result, size);
             '''),
            ("truncate", "METH_O",
             '''
             wchar_t buffer[5] = { 0 };

             if (PyUnicode_AsWideChar(args, buffer, 4) == -1)
                 return NULL;

             return PyUnicode_FromWideChar(buffer, -1);
             '''),
            ("make_wide", "METH_NOARGS",
             """
            #if defined(SIZEOF_WCHAR_T) && (SIZEOF_WCHAR_T == 4)
                const wchar_t wtext[2] = {(wchar_t)0x10ABCDu};
                size_t wtextlen = 1;
            #else
                const wchar_t wtext[3] = {(wchar_t)0xDBEAu, (wchar_t)0xDFCDu};
                size_t wtextlen = 2;
            #endif
                return PyUnicode_FromWideChar(wtext, wtextlen);
             """),
            ("make_utf8", "METH_NOARGS",
             """
            return PyUnicode_FromString("\\xf4\\x8a\\xaf\\x8d");
             """),
            ("sizeof_wchar", "METH_NOARGS",
             """
            return PyLong_FromSsize_t((Py_ssize_t)sizeof(wchar_t));
             """)])
        res = module.aswidecharstring("Caf\xe9")
        assert res == ("Caf\xe9\0", 4)

        # a codepoint outside the BMP needs a surrogate pair where
        # wchar_t is 2 bytes, so the length is not the number of codepoints
        s = "Caf\xe9\U0001F4A9"
        wlen = len(s) + (1 if module.sizeof_wchar() == 2 else 0)
        assert module.aswidecharstring(s) == (s + "\0", wlen)

        assert module.truncate("Caf\xe9") == "Caf\xe9"
        assert module.truncate("abcde") == "abcd"
        assert module.truncate("ab") == "ab"

        wide = module.make_wide()
        utf8 = module.make_utf8()
        print(repr(wide), repr(utf8))
        assert wide == utf8

    def test_invalid(self):
        m = self.import_module('_widechar')
        if m.get_sizeof_wchar() != 4:
            #pytest.skip('only for sizeof(wchar)==4')
            return
        exc = raises((SystemError, ValueError), m.test_widechar)
        assert 'character out of range' in str(exc.value), str(exc.value)

    def test_AsUTFNString(self):
        module = self.import_extension('foo', [
            ("asutf8", "METH_O", "return PyUnicode_AsUTF8String(args);"),
            ("asutf16", "METH_O", "return PyUnicode_AsUTF16String(args);"),
            ("asutf32", "METH_O", "return PyUnicode_AsUTF32String(args);"),
            ])
        u = u'sp\x09m\u1234\U00012345'
        s = module.asutf8(u)
        assert s == u.encode('utf-8')
        s = module.asutf16(u)
        assert s == u.encode('utf-16')
        s = module.asutf32(u)
        assert s == u.encode('utf-32')

    def test_lower_cython(self):
        # mimic exactly what cython does, without the extra checks
        import time
        module = self.import_extension('foo', [
            ("lower", "METH_O",
            """
                PyObject *p, *res, *tup;
                p = PyObject_GetAttrString(args, "lower");
                if (p == NULL) {
                    return NULL;
                }
                tup = PyTuple_New(0);
                Py_INCREF(tup);
                res = PyObject_Call(p, tup, NULL);
                Py_DECREF(tup);
                return res;
            """)])
        assert module.lower('ABC') == 'abc'
        try:
            time.tzset()
        except AttributeError:
            # only on posix
            pass
        tz1 = time.tzname[1]
        assert module.lower(tz1) == tz1.lower()

    def test_UnicodeNew(self):
        module = self.import_extension('unicodenew', [
            ("make", "METH_VARARGS",
            """
                long length = PyLong_AsLong(PyTuple_GetItem(args, 0));
                long unichr = PyLong_AsLong(PyTuple_GetItem(args, 1));

                PyObject *retval = PyUnicode_New(length, (Py_UCS4)unichr);
                if (unichr <= 255) {
                    Py_UCS1 *retbuf = PyUnicode_1BYTE_DATA(retval);
                    for (long i = 0; i < length; i++)
                        retbuf[i] = unichr;
                }
                else if (unichr <= 65535) {
                    Py_UCS2 *retbuf = PyUnicode_2BYTE_DATA(retval);
                    for (long i = 0; i < length; i++)
                        retbuf[i] = unichr;
                }
                else {
                    Py_UCS4 *retbuf = PyUnicode_4BYTE_DATA(retval);
                    for (long i = 0; i < length; i++)
                        retbuf[i] = unichr;
                }
                return retval;
            """),
            ])
        assert module.make(0, 32) == u''
        assert module.make(1, 32) == u' '
        assert module.make(5, 255) == u'\xff' * 5
        assert module.make(3, 0x1234) == u'\u1234' * 3
        assert module.make(7, 0x12345) == u'\U00012345' * 7

    def test_char_ops(self):
        module = self.import_extension('char_ops', [
            ("readchar", "METH_VARARGS",
            """
                PyObject *obj = PyTuple_GetItem(args, 0);
                Py_ssize_t indx = PyLong_AsLong(PyTuple_GetItem(args, 1));
                Py_UCS4 chr = PyUnicode_ReadChar(obj, indx);
                if (chr == (Py_UCS4)-1 || chr == (Py_UCS4)-2) {
                    return NULL;
                }
                return PyLong_FromLong(chr);
            """),
            ("writechar", "METH_VARARGS",
            """
                char *str;
                Py_ssize_t indx;
                int ch;
                if (!PyArg_ParseTuple(args, "sni", &str, &indx, &ch)) {
                    return NULL;
                }
                if (ch > (int)0xffff || ch < 0) {
                    PyErr_SetString(PyExc_OverflowError, "ch is out of bounds");
                    return NULL;
                }
                PyObject * newstr = PyUnicode_FromString(str);
                int ret = PyUnicode_WriteChar(newstr, indx, ch);
                if (ret < 0) {
                    Py_DECREF(newstr);
                    return NULL;
                }
                return newstr;
            """),
            ("findchar", "METH_VARARGS",
            """
                PyObject *uni;
                unsigned long ch;
                Py_ssize_t start, end, ret;
                int direction;
                if (!PyArg_ParseTuple(args, "Oknni", &uni, &ch, &start, &end, &direction)) {
                    return NULL;
                }
                ret = PyUnicode_FindChar(uni, (Py_UCS4)ch, start, end, direction);
                if (ret < 0 && PyErr_Occurred()) return NULL;
                return PyLong_FromSsize_t(ret);
            """),
            ])
        s = 'abcdef'
        assert module.readchar(s, 3) == ord(s[3])
        import sys
        if sys.implementation.name == 'pypy':
            # PyUnicode_FromString already built the interpreter-level
            # string, which is immutable, so the write cannot be seen
            raises(SystemError, module.writechar, s, 3, ord('z'))
        else:
            newstr = module.writechar(s, 3, ord('z'))
            assert newstr[3] == 'z'
            assert newstr[0] == 'a'
        indx = module.findchar(s, ord('z'), 0, -1, 0)
        assert indx == -1
        indx = module.findchar(s, ord('d'), 0, -1, 0)
        assert indx == 3
        assert module.findchar(s, 0xD800, 0, len(s), 1) == -1
        assert module.findchar(s, 0xDFFF, 0, len(s), 1) == -1
        assert module.findchar(s, 0x110000, 0, len(s), 1) == -1
        assert module.findchar('a\ud800b', 0xD800, 0, 3, 1) == 1
        assert module.findchar('a\U00012345b', 0x12345, 0, 3, -1) == 1 

    def test_subclass(self):
        module = self.import_extension('gcc', [
            ('is_ascii', "METH_O",
             '''
                if (!PyUnicode_Check(args)) {
                    Py_RETURN_FALSE;
                }
                if (PyUnicode_IS_ASCII(args)) {
                    Py_RETURN_TRUE;
                }
                Py_RETURN_FALSE;
             '''),
            ('is_compact', "METH_O",
             '''
                if (!PyUnicode_Check(args)) {
                    Py_RETURN_FALSE;
                }
                if (PyUnicode_IS_COMPACT(args)) {
                    Py_RETURN_TRUE;
                }
                Py_RETURN_FALSE;
             '''),
            ], prologue="""
                #include <Python.h>
                PyTypeObject PyUnicodeSubtype = {
                    PyVarObject_HEAD_INIT(NULL, 0)
                    "foo.unicode_",               /* tp_name*/
                    sizeof(PyUnicodeObject),      /* tp_basicsize*/
                    0                             /* tp_itemsize */
                    };

            """, more_init = '''
                PyUnicodeSubtype.tp_alloc = NULL;
                PyUnicodeSubtype.tp_free = NULL;

                PyUnicodeSubtype.tp_flags = Py_TPFLAGS_DEFAULT|Py_TPFLAGS_BASETYPE;
                PyUnicodeSubtype.tp_itemsize = sizeof(char);
                PyUnicodeSubtype.tp_base = &PyUnicode_Type;
                if (PyType_Ready(&PyUnicodeSubtype) < 0) INITERROR;
                PyModule_AddObject(mod, "subtype",
                                   (PyObject *)&PyUnicodeSubtype); 
            ''')

        a = module.subtype('abc')
        assert module.is_ascii(a) is True
        assert module.is_compact(a) is False

    def test_fromobject_ignores_str_override(self):
        # PyUnicode_FromObject on a str subtype must return a raw copy of
        # the underlying data -- like CPython's _PyUnicode_Copy -- and
        # must NOT go through the subtype's __str__/tp_str override.
        # numpy's np.str_ overrides tp_str to strip a trailing NUL (its
        # own legitimate behavior for the legacy fixed-width scalar) and
        # relies on PyUnicode_FromObject to hand back the untouched data
        # when using it as a generic "copy to plain str" utility; if
        # FromObject goes through __str__ instead, that NUL-stripping
        # leaks into contexts where it should not apply, corrupting data.
        module = self.import_extension('foo_str_override', [
           ("from_object", "METH_O",
            '''
                return PyUnicode_FromObject(args);
            '''),
            ], prologue="""
                PyTypeObject Weird_Type = {
                    PyVarObject_HEAD_INIT(NULL, 0)
                    "foo_str_override.Weird",
                    sizeof(PyUnicodeObject),
                    0
                };
                static PyObject *
                weird_str(PyObject *self) {
                    Py_ssize_t size;
                    const char *buf = PyUnicode_AsUTF8AndSize(self, &size);
                    if (buf == NULL) return NULL;
                    if (size > 0 && buf[size - 1] == 0) {
                        size--;
                    }
                    return PyUnicode_FromStringAndSize(buf, size);
                }
            """, more_init='''
                Weird_Type.tp_str = weird_str;
                Weird_Type.tp_flags = Py_TPFLAGS_DEFAULT | Py_TPFLAGS_BASETYPE;
                Weird_Type.tp_base = &PyUnicode_Type;
                if (PyType_Ready(&Weird_Type) < 0) INITERROR;
                PyModule_AddObject(mod, "Weird", (PyObject *)&Weird_Type);
            ''')
        w = module.Weird("q\x00")
        assert len(w) == 2
        # sanity check: __str__ itself really does strip the trailing NUL
        assert len(str(w)) == 1
        # but FromObject must give back the raw, untouched data
        copy = module.from_object(w)
        assert len(copy) == 2
        assert copy == "q\x00"

    def test_fsconverter(self):
        module = self.import_extension("foo", [
            ('fsdecoder', "METH_O",
             """
                PyObject *result = Py_None;
                int ret;
                Py_INCREF(result);
                Py_INCREF(result);
                if (args == Py_None) {
                    ret = PyUnicode_FSDecoder(NULL, &result);
                    if (ret != 1)
                        return PyLong_FromLong(ret);
                }
                else
                    ret = PyUnicode_FSDecoder(args, &result);
                if (ret == 0)
                    return NULL;
                if (ret == 1)
                    return Py_None;
                if (ret != Py_CLEANUP_SUPPORTED)
                    return NULL;
                return result;
             """),
            ('fsconverter', "METH_O",
             """
                PyObject *result = Py_None;
                int ret;
                Py_INCREF(result);
                Py_INCREF(result);
                if (args == Py_None) {
                    ret = PyUnicode_FSDecoder(NULL, &result);
                    if (ret != 1)
                        return PyLong_FromLong(ret);
                }
                else
                    ret = PyUnicode_FSConverter(args, &result);
                if (ret == 0)
                    return NULL;
                if (ret == 1)
                    return Py_None;
                if (ret != Py_CLEANUP_SUPPORTED)
                    return NULL;
                return result;
             """)])
        
        assert module.fsdecoder(None) is None
        assert module.fsconverter(None) is None
        # Input is bytes
        assert module.fsdecoder(b"test") == "test"
        assert module.fsconverter(b"test") == b"test"

        # Input is unicode
        assert module.fsdecoder("test") == "test"
        assert module.fsconverter("test") == b"test"

        # Input has __fspath__, returns str
        class pathlike_str(object):
            def __fspath__(self):
                return "test"

        inpt = pathlike_str()
        assert module.fsdecoder(inpt) == "test"
        assert module.fsconverter(inpt) == b"test"

        # Input is invalid
        with raises(TypeError):
            module.fsconverter(42)

    def test_cython_unicode_tests(self):
        module = self.import_extension("foo", [
            ('encoderaw', "METH_O",
             """
                return PyUnicode_AsRawUnicodeEscapeString(args);
             """),
            ('decoderaw', "METH_O",
            """
                char* as_c_string;
                Py_ssize_t size;
                if (PyBytes_AsStringAndSize(args, &as_c_string, &size) < 0) {
                    return NULL;
                }
                return PyUnicode_DecodeRawUnicodeEscape(as_c_string, size, NULL);
            """),
            ('encode', "METH_O",
             """
                return PyUnicode_AsUnicodeEscapeString(args);
             """),
            ('decode', "METH_O",
            """
                char* as_c_string;
                Py_ssize_t size;
                if (PyBytes_AsStringAndSize(args, &as_c_string, &size) < 0) {
                    return NULL;
                }
                return PyUnicode_DecodeUnicodeEscape(as_c_string, size, NULL);
            """),
        ])
        
        x = u'\U00100000'
        y = module.decoderaw(module.encoderaw(x))
        assert y == x
 
        x = b'\U00100000'
        y = module.encoderaw(module.decoderaw(x))
        assert y == x
 
        x = b'\U00010000'
        y = module.encoderaw(module.decoderaw(x))
        assert y == x

        try:
            module.decoderaw(br'\U11111111')
        except UnicodeDecodeError as e:
            assert e.start == 0
            assert e.end == 10
        else:
            assert False, "Should have raised UnicodeDecodeError"

        x = u'\U00100000'
        y = module.decode(module.encode(x))
        assert y == x

        x = b'a\\tb\\n\\u674f'
        y = module.encode(module.decode(x))
        assert y == x

        raises(ValueError, module.decode, br'\x1')

    def test_c_tuple_releases_items(self):
        # A tuple that only C code has seen must not be handed to the
        # interpreter: its items would then stay alive until the next
        # collection, not until the tuple is decref'ed.
        module = self.import_extension('foo', [
            ("join", "METH_VARARGS",
             """
             Py_ssize_t before = Py_REFCNT(PyTuple_GET_ITEM(args, 1));
             int ok = 1;
             PyObject *res;
             PyObject *tup = c_tuple(PyTuple_GET_ITEM(args, 1));
             if (tup == NULL)
                 return NULL;
             res = PyUnicode_Join(PyTuple_GET_ITEM(args, 0), tup);
             ok = ok && res != NULL
                     && PyUnicode_Compare(res, PyTuple_GET_ITEM(args, 1)) == 0;
             Py_XDECREF(res);
             return c_tuple_done(tup, PyTuple_GET_ITEM(args, 1), before, ok);
             """),
            ("format", "METH_VARARGS",
             """
             Py_ssize_t before = Py_REFCNT(PyTuple_GET_ITEM(args, 1));
             int ok = 1;
             PyObject *res;
             PyObject *tup = c_tuple(PyTuple_GET_ITEM(args, 1));
             if (tup == NULL)
                 return NULL;
             res = PyUnicode_Format(PyTuple_GET_ITEM(args, 0), tup);
             ok = ok && res != NULL
                     && PyUnicode_Compare(res, PyTuple_GET_ITEM(args, 1)) == 0;
             Py_XDECREF(res);
             return c_tuple_done(tup, PyTuple_GET_ITEM(args, 1), before, ok);
             """),
        ], prologue='''
            static PyObject *
            c_tuple(PyObject *item)
            {
                /* a tuple that only C code has seen */
                PyObject *tup = PyTuple_New(1);
                if (tup != NULL) {
                    Py_INCREF(item);
                    PyTuple_SET_ITEM(tup, 0, item);
                }
                return tup;
            }
            static PyObject *
            c_tuple_done(PyObject *tup, PyObject *item, Py_ssize_t before,
                         int ok)
            {
                /* the tuple must release item now, not at the next
                   collection: return the change in its refcount */
                Py_DECREF(tup);
                if (PyErr_Occurred())
                    return NULL;
                if (!ok) {
                    PyErr_SetString(PyExc_AssertionError, "wrong result");
                    return NULL;
                }
                return PyLong_FromSsize_t(Py_REFCNT(item) - before);
            }
            ''')
        assert module.join(u', ', u'only item') == 0
        assert module.format(u'%s', u'only item') == 0

 
class TestUnicode(BaseApiTest):
    def test_unicodeobject(self, space):
        encoding = rffi.charp2str(PyUnicode_GetDefaultEncoding(space, ))
        w_default_encoding = space.call_function(
            space.sys.get('getdefaultencoding')
        )
        assert encoding == space.unwrap(w_default_encoding)

    def test_AsEncoded(self, space):
        utf_8 = rffi.str2charp('utf-8')
        encoded = PyUnicode_AsEncodedString(space, space.wrap(u'späm'),
                                                utf_8, None)
        assert space.unwrap(encoded) == 'sp\xc3\xa4m'
        encoded_obj = PyUnicode_AsEncodedObject(space, space.wrap(u'späm'),
                                                utf_8, None)
        assert space.eq_w(encoded, encoded_obj)
        one = space.newint(1)
        with raises_w(space, TypeError):
            PyUnicode_AsEncodedString(
                space, space.newtuple([one, one, one]), None, None)
        with raises_w(space, TypeError):
            PyUnicode_AsEncodedString(space, space.newbytes(''), None, None)
        ascii = rffi.str2charp('ascii')
        replace = rffi.str2charp('replace')
        encoded = PyUnicode_AsEncodedString(space, space.wrap(u'späm'),
                                                ascii, replace)
        assert space.unwrap(encoded) == 'sp?m'
        rffi.free_charp(utf_8)
        rffi.free_charp(replace)
        rffi.free_charp(ascii)

        buf = rffi.unicode2wcharp(u"12345")
        PyUnicode_AsWideChar(space, space.wrap(u'longword'), buf, 5)
        assert rffi.wcharp2unicode(buf) == 'longw'
        PyUnicode_AsWideChar(space, space.wrap(u'a'), buf, 5)
        assert rffi.wcharp2unicode(buf) == 'a'
        rffi.free_wcharp(buf)

    def test_fromstring(self, space):
        s = rffi.str2charp(u'sp\x09m'.encode("utf-8"))
        w_res = PyUnicode_FromString(space, s)
        assert space.utf8_w(w_res) == u'sp\x09m'.encode("utf-8")

        res = PyUnicode_FromStringAndSize(space, s, 4)
        w_res = from_ref(space, res)
        decref(space, res)
        assert space.utf8_w(w_res) == u'sp\x09m'.encode("utf-8")
        rffi.free_charp(s)

    def test_internfromstring(self, space):
        with rffi.scoped_str2charp('foo') as s:
            w_res = PyUnicode_InternFromString(space, s)
            assert space.unwrap(w_res) == u'foo'
            w_res2 = PyUnicode_InternFromString(space, s)
            assert w_res is w_res2

    def test_unicode_resize(self, space):
        py_uni = _new_compact_unicode(space, 10, 0x61)
        ar = lltype.malloc(PyObjectP.TO, 1, flavor='raw')
        data = cts.cast('char *', get_data(py_uni))
        data[0] = 'a'
        data[1] = 'b'
        data[2] = 'c'
        ar[0] = rffi.cast(PyObject, py_uni)
        PyUnicode_Resize(space, ar, 3)
        py_uni = ar[0]
        assert get_len(py_uni) == 3
        data = cts.cast('char *', get_data(py_uni))
        assert data[1] == 'b'
        assert data[3] == '\x00'
        # the same for growing
        PyUnicode_Resize(space, ar, 10)
        py_uni = ar[0]
        assert get_len(py_uni) == 10
        data = cts.cast('char *', get_data(py_uni))
        assert data[1] == 'b'
        assert data[10] == '\x00'
        decref(space, ar[0])
        lltype.free(ar, flavor='raw')

    def test_AsUTF8String(self, space):
        w_u = space.wrap(u'sp\x09m\u1234')
        w_res = PyUnicode_AsUTF8String(space, w_u)
        assert space.type(w_res) is space.w_bytes
        assert space.unwrap(w_res) == 'sp\tm\xe1\x88\xb4'

    def test_AsUTF16String(self, space):
        u = u'sp\x09m\u1234\U00012345'
        w_u = space.wrap(u)
        w_res = PyUnicode_AsUTF16String(space, w_u)
        assert space.type(w_res) is space.w_bytes
        assert space.unwrap(w_res) == u.encode('utf-16')

    def test_AsUTF32String(self, space):
        u = u'sp\x09m\u1234\U00012345'
        w_u = space.wrap(u)
        w_res = PyUnicode_AsUTF32String(space, w_u)
        assert space.type(w_res) is space.w_bytes
        assert space.unwrap(w_res) == u.encode('utf-32')

    def test_decode_utf8(self, space):
        u = rffi.str2charp(u'sp\x134m'.encode("utf-8"))
        w_u = PyUnicode_DecodeUTF8(space, u, 5, None)
        assert space.type(w_u) is space.w_unicode
        assert space.utf8_w(w_u) == u'sp\x134m'.encode("utf-8")

        w_u = PyUnicode_DecodeUTF8(space, u, 2, None)
        assert space.type(w_u) is space.w_unicode
        assert space.utf8_w(w_u) == 'sp'
        rffi.free_charp(u)

    def test_encode_utf8(self, space):
        u = rffi.unicode2wcharp(u'sp\x09m')
        w_b = PyUnicode_EncodeUTF8(space, u, 4, None)
        assert space.type(w_b) is space.w_bytes
        assert space.bytes_w(w_b) == u'sp\x09m'.encode('utf-8')
        rffi.free_wcharp(u)

    def test_encode_decimal(self, space):
        with rffi.scoped_unicode2wcharp(u' (12, 35 ABC)') as u:
            with rffi.scoped_alloc_buffer(20) as buf:
                res = PyUnicode_EncodeDecimal(space, u, 13, buf.raw, None)
                s = rffi.charp2str(buf.raw)
        assert res == 0
        assert s == ' (12, 35 ABC)'

        with rffi.scoped_unicode2wcharp(u' (12, \u1234\u1235)') as u:
            with rffi.scoped_alloc_buffer(20) as buf:
                with pytest.raises(OperationError):
                    PyUnicode_EncodeDecimal(space, u, 9, buf.raw, None)

        with rffi.scoped_unicode2wcharp(u' (12, \u1234\u1235)') as u:
            with rffi.scoped_alloc_buffer(20) as buf:
                with rffi.scoped_str2charp("replace") as errors:
                    res = PyUnicode_EncodeDecimal(space, u, 9, buf.raw,
                                                      errors)
                s = rffi.charp2str(buf.raw)
        assert res == 0
        assert s == " (12, ??)"

        with rffi.scoped_unicode2wcharp(u'12\u1234') as u:
            with rffi.scoped_alloc_buffer(20) as buf:
                with rffi.scoped_str2charp("xmlcharrefreplace") as errors:
                    res = PyUnicode_EncodeDecimal(space, u, 3, buf.raw,
                                                      errors)
                s = rffi.charp2str(buf.raw)
        assert res == 0
        assert s == "12&#4660;"

    def test_encode_fsdefault(self, space):
        w_u = space.wrap(u'späm')
        try:
            w_s = PyUnicode_EncodeFSDefault(space, w_u)
        except (OperationError, UnicodeEncodeError):
            py.test.skip("Requires a unicode-aware fsencoding")
        with rffi.scoped_str2charp(space.bytes_w(w_s)) as encoded:
            w_decoded = PyUnicode_DecodeFSDefaultAndSize(space, encoded, space.len_w(w_s))
            assert space.eq_w(w_decoded, w_u)
            w_decoded = PyUnicode_DecodeFSDefault(space, encoded)
            assert space.eq_w(w_decoded, w_u)


    def test_locale(self, space):
        # Input is char *
        with rffi.scoped_str2charp('test') as test:
            with rffi.scoped_str2charp('strict') as errors:
                w_ret = PyUnicode_DecodeLocale(space, test, errors)
                assert space.utf8_w(w_ret) == 'test'
            with rffi.scoped_str2charp('surrogateescape') as errors:
                w_ret = PyUnicode_DecodeLocale(space, test, errors)
                assert space.utf8_w(w_ret) == 'test'

        # Input is w_unicode
        w_input = space.newtext("test", 4)
        with rffi.scoped_str2charp('strict') as errors:
            w_ret = PyUnicode_EncodeLocale(space, w_input, errors)
            assert space.bytes_w(w_ret) == b'test'
        with rffi.scoped_str2charp(None) as errors:
            w_ret = PyUnicode_EncodeLocale(space, w_input, errors)
            assert space.bytes_w(w_ret) == b'test'
        with rffi.scoped_str2charp('surrogateescape') as errors:
            w_ret = PyUnicode_EncodeLocale(space, w_input, errors)
            assert space.bytes_w(w_ret) == b'test'
        # 'errors' is invalid
        with rffi.scoped_str2charp('something else') as errors:
            with pytest.raises(OperationError):
                PyUnicode_EncodeLocale(space, w_input, errors)


    def test_IS(self, space):
        from pypy.module.cpyext.unicodeobject import (_PyUnicode_IsAlpha,
            _PyUnicode_IsDecimalDigit, _PyUnicode_IsDigit, _PyUnicode_IsNumeric,
            _PyUnicode_IsLowercase, _PyUnicode_IsUppercase,
            _PyUnicode_IsTitlecase)
        assert not _PyUnicode_IsAlpha(space, ord('0'))
        assert _PyUnicode_IsAlpha(space, ord('a'))
        assert not _PyUnicode_IsAlpha(space, ord('+'))

        assert _PyUnicode_IsDecimalDigit(space, ord(u'\u0660'))
        assert not _PyUnicode_IsDecimalDigit(space, ord('a'))
        assert _PyUnicode_IsDigit(space, ord('9'))
        assert not _PyUnicode_IsDigit(space, ord('@'))
        assert _PyUnicode_IsNumeric(space, ord('9'))
        assert not _PyUnicode_IsNumeric(space, ord('@'))

        assert _PyUnicode_IsLowercase(space, ord('\xdf')) # sharp s
        assert _PyUnicode_IsUppercase(space, ord('\xde')) # capital thorn
        assert _PyUnicode_IsLowercase(space, ord('a'))
        assert not _PyUnicode_IsUppercase(space, ord('a'))
        assert not _PyUnicode_IsTitlecase(space, ord('\xce'))
        assert _PyUnicode_IsTitlecase(space,
            ord(u'\N{LATIN CAPITAL LETTER L WITH SMALL LETTER J}'))

    def test_TOLOWER(self, space):
        from pypy.module.cpyext.unicodeobject import _PyUnicode_ToLowercase
        assert _PyUnicode_ToLowercase(space, ord(u'�') == ord(u'�'))
        assert _PyUnicode_ToLowercase(space, ord(u'�') == ord(u'�'))

    def test_TOUPPER(self, space):
        from pypy.module.cpyext.unicodeobject import _PyUnicode_ToUppercase
        assert _PyUnicode_ToUppercase(space, ord(u'�') == ord(u'�'))
        assert _PyUnicode_ToUppercase(space, ord(u'�') == ord(u'�'))

    def test_TOTITLE(self, space):
        from pypy.module.cpyext.unicodeobject import _PyUnicode_ToTitlecase
        assert _PyUnicode_ToTitlecase(space, ord('/') == ord('/'))

    def test_TODECIMAL(self, space):
        from pypy.module.cpyext.unicodeobject import _PyUnicode_ToDecimalDigit
        assert _PyUnicode_ToDecimalDigit(space, ord('6')) == 6
        assert _PyUnicode_ToDecimalDigit(space, ord('A')) == -1

    def test_TODIGIT(self, space):
        from pypy.module.cpyext.unicodeobject import _PyUnicode_ToDigit
        assert _PyUnicode_ToDigit(space, ord('6')) == 6
        assert _PyUnicode_ToDigit(space, ord('A')) == -1

    def test_transform_decimal(self, space):
        def transform_decimal(s):
            with rffi.scoped_unicode2wcharp(s) as u:
                return space.unwrap(
                    PyUnicode_TransformDecimalToASCII(space, u, len(s)))
        assert isinstance(transform_decimal(u'123'), unicode)
        assert transform_decimal(u'123') == u'123'
        assert transform_decimal(u'\u0663.\u0661\u0664') == u'3.14'
        assert transform_decimal(u"\N{EM SPACE}3.14\N{EN SPACE}") == (
            u"\N{EM SPACE}3.14\N{EN SPACE}")
        assert transform_decimal(u'123\u20ac') == u'123\u20ac'

    def test_fromobject(self, space):
        w_u = space.wrap(u'a')
        assert PyUnicode_FromObject(space, w_u) is w_u
        with raises_w(space, TypeError):
            PyUnicode_FromObject(space, space.newbytes('test'))
        with raises_w(space, TypeError):
            PyUnicode_FromObject(space, space.newint(42))


    def test_decode(self, space):
        b_text = rffi.str2charp('caf\x82xx')
        b_encoding = rffi.str2charp('cp437')
        b_errors = rffi.str2charp('strict')
        assert space.text_w(PyUnicode_Decode(
            space, b_text, 4, b_encoding, b_errors)).decode('utf8') == u'caf\xe9'
        assert (space.text_w(
            PyUnicode_Decode(space, b_text, 4, b_encoding, None)) ==
            u'caf\xe9'.encode("utf-8"))

        w_text = PyUnicode_FromEncodedObject(space, space.newbytes("test"), b_encoding, None)
        assert space.isinstance_w(w_text, space.w_unicode)
        assert space.utf8_w(w_text) == "test"

        with raises_w(space, TypeError):
            PyUnicode_FromEncodedObject(space, space.wrap(u"test"),
                                        b_encoding, None)
        with raises_w(space, TypeError):
            PyUnicode_FromEncodedObject(space, space.wrap(1), b_encoding, None)
        with raises_w(space, TypeError):
            PyUnicode_FromEncodedObject(space, space.newlist([]), b_encoding, None)
        with raises_w(space, SystemError):
            PyUnicode_FromEncodedObject(space, None, b_encoding, None)
        w_text = PyUnicode_FromEncodedObject(space, space.newbytearray([]),
                                             b_encoding, None)
        assert space.utf8_w(w_text) == ""
        w_text = PyUnicode_FromEncodedObject(
            space, space.call_function(space.w_bytearray, space.newbytes("caf\xc3\xa9")),
            None, None)
        assert space.utf8_w(w_text) == "caf\xc3\xa9"

        rffi.free_charp(b_text)
        rffi.free_charp(b_encoding)

    def test_decode_null_encoding(self, space):
        null_charp = lltype.nullptr(rffi.CCHARP.TO)
        u_text = u'abcdefg'
        s_text = space.bytes_w(PyUnicode_AsEncodedString(space, space.wrap(u_text), null_charp, null_charp))
        b_text = rffi.str2charp(s_text)
        assert (space.utf8_w(PyUnicode_Decode(
            space, b_text, len(s_text), null_charp, null_charp)) ==
            u_text.encode("utf-8"))
        with raises_w(space, TypeError):
            PyUnicode_FromEncodedObject(
                space, space.wrap(u_text), null_charp, None)
        assert space.text_w(PyUnicode_FromEncodedObject(
            space, space.newbytes(s_text), null_charp, None)) == u_text
        rffi.free_charp(b_text)

    def test_mbcs(self, space):
        if sys.platform != 'win32':
            py.test.skip("mcbs encoding only exists on Windows")
        unichars = u"abc"
        wbuf = rffi.unicode2wcharp(unichars)
        try:
            w_bytes = PyUnicode_EncodeMBCS(space, wbuf, 3, None)
        finally:
            rffi.free_wcharp(wbuf)
        assert space.type(w_bytes) is space.w_bytes
        assert space.bytes_w(w_bytes) == b"abc"

    def test_codepage(self, space):
        if sys.platform != 'win32':
            py.test.skip("codepage encoding only exists on Windows")
        chars = "abc"
        w_obj = space.newtext(chars)
        w_bytes = PyUnicode_EncodeCodePage(space, 932, w_obj, None)
        assert space.type(w_bytes) is space.w_bytes
        assert space.bytes_w(w_bytes) == b"abc"

    def test_escape(self, space):
        def test(ustr):
            w_ustr = space.wrap(ustr.decode('Unicode-Escape'))
            result = PyUnicode_AsUnicodeEscapeString(space, w_ustr)
            assert space.eq_w(space.newbytes(ustr), result)

        test('\\u674f\\u7f8e')
        test('\\u0105\\u0107\\u017c\\u017a')
        test('El Ni\\xf1o')

    def test_ascii(self, space):
        ustr = "abcdef"
        w_ustr = space.wrap(ustr.decode("ascii"))
        result = PyUnicode_AsASCIIString(space, w_ustr)
        assert space.eq_w(space.newbytes(ustr), result)
        with raises_w(space, UnicodeEncodeError):
            PyUnicode_AsASCIIString(space, space.wrap(u"abcd\xe9f"))

    def test_decode_utf16(self, space):
        def test(encoded, endian, realendian=None):
            encoded_charp = rffi.str2charp(encoded)
            strict_charp = rffi.str2charp("strict")
            if endian is not None:
                if endian < 0:
                    value = -1
                elif endian > 0:
                    value = 1
                else:
                    value = 0
                pendian = lltype.malloc(INTP_real.TO, 1, flavor='raw')
                pendian[0] = rffi.cast(rffi.INT_real, value)
            else:
                pendian = None

            w_ustr = PyUnicode_DecodeUTF16(space, encoded_charp, len(encoded), strict_charp, pendian)
            assert space.eq_w(space.call_method(w_ustr, 'encode', space.wrap('ascii')),
                              space.newbytes("abcd"))

            rffi.free_charp(encoded_charp)
            rffi.free_charp(strict_charp)
            if pendian:
                if realendian is not None:
                    assert rffi.cast(rffi.INT_real, realendian) == pendian[0]
                lltype.free(pendian, flavor='raw')

        test("\x61\x00\x62\x00\x63\x00\x64\x00", -1)
        if sys.byteorder == 'big':
            test("\x00\x61\x00\x62\x00\x63\x00\x64", None)
        else:
            test("\x61\x00\x62\x00\x63\x00\x64\x00", None)
        test("\x00\x61\x00\x62\x00\x63\x00\x64", 1)
        test("\xFE\xFF\x00\x61\x00\x62\x00\x63\x00\x64", 0, 1)
        test("\xFF\xFE\x61\x00\x62\x00\x63\x00\x64\x00", 0, -1)

    def test_decode_utf32(self, space):
        def test(encoded, endian, realendian=None):
            encoded_charp = rffi.str2charp(encoded)
            strict_charp = rffi.str2charp("strict")
            if endian is not None:
                if endian < 0:
                    value = -1
                elif endian > 0:
                    value = 1
                else:
                    value = 0
                pendian = lltype.malloc(INTP_real.TO, 1, flavor='raw')
                pendian[0] = rffi.cast(rffi.INT_real, value)
            else:
                pendian = None

            w_ustr = PyUnicode_DecodeUTF32(space, encoded_charp, len(encoded),
                                           strict_charp, pendian)
            assert space.eq_w(space.call_method(w_ustr, 'encode', space.wrap('ascii')),
                              space.newbytes("ab"))

            rffi.free_charp(encoded_charp)
            rffi.free_charp(strict_charp)
            if pendian:
                if realendian is not None:
                    assert rffi.cast(rffi.INT, realendian) == pendian[0]
                lltype.free(pendian, flavor='raw')

        test("\x61\x00\x00\x00\x62\x00\x00\x00", -1)

        if sys.byteorder == 'big':
            test("\x00\x00\x00\x61\x00\x00\x00\x62", None)
        else:
            test("\x61\x00\x00\x00\x62\x00\x00\x00", None)

        test("\x00\x00\x00\x61\x00\x00\x00\x62", 1)

        test("\x00\x00\xFE\xFF\x00\x00\x00\x61\x00\x00\x00\x62", 0, 1)

        # lone surrogate: an error in strict mode, U+FFFD with 'replace'
        encoded_charp = rffi.str2charp("\x3d\xd8\x00\x00")
        errors_charp = rffi.str2charp("strict")
        pendian = lltype.malloc(INTP_real.TO, 1, flavor='raw')
        pendian[0] = rffi.cast(rffi.INT_real, -1)
        with raises_w(space, UnicodeDecodeError):
            PyUnicode_DecodeUTF32(space, encoded_charp, 4, errors_charp, pendian)
        rffi.free_charp(errors_charp)
        errors_charp = rffi.str2charp("replace")
        w_ustr = PyUnicode_DecodeUTF32(space, encoded_charp, 4, errors_charp, pendian)
        assert space.utf8_w(w_ustr) == u'\ufffd'.encode('utf-8')
        rffi.free_charp(errors_charp)
        rffi.free_charp(encoded_charp)
        lltype.free(pendian, flavor='raw')
        test("\xFF\xFE\x00\x00\x61\x00\x00\x00\x62\x00\x00\x00", 0, -1)

    def test_compare(self, space):
        assert PyUnicode_Compare(space, space.wrap('a'), space.wrap('b')) == -1

    def test_concat(self, space):
        w_res = PyUnicode_Concat(space, space.wrap(u'a'), space.wrap(u'b'))
        assert space.utf8_w(w_res) == 'ab'

    def test_copy(self, space):
        w_x = space.wrap(u"abcd\u0660")
        count1 = space.int_w(space.len(w_x))
        target_chunk = lltype.malloc(rffi.CWCHARP.TO, count1, flavor='raw')
        x_chunk = lltype.malloc(rffi.CWCHARP.TO, count1 + 1, flavor='raw')
        PyUnicode_AsWideChar(space, as_pyobj(space, w_x), x_chunk, count1 + 1)

        Py_UNICODE_COPY(space, target_chunk, x_chunk, 4)
        w_y = space.wrap(rffi.wcharpsize2unicode(target_chunk, 4))

        assert space.eq_w(w_y, space.wrap(u"abcd"))

        size = count1
        Py_UNICODE_COPY(space, target_chunk, x_chunk, size)
        w_y = space.wrap(rffi.wcharpsize2unicode(target_chunk, size))

        assert space.eq_w(w_y, w_x)

        lltype.free(target_chunk, flavor='raw')
        lltype.free(x_chunk, flavor='raw')

    def test_ascii_codec(self, space):
        s = 'abcdefg'
        data = rffi.str2charp(s)
        NULL = lltype.nullptr(rffi.CCHARP.TO)
        w_u = PyUnicode_DecodeASCII(space, data, len(s), NULL)
        assert space.eq_w(w_u, space.wrap(u"abcdefg"))
        rffi.free_charp(data)

        s = 'abcd\xFF'
        data = rffi.str2charp(s)
        with raises_w(space, UnicodeDecodeError):
            PyUnicode_DecodeASCII(space, data, len(s), NULL)
        rffi.free_charp(data)

        uni = u'abcdefg'
        data = rffi.unicode2wcharp(uni)
        w_s = PyUnicode_EncodeASCII(space, data, len(uni), NULL)
        assert space.eq_w(space.newbytes("abcdefg"), w_s)
        rffi.free_wcharp(data)

        u = u'�bcd�fg'
        data = rffi.unicode2wcharp(u)
        with raises_w(space, UnicodeEncodeError):
            PyUnicode_EncodeASCII(space, data, len(u), NULL)
        rffi.free_wcharp(data)

    def test_latin1(self, space):
        s = 'abcdefg'
        data = rffi.str2charp(s)
        w_u = PyUnicode_DecodeLatin1(space, data, len(s),
                                     lltype.nullptr(rffi.CCHARP.TO))
        assert space.eq_w(w_u, space.wrap(u"abcdefg"))
        rffi.free_charp(data)

        uni = u'abcdefg'
        data = rffi.unicode2wcharp(uni)
        w_s = PyUnicode_EncodeLatin1(space, data, len(uni),
                                     lltype.nullptr(rffi.CCHARP.TO))
        assert space.eq_w(space.newbytes("abcdefg"), w_s)
        rffi.free_wcharp(data)

        ustr = "abcdef"
        w_ustr = space.wrap(ustr.decode("ascii"))
        result = PyUnicode_AsLatin1String(space, w_ustr)
        assert space.eq_w(space.newbytes(ustr), result)

    def test_format(self, space):
        w_format = space.wrap(u'hi %s')
        w_args = space.wrap((u'test',))
        w_formated = PyUnicode_Format(space, w_format, w_args)
        assert (space.utf8_w(w_formated) ==
                space.utf8_w(space.mod(w_format, w_args)))

    def test_join(self, space):
        w_sep = space.wrap(u'<sep>')
        w_seq = space.wrap([u'a', u'b'])
        w_joined = PyUnicode_Join(space, w_sep, w_seq)
        assert space.utf8_w(w_joined) == u'a<sep>b'.encode("utf-8")

    def test_fromordinal(self, space):
        w_char = PyUnicode_FromOrdinal(space, 65)
        assert space.utf8_w(w_char) == u'A'
        w_char = PyUnicode_FromOrdinal(space, 0)
        assert space.utf8_w(w_char) == u'\0'
        w_char = PyUnicode_FromOrdinal(space, 0xFFFF)
        assert space.utf8_w(w_char) == u'\uFFFF'.encode('utf-8')

    def test_replace(self, space):
        w_str = space.wrap(u"abababab")
        w_substr = space.wrap(u"a")
        w_replstr = space.wrap(u"z")
        assert u"zbzbabab" == space.utf8_w(
            PyUnicode_Replace(space, w_str, w_substr, w_replstr, 2))
        assert u"zbzbzbzb" == space.utf8_w(
            PyUnicode_Replace(space, w_str, w_substr, w_replstr, -1))

    def test_tailmatch(self, space):
        w_str = space.wrap(u"abcdef")
        # prefix match
        assert PyUnicode_Tailmatch(space, w_str, space.wrap("cde"), 2, 9, -1) == 1
        assert PyUnicode_Tailmatch(space, w_str, space.wrap("cde"), 2, 4, -1) == 0 # ends at 'd'
        assert PyUnicode_Tailmatch(space, w_str, space.wrap("cde"), 1, 6, -1) == 0 # starts at 'b'
        assert PyUnicode_Tailmatch(space, w_str, space.wrap("cdf"), 2, 6, -1) == 0
        # suffix match
        assert PyUnicode_Tailmatch(space, w_str, space.wrap("cde"), 1, 5,  1) == 1
        assert PyUnicode_Tailmatch(space, w_str, space.wrap("cde"), 3, 5,  1) == 0 # starts at 'd'
        assert PyUnicode_Tailmatch(space, w_str, space.wrap("cde"), 1, 6,  1) == 0 # ends at 'f'
        assert PyUnicode_Tailmatch(space, w_str, space.wrap("bde"), 1, 5,  1) == 0
        # type checks
        with raises_w(space, TypeError):
            PyUnicode_Tailmatch(space, w_str, space.wrap(3), 2, 10, 1)
        with raises_w(space, TypeError):
            PyUnicode_Tailmatch(
                space, space.wrap(3), space.wrap("abc"), 2, 10, 1)

    def test_count(self, space):
        w_str = space.wrap(u"abcabdab")
        assert PyUnicode_Count(space, w_str, space.wrap(u"ab"), 0, -1) == 2
        assert PyUnicode_Count(space, w_str, space.wrap(u"ab"), 0, 2) == 1
        assert PyUnicode_Count(space, w_str, space.wrap(u"ab"), -5, 30) == 2

    def test_find(self, space):
        w_str = space.wrap(u"abcabcd")
        assert PyUnicode_Find(space, w_str, space.wrap(u"c"), 0, 7, 1) == 2
        assert PyUnicode_Find(space, w_str, space.wrap(u"c"), 3, 7, 1) == 5
        assert PyUnicode_Find(space, w_str, space.wrap(u"c"), 0, 7, -1) == 5
        assert PyUnicode_Find(space, w_str, space.wrap(u"c"), 3, 7, -1) == 5
        assert PyUnicode_Find(space, w_str, space.wrap(u"c"), 0, 4, -1) == 2
        assert PyUnicode_Find(space, w_str, space.wrap(u"z"), 0, 4, -1) == -1

    def test_split(self, space):
        w_str = space.wrap(u"a\nb\nc\nd")
        assert "['a', 'b', 'c', 'd']" == space.unwrap(space.repr(
                PyUnicode_Split(space, w_str, space.wrap('\n'), -1)))
        assert r"['a', 'b', 'c\nd']" == space.unwrap(space.repr(
                PyUnicode_Split(space, w_str, space.wrap('\n'), 2)))
        assert r"['a', 'b', 'c d']" == space.unwrap(space.repr(
                PyUnicode_Split(space, space.wrap(u'a\nb  c d'), None, 2)))
        assert "['a', 'b', 'c', 'd']" == space.unwrap(space.repr(
                PyUnicode_Splitlines(space, w_str, 0)))
        assert r"['a\n', 'b\n', 'c\n', 'd']" == space.unwrap(space.repr(
                PyUnicode_Splitlines(space, w_str, 1)))

    def test_substring_api(self, space):
        w_str = space.wrap(u"abcd")
        assert space.unwrap(PyUnicode_Substring(space, w_str, 1, 3)) == u"bc"
        assert space.unwrap(PyUnicode_Substring(space, w_str, 0, 4)) == u"abcd"
        assert space.unwrap(PyUnicode_Substring(space, w_str, 0, 9)) == u"abcd"
        assert space.unwrap(PyUnicode_Substring(space, w_str, 1, 4)) == u"bcd"
        assert space.unwrap(PyUnicode_Substring(space, w_str, 2, 2)) == u""
        assert space.unwrap(PyUnicode_Substring(space, w_str, 5, 4)) == u""
        assert space.unwrap(PyUnicode_Substring(space, w_str, 5, 3)) == u""
        assert space.unwrap(PyUnicode_Substring(space, w_str, 4, 3)) == u""

    def test_Ready(self, space):
        def as_py_uni(val):
            typedescr = get_typedescr(space.w_unicode.layout.typedef)
            py_obj = typedescr.allocate(space, space.w_unicode, itemcount=len(val))
            w_obj = space.wrap(val)
            # canonicalizes the object via _readify
            unicode_attach(space, py_obj, w_obj)
            return py_obj

        py_str = as_py_uni(u'abc')  # ASCII
        assert get_kind(py_str) == 1
        assert get_ascii(py_str) == 1

        py_str = as_py_uni(u'café')  # latin1
        assert get_kind(py_str) == 1
        assert get_ascii(py_str) == 0

        py_str = as_py_uni(u'Росси́я')  # UCS2
        assert get_kind(py_str) == 2
        assert get_ascii(py_str) == 0

        py_str = as_py_uni(u'***\U0001f4a9***')  # UCS4
        assert get_kind(py_str) == 4
        assert get_ascii(py_str) == 0

    def test_as_ucs4(self, space):
        w_x = space.wrap(u"ab\u0660")
        count1 = space.int_w(space.len(w_x))
        x_chunk = PyUnicode_AsUCS4Copy(space, w_x)
        assert x_chunk[0] == ord('a')
        assert x_chunk[1] == ord('b')
        assert x_chunk[2] == 0x0660
        assert x_chunk[3] == 0
        Py_UCS4 = lltype.typeOf(x_chunk).TO.OF
        lltype.free(x_chunk, flavor='raw', track_allocation=False)

        target_chunk = lltype.malloc(rffi.CArray(Py_UCS4), 4, flavor='raw')
        target_chunk[3] = rffi.cast(Py_UCS4, 99999)
        x_chunk = PyUnicode_AsUCS4(space, w_x, target_chunk, 3, 0)
        assert x_chunk == target_chunk
        assert x_chunk[0] == ord('a')
        assert x_chunk[1] == ord('b')
        assert x_chunk[2] == 0x0660
        assert x_chunk[3] == 99999

        x_chunk[2] = rffi.cast(Py_UCS4, 77777)
        x_chunk = PyUnicode_AsUCS4(space, w_x, target_chunk, 4, 1)
        assert x_chunk == target_chunk
        assert x_chunk[0] == ord('a')
        assert x_chunk[1] == ord('b')
        assert x_chunk[2] == 0x0660
        assert x_chunk[3] == 0
        lltype.free(target_chunk, flavor='raw')

    def test_wide_as_ucs4(self, space):
        w_x = space.wrap(u'\U00100900')
        x_chunk = PyUnicode_AsUCS4Copy(space, w_x)
        assert x_chunk[0] == 0x00100900
        Py_UCS4 = lltype.typeOf(x_chunk).TO.OF
        lltype.free(x_chunk, flavor='raw', track_allocation=False)

        target_chunk = lltype.malloc(rffi.CArray(Py_UCS4), 1, flavor='raw')
        x_chunk = PyUnicode_AsUCS4(space, w_x, target_chunk, 1, 0)
        assert x_chunk == target_chunk
        assert x_chunk[0] == 0x00100900
        lltype.free(target_chunk, flavor='raw')
