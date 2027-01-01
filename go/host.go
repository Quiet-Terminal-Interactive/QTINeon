package qtineon

import (
	"crypto/rand"
	"encoding/binary"
	"fmt"
	"log/slog"
	"net"
	"sort"
	"sync"
	"sync/atomic"
	"time"
)

var hostLogger = slog.Default().With("component", "host")

// GamePacketHandler receives a game packet (type >= 0x10): its type, the sender's client ID, the payload, and the sender's sequence number (pass it to AcknowledgePacket when the sender used SendReliablePacket).
type GamePacketHandler func(packetType, sender uint8, payload []byte, sequence uint16)

type hostClient struct {
	name  string
	token uint64
}

type reservedClient struct {
	name           string
	token          uint64
	disconnectedAt time.Time
}

// newToken returns a cryptographically random, non-zero 64-bit token.
func newToken() uint64 {
	var b [8]byte
	for {
		if _, err := rand.Read(b[:]); err != nil {
			panic(fmt.Sprintf("crypto/rand failed: %v", err))
		}
		if t := binary.LittleEndian.Uint64(b[:]); t != 0 {
			return t
		}
	}
}

// NeonHost is a session host for the Neon multiplayer protocol.
//
// The host registers a session with the relay, admits clients (assigning client IDs and reconnect tokens), delivers SESSION_CONFIG reliably, answers pings, and hands game packets to the application. Its behaviour is the same in every QTI Neon implementation; see ARCHITECTURE.md.
//
//	host, err := qtineon.NewHost(42, "relay.example.com:7777", qtineon.DefaultConfig())
//	host.SetClientConnectCallback(func(id uint8, name string, sid int32) { ... })
//	host.SetUnhandledPacketCallback(func(t, from uint8, payload []byte, seq uint16) { ... })
//	go host.StartAndRun()
//
// Callbacks run on the goroutine running StartAndRun.
type NeonHost struct {
	lifecycle
	config     *NeonConfig
	sessionID  int32
	relayAddr  net.UDPAddr
	relayHost  string
	socket     *neonSocket
	configAcks *ackTracker
	reliable   *ackTracker
	duplicates *duplicateFilter

	nextSequence atomic.Uint32
	lastPing     time.Time

	clientsMu sync.Mutex
	connected map[uint8]hostClient
	reserved  map[uint8]reservedClient

	mu                       sync.Mutex
	clientConnectCallback    func(clientID uint8, name string, sessionID int32)
	clientDenyCallback       func(name, reason string)
	clientDisconnectCallback func(clientID uint8)
	pingReceivedCallback     func(clientID uint8)
	unhandledPacketCallback  GamePacketHandler
	deliveryFailedCallback   func(sequence uint16)
	gamePacketRegistry       *GamePacketRegistry
}

// NewHost creates a host for sessionID (which must be positive) that will register with relayAddress ("host:port"). A nil config uses DefaultConfig.
func NewHost(sessionID int32, relayAddress string, config *NeonConfig) (*NeonHost, error) {
	if sessionID <= 0 {
		return nil, fmt.Errorf("sessionID must be 1-2147483647, got %d", sessionID)
	}
	if config == nil {
		config = DefaultConfig()
	}
	if err := config.Validate(); err != nil {
		return nil, err
	}
	relayAddr, err := parseAddress(relayAddress)
	if err != nil {
		return nil, err
	}
	relayHost, _, _ := splitAddress(relayAddress)
	socket, err := newNeonSocket(&net.UDPAddr{}, config)
	if err != nil {
		return nil, err
	}
	socket.setExpectedPeer(&relayAddr)
	return &NeonHost{
		config:     config,
		sessionID:  sessionID,
		relayAddr:  relayAddr,
		relayHost:  relayHost,
		socket:     socket,
		configAcks: newAckTracker(config.HostAckTimeoutMs, config.HostMaxAckRetries),
		reliable:   newAckTracker(config.ReliablePacketTimeoutMs, config.ReliablePacketMaxRetries),
		duplicates: newDuplicateFilter(),
		connected:  make(map[uint8]hostClient),
		reserved:   make(map[uint8]reservedClient),
	}, nil
}

