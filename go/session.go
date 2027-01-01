package qtineon

import (
	"net"
	"sort"
	"time"
)

// peer is one member of a session: its host (client ID 1) or a client.
type peer struct {
	sessionID int32
	clientID  uint8
	address   net.UDPAddr
	lastSeen  time.Time
}

func (p *peer) isHost() bool { return p.clientID == 1 }

// sessionManager holds relay-side session membership: sessions keyed by ID, each mapping client IDs to peers, plus an address index. An address belongs to at most one peer and a client ID to at most one address.
type sessionManager struct {
	sessions  map[int32]map[uint8]*peer
	byAddress map[string]*peer
	order     []int32
}

func newSessionManager() *sessionManager {
	return &sessionManager{sessions: make(map[int32]map[uint8]*peer), byAddress: make(map[string]*peer)}
}

func (m *sessionManager) host(sessionID int32) *peer {
	return m.sessions[sessionID][1]
}

func (m *sessionManager) member(sessionID int32, clientID uint8) *peer {
	return m.sessions[sessionID][clientID]
}

func (m *sessionManager) peerAt(addr net.UDPAddr) *peer {
	return m.byAddress[addr.String()]
}

// members returns the session's members ordered by client ID (host first).
func (m *sessionManager) members(sessionID int32) []*peer {
	members := m.sessions[sessionID]
	out := make([]*peer, 0, len(members))
	for _, p := range members {
		out = append(out, p)
	}
	sort.Slice(out, func(i, j int) bool { return out[i].clientID < out[j].clientID })
	return out
}

func (m *sessionManager) clientCount(sessionID int32) int {
	members, ok := m.sessions[sessionID]
	if !ok {
		return 0
	}
	if _, hasHost := members[1]; hasHost {
		return len(members) - 1
	}
	return len(members)
}

func (m *sessionManager) totalClients() int {
	total := 0
	for sid := range m.sessions {
		total += m.clientCount(sid)
	}
	return total
}

func (m *sessionManager) registerHost(sessionID int32, addr net.UDPAddr, now time.Time) {
	h := &peer{sessionID: sessionID, clientID: 1, address: addr, lastSeen: now}
	m.sessions[sessionID] = map[uint8]*peer{1: h}
	m.order = append(m.order, sessionID)
	m.byAddress[addr.String()] = h
}

// bind binds clientID to addr, replacing any earlier binding of either.
func (m *sessionManager) bind(sessionID int32, clientID uint8, addr net.UDPAddr, now time.Time) {
	members, ok := m.sessions[sessionID]
	if !ok {
		return
	}
	if at := m.byAddress[addr.String()]; at != nil {
		m.remove(at)
	}
	if prev := members[clientID]; prev != nil {
		m.remove(prev)
	}
	p := &peer{sessionID: sessionID, clientID: clientID, address: addr, lastSeen: now}
	members[clientID] = p
	m.byAddress[addr.String()] = p
}

func (m *sessionManager) remove(p *peer) {
	if members, ok := m.sessions[p.sessionID]; ok && members[p.clientID] == p {
		delete(members, p.clientID)
	}
	key := p.address.String()
	if m.byAddress[key] == p {
		delete(m.byAddress, key)
	}
}

func (m *sessionManager) removeSession(sessionID int32) []*peer {
	members := m.members(sessionID)
	delete(m.sessions, sessionID)
	for i, sid := range m.order {
		if sid == sessionID {
			m.order = append(m.order[:i], m.order[i+1:]...)
			break
		}
	}
	for _, p := range members {
		key := p.address.String()
		if m.byAddress[key] == p {
			delete(m.byAddress, key)
		}
	}
	return members
}

func (m *sessionManager) touch(addr net.UDPAddr, now time.Time) {
	if p := m.byAddress[addr.String()]; p != nil {
		p.lastSeen = now
	}
}

// stalePeers returns peers silent for longer than threshold: hosts first, then clients.
func (m *sessionManager) stalePeers(now time.Time, threshold time.Duration) []*peer {
	var hosts, clients []*peer
	for _, sid := range append([]int32(nil), m.order...) {
		for _, p := range m.members(sid) {
			if now.Sub(p.lastSeen) > threshold {
				if p.isHost() {
					hosts = append(hosts, p)
				} else {
					clients = append(clients, p)
				}
			}
		}
	}
	return append(hosts, clients...)
}
