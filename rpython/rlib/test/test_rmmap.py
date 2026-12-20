from rpython.tool.udir import udir
import contextlib, gc, os, sys, pytest
from rpython.rtyper.test.test_llinterp import interpret
from rpython.rtyper.lltypesystem import rffi, lltype
from rpython.rlib.rarithmetic import intmask, r_longlong
from rpython.rlib import rmmap as mmap
from rpython.rlib.rmmap import RTypeError, RValueError, alloc, free
from rpython.rlib.rmmap import madvise_free


class TestMMap:
    def setup_class(cls):
        cls.tmpname = str(udir.join('mmap-'))
    
    def test_page_size(self):
        def f():
            assert mmap.PAGESIZE > 0
            assert isinstance(mmap.PAGESIZE, int)

        interpret(f, [])
    
    def test_attributes(self):
        def f():
            assert isinstance(mmap.ACCESS_READ, int)
            assert isinstance(mmap.ACCESS_WRITE, int)
            assert isinstance(mmap.ACCESS_COPY, int)
            if os.name == "posix":
                assert isinstance(mmap.MAP_ANON, int)
                assert isinstance(mmap.MAP_ANONYMOUS, int)
                assert isinstance(mmap.MAP_PRIVATE, int)
                assert isinstance(mmap.MAP_SHARED, int)
                assert isinstance(mmap.PROT_EXEC, int)
                assert isinstance(mmap.PROT_READ, int)
                assert isinstance(mmap.PROT_WRITE, int)

        interpret(f, [])

    def test_file_size(self):
        if sys.platform == "win32":
            # mapping more than the file holds extends it on Windows, see
            # CPython's test_mmap.py: "we do not expect a ValueError"
            def func(no):
                m = mmap.mmap(no, 123)
                m.close()
        else:
            def func(no):
                try:
                    mmap.mmap(no, 123)
                except RValueError:
                    pass
                else:
                    raise Exception("didn't raise")

        f = open(self.tmpname + "a", "w+")

        f.write("c")
        f.flush()

        interpret(func, [f.fileno()])
        f.close()

    def test_create(self):
        f = open(self.tmpname + "b", "w+")
        
        f.write("c")
        f.flush()

        def func(no):
            m = mmap.mmap(no, 1)
            assert m.read(99) == "c"

        interpret(func, [f.fileno()])
        
        f.close()

    @pytest.mark.skipif("os.name != 'posix'")
    def test_unmap_range(self):
        f = open(self.tmpname + "-unmap-range", "w+")
        left, right, size = 100, 200, 500  # in pages

        f.write(size*4096*"c")
        f.flush()

        def func(no):
            m = mmap.mmap(no, size*4096)
            m.unmap_range(left*4096, (right-left)*4096)
            m.read(1)
            m.seek(right*4096)
            m.read(1)

            def in_map(m, offset):
                return rffi.ptradd(m.data, offset)
            def as_num(ptr):
                return rffi.cast(lltype.Unsigned, ptr)
            res = mmap.alloc_hinted(in_map(m, (left+right)/2 * 4096), 4096)
            if res == rffi.cast(mmap.PTR, -1):
                return -1
            assert as_num(in_map(m, left*4096)) <= as_num(res) < as_num(in_map(m, right*4096))
            return 0
        if interpret(func, [f.fileno()]) == -1:
            pytest.skip("mmap() with PROT_EXEC|PROT_WRITE failed")
        f.close()

    def test_close(self):
        f = open(self.tmpname + "c", "w+")
        
        f.write("c")
        f.flush()

        def func(no):
            m = mmap.mmap(no, 1)
            m.close()
            try:
                m.check_valid()
            except RValueError:
                pass
            else:
                raise Exception("Did not raise")
        interpret(func, [f.fileno()])
        f.close()

    def test_read_byte(self):
        f = open(self.tmpname + "d", "w+")

        f.write("c")
        f.flush()

        def func(no):
            m = mmap.mmap(no, 1)
            assert m.read_byte() == "c"
            try:
                m.read_byte()
            except RValueError:
                pass
            else:
                raise Exception("Did not raise")
            m.close()
        interpret(func, [f.fileno()])
        f.close()

    def test_readline(self):
        import os
        f = open(self.tmpname + "e", "w+")

        f.write("foo\n")
        f.flush()

        def func(no):
            m = mmap.mmap(no, 4)
            if os.name == "nt":
                # windows replaces \n with \r. it's time to change to \n only MS!
                assert m.readline() == "foo\r"
            elif os.name == "posix":
                assert m.readline() == "foo\n"
            assert m.readline() == ""
            m.close()

        interpret(func, [f.fileno()])
        f.close()

    def test_read(self):
        f = open(self.tmpname + "f", "w+")
        
        f.write("foobar")
        f.flush()

        def func(no):
            m = mmap.mmap(no, 6)
            assert m.read(1) == "f"
            assert m.read(6) == "oobar"
            assert m.read(1) == ""
            m.close()

        interpret(func, [f.fileno()])
        f.close()

    def test_find_rfind(self):
        f = open(self.tmpname + "g", "w+")
        f.write("foobarfoobar\0")
        f.flush()
        m = mmap.mmap(f.fileno(), 13)

        for s1 in range(-20, 20):
            for e1 in range(-20, 20):
                expected = "foobarfoobar\0".find("ob", s1, e1)
                assert m.find("ob", s1, e1, False) == expected
                expected = "foobarfoobar\0".rfind("ob", s1, e1)
                assert m.find("ob", s1, e1, True) == expected

        m.close()
        f.close()

    def test_find(self):
        f = open(self.tmpname + "g", "w+")
        f.write("foobarfoobar\0")
        f.flush()

        def func(no):
            m = mmap.mmap(no, 12)
            assert m.find("\0", 0, 13) == -1    # no searching past the stop
            assert m.find("\0", 0, 13, True) == -1
            m.close()
            #
            m = mmap.mmap(no, 13)
            assert m.find("b", 0, 7) == 3
            assert m.find("z", 0, 7) == -1
            assert m.find("o", 11, 13) == -1
            assert m.find("ob", 0, 7) == 2
            assert m.find("\0", 0, 13) == 12
            assert m.find("o", 1, 4) == 1
            assert m.find("o", 2, 4) == 2
            assert m.find("o", 2, -4) == 2
            assert m.find("o", 8, -5) == -1
            m.close()

        func(f.fileno())
        interpret(func, [f.fileno()])
        f.close()

    def test_is_modifiable(self):
        f = open(self.tmpname + "h", "w+")
        
        f.write("foobar")
        f.flush()

        def func(no):
            m = mmap.mmap(no, 6, access=mmap.ACCESS_READ)
            try:
                m.check_writeable()
            except RTypeError:
                pass
            else:
                assert False
            try:
                m.check_resizeable()
            except RTypeError:
                pass
            else:
                assert False
            m.close()
        interpret(func, [f.fileno()])
        f.close()

    def test_seek(self):
        f = open(self.tmpname + "i", "w+")
        
        f.write("foobar")
        f.flush()

        def func(no):
            m = mmap.mmap(no, 6)
            m.seek(0)
            assert m.tell() == 0
            m.read(1)
            m.seek(1, 1)
            assert m.tell() == 2
            m.seek(0)
            m.seek(-1, 2)
            assert m.tell() == 5
            m.close()
        interpret(func, [f.fileno()])
        f.close()

    def test_write(self):
        f = open(self.tmpname + "j", "w+")

        f.write("foobar")
        f.flush()
        def func(no):
            m = mmap.mmap(no, 6, access=mmap.ACCESS_WRITE)
            assert m.write("ciao\n") == 5
            m.seek(0)
            assert m.read(6) == "ciao\nr"
            m.close()
        interpret(func, [f.fileno()])
        f.close()

    def test_write_byte(self):
        f = open(self.tmpname + "k", "w+")
        
        f.write("foobar")
        f.flush()

        def func(no):
            m = mmap.mmap(no, 6, access=mmap.ACCESS_READ)
            m = mmap.mmap(no, 6, access=mmap.ACCESS_WRITE)
            m.write_byte("x")
            m.seek(0)
            assert m.read(6) == "xoobar"
            m.close()
        interpret(func, [f.fileno()])
        f.close()

    def test_write_readonly(self):
        if os.name == "nt":
            pytest.skip("Needs PROT_READ")
        f = open(self.tmpname + "l", "w+")
        f.write("foobar")
        f.flush()
        m = mmap.mmap(f.fileno(), 6, prot=mmap.PROT_READ)
        pytest.raises(RTypeError, m.check_writeable)
        m.close()
        f.close()

    def test_write_without_protwrite(self):
        if sys.platform in ("win32", "darwin"):
            pytest.skip("Needs PROT_WRITE")
        f = open(self.tmpname + "l2", "w+")
        f.write("foobar")
        f.flush()
        m = mmap.mmap(f.fileno(), 6, prot=mmap.PROT_READ|mmap.PROT_EXEC)
        pytest.raises(RTypeError, m.check_writeable)
        pytest.raises(RTypeError, m.check_writeable)
        m.close()
        f.close()

    def test_size(self):
        f = open(self.tmpname + "l3", "w+")
        
        f.write("foobar")
        f.flush()

        def func(no):
            m = mmap.mmap(no, 5)
            assert m.file_size() == 6 # size of the underline file, not the mmap
            m.close()

        interpret(func, [f.fileno()])
        f.close()

    def test_tell(self):
        f = open(self.tmpname + "m", "w+")
        
        f.write("c")
        f.flush()

        def func(no):
            m = mmap.mmap(no, 1)
            assert m.tell() >= 0
            m.close()

        interpret(func, [f.fileno()])
        f.close()

    def test_move(self):
        f = open(self.tmpname + "o", "w+")
        
        f.write("foobar")
        f.flush()

        def func(no):
            m = mmap.mmap(no, 6, access=mmap.ACCESS_WRITE)
            m.move(1, 3, 3)
            assert m.read(6) == "fbarar"
            m.seek(0)
            m.move(1, 3, 2)
            a = m.read(6)
            assert a == "frarar"
            m.close()

        interpret(func, [f.fileno()])
        f.close()
    
    def test_resize(self):
        if ("darwin" in sys.platform) or ("freebsd" in sys.platform):
            pytest.skip("resize does not work under OSX or FreeBSD")
        
        import os
        
        f = open(self.tmpname + "p", "w+")
        f.write("foobar")
        f.flush()

        def func(no):
            m = mmap.mmap(no, 6, access=mmap.ACCESS_WRITE)
            f_size = os.fstat(no).st_size
            assert intmask(m.file_size()) == f_size == 6
            m.resize(10)
            f_size = os.fstat(no).st_size
            assert intmask(m.file_size()) == f_size == 10
            m.close()

        interpret(func, [f.fileno()])
        f.close()

    def test_len(self):
        
        f = open(self.tmpname + "q", "w+")
        f.write("foobar")
        f.flush()

        def func(no):
            m = mmap.mmap(no, 6)
            assert m.len() == 6
            m.close()

        interpret(func, [f.fileno()])
        f.close()
     
    def test_get_item(self):
        
        f = open(self.tmpname + "r", "w+")
        f.write("foobar")
        f.flush()

        def func(no):
            m = mmap.mmap(no, 6)
            assert m.getitem(0) == 'f'
            assert m.getitem(-1) == 'r'
        # sl = slice(1, 2)
        # assert m.get_item(sl) == 'o'
            m.close()

        interpret(func, [f.fileno()])
        f.close()
    
    def test_set_item(self):
        f = open(self.tmpname + "s", "w+")
        f.write("foobar")
        f.flush()

        def func(no):
            m = mmap.mmap(no, 6, access=mmap.ACCESS_WRITE)

            # def f(m): m[1:3] = u'xx'
            # pytest.raises(IndexError, f, m)
            # def f(m): m[1:4] = "zz"
            # pytest.raises(IndexError, f, m)
            # def f(m): m[1:6] = "z" * 6
            # pytest.raises(IndexError, f, m)
            # def f(m): m[:2] = "z" * 5
            # m[1:3] = 'xx'
            # assert m.read(6) == "fxxbar"
            # m.seek(0)
            m.setitem(0, 'x')
            assert m.getitem(0) == 'x'
            m.setitem(-6, 'y')
            data = m.read(6)
            assert data == "yoobar" # yxxbar with slice's stuff
            m.close()

        interpret(func, [f.fileno()])
        f.close()

    def test_double_close(self):
        f = open(self.tmpname + "s", "w+")
        f.write("foobar")
        f.flush()

        def func(no):
            m = mmap.mmap(no, 6, access=mmap.ACCESS_WRITE)
            m.close()
            m.close() # didn't explode

        interpret(func, [f.fileno()])
        f.close()

    def test_translated(self):
        from rpython.translator.c.test.test_genc import compile

        def func(no):
            m = mmap.mmap(no, 1)
            r = m.read_byte()
            m.close()
            return r

        compile(func, [int], gcpolicy='boehm')

    @pytest.mark.skipif("not mmap.has_madvise")
    def test_translated_madvise_bug(self):
        from rpython.translator.c.test.test_genc import compile

        def func():
            m = mmap.mmap(-1, 8096)
            m.madvise(mmap.MADV_NORMAL, 0, 8096)
            m.close()

        compile(func, [], gcpolicy='boehm')

    def test_windows_crasher_1(self):
        if sys.platform != "win32":
            pytest.skip("Windows-only test")
        def func():
            m = mmap.mmap(-1, 1000, tagname="foo")
            # same tagname, but larger size
            try:
                m2 = mmap.mmap(-1, 5000, tagname="foo")
                m2.getitem(4500)
            except WindowsError:
                pass
            m.close()
        interpret(func, [])

    def test_windows_crasher_2(self):
        if sys.platform != "win32":
            pytest.skip("Windows-only test")

        f = open(self.tmpname + "t", "w+")
        f.write("foobar")
        f.flush()

        f = open(self.tmpname + "t", "r+b")
        m = mmap.mmap(f.fileno(), 0)
        f.close()
        pytest.raises(WindowsError, m.resize, 0)
        pytest.raises(RValueError, m.getitem, 0)
        m.close()

    def test_resize_fails_if_mapping_held_elsewhere(self):
        if sys.platform != "win32":
            pytest.skip("Windows-only test")
        start_size = mmap.PAGESIZE * 2
        reduced_size = mmap.PAGESIZE
        f = open(self.tmpname + "u", "wb+")
        f.write(b"x" * start_size)
        f.flush()
        m1 = mmap.mmap(f.fileno(), start_size)
        m2 = mmap.mmap(f.fileno(), start_size)
        try:
            # on Windows only, SetEndOfFile fails with ERROR_USER_MAPPED_FILE
            # while m2 still holds a mapped view of the same file
            pytest.raises(OSError, m1.resize, reduced_size)
        finally:
            m2.close()
            m1.close()
            f.close()

    @contextlib.contextmanager
    def _windows_temp_file(self, path):
        completed = False
        try:
            yield
            completed = True
        finally:
            gc.collect()
            if os.path.exists(path):
                try:
                    os.unlink(path)
                except OSError:
                    if completed:
                        raise

    def _create_windows_sparse_file(self, path, size, markers):
        import ctypes
        import msvcrt
        FSCTL_SET_SPARSE = 0x000900C4
        f = open(path, "wb+")
        try:
            handle = msvcrt.get_osfhandle(f.fileno())
            bytes_ret = ctypes.c_ulong(0)
            ok = ctypes.windll.kernel32.DeviceIoControl(
                ctypes.c_void_p(handle), FSCTL_SET_SPARSE,
                None, 0, None, 0, ctypes.byref(bytes_ret), None)
            if not ok:
                f.close()
                if os.path.exists(path):
                    os.unlink(path)
                pytest.skip("NTFS sparse files not supported on test volume")
            f.seek(size - 1)
            f.write(b"\x00")
            for offset, data in markers:
                f.seek(offset)
                f.write(data)
            f.flush()
        finally:
            f.close()

    def test_windows_get_file_size_invalid_handle(self):
        if sys.platform != "win32":
            pytest.skip("Windows-only test")
        def func():
            try:
                mmap._get_file_size(mmap.INVALID_HANDLE)
            except WindowsError:
                return 1
            return 0
        pytest.raises(WindowsError, mmap._get_file_size, mmap.INVALID_HANDLE)
        assert interpret(func, []) == 1

    def test_windows_offset_equals_file_size(self):
        if sys.platform != "win32":
            pytest.skip("Windows-only test")
        path = self.tmpname + "eqsize"
        gran = mmap.ALLOCATIONGRANULARITY
        with open(path, "wb+") as f:
            f.write(b"x" * gran)
            f.flush()
        with self._windows_temp_file(path):
            def func(no, offset):
                try:
                    m = mmap.mmap(no, 0, offset=offset)
                except RValueError:
                    return 1
                m.close()
                return 0
            with open(path, "rb") as f:
                exc = pytest.raises(
                    RValueError, mmap.mmap, f.fileno(), 0, offset=gran)
                assert "greater than file size" in exc.value.message
                assert interpret(func, [f.fileno(), gran]) == 1

    def test_windows_large_file_over_2gb(self):
        if sys.platform != "win32":
            pytest.skip("Windows-only test")
        path = self.tmpname + "over2gb"
        file_size = r_longlong(0xC0010000)
        map_offset = r_longlong(0xC0000000)
        self._create_windows_sparse_file(
            path, file_size, [(map_offset, b"Z")])
        with self._windows_temp_file(path):
            def func(no):
                m = mmap.mmap(no, 0, offset=map_offset,
                              access=mmap.ACCESS_READ)
                try:
                    sz = m.file_size()
                    assert sz == file_size
                    assert m.len() == 0x10000
                    assert m.getitem(0) == "Z"
                    return sz
                finally:
                    m.close()
            with open(path, "rb") as f:
                assert func(f.fileno()) == file_size
                assert interpret(func, [f.fileno()]) == file_size

    def test_windows_large_file_over_4gb(self):
        if sys.platform != "win32":
            pytest.skip("Windows-only test")
        from rpython.translator.c.test.test_genc import compile
        path = self.tmpname + "over4gb"
        file_size = r_longlong(0x140010000)
        map_offset = r_longlong(0x140000000)
        resized_file_size = r_longlong(0x140020000)
        self._create_windows_sparse_file(
            path, file_size,
            [(map_offset, b"A"), (map_offset + 0xFFFF, b"B")])
        with self._windows_temp_file(path):
            def read_func(no):
                m = mmap.mmap(no, 0, offset=map_offset,
                              access=mmap.ACCESS_READ)
                try:
                    sz = m.file_size()
                    assert sz == file_size
                    assert m.len() == 0x10000
                    assert m.getitem(0) == "A"
                    assert m.getitem(0xFFFF) == "B"
                    return sz
                finally:
                    m.close()

            with open(path, "rb") as f:
                assert read_func(f.fileno()) == file_size
                assert interpret(read_func, [f.fileno()]) == file_size

            O_BINARY = getattr(os, "O_BINARY", 0)

            def resize_func(p):
                fd = os.open(p, os.O_RDWR | O_BINARY, 0o666)
                try:
                    m = mmap.mmap(fd, 0x10000, offset=map_offset,
                                  access=mmap.ACCESS_WRITE)
                    try:
                        assert m.file_size() == file_size
                        m.resize(0x20000)
                        assert m.file_size() == resized_file_size
                        assert m.len() == 0x20000
                        m.setitem(0x1FFFF, "C")
                    finally:
                        m.close()
                finally:
                    os.close(fd)
                return 0

            compiled_resize = compile(resize_func, [str])
            assert compiled_resize(path) == 0
            with open(path, "rb") as f:
                f.seek(map_offset + 0x1FFFF)
                assert f.read(1) == b"C"

    @pytest.mark.skipif("not mmap.has_madvise")
    def test_madvise(self):
        m = mmap.mmap(-1, 8096)
        m.madvise(mmap.MADV_NORMAL, 0, 8096)
        m.close()