// SetClientConnectCallback sets the callback fired with (clientID, name, sessionID) when a client joins or rejoins.
func (h *NeonHost) SetClientConnectCallback(callback func(clientID uint8, name string, sessionID int32)) {
	h.mu.Lock()
	h.clientConnectCallback = callback
	h.mu.Unlock()
}

// SetClientDenyCallback sets the callback fired with (name, reason) when the host denies a connection or reconnection by a known name.
func (h *NeonHost) SetClientDenyCallback(callback func(name, reason string)) {
	h.mu.Lock()
	h.clientDenyCallback = callback
	h.mu.Unlock()
}

// SetClientDisconnectCallback sets the callback fired with the client ID when a client disconnects or the relay evicts it.
func (h *NeonHost) SetClientDisconnectCallback(callback func(clientID uint8)) {
	h.mu.Lock()
	h.clientDisconnectCallback = callback
	h.mu.Unlock()
}

// SetPingReceivedCallback sets the callback fired with the sender's client ID for every PING received from a client.
func (h *NeonHost) SetPingReceivedCallback(callback func(clientID uint8)) {
	h.mu.Lock()
	h.pingReceivedCallback = callback
	h.mu.Unlock()
}

// SetUnhandledPacketCallback sets the callback fired for every game packet (type >= 0x10).
func (h *NeonHost) SetUnhandledPacketCallback(callback GamePacketHandler) {
	h.mu.Lock()
	h.unhandledPacketCallback = callback
	h.mu.Unlock()
}

// SetDeliveryFailedCallback sets the callback fired with the sequence number of a reliable packet that was never acknowledged.
func (h *NeonHost) SetDeliveryFailedCallback(callback func(sequence uint16)) {
	h.mu.Lock()
	h.deliveryFailedCallback = callback
	h.mu.Unlock()
}

// SetGamePacketRegistry sets the game packet types advertised to clients. Without one, an empty registry is sent.
func (h *NeonHost) SetGamePacketRegistry(registry *GamePacketRegistry) {
	h.mu.Lock()
	h.gamePacketRegistry = registry
	h.mu.Unlock()
}

// Start registers the session with the relay without running the loop. Use StartAndRun instead for typical use.
func (h *NeonHost) Start() error {
	return h.start(h.doStart)
}

func (h *NeonHost) doStart() error {
	timeout := time.Duration(h.config.ClientConnectionTimeoutMs) * time.Millisecond
	if h.config.IsDTLSEnabled() {
		if err := h.socket.performClientHandshake(h.config.DTLS, h.relayAddr, h.relayHost, timeout); err != nil {
			return err
		}
	}
	if err := h.socket.sendPacket(NewNeonPacket(HostRegisterType, h.nextSeq(), 1, 0,
		HostRegister{SessionID: h.sessionID, HostToken: newToken()}), h.relayAddr); err != nil {
		return err
	}
	deadline := time.Now().Add(timeout)
	for {
		remaining := time.Until(deadline)
		if remaining <= 0 {
			return fmt.Errorf("relay registration timed out")
		}
		packet, _, ok := h.socket.receivePacketTimeout(remaining)
		if !ok {
			continue
		}
		switch p := packet.Payload.(type) {
		case ConnectAccept:
			if p.ClientID == 1 && p.SessionID == h.sessionID {
				hostLogger.Info("Registered with relay", "sessionId", h.sessionID)
				h.lastPing = time.Now()
				return nil
			}
		case ConnectDeny:
			return fmt.Errorf("registration denied: %s", p.Reason)
		}
	}
}

// Stop waits up to HostGracefulShutdownTimeoutMs for SESSION_CONFIG ACKs, sends DISCONNECT_NOTICE and closes the socket.
func (h *NeonHost) Stop() error {
	return h.stop(func() error {
		deadline := time.Now().Add(time.Duration(h.config.HostGracefulShutdownTimeoutMs) * time.Millisecond)
		for h.configAcks.hasPending() && time.Now().Before(deadline) {
			h.processPackets()
			h.retransmit(time.Now())
			time.Sleep(10 * time.Millisecond)
		}
		_ = h.socket.sendPacket(NewNeonPacket(DisconnectNoticeType, h.nextSeq(), 1, 0, DisconnectNotice{}), h.relayAddr)
		return h.socket.close()
	})
}

