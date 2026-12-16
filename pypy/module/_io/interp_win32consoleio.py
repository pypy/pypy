import sys
import os


from pypy.interpreter.error import OperationError, oefmt
from pypy.interpreter.typedef import (
    TypeDef, generic_new_descr, GetSetProperty)
from pypy.interpreter.gateway import WrappedDefault, interp2app, unwrap_spec
from pypy.module._io.interp_iobase import (W_RawIOBase, convert_size,
        DEFAULT_BUFFER_SIZE)
from pypy.module.time.interp_time import time_sleep
from pypy.interpreter.unicodehelper import (str_decode_utf_16_le,
        utf8_encode_utf_16)
from pypy.module._codecs.interp_codecs import CodecState
from rpython.rtyper.lltypesystem import lltype, rffi
from rpython.rlib._os_support import utf8_traits
from rpython.rlib import rwin32
from rpython.rlib.rstring import StringBuilder
from rpython.rlib.rwin32file import make_win32_traits
from rpython.rlib.buffer import ByteBuffer
from rpython.rlib.rarithmetic import intmask
from rpython.rlib.rposix import getfullpathname

# BUFMAX determines how many bytes can be read in one go.
# BUFSIZ is compiler/platform dependant and defined in stdio.h,
# but the actual values don't matter all that much
BUFMAX = (32*1024*1024)
BUFSIZ = 512

def err_closed(space):
    return oefmt(space.w_ValueError,
                "I/O operation on closed file")

def err_windows(space, errcode):
    message = rwin32.FormatErrorW(errcode)
    w_errcode = space.newint(errcode)
    return OperationError(space.w_WindowsError,
                          space.newtuple([w_errcode,
                                          space.newtext(*message),
                                          space.w_None, w_errcode]))

def err_mode(space, state):
    # TODO sort out the state
    return oefmt(space.w_ValueError,
                "I/O operation on closed file")

def read_console_wide(space, handle, maxlen):
    """
    Make a blocking call to ReadConsoleW, returns up to maxlen wchar as
    utf-16-le bytes (one wchar more to complete a surrogate pair)
    """
    err = 0
    buf = ByteBuffer((maxlen + 1) * 2)
    addr = buf.get_raw_address()
    off = 0  # number of wchar read so far
    extra = False
    with lltype.scoped_alloc(rwin32.LPDWORD.TO, 1) as n:
        while off < maxlen:
            n[0] = rffi.cast(rwin32.DWORD, -1)
            length = min(maxlen - off, BUFSIZ)
            rwin32.SetLastError_saved(0)
            res = rwin32.ReadConsoleW(handle,
                             rffi.cast(rwin32.LPWSTR, rffi.ptradd(addr, off * 2)),
                             length, n, rffi.cast(rwin32.LPVOID, 0))
            nread = intmask(rffi.cast(rffi.INT, n[0]))
            err = rwin32.GetLastError_saved()
            if not res:
                break

            if nread == -1 and err == rwin32.ERROR_OPERATION_ABORTED:
                break

            if nread == 0:
                if err != rwin32.ERROR_OPERATION_ABORTED:
                    break
                err = 0
                # This will only catch CTRL-C on the main thread
                time_sleep(space, space.newfloat(0.1))
                continue
            off += nread

            # We didn't manage to read the whole buffer
            # don't try again as it will just block
            if nread < length:
                break

            if buf.getitem(off * 2 - 2) == '\n' and buf.getitem(off * 2 - 1) == '\x00':
                # We read a new line
                break

            # If the buffer ends with a high surrogate, read the low one too
            if (off == maxlen and not extra and
                    '\xd8' <= buf.getitem(off * 2 - 1) <= '\xdb'):
                extra = True
                maxlen += 1
    if err:
        raise err_windows(space, err)
    if off <= 0 or (buf.getitem(0) == '\x1a' and buf.getitem(1) == '\x00'):
        return ''
    return buf.getslice(0, 1, off * 2)


def _get_console_type(handle):
    mode = lltype.malloc(rwin32.LPDWORD.TO,0,flavor='raw')
    peek_count = lltype.malloc(rwin32.LPDWORD.TO,0,flavor='raw')
    try:
        if handle == rwin32.INVALID_HANDLE_VALUE:
            return '\0'

        if not rwin32.GetConsoleMode(handle, mode):
            return '\0'

        # Peek at the handle to see whether it is an input or output handle
        if rwin32.GetNumberOfConsoleInputEvents(handle, peek_count):
            return 'r'
        return 'w'
    finally:
        lltype.free(mode, flavor='raw')
        lltype.free(peek_count, flavor='raw')

