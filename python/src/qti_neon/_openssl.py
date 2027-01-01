"""OpenSSL 3 bindings for DTLS, loaded from the system with ctypes.

The TypeScript implementation binds the same functions from the same libraries (with koffi),
so both use the system OpenSSL in the same way. Only what DTLS over memory BIOs needs is bound.
"""

from __future__ import annotations

import ctypes
import threading

LIBSSL_CANDIDATES = (
    "libssl.so.3",
    "/usr/lib/libssl.so.3",
    "/usr/lib/x86_64-linux-gnu/libssl.so.3",
    "/usr/lib/aarch64-linux-gnu/libssl.so.3",
    "/usr/local/lib/libssl.so.3",
    "libssl.3.dylib",
    "/opt/homebrew/opt/openssl@3/lib/libssl.3.dylib",
    "/usr/local/opt/openssl@3/lib/libssl.3.dylib",
    "libssl-3-x64.dll",
    "libssl-3.dll",
)

LIBCRYPTO_CANDIDATES = (
    "libcrypto.so.3",
    "/usr/lib/libcrypto.so.3",
    "/usr/lib/x86_64-linux-gnu/libcrypto.so.3",
    "/usr/lib/aarch64-linux-gnu/libcrypto.so.3",
    "/usr/local/lib/libcrypto.so.3",
    "libcrypto.3.dylib",
    "/opt/homebrew/opt/openssl@3/lib/libcrypto.3.dylib",
    "/usr/local/opt/openssl@3/lib/libcrypto.3.dylib",
    "libcrypto-3-x64.dll",
    "libcrypto-3.dll",
)

SSL_FILETYPE_PEM = 1
SSL_CTRL_SET_READ_AHEAD = 41
SSL_VERIFY_NONE = 0
SSL_VERIFY_PEER = 1
SSL_ERROR_WANT_READ = 2
SSL_ERROR_WANT_WRITE = 3

_P = ctypes.c_void_p
_INT = ctypes.c_int
_LONG = ctypes.c_long
_STR = ctypes.c_char_p

_FUNCTIONS = {
    "BIO_s_mem": ("crypto", _P, ()),
    "BIO_new": ("crypto", _P, (_P,)),
    "BIO_read": ("crypto", _INT, (_P, _P, _INT)),
    "BIO_write": ("crypto", _INT, (_P, _P, _INT)),
    "DTLS_server_method": ("ssl", _P, ()),
    "DTLS_client_method": ("ssl", _P, ()),
    "SSL_CTX_new": ("ssl", _P, (_P,)),
    "SSL_CTX_free": ("ssl", None, (_P,)),
    "SSL_CTX_ctrl": ("ssl", _LONG, (_P, _INT, _LONG, _P)),
    "SSL_CTX_use_certificate_file": ("ssl", _INT, (_P, _STR, _INT)),
    "SSL_CTX_use_PrivateKey_file": ("ssl", _INT, (_P, _STR, _INT)),
    "SSL_CTX_set_verify": ("ssl", None, (_P, _INT, _P)),
    "SSL_CTX_load_verify_locations": ("ssl", _INT, (_P, _STR, _P)),
    "SSL_new": ("ssl", _P, (_P,)),
    "SSL_free": ("ssl", None, (_P,)),
    "SSL_set_bio": ("ssl", None, (_P, _P, _P)),
    "SSL_set_accept_state": ("ssl", None, (_P,)),
    "SSL_set_connect_state": ("ssl", None, (_P,)),
    "SSL_set1_host": ("ssl", _INT, (_P, _STR)),
    "SSL_do_handshake": ("ssl", _INT, (_P,)),
    "SSL_get_error": ("ssl", _INT, (_P, _INT)),
    "SSL_is_init_finished": ("ssl", _INT, (_P,)),
    "SSL_read": ("ssl", _INT, (_P, _P, _INT)),
    "SSL_write": ("ssl", _INT, (_P, _P, _INT)),
    "SSL_get_rbio": ("ssl", _P, (_P,)),
    "SSL_get_wbio": ("ssl", _P, (_P,)),
}


class OpenSSL:
    """The bound functions, as attributes named after the C functions."""

    def __init__(self, ssl: ctypes.CDLL, crypto: ctypes.CDLL) -> None:
        libs = {"ssl": ssl, "crypto": crypto}
        for name, (lib, restype, argtypes) in _FUNCTIONS.items():
            fn = getattr(libs[lib], name)
            fn.restype = restype
            fn.argtypes = argtypes
            setattr(self, name, fn)

    def SSL_CTX_set_read_ahead(self, ctx: int, yes: int) -> None:  # noqa: N802 (C name)
        self.SSL_CTX_ctrl(ctx, SSL_CTRL_SET_READ_AHEAD, yes, None)


_lock = threading.Lock()
_bindings: OpenSSL | None = None


def _load(candidates: tuple[str, ...]) -> ctypes.CDLL:
    for path in candidates:
        try:
            return ctypes.CDLL(path)
        except OSError:
            continue
    raise RuntimeError(f"Could not load OpenSSL 3. Tried: {', '.join(candidates)}")


def bindings() -> OpenSSL:
    """Return the OpenSSL bindings, loading the libraries on first use.

    Raises:
        RuntimeError: if OpenSSL 3 is not installed.
    """
    global _bindings
    with _lock:
        if _bindings is None:
            crypto = _load(LIBCRYPTO_CANDIDATES)
            _bindings = OpenSSL(_load(LIBSSL_CANDIDATES), crypto)
        return _bindings
