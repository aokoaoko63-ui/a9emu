"""Pure-python ChaCha20 stream (OpenSSL EVP_chacha20 layout: 16-byte IV = 32-bit LE counter + 96-bit nonce)
and OpenSSL's EVP_BytesToKey(sha256, count=1)."""
import hashlib, struct

MASK = 0xffffffff


def _rotl(v, n):
    return ((v << n) & MASK) | (v >> (32 - n))


def _block(state):
    x = list(state)

    def qr(a, b, c, d):
        x[a] = (x[a] + x[b]) & MASK; x[d] = _rotl(x[d] ^ x[a], 16)
        x[c] = (x[c] + x[d]) & MASK; x[b] = _rotl(x[b] ^ x[c], 12)
        x[a] = (x[a] + x[b]) & MASK; x[d] = _rotl(x[d] ^ x[a], 8)
        x[c] = (x[c] + x[d]) & MASK; x[b] = _rotl(x[b] ^ x[c], 7)

    for _ in range(10):
        qr(0, 4, 8, 12); qr(1, 5, 9, 13); qr(2, 6, 10, 14); qr(3, 7, 11, 15)
        qr(0, 5, 10, 15); qr(1, 6, 11, 12); qr(2, 7, 8, 13); qr(3, 4, 9, 14)
    return struct.pack('<16I', *((x[i] + state[i]) & MASK for i in range(16)))


def _bind(lib):
    import ctypes
    lib.EVP_chacha20.restype = ctypes.c_void_p
    lib.EVP_CIPHER_CTX_new.restype = ctypes.c_void_p
    lib.EVP_EncryptInit_ex.argtypes = [ctypes.c_void_p] * 3 + [ctypes.c_char_p] * 2
    lib.EVP_EncryptUpdate.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.POINTER(ctypes.c_int),
                                      ctypes.c_char_p, ctypes.c_int]
    return lib


def _load_libcrypto():
    """OpenSSL's libcrypto (it backs CPython's ssl module); the pure-python cipher needs ~10 s per megabyte,
    far too slow for the 4 MB login answer.  Windows: the DLL next to _ssl.  Linux / Android (Termux): by name."""
    import ctypes, glob, os, sys
    candidates = []
    try:
        import _ssl
        dirs = [os.path.dirname(_ssl.__file__)]
    except Exception:
        dirs = []
    for d in dirs + [os.path.join(sys.base_prefix, 'DLLs'), sys.base_prefix]:
        candidates += glob.glob(os.path.join(d, 'libcrypto*.dll'))
    try:
        import ctypes.util
        name = ctypes.util.find_library('crypto')
        if name:
            candidates.append(name)
    except Exception:
        pass
    prefix = os.environ.get('PREFIX', '/data/data/com.termux/files/usr')       # Termux
    candidates += ['libcrypto_chaquopy.so', 'libcrypto_python.so',        # Python embedded in the Android app
                   'libcrypto.so.3', 'libcrypto.so', 'libcrypto.so.1.1',
                   prefix + '/lib/libcrypto.so.3', prefix + '/lib/libcrypto.so', '/system/lib64/libcrypto.so']
    for path in candidates:
        try:
            return _bind(ctypes.CDLL(path))
        except (OSError, AttributeError):
            continue
    return None


try:
    _LIB = _load_libcrypto()
except Exception:
    _LIB = None


class _OpenSSLChaCha20:
    def __init__(self, key: bytes, iv16: bytes):
        import ctypes
        self._ct = ctypes
        self.ctx = _LIB.EVP_CIPHER_CTX_new()
        if not self.ctx or _LIB.EVP_EncryptInit_ex(self.ctx, _LIB.EVP_chacha20(), None, key, iv16) != 1:
            raise RuntimeError('EVP_chacha20 init failed')

    def crypt(self, data: bytes) -> bytes:
        ct = self._ct
        out = ct.create_string_buffer(len(data) + 16)
        n = ct.c_int(0)
        pos = 0; res = []
        while pos < len(data):                      # EVP takes an int length
            chunk = data[pos:pos + (1 << 30)]
            if _LIB.EVP_EncryptUpdate(self.ctx, out, ct.byref(n), chunk, len(chunk)) != 1:
                raise RuntimeError('EVP_EncryptUpdate failed')
            res.append(out.raw[:n.value]); pos += len(chunk)
        return b''.join(res)


def new_cipher(key: bytes, iv16: bytes):
    """Fast OpenSSL-backed stream when possible, pure python otherwise."""
    if _LIB is not None:
        try:
            return _OpenSSLChaCha20(key, iv16)
        except Exception:
            pass
    return ChaCha20(key, iv16)


class ChaCha20:
    """Continuous keystream; encrypt == decrypt."""

    def __init__(self, key: bytes, iv16: bytes):
        assert len(key) == 32 and len(iv16) == 16
        self.state = list(struct.unpack('<4I', b'expand 32-byte k')) + list(struct.unpack('<8I', key)) + \
            list(struct.unpack('<4I', iv16))
        self.buf = b''

    def crypt(self, data: bytes) -> bytes:
        while len(self.buf) < len(data):
            self.buf += _block(self.state)
            self.state[12] = (self.state[12] + 1) & MASK
            if self.state[12] == 0:
                self.state[13] = (self.state[13] + 1) & MASK
        ks, self.buf = self.buf[:len(data)], self.buf[len(data):]
        return (int.from_bytes(data, 'little') ^ int.from_bytes(ks, 'little')).to_bytes(len(data), 'little')


def bytes_to_key(data: bytes, salt: bytes, key_len=32, iv_len=16):
    """EVP_BytesToKey with SHA-256, count = 1."""
    out = b''; d = b''
    while len(out) < key_len + iv_len:
        d = hashlib.sha256(d + data + salt).digest()
        out += d
    return out[:key_len], out[key_len:key_len + iv_len]


def self_test():
    # RFC 8439 section 2.4.2 test vector
    key = bytes(range(32))
    iv = struct.pack('<I', 1) + bytes.fromhex('000000000000004a00000000')
    pt = (b"Ladies and Gentlemen of the class of '99: If I could offer you only one tip for the future, "
          b"sunscreen would be it.")
    ct = ChaCha20(key, iv).crypt(pt)
    assert ct[:16].hex() == '6e2e359a2568f98041ba0728dd0d6981', ct[:16].hex()
    # the OpenSSL path must produce the same stream, also across split calls
    a = new_cipher(key, iv); b = ChaCha20(key, iv)
    big = bytes(range(256)) * 9
    assert a.crypt(pt) + a.crypt(big) == b.crypt(pt) + b.crypt(big)
    return type(a).__name__


if __name__ == '__main__':
    print('chacha20 ok', self_test())
