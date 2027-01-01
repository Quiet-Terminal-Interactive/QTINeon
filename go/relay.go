package qtineon

import (
	"fmt"
	"log/slog"
	"net"
	"strconv"
	"time"
)

var relayLogger = slog.Default().With("component", "relay")

type pendingConnection struct {
	sessionID   int32
	addr        net.UDPAddr
	requestedAt time.Time
}

type pendingReconnect struct {
	sessionID   int32
	clientID    uint8
	addr        net.UDPAddr
	requestedAt time.Time
}

func reconnectKey(sessionID int32, clientID uint8) string {
	return fmt.Sprintf("%d:%d", sessionID, clientID)
}

// NeonRelay is a UDP relay server for the Neon multiplayer protocol.
//
// A relay routes packets between session hosts and clients. It manages session membership, enforces per-source rate limits, mediates the connect and reconnect handshakes, and evicts silent peers. It never interprets game packets. The exact behaviour is specified in ARCHITECTURE.md and is the same in every QTI Neon implementation.
//
//	relay, err := qtineon.NewRelay("0.0.0.0", qtineon.DefaultConfig())
//	go relay.StartAndRun()
//	// ... later ...
//	relay.Stop()
//
// Custom packet handling can be added with SetPacketHandler, replying with Send.
//
// All packet handling happens on the goroutine running StartAndRun.
type NeonRelay struct {
	lifecycle
	config *NeonConfig
	socket *neonSocket

	sessions           *sessionManager
	rateLimiters       map[string]*rateLimiter
	pendingConnections map[string]*pendingConnection
	pendingBySession   map[int32][]net.UDPAddr
	pendingReconnects  map[string]*pendingReconnect
	reconnectOrder     []string
	lastCleanup        time.Time

	packetHandler func(packet NeonPacket, source net.UDPAddr) bool
}

// NewRelay creates a relay bound to bindAddress (an IP address or host name, e.g. "0.0.0.0") on config.RelayPort. A nil config uses DefaultConfig.
func NewRelay(bindAddress string, config *NeonConfig) (*NeonRelay, error) {
	if config == nil {
		config = DefaultConfig()
	}
	if err := config.Validate(); err != nil {
		return nil, err
	}
	laddr, err := net.ResolveUDPAddr("udp4", net.JoinHostPort(bindAddress, strconv.Itoa(config.RelayPort)))
	if err != nil {
		return nil, err
	}
	socket, err := newNeonSocket(laddr, config)
	if err != nil {
		return nil, err
	}
	return &NeonRelay{
		config:             config,
		socket:             socket,
		sessions:           newSessionManager(),
		rateLimiters:       make(map[string]*rateLimiter),
		pendingConnections: make(map[string]*pendingConnection),
		pendingBySession:   make(map[int32][]net.UDPAddr),
		pendingReconnects:  make(map[string]*pendingReconnect),
		lastCleanup:        time.Now(),
	}, nil
}

// SetPacketHandler sets a handler called for every packet that passes rate limiting, before the relay's default handling. Return true from it to consume the packet. Pass nil to remove it. Set it before StartAndRun.
func (r *NeonRelay) SetPacketHandler(handler func(packet NeonPacket, source net.UDPAddr) bool) {
	r.packetHandler = handler
}

// Send sends a packet to dest, encrypting it if a DTLS session with that address exists.
func (r *NeonRelay) Send(packet NeonPacket, dest net.UDPAddr) error {
	return r.socket.sendPacket(packet, dest)
}

// Start starts the relay without running its loop. Use StartAndRun instead for typical use.
func (r *NeonRelay) Start() error {
	return r.start(func() error {
		if r.config.IsDTLSEnabled() {
			r.socket.enableServerDTLS(r.config.DTLS)
		}
		relayLogger.Info("NeonRelay started", "port", r.socket.localAddr().Port)
		return nil
	})
}

// Stop stops the relay and closes its socket.
func (r *NeonRelay) Stop() error {
	return r.stop(r.socket.close)
}

// Close stops the relay if it is running, otherwise just closes its socket.
func (r *NeonRelay) Close() error {
	if r.running() {
		return r.Stop()
	}
	return r.socket.close()
}

// StartAndRun starts the relay and runs its loop until Stop is called.
//
//	go relay.StartAndRun()
func (r *NeonRelay) StartAndRun() error {
	if err := r.Start(); err != nil {
		return err
	}
	sleep := time.Duration(r.config.RelayMainLoopSleepMs) * time.Millisecond
	for r.running() {
		safely(relayLogger.Warn, func() {
			r.processPackets()
			r.performCleanup(time.Now())
		})
		time.Sleep(sleep)
	}
	return nil
}

