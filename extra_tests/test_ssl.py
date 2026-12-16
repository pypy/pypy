import pytest
import _ssl
import ssl
import socket
import os
import hashlib

CERTDIR = os.path.join(os.path.dirname(__file__), '..', 'lib-python', '3',
                       'test', 'certdata')


@pytest.mark.skipif(os.name != 'posix', reason="needs /dev/null")
def test_invalid_file():
    # gh-5120: do not segfault
    with pytest.raises(_ssl.SSLError):
        cert = _ssl._test_decode_cert("/dev/null")


def _bio_pair():
    server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_ctx.load_cert_chain(os.path.join(CERTDIR, 'keycert.pem'))
    client_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    client_ctx.check_hostname = False
    client_ctx.verify_mode = ssl.CERT_NONE
    c_in, c_out = ssl.MemoryBIO(), ssl.MemoryBIO()
    s_in, s_out = ssl.MemoryBIO(), ssl.MemoryBIO()
    client = client_ctx.wrap_bio(c_in, c_out, server_hostname="localhost")
    server = server_ctx.wrap_bio(s_in, s_out, server_side=True)

    def pump():
        s_in.write(c_out.read())
        c_in.write(s_out.read())

    for _ in range(10):
        for obj in (client, server):
            try:
                obj.do_handshake()
            except ssl.SSLWantReadError:
                pass
        pump()
    return client, server, pump


def test_read_into_bytearray_then_resize():
    # gh-5589: the ffi.from_buffer() export must be released when the call
    # returns, otherwise resizing the bytearray raises BufferError
    client, server, pump = _bio_pair()
    server.write(b"hello world")
    pump()
    buf = bytearray(64)
    n = client.read(64, buf)
    assert bytes(buf[:n]) == b"hello world"
    del buf[n:]
    assert buf == b"hello world"

    data = bytearray(b"again")
    server.write(data)
    del data[2:]
    pump()
    assert client.read(64) == b"again"


def test_tls_unique_channel_binding():
    # gh-5676: tls-unique is the *first* Finished message of the handshake
    # (RFC 5929 section 3.1), the client's in a full handshake; PyPy used to
    # return the server's, while tls_unique_cb() had the condition right
    client, server, pump = _bio_pair()
    cb = client.get_channel_binding("tls-unique")
    assert cb is not None
    assert cb == server.get_channel_binding("tls-unique")
    tls_unique_cb = getattr(client._sslobj, 'tls_unique_cb', None)
    if tls_unique_cb is not None:       # PyPy only, not in CPython's _ssl
        assert cb == tls_unique_cb()
        assert cb == server._sslobj.tls_unique_cb()
    with pytest.raises(ValueError):
        client.get_channel_binding("tls-server-end-point")


def test_memorybio_write_bytearray_then_resize():
    bio = ssl.MemoryBIO()
    data = bytearray(b"abcdef")
    bio.write(data)
    del data[3:]
    assert bio.read() == b"abcdef"


@pytest.mark.parametrize('name', ['sha256', 'sha3_256', 'blake2b'])
def test_hashlib_update_bytearray_then_resize(name):
    expected = hashlib.new(name, b"abcdef").hexdigest()
    data = bytearray(b"abcdef")
    h = hashlib.new(name)
    h.update(data)
    del data[3:]
    assert h.hexdigest() == expected
    data = bytearray(b"abcdef")
    h = hashlib.new(name, data)
    del data[3:]
    assert h.hexdigest() == expected


def _socket_pair():
    server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server_ctx.load_cert_chain(os.path.join(CERTDIR, 'keycert.pem'))
    client_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    client_ctx.check_hostname = False
    client_ctx.verify_mode = ssl.CERT_NONE
    c, s = socket.socketpair()
    c.setblocking(False)
    s.setblocking(False)
    client = client_ctx.wrap_socket(c, do_handshake_on_connect=False)
    server = server_ctx.wrap_socket(s, server_side=True,
                                    do_handshake_on_connect=False)
    for _ in range(10):
        for obj in (client, server):
            try:
                obj.do_handshake()
            except ssl.SSLWantReadError:
                pass
    return client, server


def test_eof_on_one_socket_does_not_affect_another():
    # gh-5131: after an unexpected EOF on one connection, a non-blocking
    # read on another connection in the same thread also reported EOF
    client1, server1 = _socket_pair()
    client2, server2 = _socket_pair()
    with client1, client2, server2:
        server2.send(b"first")
        assert client2.recv(10) == b"first"
        server1.close()     # no close_notify
        try:
            assert client1.recv(10) == b""
        except BrokenPipeError:
            # OpenSSL 3.5 tries to send an alert after the EOF
            pass
        with pytest.raises(ssl.SSLWantReadError):
            client2.recv(10)
        server2.send(b"hello")
        assert client2.recv(10) == b"hello"
