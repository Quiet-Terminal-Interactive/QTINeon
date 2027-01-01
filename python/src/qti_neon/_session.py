"""Relay-side session membership."""

from __future__ import annotations

Address = tuple[str, int]


class _Peer:
    """One member of a session: its host (client ID 1) or a client."""

    __slots__ = ("session_id", "client_id", "address", "last_seen_ms")

    def __init__(self, session_id: int, client_id: int, address: Address, now_ms: float) -> None:
        self.session_id = session_id
        self.client_id = client_id
        self.address = address
        self.last_seen_ms = now_ms

    @property
    def is_host(self) -> bool:
        return self.client_id == 1


class _SessionManager:
    """Sessions keyed by ID, each mapping client IDs to peers, plus an address index.

    An address belongs to at most one peer and a client ID to at most one address.
    """

    def __init__(self) -> None:
        self._sessions: dict[int, dict[int, _Peer]] = {}
        self._by_address: dict[Address, _Peer] = {}

    def has_session(self, session_id: int) -> bool:
        return session_id in self._sessions

    def host(self, session_id: int) -> _Peer | None:
        members = self._sessions.get(session_id)
        return members.get(1) if members else None

    def member(self, session_id: int, client_id: int) -> _Peer | None:
        members = self._sessions.get(session_id)
        return members.get(client_id) if members else None

    def peer_at(self, address: Address) -> _Peer | None:
        return self._by_address.get(address)

    def members(self, session_id: int) -> list[_Peer]:
        """Members of the session ordered by client ID (host first)."""
        members = self._sessions.get(session_id)
        if not members:
            return []
        return [members[cid] for cid in sorted(members)]

    def client_count(self, session_id: int) -> int:
        members = self._sessions.get(session_id)
        if not members:
            return 0
        return len(members) - (1 if 1 in members else 0)

    def total_clients(self) -> int:
        return sum(self.client_count(sid) for sid in self._sessions)

    def register_host(self, session_id: int, address: Address, now_ms: float) -> None:
        host = _Peer(session_id, 1, address, now_ms)
        self._sessions[session_id] = {1: host}
        self._by_address[address] = host

    def bind(self, session_id: int, client_id: int, address: Address, now_ms: float) -> None:
        """Bind *client_id* to *address*, replacing any earlier binding of either."""
        members = self._sessions.get(session_id)
        if members is None:
            return
        at_address = self._by_address.get(address)
        if at_address is not None:
            self.remove(at_address)
        previous = members.get(client_id)
        if previous is not None:
            self.remove(previous)
        peer = _Peer(session_id, client_id, address, now_ms)
        members[client_id] = peer
        self._by_address[address] = peer

    def remove(self, peer: _Peer) -> None:
        members = self._sessions.get(peer.session_id)
        if members is not None and members.get(peer.client_id) is peer:
            del members[peer.client_id]
        if self._by_address.get(peer.address) is peer:
            del self._by_address[peer.address]

    def remove_session(self, session_id: int) -> list[_Peer]:
        members = self.members(session_id)
        self._sessions.pop(session_id, None)
        for p in members:
            if self._by_address.get(p.address) is p:
                del self._by_address[p.address]
        return members

    def touch(self, address: Address, now_ms: float) -> None:
        peer = self._by_address.get(address)
        if peer is not None:
            peer.last_seen_ms = now_ms

    def stale_peers(self, now_ms: float, threshold_ms: int) -> list[_Peer]:
        """Peers silent for longer than *threshold_ms*: hosts first, then clients."""
        hosts: list[_Peer] = []
        clients: list[_Peer] = []
        for sid in list(self._sessions):
            for p in self.members(sid):
                if now_ms - p.last_seen_ms > threshold_ms:
                    (hosts if p.is_host else clients).append(p)
        return hosts + clients