@pytest.mark.skipif("sys.platform != 'darwin' or __import__('platform').machine() != 'arm64'")
def test_untranslated_alloc_mprotect_without_map_jit():
    import ctypes
    from rpython.rlib.rmmap import (enter_assembler_writing,
                                    leave_assembler_writing,
                                    c_pthread_jit_write_protect_np,
                                    _untranslated_jit_chunks)

    map_size = 16384
    data = alloc(map_size)
    addr = rffi.cast(lltype.Signed, data)

    def chunk_registered():
        for p, sz in _untranslated_jit_chunks:
            if rffi.cast(lltype.Signed, p) == addr:
                assert sz == map_size
                return True
        return False

    def write_insns(word0, word1):
        for i, word in enumerate((word0, word1)):
            for b in range(4):
                data[i * 4 + b] = chr((word >> (8 * b)) & 0xff)

    def invalidate_and_call():
        libc = ctypes.CDLL(None)
        libc.sys_icache_invalidate.argtypes = [ctypes.c_void_p, ctypes.c_size_t]
        libc.sys_icache_invalidate.restype = None
        libc.sys_icache_invalidate(addr, 8)
        return ctypes.CFUNCTYPE(ctypes.c_long)(addr)()

    try:
        assert chunk_registered()
        enter_assembler_writing()
        c_pthread_jit_write_protect_np(rffi.cast(rffi.INT, 1))
        write_insns(0xd2800540, 0xd65f03c0)  # mov x0, #42; ret
        leave_assembler_writing()
        assert invalidate_and_call() == 42

        enter_assembler_writing()
        write_insns(0xd2800560, 0xd65f03c0)  # mov x0, #43; ret
        leave_assembler_writing()
        assert invalidate_and_call() == 43
    finally:
        free(data, map_size)
    assert not chunk_registered()


