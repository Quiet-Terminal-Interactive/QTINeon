"""Neon relay-connected client."""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable

from ._ack import _AckTracker, _DuplicateFilter
from ._config import NeonConfig
from ._lifecycle import State, _Lifecycle
from ._protocol import (
    VERSION,
    Ack,
    ConnectAccept,
    ConnectDeny,
    ConnectRequest,
    DisconnectNotice,
    GamePacket,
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
from ._socket import _NeonSocket, address_host, parse_address

logger = logging.getLogger(__name__)

GamePacketCallback = Callable[[int, int, bytes, int], None]
"""Called with ``(packet_type, sender_id, payload, sequence)`` for each game packet."""


class _Denied(OSError):
    def __init__(self, reason: str) -> None:
        super().__init__(f"Connection denied: {reason}")


def _now_ms() -> float:
    return time.monotonic() * 1000.0


class NeonClient(_Lifecycle):
    """Relay-connected client for the Neon multiplayer protocol.

    Call `connect` to join a session, then drive the client with `run` on a
    dedicated thread (or call `process_packets` from your own loop). The
    client pings the host periodically, acknowledges `SessionConfig`, and can
    rejoin with `reconnect` using the token it was issued. Its behaviour is the
    same in every QTI Neon implementation; see ARCHITECTURE.md.

    ```python
    import threading
    from qti_neon import NeonClient, NeonConfig

    client = NeonClient("player1", NeonConfig())
    client.set_unhandled_packet_callback(lambda ptype, sender, payload, seq: handle(ptype, sender, payload))
    if client.connect(42, "relay.example.com:7777"):
        threading.Thread(target=client.run, daemon=True).start()
    ```
    """

    def __init__(self, name: str, config: NeonConfig | None = None) -> None:
        """Create a client.

        Args:
            name: Player name: 1-64 UTF-8 bytes, no control characters, no
                leading or trailing space (see `is_valid_name`).
            config: Protocol configuration. Uses defaults when ``None``.

        Raises:
            OSError: if the local socket cannot be opened.
        """
        super().__init__()
        self._name = name
        self._config = config or NeonConfig()
        self._socket = _NeonSocket(config=self._config)
        self._relay_addr: tuple[str, int] | None = None
        self._relay_host = ""
        self._client_id: int | None = None
        self._session_id = 0
        self._session_token = 0
        self._session_config: SessionConfig | None = None
        self._reliable = _AckTracker(
            self._config.reliable_packet_timeout_ms, self._config.reliable_packet_max_retries
        )
        self._duplicates = _DuplicateFilter()
        self._seq_lock = threading.Lock()
        self._next_sequence = 0
        self._last_ping_ms = 0.0
        self._reconnecting = False

        self._pong_callback: Callable[[Pong], None] | None = None
        self._session_config_callback: Callable[[SessionConfig], None] | None = None
        self._packet_type_registry_callback: Callable[[PacketTypeRegistry], None] | None = None
        self._unhandled_packet_callback: GamePacketCallback | None = None
        self._disconnect_callback: Callable[[int], None] | None = None
        self._delivery_failed_callback: Callable[[int], None] | None = None

    # ------------------------------------------------------------------ #
    # Callbacks                                                            #
    # ------------------------------------------------------------------ #

    def set_pong_callback(self, callback: Callable[[Pong], None] | None) -> None:
        """Called with every `Pong` received."""
        self._pong_callback = callback

    def set_session_config_callback(self, callback: Callable[[SessionConfig], None] | None) -> None:
        """Called with the session parameters when the host sends SESSION_CONFIG (after it is ACKed)."""
        self._session_config_callback = callback

    def set_packet_type_registry_callback(self, callback: Callable[[PacketTypeRegistry], None] | None) -> None:
        """Called with the host's game packet type registry."""
        self._packet_type_registry_callback = callback

    def set_unhandled_packet_callback(self, callback: GamePacketCallback | None) -> None:
        """Called with ``(packet_type, sender_id, payload, sequence)`` for every game packet addressed to this client."""
        self._unhandled_packet_callback = callback

    def set_disconnect_callback(self, callback: Callable[[int], None] | None) -> None:
        """Called with the client ID of a peer that disconnected; ``1`` means the host left and the session ended."""
        self._disconnect_callback = callback

    def set_delivery_failed_callback(self, callback: Callable[[int], None] | None) -> None:
        """Called with the sequence number of a reliable packet that was never acknowledged."""
        self._delivery_failed_callback = callback

    # ------------------------------------------------------------------ #
    # Lifecycle                                                            #
    # ------------------------------------------------------------------ #

    def connect(self, session_id: int, relay_address: str) -> bool:
        """Join a session through the relay.

        Blocks until the host accepts or denies the request, or
        ``client_connection_timeout_ms`` passes.

        Returns:
            ``True`` if the client joined the session.
        """
        try:
            if isinstance(session_id, bool) or not isinstance(session_id, int) \
                    or not -0x80000000 <= session_id <= 0x7FFFFFFF:
                raise ValueError(f"session_id must be a 32-bit integer, got {session_id!r}")
            self._session_id = session_id
            self._relay_addr = parse_address(relay_address)
            self._relay_host = address_host(relay_address)
            if not is_valid_name(self._name):
                raise ValueError("Invalid player name")
            self.start()
            return True
        except (OSError, ValueError, RuntimeError) as exc:
            logger.warning("Connection failed: %s", exc)
            return False

    def _do_start(self) -> None:
        relay = self._relay_addr
        assert relay is not None
        self._socket.set_expected_peer(relay)
        if self._config.is_dtls_enabled:
            self._socket.perform_client_handshake(
                self._config.dtls_config, relay, self._config.client_connection_timeout_ms,  # type: ignore[arg-type]
                server_name=self._relay_host,
            )
        self._socket.send_packet(
            NeonPacket.create(
                PacketType.CONNECT_REQUEST,
                self._next_seq(),
                0,
                1,
                ConnectRequest(VERSION, self._name, self._session_id, 0),
            ),
            relay,
        )
        accept = self._await_accept(0)
        self._client_id = accept.client_id
        self._session_token = accept.token
        self._last_ping_ms = _now_ms()
        logger.info("Connected as client %d to session %d", accept.client_id, self._session_id)

    def _await_accept(self, expected_id: int) -> ConnectAccept:
        """Wait for the CONNECT_ACCEPT (or CONNECT_DENY) answering a connect or reconnect request.

        *expected_id* is the client ID the accept must carry, or 0 to accept any.
        """
        deadline = time.monotonic() + self._config.client_connection_timeout_ms / 1000.0
        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise OSError("Connection timed out")
                self._socket.set_blocking(True, remaining)
                result = self._socket.receive_packet()
                if result is None:
                    continue
                payload = result[0].payload
                if isinstance(payload, ConnectAccept) and payload.session_id == self._session_id:
                    if (expected_id == 0 and 2 <= payload.client_id <= 254) or payload.client_id == expected_id:
                        return payload
                if isinstance(payload, ConnectDeny):
                    raise _Denied(payload.reason)
        finally:
            self._socket.set_blocking(False)

    def _do_stop(self) -> None:
        try:
            self._socket.send_packet(
                NeonPacket.create(PacketType.DISCONNECT_NOTICE, self._next_seq(), self._my_id(), 0, DisconnectNotice()),
                self._relay_addr,  # type: ignore[arg-type]
            )
        except OSError:
            pass
        self._socket.close()

    def close(self) -> None:
        """Stop the client if it is running, otherwise just close its socket."""
        if self.is_running:
            self.stop()
        else:
            self._socket.close()

    def run(self) -> None:
        """Run the client loop until the client stops. Intended to run on a dedicated thread."""
        while self.is_running:
            try:
                self.process_packets()
                time.sleep(self._config.client_processing_loop_sleep_ms / 1000.0)
            except OSError as exc:
                if not self._socket.is_closed:
                    logger.warning("IO error in client loop: %s", exc)
                break
            except Exception:
                logger.exception("Unexpected error in client loop; continuing")

    def process_packets(self) -> None:
        """Handle every waiting packet, then send the periodic ping and any due reliable resends.

        Call this from your own loop instead of `run` if you prefer.
        """
        if self._reconnecting:
            return
        while self.is_running:
            result = self._socket.receive_packet()
            if result is None:
                break
            self._handle_packet(result[0])
        if self.is_running:
            self._tick(_now_ms())

    def _tick(self, now: float) -> None:
        relay = self._relay_addr
        assert relay is not None
        if now - self._last_ping_ms >= self._config.client_ping_interval_ms:
            self._last_ping_ms = now
            self._socket.send_packet(
                NeonPacket.create(PacketType.PING, self._next_seq(), self._my_id(), 1, Ping(int(time.time() * 1000))),
                relay,
            )
        result = self._reliable.process(now)
        for pkt in result.resend:
            self._socket.send_packet(pkt, relay)
        cb = self._delivery_failed_callback
        for seq in result.failed:
            if cb is not None:
                cb(seq)

    def _handle_packet(self, packet: NeonPacket) -> None:
        header = packet.header
        if header.destination_id not in (0, self._my_id()):
            return
        sender = header.client_id
        payload = packet.payload
        relay = self._relay_addr
        assert relay is not None
        match payload:
            case Pong():
                if self._pong_callback is not None:
                    self._pong_callback(payload)
            case SessionConfig():
                if sender != 1:
                    return
                self._session_config = payload
                self._socket.send_packet(
                    NeonPacket.create(PacketType.ACK, self._next_seq(), self._my_id(), 1, Ack((header.sequence,))),
                    relay,
                )
                if self._session_config_callback is not None:
                    self._session_config_callback(payload)
            case PacketTypeRegistry():
                if sender != 1:
                    return
                if self._packet_type_registry_callback is not None:
                    self._packet_type_registry_callback(payload)
            case Ping():
                if sender != 0:
                    self._socket.send_packet(
                        NeonPacket.create(PacketType.PONG, self._next_seq(), self._my_id(), sender, Pong(payload.timestamp)),
                        relay,
                    )
            case Ack():
                for seq in payload.sequences:
                    self._reliable.acknowledge(seq)
            case DisconnectNotice():
                if self._disconnect_callback is not None:
                    self._disconnect_callback(sender)
            case GamePacket():
                if self._unhandled_packet_callback is not None:
                    self._unhandled_packet_callback(header.packet_type, sender, payload.payload, header.sequence)
            case _:
                pass

    # ------------------------------------------------------------------ #
    # Reconnect                                                            #
    # ------------------------------------------------------------------ #

    def reconnect(self, max_attempts: int = 0) -> bool:
        """Rejoin the session using the stored token.

        Use it after a network change or after `stop`. Attempts are spaced by
        an exponential backoff starting at ``client_initial_reconnect_delay_ms``.
        A denial ends the attempts immediately. On success the client is
        running again; call `run` again if its loop had exited.

        Args:
            max_attempts: Number of attempts; 0 or less uses
                ``client_max_reconnect_attempts``.

        Returns:
            ``True`` if the client rejoined.
        """
        client_id = self._client_id
        if client_id is None or self._relay_addr is None:
            logger.warning("Cannot reconnect: never connected")
            return False
        if self.state in (State.STARTING, State.STOPPING):
            return False
        attempts = max_attempts if max_attempts > 0 else self._config.client_max_reconnect_attempts
        self._reconnecting = True
        try:
            return self._reconnect_loop(client_id, attempts)
        finally:
            self._reconnecting = False

    def _reconnect_loop(self, client_id: int, attempts: int) -> bool:
        delay = self._config.client_initial_reconnect_delay_ms
        for attempt in range(attempts):
            if attempt > 0:
                time.sleep(delay / 1000.0)
                delay = min(delay * 2, self._config.client_max_reconnect_delay_ms)
            try:
                if self._attempt_reconnect(client_id):
                    return True
            except _Denied as exc:
                logger.warning("Reconnect failed: %s", exc)
                return False
            except OSError as exc:
                logger.debug("Reconnect attempt failed: %s", exc)
        return False

    def _attempt_reconnect(self, client_id: int) -> bool:
        relay = self._relay_addr
        assert relay is not None
        if self._socket.is_closed or self._config.is_dtls_enabled:
            if not self._socket.is_closed:
                self._socket.close()
            self._socket = _NeonSocket(config=self._config)
            self._socket.set_expected_peer(relay)
            if self._config.is_dtls_enabled:
                self._socket.perform_client_handshake(
                    self._config.dtls_config, relay, self._config.client_connection_timeout_ms,  # type: ignore[arg-type]
                    server_name=self._relay_host,
                )
        self._socket.send_packet(
            NeonPacket.create(
                PacketType.RECONNECT_REQUEST,
                self._next_seq(),
                client_id,
                1,
                ReconnectRequest(self._session_token, self._session_id, client_id),
            ),
            relay,
        )
        accept = self._await_accept(client_id)
        self._session_token = accept.token
        self._last_ping_ms = _now_ms()
        self._force_running()
        logger.info("Reconnected as client %d", client_id)
        return True

    # ------------------------------------------------------------------ #
    # Sending                                                              #
    # ------------------------------------------------------------------ #

    def send_packet(self, payload: bytes, packet_type: int, dest_id: int) -> int:
        """Send a game packet.

        Args:
            payload: Payload bytes, at most the session's ``max_packet_size``
                once SESSION_CONFIG has arrived.
            packet_type: Type byte, ``0x10``-``0xFF``.
            dest_id: ``0`` broadcasts to the whole session, ``1`` is the host, 2-254 a client.

        Returns:
            The packet's sequence number (0-65535).
        """
        packet = self._build_game_packet(payload, packet_type, dest_id)
        self._socket.send_packet(packet, self._relay_addr)  # type: ignore[arg-type]
        return packet.header.sequence

    def send_reliable_packet(self, payload: bytes, packet_type: int, dest_id: int) -> int:
        """Send a game packet to one peer and resend it until that peer acknowledges it.

        If it is never acknowledged, the delivery failed callback fires.

        Args:
            dest_id: ``1`` is the host, 2-254 a client.

        Returns:
            The packet's sequence number (0-65535).
        """
        if dest_id == 0:
            raise ValueError("Reliable packets need a single destination (1-254)")
        packet = self._build_game_packet(payload, packet_type, dest_id)
        self._socket.send_packet(packet, self._relay_addr)  # type: ignore[arg-type]
        self._reliable.track(packet, _now_ms())
        return packet.header.sequence

    def acknowledge_packet(self, sender_id: int, sequence: int) -> bool:
        """Acknowledge a packet from *sender_id* so a reliable sender stops resending it.

        Returns:
            ``True`` the first time this packet is acknowledged, ``False`` for a duplicate.
        """
        self._require_connected()
        self._socket.send_packet(
            NeonPacket.create(PacketType.ACK, self._next_seq(), self._my_id(), sender_id, Ack((sequence & 0xFFFF,))),
            self._relay_addr,  # type: ignore[arg-type]
        )
        return self._duplicates.first_time(sender_id, sequence)

    def _build_game_packet(self, payload: bytes, packet_type: int, dest_id: int) -> NeonPacket:
        self._require_connected()
        if not 0x10 <= packet_type <= 0xFF:
            raise ValueError("Game packet types must be 0x10-0xFF")
        if not 0 <= dest_id <= 254:
            raise ValueError(f"Invalid destination: {dest_id}")
        sc = self._session_config
        if sc is not None and len(payload) > sc.max_packet_size:
            raise ValueError(f"Payload of {len(payload)} bytes exceeds maxPacketSize {sc.max_packet_size}")
        return NeonPacket(
            PacketHeader.create(packet_type, self._next_seq(), self._my_id(), dest_id), GamePacket(bytes(payload))
        )

    def _require_connected(self) -> None:
        if self._client_id is None:
            raise RuntimeError("Not connected")

    # ------------------------------------------------------------------ #
    # Accessors                                                            #
    # ------------------------------------------------------------------ #

    @property
    def client_id(self) -> int | None:
        """The client ID assigned by the host, or ``None`` before the first successful connect."""
        return self._client_id

    @property
    def session_config(self) -> SessionConfig | None:
        """The last SESSION_CONFIG received, or ``None`` if none has arrived yet."""
        return self._session_config

    def local_address(self) -> tuple[str, int]:
        """Return the local ``(host, port)`` of the client's socket."""
        return self._socket.local_address()

    def _my_id(self) -> int:
        return self._client_id if self._client_id is not None else 0

    def _next_seq(self) -> int:
        with self._seq_lock:
            seq = self._next_sequence & 0xFFFF
            self._next_sequence += 1
            return seq