// Close stops the host if it is running, otherwise just closes its socket.
func (h *NeonHost) Close() error {
	if h.running() {
		return h.Stop()
	}
	return h.socket.close()
}

// StartAndRun registers with the relay and runs the host loop until Stop is called.
func (h *NeonHost) StartAndRun() error {
	if err := h.Start(); err != nil {
		return err
	}
	sleep := time.Duration(h.config.HostProcessingLoopSleepMs) * time.Millisecond
	for h.running() {
		safely(hostLogger.Warn, func() {
			h.processPackets()
			h.tick(time.Now())
		})
		time.Sleep(sleep)
	}
	return nil
}

// IsRunning reports whether the host is in the RUNNING state.
func (h *NeonHost) IsRunning() bool { return h.running() }

// State returns the host's lifecycle state.
func (h *NeonHost) State() State { return h.get() }

// SessionID returns the session this host serves.
func (h *NeonHost) SessionID() int32 { return h.sessionID }

// LocalAddress returns the local address of the host's socket.
func (h *NeonHost) LocalAddress() *net.UDPAddr {
	return h.socket.localAddr()
}

func (h *NeonHost) processPackets() {
	for {
		packet, _, ok := h.socket.receivePacket()
		if !ok {
			return
		}
		h.handlePacket(packet)
	}
}

func (h *NeonHost) tick(now time.Time) {
	h.retransmit(now)
	h.expireReservations(now)
	if now.Sub(h.lastPing) >= time.Duration(h.config.HostPingIntervalMs)*time.Millisecond {
		h.lastPing = now
		_ = h.socket.sendPacket(NewNeonPacket(PingType, h.nextSeq(), 1, 0, Ping{Timestamp: uint64(time.Now().UnixMilli())}), h.relayAddr)
	}
}

func (h *NeonHost) handlePacket(packet NeonPacket) {
	header := packet.Header
	switch p := packet.Payload.(type) {
	case ConnectRequest:
		h.handleConnectRequest(p)
	case ReconnectRequest:
		h.handleReconnectRequest(p)
	case Ping:
		h.handlePing(p, header.ClientID)
	case Ack:
		for _, seq := range p.Sequences {
			h.configAcks.acknowledge(seq)
			h.reliable.acknowledge(seq)
		}
	case DisconnectNotice:
		h.handleDisconnect(header.ClientID)
	case GamePacket:
		h.mu.Lock()
		cb := h.unhandledPacketCallback
		h.mu.Unlock()
		if cb != nil {
			cb(header.PacketType, header.ClientID, p.RawPayload, header.Sequence)
		}
	}
}

func (h *NeonHost) handleConnectRequest(req ConnectRequest) {
	name := req.Name
	h.clientsMu.Lock()
	reason := ""
	switch {
	case !IsValidName(name):
		reason = "Invalid name"
	case len(h.connected) >= h.config.MaxClientsPerSession:
		reason = "Session full"
	case h.nameInUse(name):
		reason = "Name taken"
	}
	var id uint8
	if reason == "" {
		id = h.lowestFreeID()
		if id == 0 {
			reason = "Session full"
		}
	}
	if reason != "" {
		h.clientsMu.Unlock()
		h.deny(name, reason, 0)
		return
	}
	token := newToken()
	h.connected[id] = hostClient{name: name, token: token}
	h.clientsMu.Unlock()
	h.duplicates.forget(id)
	h.admit(id, name, token)
	hostLogger.Info("Client connected", "clientId", id, "name", name, "sessionId", h.sessionID)
}

func (h *NeonHost) handleReconnectRequest(req ReconnectRequest) {
	id := req.PreviousClientID
	h.clientsMu.Lock()
	current, isConnected := h.connected[id]
	held, isReserved := h.reserved[id]
	knownName := ""
	var expected uint64
	if isConnected {
		knownName, expected = current.name, current.token
	} else if isReserved {
		knownName, expected = held.name, held.token
	}
	if req.SessionID != h.sessionID || (!isConnected && !isReserved) || expected != req.Token {
		h.clientsMu.Unlock()
		h.deny(knownName, "Reconnect denied", id)
		return
	}
	if !isConnected && time.Since(held.disconnectedAt) > time.Duration(h.config.HostSessionTokenTimeoutMs)*time.Millisecond {
		delete(h.reserved, id)
		h.clientsMu.Unlock()
		h.deny(knownName, "Token expired", id)
		return
	}
	token := newToken()
	delete(h.reserved, id)
	h.connected[id] = hostClient{name: knownName, token: token}
	h.clientsMu.Unlock()
	h.configAcks.forgetDestination(id)
	h.admit(id, knownName, token)
	hostLogger.Info("Client reconnected", "clientId", id, "name", knownName, "sessionId", h.sessionID)
}

