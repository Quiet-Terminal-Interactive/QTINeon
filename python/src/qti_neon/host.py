"""Neon session host."""

from __future__ import annotations

import logging
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Callable

from ._ack import _AckTracker, _DuplicateFilter
from ._config import NeonConfig
from ._lifecycle import _Lifecycle
from ._protocol import (
    VERSION,
    Ack,
    ConnectAccept,
    ConnectDeny,
    ConnectRequest,
    DisconnectNotice,
    GamePacket,
    HostRegister,
    NeonPacket,
    PacketHeader,
    PacketType,
    PacketTypeRegistry,
    Ping,
    Pong,
    ReconnectRequest,
    SessionConfig,
    is_valid_name,
)
from ._registry import GamePacketRegistry
from ._socket import _NeonSocket, address_host, parse_address

logger = logging.getLogger(__name__)

GamePacketCallback = Callable[[int, int, bytes, int], None]
"""Called with ``(packet_type, sender_id, payload, sequence)`` for each game packet."""


@dataclass(frozen=True)
class _Client:
    name: str
    token: int


@dataclass(frozen=True)
class _ReservedClient:
    name: str
    token: int
    disconnected_at_ms: float


def _now_ms() -> float:
    return time.monotonic() * 1000.0


def _new_token() -> int:
    while True:
        token = secrets.randbits(64)
        if token:
            return token


