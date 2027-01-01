"""Neon relay server."""

from __future__ import annotations

import logging
import time
from collections import deque
from dataclasses import dataclass

from ._config import NeonConfig
from ._lifecycle import _Lifecycle
from ._protocol import (
    ConnectAccept,
    ConnectDeny,
    ConnectRequest,
    DisconnectNotice,
    HostRegister,
    NeonPacket,
    PacketType,
    Ping,
    Pong,
    ReconnectRequest,
)
from ._rate_limiter import _RateLimiter
from ._session import Address, _Peer, _SessionManager
from ._socket import _NeonSocket

logger = logging.getLogger(__name__)


@dataclass
class _PendingConnection:
    session_id: int
    requested_at_ms: float


@dataclass
class _PendingReconnect:
    session_id: int
    client_id: int
    address: Address
    requested_at_ms: float


def _now_ms() -> float:
    return time.monotonic() * 1000.0


class NeonRelay(_Lifecycle):
    """UDP relay server for the Neon multiplayer protocol.

    Routes packets between session hosts and clients. It manages session
    membership, enforces per-source rate limits, mediates the connect and
    reconnect handshakes and evicts silent peers. It never interprets game
    packets. The exact behaviour is specified in ARCHITECTURE.md and is the
    same in every QTI Neon implementation.

    ```python
    import threading
    from qti_neon import NeonRelay, NeonConfig

    relay = NeonRelay("0.0.0.0", NeonConfig())
    threading.Thread(target=relay.start_and_run, daemon=True).start()
    # ... later ...
    relay.stop()
    ```

    Subclasses can intercept packets by overriding `on_packet` and reply with
    `send`.
    """

    def __init__(self, bind_address: str, config: NeonConfig | None = None) -> None:
        """Create a relay bound to *bind_address* on ``config.relay_port``.

        Raises:
            OSError: if the socket cannot be bound.
        """
        super().__init__()
        self._config = config or NeonConfig()
        self._socket = _NeonSocket(bind_address=(bind_address, self._config.relay_port), config=self._config)
        self._sessions = _SessionManager()
        self._rate_limiters: dict[Address, _RateLimiter] = {}
        self._pending_connections: dict[Address, _PendingConnection] = {}
        self._pending_by_session: dict[int, deque[Address]] = {}
        self._pending_reconnects: dict[str, _PendingReconnect] = {}
        self._last_cleanup_ms = _now_ms()

    # ------------------------------------------------------------------ #
    # Lifecycle                                                            #
    # ------------------------------------------------------------------ #

    def _do_start(self) -> None:
        if self._config.is_dtls_enabled:
            self._socket.enable_server_dtls(self._config.dtls_config)  # type: ignore[arg-type]
        logger.info("NeonRelay started on port %d", self._config.relay_port)

    def _do_stop(self) -> None:
        self._socket.close()

    def start_and_run(self) -> None:
        """Start the relay and run its loop until `stop` is called.

        Intended to run on a dedicated thread.
        """
        self.start()
        self._run()

    def _run(self) -> None:
        while self.is_running:
            try:
                self._process_packets()
                self._perform_cleanup(_now_ms())
                time.sleep(self._config.relay_main_loop_sleep_ms / 1000.0)
            except OSError as exc:
                if not self._socket.is_closed:
                    logger.warning("IO error in relay loop: %s", exc)
                break
            except Exception:
                logger.exception("Unexpected error in relay loop; continuing")

    def local_address(self) -> tuple[str, int]:
        """Return the local ``(host, port)`` the relay is bound to."""
        return self._socket.local_address()

    # ------------------------------------------------------------------ #
    # Extension hooks                                                      #
    # ------------------------------------------------------------------ #

    def on_packet(self, packet: NeonPacket, source: Address) -> bool:
        """Called for every packet that passes rate limiting, before default handling.

        The default implementation does nothing.

        Returns:
            ``True`` to consume the packet and skip default handling.
        """
        return False

    def send(self, packet: NeonPacket, dest: Address) -> None:
        """Send *packet* to *dest*, encrypting it if a DTLS session with *dest* exists."""
        self._socket.send_packet(packet, dest)

    # ------------------------------------------------------------------ #
    # Packet processing                                                    #
    # ------------------------------------------------------------------ #

    def _process_packets(self) -> None:
        while True:
            result = self._socket.receive_packet()
            if result is None:
                return
            packet, source = result
            now = _now_ms()
            limiter = self._rate_limiters.get(source)
            if limiter is None:
                if len(self._rate_limiters) >= self._config.max_rate_limiters:
                    logger.debug("Rate limiter capacity reached; packet discarded from %s", source)
                    continue
                limiter = _RateLimiter(self._config.max_packets_per_second, now)
                self._rate_limiters[source] = limiter
            if not limiter.allow_packet(now):
                logger.debug("Rate limited: %s", source)
                continue
            self._sessions.touch(source, now)
            self._handle_packet(packet, source, now)

    def _handle_packet(self, packet: NeonPacket, source: Address, now: float) -> None:
        if self.on_packet(packet, source):
            return
        payload = packet.payload
        match payload:
            case HostRegister():
                self._handle_host_register(payload, source, now)
            case ConnectRequest():
                self._handle_connect_request(payload, packet, source, now)
            case ConnectAccept():
                self._handle_connect_accept(payload, packet, source, now)
            case ConnectDeny():
                self._handle_connect_deny(payload, packet, source)
            case ReconnectRequest():
                self._handle_reconnect_request(payload, packet, source, now)
            case DisconnectNotice():
                self._handle_disconnect_notice(packet, source)
            case _:
                self._route_packet(packet, source)

    def _handle_host_register(self, req: HostRegister, source: Address, now: float) -> None:
        sid = req.session_id
        if sid <= 0:
            logger.warning("Rejected HOST_REGISTER: invalid session_id=%d", sid)
            return
        existing = self._sessions.host(sid)
        if existing is not None and existing.address != source:
            self._send_deny(source, "Session already exists")
            return
        if existing is None:
            other = self._sessions.peer_at(source)
            if other is not None:
                self._remove_member(other, 0)
            self._sessions.register_host(sid, source, now)
            logger.info("Host registered for session %d from %s", sid, source)
        self._socket.send_packet(
            NeonPacket.create(PacketType.CONNECT_ACCEPT, 0, 0, 1, ConnectAccept(1, sid, req.host_token)),
            source,
        )

    def _handle_connect_request(
        self, req: ConnectRequest, packet: NeonPacket, source: Address, now: float
    ) -> None:
        if self._is_host_address(source):
            return
        sid = req.session_id
        host = self._sessions.host(sid)
        if host is None:
            self._send_deny(source, "Session not found")
            return
        if source in self._pending_connections:
            return
        if self._sessions.total_clients() >= self._config.max_total_connections:
            self._send_deny(source, "Relay full")
            return
        if self._sessions.client_count(sid) >= self._config.max_clients_per_session:
            self._send_deny(source, "Session full")
            return
        if len(self._pending_connections) >= self._config.max_pending_connections:
            self._send_deny(source, "Relay busy")
            return
        self._pending_connections[source] = _PendingConnection(sid, now)
        self._pending_by_session.setdefault(sid, deque()).append(source)
        self._socket.send_packet(
            NeonPacket.create(PacketType.CONNECT_REQUEST, packet.header.sequence, 0, 1, req), host.address
        )

    def _handle_connect_accept(
        self, accept: ConnectAccept, packet: NeonPacket, source: Address, now: float
    ) -> None:
        sid = accept.session_id
        cid = accept.client_id
        host = self._sessions.host(sid)
        if host is None or host.address != source:
            logger.debug("Ignoring CONNECT_ACCEPT from non-host %s", source)
            return
        if not 2 <= cid <= 254:
            return
        forward = NeonPacket.create(PacketType.CONNECT_ACCEPT, packet.header.sequence, 1, cid, accept)

        reconnect = self._pending_reconnects.pop(_reconnect_key(sid, cid), None)
        if reconnect is not None:
            self._sessions.bind(sid, cid, reconnect.address, now)
            self._socket.send_packet(forward, reconnect.address)
            logger.info("Reconnect confirmed: client %d session %d", cid, sid)
            return

        client_addr = self._pop_pending(sid)
        if client_addr is None:
            logger.warning("CONNECT_ACCEPT for session %d but no pending clients", sid)
            return
        self._sessions.bind(sid, cid, client_addr, now)
        self._socket.send_packet(forward, client_addr)
        logger.info("Client %d joined session %d", cid, sid)

    def _handle_connect_deny(self, deny: ConnectDeny, packet: NeonPacket, source: Address) -> None:
        sender = self._sessions.peer_at(source)
        if sender is None or not sender.is_host:
            return
        sid = sender.session_id
        dest = packet.header.destination_id
        if 2 <= dest <= 254:
            reconnect = self._pending_reconnects.pop(_reconnect_key(sid, dest), None)
            if reconnect is not None:
                self._socket.send_packet(
                    NeonPacket.create(PacketType.CONNECT_DENY, packet.header.sequence, 1, dest, deny),
                    reconnect.address,
                )
                return
        client_addr = self._pop_pending(sid)
        if client_addr is not None:
            self._socket.send_packet(
                NeonPacket.create(PacketType.CONNECT_DENY, packet.header.sequence, 1, 0, deny), client_addr
            )

    def _handle_reconnect_request(
        self, req: ReconnectRequest, packet: NeonPacket, source: Address, now: float
    ) -> None:
        if self._is_host_address(source):
            return
        sid = req.session_id
        host = self._sessions.host(sid)
        if host is None:
            self._send_deny(source, "Session not found")
            return
        key = _reconnect_key(sid, req.previous_client_id)
        is_new = key not in self._pending_reconnects
        if is_new and len(self._pending_reconnects) >= self._config.max_pending_connections:
            self._send_deny(source, "Relay busy")
            return
        self._pending_reconnects[key] = _PendingReconnect(sid, req.previous_client_id, source, now)
        if is_new:
            self._socket.send_packet(
                NeonPacket.create(
                    PacketType.RECONNECT_REQUEST, packet.header.sequence, req.previous_client_id, 1, req
                ),
                host.address,
            )

    def _handle_disconnect_notice(self, packet: NeonPacket, source: Address) -> None:
        peer = self._sessions.peer_at(source)
        if peer is not None:
            self._remove_member(peer, packet.header.sequence)
        pending = self._pending_connections.pop(source, None)
        if pending is not None:
            self._discard_pending(pending.session_id, source)
        for key in [k for k, r in self._pending_reconnects.items() if r.address == source]:
            del self._pending_reconnects[key]
        self._rate_limiters.pop(source, None)
        self._socket.remove_dtls_session(source)

    def _route_packet(self, packet: NeonPacket, source: Address) -> None:
        sender = self._sessions.peer_at(source)
        if sender is None:
            logger.debug("Unroutable from %s: not in any session", source)
            return
        header = packet.header
        if header.client_id != sender.client_id:
            logger.debug("Dropped packet with spoofed sender ID from %s", source)
            return
        if (
            header.packet_type in (PacketType.SESSION_CONFIG, PacketType.PACKET_TYPE_REGISTRY)
            and not sender.is_host
        ):
            return
        if isinstance(packet.payload, Ping) and header.destination_id == 0:
            self._socket.send_packet(
                NeonPacket.create(PacketType.PONG, 0, 0, sender.client_id, Pong(packet.payload.timestamp)),
                source,
            )
            return
        data = packet.to_bytes()
        if header.destination_id == 0:
            for member in self._sessions.members(sender.session_id):
                if member is not sender:
                    self._socket.send(data, member.address)
            return
        dest = self._sessions.member(sender.session_id, header.destination_id)
        if dest is None or dest is sender:
            logger.debug("Unroutable from %s: destination %d not found", source, header.destination_id)
            return
        self._socket.send(data, dest.address)

    # ------------------------------------------------------------------ #
    # Helpers                                                              #
    # ------------------------------------------------------------------ #

    def _remove_member(self, peer: _Peer, sequence: int) -> None:
        """Remove *peer* and tell the rest of its session; removing a host ends the session."""
        notice = NeonPacket.create(PacketType.DISCONNECT_NOTICE, sequence, peer.client_id, 0, DisconnectNotice())
        data = notice.to_bytes()
        members = self._sessions.members(peer.session_id)
        if peer.is_host:
            sid = peer.session_id
            self._sessions.remove_session(sid)
            self._pending_by_session.pop(sid, None)
            for addr in [a for a, p in self._pending_connections.items() if p.session_id == sid]:
                del self._pending_connections[addr]
            for key in [k for k, r in self._pending_reconnects.items() if r.session_id == sid]:
                del self._pending_reconnects[key]
            logger.info("Session %d closed", sid)
        else:
            self._sessions.remove(peer)
            logger.info("Client %d left session %d", peer.client_id, peer.session_id)
        for member in members:
            if member is not peer:
                self._socket.send(data, member.address)

    def _is_host_address(self, address: Address) -> bool:
        peer = self._sessions.peer_at(address)
        return peer is not None and peer.is_host

    def _pop_pending(self, session_id: int) -> Address | None:
        queue = self._pending_by_session.get(session_id)
        if not queue:
            return None
        addr = queue.popleft()
        if not queue:
            del self._pending_by_session[session_id]
        self._pending_connections.pop(addr, None)
        return addr

    def _discard_pending(self, session_id: int, address: Address) -> None:
        queue = self._pending_by_session.get(session_id)
        if queue is not None:
            try:
                queue.remove(address)
            except ValueError:
                pass
            if not queue:
                del self._pending_by_session[session_id]

    def _send_deny(self, dest: Address, reason: str) -> None:
        self._socket.send_packet(NeonPacket.create(PacketType.CONNECT_DENY, 0, 0, 0, ConnectDeny(reason)), dest)

    def _perform_cleanup(self, now: float) -> None:
        if now - self._last_cleanup_ms < self._config.relay_cleanup_interval_ms:
            return
        self._last_cleanup_ms = now
        timeout = self._config.relay_client_timeout_ms
        self._socket.expire_dtls_sessions(timeout)

        for peer in self._sessions.stale_peers(now, timeout):
            if self._sessions.peer_at(peer.address) is peer:
                logger.info(
                    "Evicting silent %s of session %d",
                    "host" if peer.is_host else f"client {peer.client_id}",
                    peer.session_id,
                )
                self._remove_member(peer, 0)

        for addr, pending in list(self._pending_connections.items()):
            if now - pending.requested_at_ms > timeout:
                del self._pending_connections[addr]
                self._discard_pending(pending.session_id, addr)
        for key, r in list(self._pending_reconnects.items()):
            if now - r.requested_at_ms > timeout:
                del self._pending_reconnects[key]
        for addr, limiter in list(self._rate_limiters.items()):
            if now - limiter.last_access_ms > timeout:
                del self._rate_limiters[addr]


def _reconnect_key(session_id: int, client_id: int) -> str:
    return f"{session_id}:{client_id}"