def _pyio_get_console_type(space, w_path_or_fd):

    # TODO: refactor the w_path_or_fd handling to be more like interp_posix
    #       and use the path_or_fd() unwrap_spec all through the _io module
    #       Then this will recieve a already-processed Path object
    # Another alternative to this whole mess would be to adapt the ctypes-based
    # https://pypi.org/project/win_unicode_console/ which also implements PEP 528

    if os.environ.get("PYPY_ENABLE_WINCONSOLEIO") == "0":
        return '\0'

    if space.isinstance_w(w_path_or_fd, space.w_int):
        fd = space.int_w(w_path_or_fd)
        try:
            handle = rwin32.get_osfhandle(fd)
        except OSError:
            return '\0'
        return _get_console_type(handle)

    encoded = space.fsencode_w(w_path_or_fd)
    if not encoded:
        return '\0'
 
    m = '\0'

    # In CPython the _wcsicmp function is used to perform case insensitive comparison
    dlower = encoded.lower()
    if len(dlower) >=4:
        if dlower[:4] == '\\\\.\\' or dlower[:4] == '\\\\?\\':
            dlower = dlower[4:]
        if dlower[:4] == '//./' or dlower[:4] == '//?/':
            dlower = dlower[4:]
        elif dlower[:3] == 'c:\\':
            dlower = dlower[3:]
    if  dlower == 'conin$':
        m = 'r'
    elif dlower == 'conout$':
        m = 'w'
    elif dlower == 'con':
        m = 'x'
    if m != '\0':
        return m

    # Handle things like 'c:\users\user\appdata\local\temp\usession\CONOUT$
    dlower = getfullpathname(encoded).lower()
    if dlower[:4] == '\\\\.\\' or dlower[:4] == '\\\\?\\':
        dlower = dlower[4:]
    if  dlower == 'conin$':
        m = 'r'
    elif dlower == 'conout$':
        m = 'w'
    elif dlower == 'con':
        m = 'x'
    return m