@pytest.mark.skipif("sys.platform == 'darwin'", reason="needs entitlement")
def test_alloc_free():
    map_size = 65536
    data = alloc(map_size)

    for i in range(0, map_size, 171):
        data[i] = chr(i & 0xff)
    for i in range(0, map_size, 171):
        assert data[i] == chr(i & 0xff)
    madvise_free(data, map_size)
    free(data, map_size)

@pytest.mark.skipif("sys.platform == 'darwin'", reason="needs entitlement")
def test_compile_alloc_free():
    from rpython.translator.c.test.test_genc import compile

    fn = compile(test_alloc_free, [], gcpolicy='boehm')
    fn()

@pytest.mark.skipif("sys.platform != 'darwin' or __import__('platform').machine() != 'arm64'")
def test_compile_jit_writing_per_thread():
    # A enters, B enters, A leaves, B leaves: with a process-wide count
    # A's leave does not toggle, so A is left unable to execute JIT code
    from rpython.translator.c.test.test_genc import compile
    from rpython.translator.tool.cbuild import ExternalCompilationInfo
    from rpython.rlib import rthread
    from rpython.rlib.rmmap import (enter_assembler_writing,
                                    leave_assembler_writing)
    FUNC = lltype.Ptr(lltype.FuncType([], lltype.Signed))
    icache_invalidate = rffi.llexternal('sys_icache_invalidate',
        [rffi.VOIDP, rffi.SIZE_T], lltype.Void, _nowrapper=True,
        compilation_info=ExternalCompilationInfo(
            includes=['libkern/OSCacheControl.h']))

    class State:
        pass
    state = State()

    def thread_b():
        state.go_enter.acquire(True)
        enter_assembler_writing()
        state.b_entered.release()
        state.go_leave.acquire(True)
        leave_assembler_writing()
        state.b_done.release()

    def f():
        state.go_enter = rthread.allocate_lock()
        state.b_entered = rthread.allocate_lock()
        state.go_leave = rthread.allocate_lock()
        state.b_done = rthread.allocate_lock()
        for lock in [state.go_enter, state.b_entered,
                     state.go_leave, state.b_done]:
            lock.acquire(True)
        map_size = 16384
        data = alloc(map_size)
        rthread.start_new_thread(thread_b, ())

        enter_assembler_writing()
        for i, word in enumerate([0xd2800540, 0xd65f03c0]):  # mov x0, #42; ret
            for b in range(4):
                data[i * 4 + b] = chr((word >> (8 * b)) & 0xff)
        state.go_enter.release()
        state.b_entered.acquire(True)
        leave_assembler_writing()
        state.go_leave.release()
        state.b_done.acquire(True)

        icache_invalidate(rffi.cast(rffi.VOIDP, data), rffi.cast(rffi.SIZE_T, 8))
        res = rffi.cast(FUNC, data)()
        free(data, map_size)
        return res

    fn = compile(f, [], gcpolicy='boehm', thread=True)
    assert fn() == 42

