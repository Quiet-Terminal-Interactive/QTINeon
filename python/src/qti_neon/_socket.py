"""Internal UDP socket wrapper with optional DTLS encryption."""

from __future__ import annotations

import ctypes
import logging
import socket
import time
from typing import TYPE_CHECKING

from . import _openssl
from ._protocol import NeonPacket, HEADER_SIZE

if TYPE_CHECKING:
    from ._config import NeonConfig
    from .dtls import DtlsConfig

logger = logging.getLogger(__name__)

# DTLS 1.2 content-type bytes (0x14–0x17) and DTLS 1.3 unified header (0x20–0x3F)
_MAX_DATAGRAM_BYTES = 65535
"""Largest UDP payload; datagrams are read with one byte of headroom to detect truncation."""

_RECEIVE_BUFFER_BYTES = 4 * 1024 * 1024
"""Kernel receive buffer requested for every socket (SO_RCVBUF)."""

_DTLS_12_RANGE = range(0x14, 0x18)
_DTLS_13_RANGE = range(0x20, 0x40)


def _is_dtls_record(first_byte: int) -> bool:
    return first_byte in _DTLS_12_RANGE or first_byte in _DTLS_13_RANGE


# ---------------------------------------------------------------------------
# _DtlsSession — one DTLS peer session driven via OpenSSL memory BIOs
# ---------------------------------------------------------------------------

_DTLS_BUFFER_BYTES = 65536


class _DtlsSession:
    """Per-peer DTLS session backed by OpenSSL memory BIOs.

    Drives the SSL state machine by feeding raw bytes in through the read BIO and draining
    encrypted output from the write BIO, so no real socket is attached to the SSL object.
    """

    __slots__ = ("_ssl", "_lib", "_ready", "_failed", "_buf", "last_active")

    def __init__(self, ctx: int, server_side: bool, server_name: str | None = None) -> None:
        lib = _openssl.bindings()
        self._lib = lib
        self._ready = False
        self._failed = False
        self.last_active = time.monotonic()
        """Monotonic time of the last datagram received for this session."""
        self._buf = ctypes.create_string_buffer(_DTLS_BUFFER_BYTES)
        ssl = lib.SSL_new(ctx)
        if not ssl:
            raise RuntimeError("SSL_new failed")
        self._ssl = ssl
        mem = lib.BIO_s_mem()
        rbio, wbio = lib.BIO_new(mem), lib.BIO_new(mem)
        if not rbio or not wbio:
            self.close()
            raise RuntimeError("BIO_new failed")
        lib.SSL_set_bio(ssl, rbio, wbio)
        if server_side:
            lib.SSL_set_accept_state(ssl)
        else:
            if server_name and lib.SSL_set1_host(ssl, server_name.encode("utf-8")) != 1:
                self.close()
                raise RuntimeError(f"Cannot set the expected DTLS peer name {server_name!r}")
            lib.SSL_set_connect_state(ssl)

    def close(self) -> None:
        if self._ssl:
            self._lib.SSL_free(self._ssl)
            self._ssl = None

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass

    @property
    def is_ready(self) -> bool:
        """``True`` once the DTLS handshake has completed."""
        return self._ready

    @property
    def failed(self) -> bool:
        """``True`` once the session has hit a fatal error (a failed handshake, a fatal alert or
        the peer closing it). A failed session is discarded."""
        return self._failed

    def _check(self, rc: int) -> None:
        if rc <= 0 and self._lib.SSL_get_error(self._ssl, rc) not in (
                _openssl.SSL_ERROR_WANT_READ, _openssl.SSL_ERROR_WANT_WRITE):
            self._failed = True

    def initiate(self) -> bytes:
        """Start the handshake (client side). Returns the ClientHello bytes to send."""
        self._lib.SSL_do_handshake(self._ssl)
        return self._drain_outbound()

    def receive(self, data: bytes) -> tuple[bytes | None, bytes]:
        """Feed inbound DTLS bytes from the network.

        Returns ``(plaintext_or_None, outbound_bytes_to_send)``. The caller must send
        *outbound_bytes_to_send* to the peer if it is not empty.
        """
        lib = self._lib
        self.last_active = time.monotonic()
        lib.BIO_write(lib.SSL_get_rbio(self._ssl), data, len(data))
        plaintext: bytes | None = None
        if not self._ready:
            rc = lib.SSL_do_handshake(self._ssl)
            if lib.SSL_is_init_finished(self._ssl):
                self._ready = True
            else:
                self._check(rc)
        if self._ready and not self._failed:
            n = lib.SSL_read(self._ssl, self._buf, _DTLS_BUFFER_BYTES)
            if n > 0:
                plaintext = self._buf.raw[:n]
            else:
                self._check(n)
        return plaintext, self._drain_outbound()

    def wrap(self, plaintext: bytes) -> bytes:
        """Encrypt *plaintext* and return the ciphertext bytes to send."""
        self._lib.SSL_write(self._ssl, plaintext, len(plaintext))
        return self._drain_outbound()

    def _drain_outbound(self) -> bytes:
        lib = self._lib
        n = lib.BIO_read(lib.SSL_get_wbio(self._ssl), self._buf, _DTLS_BUFFER_BYTES)
        return self._buf.raw[:n] if n > 0 else b""