// IsRunning reports whether the relay is in the RUNNING state.
func (r *NeonRelay) IsRunning() bool { return r.running() }

// State returns the relay's lifecycle state.
func (r *NeonRelay) State() State { return r.get() }

// LocalAddress returns the local address the relay is bound to.
func (r *NeonRelay) LocalAddress() *net.UDPAddr {
	return r.socket.localAddr()
}

func (r *NeonRelay) processPackets() {
	for {
		packet, source, ok := r.socket.receivePacket()
		if !ok {
			return
		}
		now := time.Now()
		key := source.String()
		limiter, exists := r.rateLimiters[key]
		if !exists {
			if len(r.rateLimiters) >= r.config.MaxRateLimiters {
				relayLogger.Debug("Rate limiter capacity reached; packet discarded", "source", key)
				continue
			}
			limiter = newRateLimiter(r.config.MaxPacketsPerSecond, now)
			r.rateLimiters[key] = limiter
		}
		if !limiter.allowPacket(now) {
			relayLogger.Debug("Rate limited", "source", key)
			continue
		}
		r.sessions.touch(source, now)
		r.handlePacket(packet, source, now)
	}
}

func (r *NeonRelay) handlePacket(packet NeonPacket, source net.UDPAddr, now time.Time) {
	if r.packetHandler != nil && r.packetHandler(packet, source) {
		return
	}
	switch p := packet.Payload.(type) {
	case HostRegister:
		r.handleHostRegister(p, source, now)
	case ConnectRequest:
		r.handleConnectRequest(p, packet.Header, source, now)
	case ConnectAccept:
		r.handleConnectAccept(p, packet.Header, source, now)
	case ConnectDeny:
		r.handleConnectDeny(p, packet.Header, source)
	case ReconnectRequest:
		r.handleReconnectRequest(p, packet.Header, source, now)
	case DisconnectNotice:
		r.handleDisconnectNotice(packet.Header, source)
	default:
		r.routePacket(packet, source)
	}
}

func (r *NeonRelay) handleHostRegister(req HostRegister, source net.UDPAddr, now time.Time) {
	sid := req.SessionID
	if sid <= 0 {
		relayLogger.Warn("Rejected HOST_REGISTER: invalid sessionId", "sessionId", sid)
		return
	}
	existing := r.sessions.host(sid)
	if existing != nil && existing.address.String() != source.String() {
		r.sendDeny(source, "Session already exists")
		return
	}
	if existing == nil {
		if other := r.sessions.peerAt(source); other != nil {
			r.removeMember(other, 0)
		}
		r.sessions.registerHost(sid, source, now)
		relayLogger.Info("Host registered", "sessionId", sid, "source", source.String())
	}
	_ = r.socket.sendPacket(NewNeonPacket(ConnectAcceptType, 0, 0, 1,
		ConnectAccept{ClientID: 1, SessionID: sid, Token: req.HostToken}), source)
}

func (r *NeonRelay) handleConnectRequest(req ConnectRequest, header PacketHeader, source net.UDPAddr, now time.Time) {
	if r.isHostAddress(source) {
		return
	}
	sid := req.SessionID
	host := r.sessions.host(sid)
	if host == nil {
		r.sendDeny(source, "Session not found")
		return
	}
	key := source.String()
	if _, pending := r.pendingConnections[key]; pending {
		return
	}
	if r.sessions.totalClients() >= r.config.MaxTotalConnections {
		r.sendDeny(source, "Relay full")
		return
	}
	if r.sessions.clientCount(sid) >= r.config.MaxClientsPerSession {
		r.sendDeny(source, "Session full")
		return
	}
	if len(r.pendingConnections) >= r.config.MaxPendingConnections {
		r.sendDeny(source, "Relay busy")
		return
	}
	r.pendingConnections[key] = &pendingConnection{sessionID: sid, addr: source, requestedAt: now}
	r.pendingBySession[sid] = append(r.pendingBySession[sid], source)
	_ = r.socket.sendPacket(NewNeonPacket(ConnectRequestType, header.Sequence, 0, 1, req), host.address)
}