// admit sends CONNECT_ACCEPT, SESSION_CONFIG and PACKET_TYPE_REGISTRY, then fires the connect callback.
func (h *NeonHost) admit(id uint8, name string, token uint64) {
	_ = h.socket.sendPacket(NewNeonPacket(ConnectAcceptType, h.nextSeq(), 1, 0,
		ConnectAccept{ClientID: id, SessionID: h.sessionID, Token: token}), h.relayAddr)
	cfg := NewNeonPacket(SessionConfigType, h.nextSeq(), 1, id, SessionConfig{
		Version:       VERSION,
		TickRate:      h.config.HostSessionTickRate,
		MaxPacketSize: h.config.HostSessionMaxPacketSize,
	})
	_ = h.socket.sendPacket(cfg, h.relayAddr)
	h.configAcks.track(cfg, time.Now())
	h.mu.Lock()
	registry := h.gamePacketRegistry
	cb := h.clientConnectCallback
	h.mu.Unlock()
	types := PacketTypeRegistry{Entries: []PacketTypeEntry{}}
	if registry != nil {
		types = registry.BuildRegistry()
	}
	_ = h.socket.sendPacket(NewNeonPacket(PacketTypeRegistryType, h.nextSeq(), 1, id, types), h.relayAddr)
	if cb != nil {
		cb(id, name, h.sessionID)
	}
}

func (h *NeonHost) handlePing(ping Ping, sender uint8) {
	if sender == 0 {
		return
	}
	_ = h.socket.sendPacket(NewNeonPacket(PongType, h.nextSeq(), 1, sender, Pong{OriginalTimestamp: ping.Timestamp}), h.relayAddr)
	h.mu.Lock()
	cb := h.pingReceivedCallback
	h.mu.Unlock()
	if cb != nil {
		cb(sender)
	}
}

func (h *NeonHost) handleDisconnect(id uint8) {
	h.clientsMu.Lock()
	client, ok := h.connected[id]
	if !ok {
		h.clientsMu.Unlock()
		return
	}
	delete(h.connected, id)
	h.reserved[id] = reservedClient{name: client.name, token: client.token, disconnectedAt: time.Now()}
	h.clientsMu.Unlock()
	h.configAcks.forgetDestination(id)
	h.reliable.forgetDestination(id)
	h.mu.Lock()
	cb := h.clientDisconnectCallback
	h.mu.Unlock()
	if cb != nil {
		cb(id)
	}
	hostLogger.Info("Client disconnected", "clientId", id, "name", client.name, "sessionId", h.sessionID)
}

func (h *NeonHost) retransmit(now time.Time) {
	resend, failed := h.configAcks.process(now)
	for _, p := range resend {
		_ = h.socket.sendPacket(p, h.relayAddr)
	}
	for _, seq := range failed {
		hostLogger.Warn("SESSION_CONFIG was never acknowledged", "sequence", seq)
	}
	resend, failed = h.reliable.process(now)
	for _, p := range resend {
		_ = h.socket.sendPacket(p, h.relayAddr)
	}
	h.mu.Lock()
	cb := h.deliveryFailedCallback
	h.mu.Unlock()
	for _, seq := range failed {
		if cb != nil {
			cb(seq)
		}
	}
}

func (h *NeonHost) expireReservations(now time.Time) {
	timeout := time.Duration(h.config.HostSessionTokenTimeoutMs) * time.Millisecond
	h.clientsMu.Lock()
	defer h.clientsMu.Unlock()
	for id, r := range h.reserved {
		if now.Sub(r.disconnectedAt) > timeout {
			delete(h.reserved, id)
		}
	}
}

// nameInUse must be called with clientsMu held.
func (h *NeonHost) nameInUse(name string) bool {
	for _, c := range h.connected {
		if c.name == name {
			return true
		}
	}
	for _, r := range h.reserved {
		if r.name == name {
			return true
		}
	}
	return false
}