# ---------------------------------------------------------------------------
# _DtlsCtx — owns an SSL_CTX* and frees it on deletion
# ---------------------------------------------------------------------------

class _DtlsCtx:
    """An ``SSL_CTX`` configured from a `DtlsConfig`."""

    __slots__ = ("_lib", "_ctx")

    def __init__(self, cfg: "DtlsConfig") -> None:
        lib = _openssl.bindings()
        self._lib = lib
        ctx = lib.SSL_CTX_new(lib.DTLS_server_method() if cfg.server_side else lib.DTLS_client_method())
        if not ctx:
            raise RuntimeError("SSL_CTX_new failed")
        self._ctx = ctx
        lib.SSL_CTX_set_read_ahead(ctx, 1)
        pem = _openssl.SSL_FILETYPE_PEM
        if cfg.server_side:
            if cfg.certfile and lib.SSL_CTX_use_certificate_file(ctx, cfg.certfile.encode(), pem) != 1:
                self.close()
                raise RuntimeError(f"Failed to load certificate: {cfg.certfile}")
            if cfg.keyfile and lib.SSL_CTX_use_PrivateKey_file(ctx, cfg.keyfile.encode(), pem) != 1:
                self.close()
                raise RuntimeError(f"Failed to load private key: {cfg.keyfile}")
        elif cfg.insecure:
            lib.SSL_CTX_set_verify(ctx, _openssl.SSL_VERIFY_NONE, None)
        elif cfg.cafile:
            if lib.SSL_CTX_load_verify_locations(ctx, cfg.cafile.encode(), None) != 1:
                self.close()
                raise RuntimeError(f"Failed to load CA file: {cfg.cafile}")
            lib.SSL_CTX_set_verify(ctx, _openssl.SSL_VERIFY_PEER, None)

    def close(self) -> None:
        if self._ctx:
            self._lib.SSL_CTX_free(self._ctx)
            self._ctx = None

    def __del__(self) -> None:
        try:
            self.close()
        except Exception:
            pass

    def new_session(self, server_side: bool, server_name: str | None = None) -> _DtlsSession:
        return _DtlsSession(self._ctx, server_side, server_name)


# ---------------------------------------------------------------------------
# _NeonSocket
# ---------------------------------------------------------------------------

def parse_address(address: str) -> tuple[str, int]:
    """Parse ``"host:port"`` and resolve the host to an IPv4 address.

    Raises:
        ValueError: if there is no port or the port is not 1-65535.
        OSError: if the host name cannot be resolved.
    """
    if not isinstance(address, str):
        raise ValueError(f"Address must be host:port, got {address!r}")
    colon = address.rfind(":")
    if colon <= 0 or colon == len(address) - 1:
        raise ValueError(f"Address must be host:port, got {address!r}")
    try:
        port = int(address[colon + 1 :])
    except ValueError as exc:
        raise ValueError(f"Invalid port in {address!r}") from exc
    if not 1 <= port <= 65535:
        raise ValueError(f"Port must be 1-65535, got {port}")
    return socket.gethostbyname(address[:colon]), port


def address_host(address: str) -> str:
    """Return the host part of ``"host:port"``."""
    return address[: address.rfind(":")]