@pytest.mark.skipif("sys.platform != 'darwin' or __import__('platform').machine() != 'arm64'")
def test_compile_jit_writing_after_fork():
    # macOS fork() hands the child the write-protect state saved at the
    # last context switch: get descheduled in write mode, leave in user
    # space, fork, and the child faults executing JIT code
    from rpython.translator.c.test.test_genc import compile
    from rpython.translator.tool.cbuild import ExternalCompilationInfo
    from rpython.rlib.rmmap import (enter_assembler_writing,
                                    leave_assembler_writing)
    FUNC = lltype.Ptr(lltype.FuncType([], lltype.Signed))
    icache_invalidate = rffi.llexternal('sys_icache_invalidate',
        [rffi.VOIDP, rffi.SIZE_T], lltype.Void, _nowrapper=True,
        compilation_info=ExternalCompilationInfo(
            includes=['libkern/OSCacheControl.h']))
    usleep = rffi.llexternal('usleep', [rffi.UINT], rffi.INT,
                             _nowrapper=True)

    def f():
        map_size = 16384
        data = alloc(map_size)
        enter_assembler_writing()
        for i, word in enumerate([0xd2800540, 0xd65f03c0]):  # mov x0, #42; ret
            for b in range(4):
                data[i * 4 + b] = chr((word >> (8 * b)) & 0xff)
        leave_assembler_writing()
        icache_invalidate(rffi.cast(rffi.VOIDP, data), rffi.cast(rffi.SIZE_T, 8))
        failures = 0
        for i in range(50):
            enter_assembler_writing()
            usleep(rffi.cast(rffi.UINT, 1000))
            leave_assembler_writing()
            pid = os.fork()
            if pid == 0:
                res = rffi.cast(FUNC, data)()
                os._exit(0 if res == 42 else 1)
            _, status = os.waitpid(pid, 0)
            if not os.WIFEXITED(status) or os.WEXITSTATUS(status) != 0:
                failures += 1
        free(data, map_size)
        return failures

    fn = compile(f, [], gcpolicy='boehm', thread=True)
    assert fn() == 0