// lowestFreeID must be called with clientsMu held.
func (h *NeonHost) lowestFreeID() uint8 {
	for id := 2; id <= 254; id++ {
		_, c := h.connected[uint8(id)]
		_, r := h.reserved[uint8(id)]
		if !c && !r {
			return uint8(id)
		}
	}
	return 0
}

func (h *NeonHost) deny(name, reason string, destID uint8) {
	_ = h.socket.sendPacket(NewNeonPacket(ConnectDenyType, h.nextSeq(), 1, destID, ConnectDeny{Reason: reason}), h.relayAddr)
	h.mu.Lock()
	cb := h.clientDenyCallback
	h.mu.Unlock()
	if cb != nil && name != "" {
		cb(name, reason)
	}
}

// SendPacket sends a game packet of packetType (0x10-0xFF) to destID (a client ID, or 0 to broadcast to every client). The payload must be at most HostSessionMaxPacketSize bytes. It returns the packet's sequence number.
func (h *NeonHost) SendPacket(payload []byte, packetType uint8, destID uint8) (uint16, error) {
	packet, err := h.buildGamePacket(payload, packetType, destID)
	if err != nil {
		return 0, err
	}
	return packet.Header.Sequence, h.socket.sendPacket(packet, h.relayAddr)
}

// SendReliablePacket sends a game packet to one client (2-254) and resends it until that client acknowledges it with AcknowledgePacket. If it is never acknowledged, the delivery failed callback fires. It returns the packet's sequence number.
func (h *NeonHost) SendReliablePacket(payload []byte, packetType uint8, destID uint8) (uint16, error) {
	if destID < 2 || destID > 254 {
		return 0, fmt.Errorf("reliable packets need a single client destination (2-254), got %d", destID)
	}
	packet, err := h.buildGamePacket(payload, packetType, destID)
	if err != nil {
		return 0, err
	}
	if err := h.socket.sendPacket(packet, h.relayAddr); err != nil {
		return 0, err
	}
	h.reliable.track(packet, time.Now())
	return packet.Header.Sequence, nil
}

// AcknowledgePacket acknowledges a packet received from senderID, so a sender using SendReliablePacket stops resending it. It reports true the first time this packet is acknowledged and false for a duplicate.
func (h *NeonHost) AcknowledgePacket(senderID uint8, sequence uint16) (bool, error) {
	err := h.socket.sendPacket(NewNeonPacket(AckType, h.nextSeq(), 1, senderID, Ack{Sequences: []uint16{sequence}}), h.relayAddr)
	return h.duplicates.firstTime(senderID, sequence), err
}

func (h *NeonHost) buildGamePacket(payload []byte, packetType, destID uint8) (NeonPacket, error) {
	if packetType < 0x10 {
		return NeonPacket{}, fmt.Errorf("game packet types must be 0x10-0xFF")
	}
	if destID == 1 || destID == 255 {
		return NeonPacket{}, fmt.Errorf("invalid destination: %d", destID)
	}
	if len(payload) > int(h.config.HostSessionMaxPacketSize) {
		return NeonPacket{}, fmt.Errorf("payload of %d bytes exceeds maxPacketSize %d", len(payload), h.config.HostSessionMaxPacketSize)
	}
	data := append([]byte(nil), payload...)
	return NeonPacket{Header: NewPacketHeader(packetType, h.nextSeq(), 1, destID), Payload: GamePacket{RawPayload: data}}, nil
}

// ClientInfo is one connected client, as returned by ConnectedClients.
type ClientInfo struct {
	ID   uint8
	Name string
}

// ConnectedClients returns a snapshot of connected clients ordered by ID.
func (h *NeonHost) ConnectedClients() []ClientInfo {
	h.clientsMu.Lock()
	defer h.clientsMu.Unlock()
	out := make([]ClientInfo, 0, len(h.connected))
	for id, c := range h.connected {
		out = append(out, ClientInfo{ID: id, Name: c.name})
	}
	sort.Slice(out, func(i, j int) bool { return out[i].ID < out[j].ID })
	return out
}

func (h *NeonHost) nextSeq() uint16 {
	return uint16(h.nextSequence.Add(1) - 1)
}