func (r *NeonRelay) handleConnectAccept(accept ConnectAccept, header PacketHeader, source net.UDPAddr, now time.Time) {
	sid := accept.SessionID
	cid := accept.ClientID
	host := r.sessions.host(sid)
	if host == nil || host.address.String() != source.String() {
		relayLogger.Debug("Ignoring CONNECT_ACCEPT from non-host", "source", source.String())
		return
	}
	if cid < 2 || cid > 254 {
		return
	}
	forward := NewNeonPacket(ConnectAcceptType, header.Sequence, 1, cid, accept)

	if rc, ok := r.takeReconnect(reconnectKey(sid, cid)); ok {
		r.sessions.bind(sid, cid, rc.addr, now)
		_ = r.socket.sendPacket(forward, rc.addr)
		relayLogger.Info("Reconnect confirmed", "clientId", cid, "sessionId", sid)
		return
	}

	clientAddr, ok := r.popPending(sid)
	if !ok {
		relayLogger.Warn("CONNECT_ACCEPT but no pending clients", "sessionId", sid)
		return
	}
	r.sessions.bind(sid, cid, clientAddr, now)
	_ = r.socket.sendPacket(forward, clientAddr)
	relayLogger.Info("Client joined", "clientId", cid, "sessionId", sid)
}

func (r *NeonRelay) handleConnectDeny(deny ConnectDeny, header PacketHeader, source net.UDPAddr) {
	sender := r.sessions.peerAt(source)
	if sender == nil || !sender.isHost() {
		return
	}
	sid := sender.sessionID
	dest := header.DestinationID
	if dest >= 2 && dest <= 254 {
		if rc, ok := r.takeReconnect(reconnectKey(sid, dest)); ok {
			_ = r.socket.sendPacket(NewNeonPacket(ConnectDenyType, header.Sequence, 1, dest, deny), rc.addr)
			return
		}
	}
	if clientAddr, ok := r.popPending(sid); ok {
		_ = r.socket.sendPacket(NewNeonPacket(ConnectDenyType, header.Sequence, 1, 0, deny), clientAddr)
	}
}

func (r *NeonRelay) handleReconnectRequest(req ReconnectRequest, header PacketHeader, source net.UDPAddr, now time.Time) {
	if r.isHostAddress(source) {
		return
	}
	sid := req.SessionID
	host := r.sessions.host(sid)
	if host == nil {
		r.sendDeny(source, "Session not found")
		return
	}
	key := reconnectKey(sid, req.PreviousClientID)
	_, exists := r.pendingReconnects[key]
	if !exists && len(r.pendingReconnects) >= r.config.MaxPendingConnections {
		r.sendDeny(source, "Relay busy")
		return
	}
	if !exists {
		r.reconnectOrder = append(r.reconnectOrder, key)
	}
	r.pendingReconnects[key] = &pendingReconnect{sessionID: sid, clientID: req.PreviousClientID, addr: source, requestedAt: now}
	if !exists {
		_ = r.socket.sendPacket(NewNeonPacket(ReconnectRequestType, header.Sequence, req.PreviousClientID, 1, req), host.address)
	}
}

func (r *NeonRelay) handleDisconnectNotice(header PacketHeader, source net.UDPAddr) {
	if p := r.sessions.peerAt(source); p != nil {
		r.removeMember(p, header.Sequence)
	}
	key := source.String()
	if pending, ok := r.pendingConnections[key]; ok {
		delete(r.pendingConnections, key)
		r.discardPending(pending.sessionID, key)
	}
	r.dropReconnects(func(rc *pendingReconnect) bool { return rc.addr.String() == key })
	delete(r.rateLimiters, key)
	r.socket.removeDTLSSession(source)
}

func (r *NeonRelay) routePacket(packet NeonPacket, source net.UDPAddr) {
	sender := r.sessions.peerAt(source)
	if sender == nil {
		relayLogger.Debug("Unroutable: not in any session", "source", source.String())
		return
	}
	header := packet.Header
	if header.ClientID != sender.clientID {
		relayLogger.Debug("Dropped packet with spoofed sender ID", "source", source.String())
		return
	}
	if (header.PacketType == uint8(SessionConfigType) || header.PacketType == uint8(PacketTypeRegistryType)) && !sender.isHost() {
		return
	}
	if ping, ok := packet.Payload.(Ping); ok && header.DestinationID == 0 {
		_ = r.socket.sendPacket(NewNeonPacket(PongType, 0, 0, sender.clientID, Pong{OriginalTimestamp: ping.Timestamp}), source)
		return
	}
	data, err := packet.ToBytes()
	if err != nil {
		return
	}
	if header.DestinationID == 0 {
		for _, m := range r.sessions.members(sender.sessionID) {
			if m != sender {
				_ = r.socket.send(data, m.address)
			}
		}
		return
	}
	dest := r.sessions.member(sender.sessionID, header.DestinationID)
	if dest == nil || dest == sender {
		relayLogger.Debug("Unroutable: destination not found", "source", source.String(), "dest", header.DestinationID)
		return
	}
	_ = r.socket.send(data, dest.address)
}