class NeonHost(_Lifecycle):
    """Session host for the Neon multiplayer protocol.

    Registers a session with the relay, admits clients (assigning client IDs
    and reconnect tokens), delivers `SessionConfig` reliably, answers pings and
    hands game packets to the application. Its behaviour is the same in every
    QTI Neon implementation; see ARCHITECTURE.md.

    ```python
    import threading
    from qti_neon import NeonHost, NeonConfig

    host = NeonHost(42, "relay.example.com:7777", NeonConfig())
    host.set_client_connect_callback(lambda cid, name, sid: print(f"{name} joined"))
    host.set_unhandled_packet_callback(lambda ptype, sender, payload, seq: handle(ptype, sender, payload))
    threading.Thread(target=host.start_and_run, daemon=True).start()
    ```
    """

    def __init__(self, session_id: int, relay_address: str, config: NeonConfig | None = None) -> None:
        """Create a host for *session_id*.

        Args:
            session_id: Session to register; must be positive.
            relay_address: Relay address as ``"host:port"``.
            config: Protocol configuration. Uses defaults when ``None``.

        Raises:
            ValueError: if *session_id* is not positive or the address is malformed.
            OSError: if the local socket cannot be opened.
        """
        super().__init__()
        if isinstance(session_id, bool) or not isinstance(session_id, int):
            raise TypeError(f"session_id must be an int, got {type(session_id).__name__}")
        if not 0 < session_id <= 0x7FFFFFFF:
            raise ValueError(f"session_id must be 1-2147483647, got {session_id}")
        self._session_id = session_id
        self._config = config or NeonConfig()
        self._relay_addr = parse_address(relay_address)
        self._relay_host = address_host(relay_address)
        self._config_acks = _AckTracker(self._config.host_ack_timeout_ms, self._config.host_max_ack_retries)
        self._reliable = _AckTracker(
            self._config.reliable_packet_timeout_ms, self._config.reliable_packet_max_retries
        )
        self._duplicates = _DuplicateFilter()
        self._socket = _NeonSocket(config=self._config)
        self._socket.set_expected_peer(self._relay_addr)

        self._lock = threading.Lock()
        self._seq_lock = threading.Lock()
        self._next_sequence = 0
        self._connected: dict[int, _Client] = {}
        self._reserved: dict[int, _ReservedClient] = {}
        self._last_ping_ms = 0.0

        self._client_connect_callback: Callable[[int, str, int], None] | None = None
        self._client_deny_callback: Callable[[str, str], None] | None = None
        self._client_disconnect_callback: Callable[[int], None] | None = None
        self._ping_received_callback: Callable[[int], None] | None = None
        self._unhandled_packet_callback: GamePacketCallback | None = None
        self._delivery_failed_callback: Callable[[int], None] | None = None
        self._game_packet_registry: GamePacketRegistry | None = None

    # ------------------------------------------------------------------ #
    # Callbacks                                                            #
    # ------------------------------------------------------------------ #

    def set_client_connect_callback(self, callback: Callable[[int, str, int], None] | None) -> None:
        """Called with ``(client_id, name, session_id)`` when a client joins or rejoins."""
        self._client_connect_callback = callback

    def set_client_deny_callback(self, callback: Callable[[str, str], None] | None) -> None:
        """Called with ``(name, reason)`` when the host denies a connection or reconnection by a known name."""
        self._client_deny_callback = callback

    def set_client_disconnect_callback(self, callback: Callable[[int], None] | None) -> None:
        """Called with the client ID when a client disconnects or the relay evicts it."""
        self._client_disconnect_callback = callback

    def set_ping_received_callback(self, callback: Callable[[int], None] | None) -> None:
        """Called with the sender's client ID for every PING received from a client."""
        self._ping_received_callback = callback

    def set_unhandled_packet_callback(self, callback: GamePacketCallback | None) -> None:
        """Called with ``(packet_type, sender_id, payload, sequence)`` for every game packet (type ``>= 0x10``)."""
        self._unhandled_packet_callback = callback

    def set_delivery_failed_callback(self, callback: Callable[[int], None] | None) -> None:
        """Called with the sequence number of a reliable packet that was never acknowledged."""
        self._delivery_failed_callback = callback

    def set_game_packet_registry(self, registry: GamePacketRegistry | None) -> None:
        """Set the game packet types advertised to clients. Without one, an empty registry is sent."""
        self._game_packet_registry = registry

    # ------------------------------------------------------------------ #
    # Lifecycle                                                            #
    # ------------------------------------------------------------------ #

    def _do_start(self) -> None:
        cfg = self._config
        if cfg.is_dtls_enabled:
            self._socket.perform_client_handshake(
                cfg.dtls_config, self._relay_addr, cfg.client_connection_timeout_ms,  # type: ignore[arg-type]
                server_name=self._relay_host,
            )
        self._socket.send_packet(
            NeonPacket.create(
                PacketType.HOST_REGISTER, self._next_seq(), 1, 0, HostRegister(self._session_id, _new_token())
            ),
            self._relay_addr,
        )
        deadline = time.monotonic() + cfg.client_connection_timeout_ms / 1000.0
        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise OSError("Relay registration timed out")
                self._socket.set_blocking(True, remaining)
                result = self._socket.receive_packet()
                if result is None:
                    continue
                payload = result[0].payload
                if (
                    isinstance(payload, ConnectAccept)
                    and payload.client_id == 1
                    and payload.session_id == self._session_id
                ):
                    logger.info("Registered with relay for session %d", self._session_id)
                    self._last_ping_ms = _now_ms()
                    return
                if isinstance(payload, ConnectDeny):
                    raise OSError(f"Registration denied: {payload.reason}")
        finally:
            self._socket.set_blocking(False)

    def _do_stop(self) -> None:
        deadline = time.monotonic() + self._config.host_graceful_shutdown_timeout_ms / 1000.0
        while self._config_acks.has_pending and time.monotonic() < deadline:
            try:
                self._process_packets()
                self._retransmit(_now_ms())
            except OSError:
                break
            time.sleep(0.01)
        try:
            self._socket.send_packet(
                NeonPacket.create(PacketType.DISCONNECT_NOTICE, self._next_seq(), 1, 0, DisconnectNotice()),
                self._relay_addr,
            )
        except OSError:
            pass
        self._socket.close()

    def start_and_run(self) -> None:
        """Start the host and run its loop until `stop` is called.

        Intended to run on a dedicated thread.

        Raises:
            OSError: if registration fails.
        """
        self.start()
        self._run()

    def _run(self) -> None:
        while self.is_running:
            try:
                self._process_packets()
                self._tick(_now_ms())
                time.sleep(self._config.host_processing_loop_sleep_ms / 1000.0)
            except OSError as exc:
                if not self._socket.is_closed:
                    logger.warning("IO error in host loop: %s", exc)
                break
            except Exception:
                logger.exception("Unexpected error in host loop; continuing")

    def close(self) -> None:
        """Stop the host if it is running, otherwise just close its socket."""
        if self.is_running:
            self.stop()
        else:
            self._socket.close()

    # ------------------------------------------------------------------ #
    # Packet handling                                                      #
    # ------------------------------------------------------------------ #

    def _process_packets(self) -> None:
        while True:
            result = self._socket.receive_packet()
            if result is None:
                return
            self._handle_packet(result[0])

    def _tick(self, now: float) -> None:
        self._retransmit(now)
        self._expire_reservations(now)
        if now - self._last_ping_ms >= self._config.host_ping_interval_ms:
            self._last_ping_ms = now
            self._socket.send_packet(
                NeonPacket.create(PacketType.PING, self._next_seq(), 1, 0, Ping(int(time.time() * 1000))),
                self._relay_addr,
            )

    def _handle_packet(self, packet: NeonPacket) -> None:
        header = packet.header
        payload = packet.payload
        match payload:
            case ConnectRequest():
                self._handle_connect_request(payload)
            case ReconnectRequest():
                self._handle_reconnect_request(payload)
            case Ping():
                self._handle_ping(payload, header)
            case Ack():
                for seq in payload.sequences:
                    self._config_acks.acknowledge(seq)
                    self._reliable.acknowledge(seq)
            case DisconnectNotice():
                self._handle_disconnect(header.client_id)
            case GamePacket():
                cb = self._unhandled_packet_callback
                if cb is not None:
                    cb(header.packet_type, header.client_id, payload.payload, header.sequence)
            case _:
                pass

    def _handle_connect_request(self, req: ConnectRequest) -> None:
        name = req.name
        with self._lock:
            reason: str | None = None
            if not is_valid_name(name):
                reason = "Invalid name"
            elif len(self._connected) >= self._config.max_clients_per_session:
                reason = "Session full"
            elif self._name_in_use(name):
                reason = "Name taken"
            client_id = self._lowest_free_id() if reason is None else 0
            if reason is None and client_id == 0:
                reason = "Session full"
            if reason is not None:
                self._deny(name, reason, 0)
                return
            token = _new_token()
            self._connected[client_id] = _Client(name, token)
            self._duplicates.forget(client_id)
        self._admit(client_id, name, token)
        logger.info("Client %d (%s) connected to session %d", client_id, name, self._session_id)

    def _handle_reconnect_request(self, req: ReconnectRequest) -> None:
        client_id = req.previous_client_id
        with self._lock:
            current = self._connected.get(client_id)
            held = self._reserved.get(client_id)
            known = current or held
            known_name = known.name if known is not None else None
            expected = known.token if known is not None else 0
            if req.session_id != self._session_id or known is None or expected != req.token:
                self._deny(known_name, "Reconnect denied", client_id)
                return
            if current is None and held is not None and (
                _now_ms() - held.disconnected_at_ms > self._config.host_session_token_timeout_ms
            ):
                del self._reserved[client_id]
                self._deny(known_name, "Token expired", client_id)
                return
            name = known.name
            token = _new_token()
            self._reserved.pop(client_id, None)
            self._connected[client_id] = _Client(name, token)
        self._config_acks.forget_destination(client_id)
        self._admit(client_id, name, token)
        logger.info("Client %d (%s) reconnected to session %d", client_id, name, self._session_id)

    def _admit(self, client_id: int, name: str, token: int) -> None:
        """Send CONNECT_ACCEPT, SESSION_CONFIG and PACKET_TYPE_REGISTRY, then fire the connect callback."""
        self._socket.send_packet(
            NeonPacket.create(
                PacketType.CONNECT_ACCEPT, self._next_seq(), 1, 0, ConnectAccept(client_id, self._session_id, token)
            ),
            self._relay_addr,
        )
        cfg_packet = NeonPacket.create(
            PacketType.SESSION_CONFIG,
            self._next_seq(),
            1,
            client_id,
            SessionConfig(VERSION, self._config.host_session_tick_rate, self._config.host_session_max_packet_size),
        )
        self._socket.send_packet(cfg_packet, self._relay_addr)
        self._config_acks.track(cfg_packet, _now_ms())
        registry = self._game_packet_registry
        types = registry.build_registry() if registry is not None else PacketTypeRegistry(())
        self._socket.send_packet(
            NeonPacket.create(PacketType.PACKET_TYPE_REGISTRY, self._next_seq(), 1, client_id, types),
            self._relay_addr,
        )
        cb = self._client_connect_callback
        if cb is not None:
            cb(client_id, name, self._session_id)

    def _handle_ping(self, ping: Ping, header: PacketHeader) -> None:
        sender = header.client_id
        if sender == 0:
            return
        self._socket.send_packet(
            NeonPacket.create(PacketType.PONG, self._next_seq(), 1, sender, Pong(ping.timestamp)),
            self._relay_addr,
        )
        cb = self._ping_received_callback
        if cb is not None:
            cb(sender)

    def _handle_disconnect(self, client_id: int) -> None:
        with self._lock:
            client = self._connected.pop(client_id, None)
            if client is None:
                return
            self._reserved[client_id] = _ReservedClient(client.name, client.token, _now_ms())
        self._config_acks.forget_destination(client_id)
        self._reliable.forget_destination(client_id)
        cb = self._client_disconnect_callback
        if cb is not None:
            cb(client_id)
        logger.info("Client %d (%s) disconnected from session %d", client_id, client.name, self._session_id)

    def _retransmit(self, now: float) -> None:
        cfg = self._config_acks.process(now)
        for pkt in cfg.resend:
            self._socket.send_packet(pkt, self._relay_addr)
        for seq in cfg.failed:
            logger.warning("SESSION_CONFIG with sequence %d was never acknowledged", seq)
        rel = self._reliable.process(now)
        for pkt in rel.resend:
            self._socket.send_packet(pkt, self._relay_addr)
        cb = self._delivery_failed_callback
        for seq in rel.failed:
            if cb is not None:
                cb(seq)

    def _expire_reservations(self, now: float) -> None:
        timeout = self._config.host_session_token_timeout_ms
        with self._lock:
            for cid in [c for c, r in self._reserved.items() if now - r.disconnected_at_ms > timeout]:
                del self._reserved[cid]

    def _name_in_use(self, name: str) -> bool:
        return any(c.name == name for c in self._connected.values()) or any(
            r.name == name for r in self._reserved.values()
        )

    def _lowest_free_id(self) -> int:
        for cid in range(2, 255):
            if cid not in self._connected and cid not in self._reserved:
                return cid
        return 0

    def _deny(self, name: str | None, reason: str, dest_id: int) -> None:
        self._socket.send_packet(
            NeonPacket.create(PacketType.CONNECT_DENY, self._next_seq(), 1, dest_id, ConnectDeny(reason)),
            self._relay_addr,
        )
        cb = self._client_deny_callback
        if cb is not None and name:
            cb(name, reason)

    # ------------------------------------------------------------------ #
    # Public API                                                           #
    # ------------------------------------------------------------------ #

    def send_packet(self, payload: bytes, packet_type: int, dest_id: int) -> int:
        """Send a game packet.

        Args:
            payload: Payload bytes, at most ``host_session_max_packet_size``.
            packet_type: Type byte, ``0x10``-``0xFF``.
            dest_id: Destination client ID, or ``0`` to broadcast to every client.

        Returns:
            The packet's sequence number (0-65535).
        """
        packet = self._build_game_packet(payload, packet_type, dest_id)
        self._socket.send_packet(packet, self._relay_addr)
        return packet.header.sequence

    def send_reliable_packet(self, payload: bytes, packet_type: int, dest_id: int) -> int:
        """Send a game packet to one client and resend it until it is acknowledged.

        If the client never calls ``acknowledge_packet`` for it, the delivery
        failed callback fires.

        Args:
            dest_id: Destination client ID, 2-254.

        Returns:
            The packet's sequence number (0-65535).
        """
        if not 2 <= dest_id <= 254:
            raise ValueError(f"Reliable packets need a single client destination (2-254), got {dest_id}")
        packet = self._build_game_packet(payload, packet_type, dest_id)
        self._socket.send_packet(packet, self._relay_addr)
        self._reliable.track(packet, _now_ms())
        return packet.header.sequence

    def acknowledge_packet(self, sender_id: int, sequence: int) -> bool:
        """Acknowledge a packet from *sender_id* so a reliable sender stops resending it.

        Returns:
            ``True`` the first time this packet is acknowledged, ``False`` for a duplicate.
        """
        self._socket.send_packet(
            NeonPacket.create(PacketType.ACK, self._next_seq(), 1, sender_id, Ack((sequence & 0xFFFF,))),
            self._relay_addr,
        )
        return self._duplicates.first_time(sender_id, sequence)

    def _build_game_packet(self, payload: bytes, packet_type: int, dest_id: int) -> NeonPacket:
        if not 0x10 <= packet_type <= 0xFF:
            raise ValueError("Game packet types must be 0x10-0xFF")
        if not 0 <= dest_id <= 254 or dest_id == 1:
            raise ValueError(f"Invalid destination: {dest_id}")
        if len(payload) > self._config.host_session_max_packet_size:
            raise ValueError(
                f"Payload of {len(payload)} bytes exceeds maxPacketSize {self._config.host_session_max_packet_size}"
            )
        return NeonPacket(PacketHeader.create(packet_type, self._next_seq(), 1, dest_id), GamePacket(bytes(payload)))

    def connected_clients(self) -> dict[int, str]:
        """Return a snapshot of connected clients, ``{client_id: name}``, ordered by ID."""
        with self._lock:
            return {cid: self._connected[cid].name for cid in sorted(self._connected)}

    @property
    def session_id(self) -> int:
        """The session this host serves."""
        return self._session_id

    def local_address(self) -> tuple[str, int]:
        """Return the local ``(host, port)`` of the host's socket."""
        return self._socket.local_address()

    def _next_seq(self) -> int:
        with self._seq_lock:
            seq = self._next_sequence & 0xFFFF
            self._next_sequence += 1
            return seq