class W_WinConsoleIO(W_RawIOBase):
    def __init__(self, space):
        W_RawIOBase.__init__(self, space)
        self.handle = rwin32.INVALID_HANDLE_VALUE
        self.fd = -1
        self.created = 0
        self.readable = False
        self.writable = False
        self.closehandle = False
        self.blksize = 0
        # utf8 that did not fit in the buffer given to read() or readinto()
        self.pending_utf8 = ''

    def _get_handle(self, space):
        # Like CPython, fetch the handle for every operation instead of
        # caching the one we were created with: dup2() on the fd (pytest
        # does this to capture output) closes the handle behind it, and
        # WriteConsoleW/ReadConsoleW would then fail with WinError 6
        if self.fd >= 0:
            try:
                return rwin32.get_osfhandle(self.fd)
            except OSError:
                raise err_closed(space)
        return self.handle

    @unwrap_spec(mode='text', closefd=int)
    def descr_init(self, space, w_nameobj, mode='r', closefd=True, w_opener=None):
        name = rffi.cast(rffi.CWCHARP, 0)
        self.fd = -1
        self.handle = rwin32.INVALID_HANDLE_VALUE
        self.readable = False
        self.writable = False
        self.blksize = 0
        rwa = False
        console_type = '\0'
        self.pending_utf8 = ''

        if space.isinstance_w(w_nameobj, space.w_int): 
            self.fd = space.int_w(w_nameobj)
            if self.fd < 0:
                raise oefmt(space.w_ValueError,
                        "negative file descriptor")

        # make the flow analysis happy,otherwise it thinks w_path
        # is undefined later
        w_path = w_nameobj
        if self.fd < 0:
            from pypy.module.posix.interp_posix import fspath
            w_path = fspath(space, w_nameobj)
            console_type = _pyio_get_console_type(space, w_path)
            if not console_type:
                raise oefmt(space.w_ValueError,
                        "Invalid console type")
            if console_type == '\0':
                raise oefmt(space.w_ValueError,
                        "Cannot open non-console file")
        for char in mode:
            if char in "+axb":
                # OK do nothing
                pass
            elif char == "r":
                if rwa:
                    raise oefmt(space.w_ValueError,
                            "invalid mode: %s", mode)
                rwa = True
                self.readable = True
                if console_type == "x":
                    console_type = "r"
            elif char == "w":
                if rwa:
                    raise oefmt(space.w_ValueError,
                            "invalid mode: %s", mode)
                rwa = True
                self.writable = True
                if console_type == 'x':
                    console_type = 'w'
            else:
                raise oefmt(space.w_ValueError,
                            "invalid mode: %s", mode)
        if not rwa:
            raise oefmt(space.w_ValueError,
                        "Must have exactly one of read or write mode")
        
        if self.fd >= 0:
            self.handle = rwin32.get_osfhandle(self.fd)
            self.closehandle = False
        else:
            access = rwin32.GENERIC_READ
            self.closehandle = True
            if not closefd:
                raise oefmt(space.w_ValueError,
                        "Cannot use closefd=False with a file name")
            if self.writable:
                access = rwin32.GENERIC_WRITE
        
            traits = utf8_traits
            win32traits = make_win32_traits(traits)
            
            pathlen = space.len_w(w_path)
            name = rffi.utf82wcharp(space.utf8_w(w_path), pathlen)
            try:
                self.handle = win32traits.CreateFile(name, 
                    rwin32.ALL_READ_WRITE, rwin32.SHARE_READ_WRITE,
                    rffi.NULL, win32traits.OPEN_EXISTING,
                    0, rffi.cast(rwin32.HANDLE, 0))
                if self.handle == rwin32.INVALID_HANDLE_VALUE:
                    self.handle = win32traits.CreateFile(name, 
                        access,
                        rwin32.SHARE_READ_WRITE,
                        rffi.NULL, win32traits.OPEN_EXISTING,
                        0, rffi.cast(rwin32.HANDLE, 0))
            finally:
                lltype.free(name, flavor='raw')
            
            if self.handle == rwin32.INVALID_HANDLE_VALUE:
                raise WindowsError(rwin32.GetLastError_saved(),
                                   "Failed to open handle")
        
        if console_type == '\0':
            console_type = _get_console_type(self.handle)

        if console_type == '\0': 
            raise oefmt(space.w_ValueError,
                        "Cannot open non-console file")
        
        if self.writable and console_type != 'w':
            raise oefmt(space.w_ValueError,
                        "Cannot open input buffer for writing")

        if self.readable and console_type != 'r':
            raise oefmt(space.w_ValueError,
                        "Cannot open output buffer for reading")

        self.blksize = DEFAULT_BUFFER_SIZE
    
    def readable_w(self, space):
        if self.handle == rwin32.INVALID_HANDLE_VALUE:
            raise err_closed(space)
        return space.newbool(self.readable)
    
    def writable_w(self, space):
        if self.handle == rwin32.INVALID_HANDLE_VALUE:
            raise err_closed(space)
        return space.newbool(self.writable)
    
    def isatty_w(self, space):
        if self.handle == rwin32.INVALID_HANDLE_VALUE:
            raise err_closed(space)
        return space.newbool(True)
    
    def repr_w(self, space):
        typename = space.type(self).name
        try:
            w_name = space.getattr(self, space.newtext("name"))
        except OperationError as e:
            if not e.match(space, space.w_Exception):
                raise
            return space.newtext("<%s>" % (typename,))
        else:
            name_repr = space.text_w(space.repr(w_name))
            return space.newtext("<%s name=%s>" % (typename, name_repr))
            
    def fileno_w(self, space):
        traits = utf8_traits
        win32traits = make_win32_traits(traits)
        if self.fd < 0 and self.handle != rwin32.INVALID_HANDLE_VALUE:
            if self.writable:
                self.fd = rwin32.open_osfhandle(rffi.cast(rffi.INTP, self.handle), win32traits._O_WRONLY | win32traits._O_BINARY)
            else:
                self.fd = rwin32.open_osfhandle(rffi.cast(rffi.INTP, self.handle), win32traits._O_RDONLY | win32traits._O_BINARY)
        if self.fd < 0:
            raise err_mode(space, "fileno")
        return space.newint(self.fd)
        
    def _read_utf8(self, space, wlen):
        """read up to wlen wchar from the console, returned as utf8.
        An empty result means EOF"""
        handle = self._get_handle(space)
        if handle == rwin32.INVALID_HANDLE_VALUE:
            raise err_closed(space)
        if not self.readable:
            raise err_mode(space, "reading")
        wbuf = read_console_wide(space, handle, wlen)
        if not wbuf:
            return ''
        state = space.fromcache(CodecState)
        errh = state.decode_error_handler
        utf8, lgt, pos = str_decode_utf_16_le(space, wbuf, space.newbytes(wbuf),
                                              'strict', final=True,
                                              errorhandler=errh)
        return utf8

    def _read_bytes(self, space, length):
        "read up to length bytes of utf8"
        if length <= 0:
            return ''
        utf8 = self.pending_utf8
        if not utf8:
            # a wchar is at most 3 bytes of utf8, a surrogate pair is 4
            utf8 = self._read_utf8(space, max(length // 4, 1))
        n = min(len(utf8), length)
        assert n >= 0
        self.pending_utf8 = utf8[n:]
        return utf8[:n]

    def readinto_w(self, space, w_buffer):
        view, rwbuffer = space.acquire_writebuf(w_buffer)
        with view:
            data = self._read_bytes(space, rwbuffer.getlength())
            rwbuffer.setslice(0, data)
            return space.newint(len(data))

    def read_w(self, space, w_size=None):
        size = convert_size(space, w_size)
        if self._get_handle(space) == rwin32.INVALID_HANDLE_VALUE:
            raise err_closed(space)
        if not self.readable:
            raise err_mode(space,"reading")

        if size < 0:
            return self.readall_w(space)

        if size > BUFMAX:
             raise oefmt(space.w_ValueError,
                        "Cannot read more than %d bytes",
                        BUFMAX)

        return space.newbytes(self._read_bytes(space, size))

    def readall_w(self, space):
        result = StringBuilder()
        result.append(self.pending_utf8)
        self.pending_utf8 = ''
        while True:
            utf8 = self._read_utf8(space, BUFSIZ)
            if len(utf8) == 0:
                break
            result.append(utf8)
        return space.newbytes(result.build())

    def write_w(self, space, w_data):
        handle = self._get_handle(space)
        if handle == rwin32.INVALID_HANDLE_VALUE:
            raise err_closed(space)
        
        if not self.writable:
            raise err_mode(space,"writing")
        
        if space.isinstance_w(w_data, space.w_text):
            utf8 = space.utf8_w(w_data)
        else:
            utf8 = space.bytes_w(w_data)
        if not len(utf8):
            return space.newint(0)
        
        # TODO: break up the encoding into chunks to save memory
        state = space.fromcache(CodecState)
        errh = state.encode_error_handler
        utf16 = utf8_encode_utf_16(space, utf8, w_data, 'strict', errh, allow_surrogates=False)
        wlen = len(utf16) // 2
    
        with lltype.scoped_alloc(rwin32.LPDWORD.TO, 1) as n:
            with rffi.scoped_nonmovingbuffer(utf16) as dataptr:
                # skip BOM, start at 1
                offset = 1
                while offset < wlen:
                    # issue11395: WriteConsoleW fails for large buffers,
                    # CPython caps a single call at 32766 bytes
                    count = min(wlen - offset, 32766 // 2)
                    res = rwin32.WriteConsoleW(handle,
                            rffi.cast(rwin32.LPVOID, rffi.ptradd(dataptr, offset * 2)),
                            count, n , rffi.cast(rwin32.LPVOID, 0))
                    if not res:
                        raise err_windows(space, rwin32.GetLastError_saved())
                    nwrote = intmask(n[0])
                    offset += nwrote
        return space.newint(len(utf8))
            
    def get_blksize(self,space):
        return space.newint(self.blksize)
        

W_WinConsoleIO.typedef = TypeDef(
    '_io.WinConsoleIO', W_RawIOBase.typedef,
    __new__  = generic_new_descr(W_WinConsoleIO),
    __init__  = interp2app(W_WinConsoleIO.descr_init),
    __repr__ = interp2app(W_WinConsoleIO.repr_w),
    
    readable = interp2app(W_WinConsoleIO.readable_w),
    writable = interp2app(W_WinConsoleIO.writable_w),
    isatty   = interp2app(W_WinConsoleIO.isatty_w),
    read     = interp2app(W_WinConsoleIO.read_w),
    readall  = interp2app(W_WinConsoleIO.readall_w),
    readinto = interp2app(W_WinConsoleIO.readinto_w),    
    fileno   = interp2app(W_WinConsoleIO.fileno_w),
    write    = interp2app(W_WinConsoleIO.write_w),   
    _blksize = GetSetProperty(W_WinConsoleIO.get_blksize),
    )