// removeMember removes p and tells the rest of its session; removing a host ends the session.
func (r *NeonRelay) removeMember(p *peer, sequence uint16) {
	notice, _ := NewNeonPacket(DisconnectNoticeType, sequence, p.clientID, 0, DisconnectNotice{}).ToBytes()
	members := r.sessions.members(p.sessionID)
	if p.isHost() {
		sid := p.sessionID
		r.sessions.removeSession(sid)
		delete(r.pendingBySession, sid)
		for k, pc := range r.pendingConnections {
			if pc.sessionID == sid {
				delete(r.pendingConnections, k)
			}
		}
		r.dropReconnects(func(rc *pendingReconnect) bool { return rc.sessionID == sid })
		relayLogger.Info("Session closed", "sessionId", sid)
	} else {
		r.sessions.remove(p)
		relayLogger.Info("Client left", "clientId", p.clientID, "sessionId", p.sessionID)
	}
	for _, m := range members {
		if m != p {
			_ = r.socket.send(notice, m.address)
		}
	}
}

func (r *NeonRelay) isHostAddress(addr net.UDPAddr) bool {
	p := r.sessions.peerAt(addr)
	return p != nil && p.isHost()
}

func (r *NeonRelay) popPending(sessionID int32) (net.UDPAddr, bool) {
	queue := r.pendingBySession[sessionID]
	if len(queue) == 0 {
		return net.UDPAddr{}, false
	}
	addr := queue[0]
	if len(queue) == 1 {
		delete(r.pendingBySession, sessionID)
	} else {
		r.pendingBySession[sessionID] = queue[1:]
	}
	delete(r.pendingConnections, addr.String())
	return addr, true
}

func (r *NeonRelay) discardPending(sessionID int32, key string) {
	queue := r.pendingBySession[sessionID]
	for i, a := range queue {
		if a.String() == key {
			queue = append(queue[:i:i], queue[i+1:]...)
			break
		}
	}
	if len(queue) == 0 {
		delete(r.pendingBySession, sessionID)
	} else {
		r.pendingBySession[sessionID] = queue
	}
}

func (r *NeonRelay) takeReconnect(key string) (*pendingReconnect, bool) {
	rc, ok := r.pendingReconnects[key]
	if ok {
		r.dropReconnects(func(c *pendingReconnect) bool { return c == rc })
	}
	return rc, ok
}

func (r *NeonRelay) dropReconnects(match func(*pendingReconnect) bool) {
	kept := r.reconnectOrder[:0]
	for _, k := range r.reconnectOrder {
		if rc, ok := r.pendingReconnects[k]; ok && match(rc) {
			delete(r.pendingReconnects, k)
			continue
		}
		kept = append(kept, k)
	}
	r.reconnectOrder = kept
}

func (r *NeonRelay) sendDeny(dest net.UDPAddr, reason string) {
	_ = r.socket.sendPacket(NewNeonPacket(ConnectDenyType, 0, 0, 0, ConnectDeny{Reason: reason}), dest)
}

func (r *NeonRelay) performCleanup(now time.Time) {
	if now.Sub(r.lastCleanup) < time.Duration(r.config.RelayCleanupIntervalMs)*time.Millisecond {
		return
	}
	r.lastCleanup = now
	timeout := time.Duration(r.config.RelayClientTimeoutMs) * time.Millisecond
	r.socket.expireDTLSSessions(timeout)

	for _, p := range r.sessions.stalePeers(now, timeout) {
		if r.sessions.peerAt(p.address) == p {
			relayLogger.Info("Evicting silent peer", "clientId", p.clientID, "sessionId", p.sessionID)
			r.removeMember(p, 0)
		}
	}
	for key, pc := range r.pendingConnections {
		if now.Sub(pc.requestedAt) > timeout {
			delete(r.pendingConnections, key)
			r.discardPending(pc.sessionID, key)
		}
	}
	r.dropReconnects(func(rc *pendingReconnect) bool { return now.Sub(rc.requestedAt) > timeout })
	for key, l := range r.rateLimiters {
		if now.Sub(l.lastAccess) > timeout {
			delete(r.rateLimiters, key)
		}
	}
}
