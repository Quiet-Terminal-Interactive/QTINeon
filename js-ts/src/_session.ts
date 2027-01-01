import { Address, addressKey } from "./_socket";

/** One member of a session: its host (client ID 1) or a client. */
export class Peer {
  constructor(
    readonly sessionId: number,
    readonly clientId: number,
    readonly address: Address,
    public lastSeenMs: number
  ) { }

  get isHost(): boolean {
    return this.clientId === 1;
  }
}

/**
 * Relay-side session membership: sessions keyed by ID, each mapping client IDs to peers, plus an
 * address index. An address belongs to at most one peer and a client ID to at most one address.
 */
export class SessionManager {
  private readonly sessions = new Map<number, Map<number, Peer>>();
  private readonly byAddress = new Map<string, Peer>();

  hasSession(sessionId: number): boolean {
    return this.sessions.has(sessionId);
  }

  host(sessionId: number): Peer | undefined {
    return this.sessions.get(sessionId)?.get(1);
  }

  member(sessionId: number, clientId: number): Peer | undefined {
    return this.sessions.get(sessionId)?.get(clientId);
  }

  peerAt(address: Address): Peer | undefined {
    return this.byAddress.get(addressKey(address));
  }

  /** Members of the session ordered by client ID (host first). */
  members(sessionId: number): Peer[] {
    const members = this.sessions.get(sessionId);
    if (!members) return [];
    return [...members.values()].sort((a, b) => a.clientId - b.clientId);
  }

  clientCount(sessionId: number): number {
    const members = this.sessions.get(sessionId);
    if (!members) return 0;
    return members.size - (members.has(1) ? 1 : 0);
  }

  totalClients(): number {
    let total = 0;
    for (const sid of this.sessions.keys()) total += this.clientCount(sid);
    return total;
  }

  registerHost(sessionId: number, address: Address, nowMs: number): void {
    const host = new Peer(sessionId, 1, address, nowMs);
    this.sessions.set(sessionId, new Map([[1, host]]));
    this.byAddress.set(addressKey(address), host);
  }

  /** Binds `clientId` to `address`, replacing any earlier binding of either. */
  bind(sessionId: number, clientId: number, address: Address, nowMs: number): void {
    const members = this.sessions.get(sessionId);
    if (!members) return;
    const atAddress = this.byAddress.get(addressKey(address));
    if (atAddress) this.remove(atAddress);
    const previous = members.get(clientId);
    if (previous) this.remove(previous);
    const peer = new Peer(sessionId, clientId, address, nowMs);
    members.set(clientId, peer);
    this.byAddress.set(addressKey(address), peer);
  }

  remove(peer: Peer): void {
    const members = this.sessions.get(peer.sessionId);
    if (members?.get(peer.clientId) === peer) members.delete(peer.clientId);
    const key = addressKey(peer.address);
    if (this.byAddress.get(key) === peer) this.byAddress.delete(key);
  }

  removeSession(sessionId: number): Peer[] {
    const members = this.members(sessionId);
    this.sessions.delete(sessionId);
    for (const p of members) {
      const key = addressKey(p.address);
      if (this.byAddress.get(key) === p) this.byAddress.delete(key);
    }
    return members;
  }

  touch(address: Address, nowMs: number): void {
    const peer = this.byAddress.get(addressKey(address));
    if (peer) peer.lastSeenMs = nowMs;
  }

  /** Peers silent for longer than `thresholdMs`: hosts first, then clients. */
  stalePeers(nowMs: number, thresholdMs: number): Peer[] {
    const hosts: Peer[] = [];
    const clients: Peer[] = [];
    for (const sid of [...this.sessions.keys()]) {
      for (const p of this.members(sid)) {
        if (nowMs - p.lastSeenMs > thresholdMs) (p.isHost ? hosts : clients).push(p);
      }
    }
    return [...hosts, ...clients];
  }
}