class _NeonSocket:
    """Non-blocking UDP socket with optional per-peer DTLS encryption.

    In plaintext mode it wraps a standard `socket.socket`. When DTLS is
    enabled, each peer address gets a `_DtlsSession` driven by memory BIOs —
    the same architecture as Java's ``NeonSocket`` + ``DtlsSession``.
    """

    def __init__(
        self,
        bind_address: tuple[str, int] | None = None,
        config: "NeonConfig | None" = None,
    ) -> None:
        from ._config import NeonConfig as _NeonConfig
        cfg = config or _NeonConfig()
        self._buffer_size: int = cfg.buffer_size
        self._enforce: bool = cfg.enforce_buffer_size

        raw = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            try:
                raw.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, _RECEIVE_BUFFER_BYTES)
            except OSError:
                pass
            if bind_address:
                raw.bind(bind_address)
            raw.setblocking(False)
        except Exception:
            raw.close()
            raise
        self._raw: socket.socket = raw

        self._dtls_ctx: _DtlsCtx | None = None
        self._dtls_sessions: dict[tuple[str, int], _DtlsSession] = {}
        self._is_dtls_server: bool = False
        self._dtls_required: bool = False
        self._expected_peer: tuple[str, int] | None = None
        self._closed: bool = False

    # ------------------------------------------------------------------ #
    # DTLS setup                                                           #
    # ------------------------------------------------------------------ #

    def enable_server_dtls(self, dtls_cfg: "DtlsConfig") -> None:
        """Configure server-side DTLS.

        Called by the relay before entering its processing loop. Inbound DTLS
        handshakes from new peers are initiated automatically when a DTLS
        record arrives from an unknown address.

        Raises:
            RuntimeError: if OpenSSL 3 cannot be loaded or the certificate or key is invalid.
        """
        self._dtls_ctx = _DtlsCtx(dtls_cfg)
        self._is_dtls_server = True
        self._dtls_required = True

    def set_expected_peer(self, peer: tuple[str, int] | None) -> None:
        """Discard every datagram that does not come from *peer* (``None`` accepts any source).

        Hosts and clients set this to the relay address.
        """
        self._expected_peer = peer

    def perform_client_handshake(
        self,
        dtls_cfg: "DtlsConfig",
        peer: tuple[str, int],
        timeout_ms: int,
        server_name: str | None = None,
    ) -> None:
        """Perform a DTLS client-side handshake with *peer*.

        Blocks until the handshake completes or *timeout_ms* elapses. Unless *dtls_cfg* trusts
        every certificate, the peer's certificate must match *server_name*, the relay host as
        given in the relay address.

        Raises:
            RuntimeError: if OpenSSL 3 cannot be loaded or the CA file is invalid.
            OSError: if the handshake fails or times out.
        """
        self._dtls_ctx = _DtlsCtx(dtls_cfg)
        self._dtls_required = True
        session = self._dtls_ctx.new_session(server_side=False, server_name=server_name)
        self._dtls_sessions[peer] = session

        # Send initial ClientHello
        initial = session.initiate()
        if initial:
            self._raw.sendto(initial, peer)

        deadline = time.monotonic() + timeout_ms / 1000.0
        self._raw.settimeout(0.1)
        try:
            while not session.is_ready:
                if time.monotonic() >= deadline:
                    raise OSError("DTLS handshake timed out")
                try:
                    data, addr = self._raw.recvfrom(_MAX_DATAGRAM_BYTES + 1)
                    if addr == peer and data and _is_dtls_record(data[0]):
                        _, outbound = session.receive(data)
                        if outbound:
                            self._raw.sendto(outbound, peer)
                        if session.failed:
                            self._dtls_sessions.pop(peer, None)
                            raise OSError("DTLS handshake failed")
                except socket.timeout:
                    pass
        finally:
            self._raw.setblocking(False)

    def remove_dtls_session(self, address: tuple[str, int]) -> None:
        """Discard the DTLS session for *address* when a peer disconnects."""
        self._dtls_sessions.pop(address, None)

    def expire_dtls_sessions(self, idle_ms: int) -> int:
        """Discard DTLS sessions, handshaking or established, that have received nothing for
        *idle_ms* milliseconds. The relay calls this on every cleanup pass.

        Returns:
            The number of sessions discarded.
        """
        cutoff = time.monotonic() - idle_ms / 1000.0
        stale = [a for a, s in self._dtls_sessions.items() if s.last_active < cutoff]
        for address in stale:
            self._dtls_sessions.pop(address, None)
        return len(stale)

    # ------------------------------------------------------------------ #
    # I/O                                                                  #
    # ------------------------------------------------------------------ #

    def send(self, data: bytes, address: tuple[str, int]) -> None:
        """Send *data* to *address*, encrypting via DTLS if a session exists."""
        session = self._dtls_sessions.get(address)
        if session is not None and session.is_ready:
            encrypted = session.wrap(data)
            if encrypted:
                self._raw.sendto(encrypted, address)
            return
        self._raw.sendto(data, address)

    def send_packet(self, packet: NeonPacket, address: tuple[str, int]) -> None:
        """Serialise *packet* and send it to *address*."""
        self.send(packet.to_bytes(), address)

    def receive(self) -> tuple[bytes, tuple[str, int]] | None:
        """Return the next accepted ``(data, address)`` pair, or ``None`` if none is waiting.

        Datagrams are discarded when they are empty or shorter than a header,
        longer than ``buffer_size`` while ``enforce_buffer_size`` is set, from
        a source other than the expected peer, or plaintext while DTLS is in
        use. DTLS handshake records drive the per-peer session and application
        records are returned decrypted.
        """
        while True:
            try:
                data, addr = self._raw.recvfrom(_MAX_DATAGRAM_BYTES + 1)
            except (BlockingIOError, socket.timeout, OSError):
                return None
            addr = (addr[0], addr[1])
            if not data or len(data) > _MAX_DATAGRAM_BYTES:
                continue
            if self._enforce and len(data) > self._buffer_size:
                continue
            if self._expected_peer is not None and addr != self._expected_peer:
                continue
            if _is_dtls_record(data[0]):
                result = self._handle_dtls(data, addr)
                if result is not None:
                    return result
                continue
            if self._dtls_required:
                continue
            if len(data) < HEADER_SIZE:
                continue
            return bytes(data), addr

    def _handle_dtls(
        self, data: bytes, addr: tuple[str, int]
    ) -> tuple[bytes, tuple[str, int]] | None:
        session = self._dtls_sessions.get(addr)

        if session is None:
            if not self._is_dtls_server or self._dtls_ctx is None:
                return None
            # New peer — start a server-side DTLS session
            try:
                session = self._dtls_ctx.new_session(server_side=True)
                self._dtls_sessions[addr] = session
            except Exception as exc:
                logger.warning("Failed to create DTLS session for %s: %s", addr, exc)
                return None

        try:
            plaintext, outbound = session.receive(data)
        except Exception as exc:
            logger.warning("DTLS session error from %s: %s", addr, exc)
            self._dtls_sessions.pop(addr, None)
            return None

        if outbound:
            try:
                self._raw.sendto(outbound, addr)
            except OSError:
                pass
        if session.failed:
            self._dtls_sessions.pop(addr, None)
            return None

        if plaintext is None or len(plaintext) < HEADER_SIZE:
            return None
        return plaintext, addr

    def receive_packet(self) -> tuple[NeonPacket, tuple[str, int]] | None:
        """Return the next valid ``(NeonPacket, address)`` pair, or ``None``.

        Malformed packets are discarded.
        """
        while True:
            result = self.receive()
            if result is None:
                return None
            data, addr = result
            try:
                return NeonPacket.from_bytes(data), addr
            except ValueError as exc:
                logger.debug("Discarded malformed packet from %s: %s", addr, exc)

    def set_blocking(self, blocking: bool, timeout_s: float = 0.0) -> None:
        """Switch between non-blocking and blocking-with-timeout mode."""
        if blocking:
            self._raw.settimeout(timeout_s if timeout_s > 0 else None)
        else:
            self._raw.setblocking(False)

    # ------------------------------------------------------------------ #
    # Metadata                                                             #
    # ------------------------------------------------------------------ #

    def local_address(self) -> tuple[str, int]:
        """Return the bound local ``(host, port)``."""
        addr = self._raw.getsockname()
        return addr[0], addr[1]

    @property
    def is_closed(self) -> bool:
        """``True`` after `close` has been called."""
        return self._closed

    def close(self) -> None:
        """Close the underlying socket."""
        if not self._closed:
            self._closed = True
            self._dtls_sessions.clear()
            try:
                self._raw.close()
            except OSError:
                pass
