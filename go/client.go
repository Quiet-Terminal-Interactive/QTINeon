package qtineon

import (
	"errors"
	"fmt"
	"log/slog"
	"net"
	"sync"
	"sync/atomic"
	"time"
)

var clientLogger = slog.Default().With("component", "client")

type deniedError struct{ reason string }

func (e deniedError) Error() string { return "connection denied: " + e.reason }

// NeonClient is a relay-connected client for the Neon multiplayer protocol.
//
// Call Connect to join a session, then drive the client with Run on a dedicated goroutine (or call ProcessPackets from your own loop). The client pings the host periodically, acknowledges SESSION_CONFIG, and can rejoin with Reconnect using the token it was issued. Its behaviour is the same in every QTI Neon implementation; see ARCHITECTURE.md.
//
//	client, err := qtineon.NewClient("player1", qtineon.DefaultConfig())
//	client.SetUnhandledPacketCallback(func(t, from uint8, payload []byte, seq uint16) { ... })
//	if client.Connect(42, "relay.example.com:7777") {
//		go client.Run()
//	}
type NeonClient struct {
	lifecycle
	name   string
	config *NeonConfig

	sockMu sync.Mutex
	socket *neonSocket

	relayAddr     net.UDPAddr
	relayHost     string
	hasRelayAddr  bool
	sessionID     int32
	clientID      atomic.Int32
	sessionToken  atomic.Uint64
	sessionConfig atomic.Pointer[SessionConfig]
	nextSequence  atomic.Uint32
	lastPing      atomic.Int64
	reconnecting  atomic.Bool
	reliable      *ackTracker
	duplicates    *duplicateFilter

	mu                         sync.Mutex
	pongCallback               func(Pong)
	sessionConfigCallback      func(SessionConfig)
	packetTypeRegistryCallback func(PacketTypeRegistry)
	unhandledPacketCallback    GamePacketHandler
	disconnectCallback         func(clientID uint8)
	deliveryFailedCallback     func(sequence uint16)
}

// NewClient creates a client. name is the player name: 1-64 UTF-8 bytes, no control characters, no leading or trailing space (see IsValidName). A nil config uses DefaultConfig.
func NewClient(name string, config *NeonConfig) (*NeonClient, error) {
	if config == nil {
		config = DefaultConfig()
	}
	if err := config.Validate(); err != nil {
		return nil, err
	}
	socket, err := newNeonSocket(&net.UDPAddr{}, config)
	if err != nil {
		return nil, err
	}
	c := &NeonClient{
		name:       name,
		config:     config,
		socket:     socket,
		reliable:   newAckTracker(config.ReliablePacketTimeoutMs, config.ReliablePacketMaxRetries),
		duplicates: newDuplicateFilter(),
	}
	c.clientID.Store(-1)
	return c, nil
}

func (c *NeonClient) sock() *neonSocket {
	c.sockMu.Lock()
	defer c.sockMu.Unlock()
	return c.socket
}

// SetPongCallback sets the callback fired with every Pong received.
func (c *NeonClient) SetPongCallback(callback func(Pong)) {
	c.mu.Lock()
	c.pongCallback = callback
	c.mu.Unlock()
}

// SetSessionConfigCallback sets the callback fired with the session parameters when the host sends SESSION_CONFIG (after it is ACKed).
func (c *NeonClient) SetSessionConfigCallback(callback func(SessionConfig)) {
	c.mu.Lock()
	c.sessionConfigCallback = callback
	c.mu.Unlock()
}

// SetPacketTypeRegistryCallback sets the callback fired with the host's game packet type registry.
func (c *NeonClient) SetPacketTypeRegistryCallback(callback func(PacketTypeRegistry)) {
	c.mu.Lock()
	c.packetTypeRegistryCallback = callback
	c.mu.Unlock()
}

// SetUnhandledPacketCallback sets the callback fired for every game packet addressed to this client.
func (c *NeonClient) SetUnhandledPacketCallback(callback GamePacketHandler) {
	c.mu.Lock()
	c.unhandledPacketCallback = callback
	c.mu.Unlock()
}

// SetDisconnectCallback sets the callback fired with the client ID of a peer that disconnected; 1 means the host left and the session ended.
func (c *NeonClient) SetDisconnectCallback(callback func(clientID uint8)) {
	c.mu.Lock()
	c.disconnectCallback = callback
	c.mu.Unlock()
}

// SetDeliveryFailedCallback sets the callback fired with the sequence number of a reliable packet that was never acknowledged.
func (c *NeonClient) SetDeliveryFailedCallback(callback func(sequence uint16)) {
	c.mu.Lock()
	c.deliveryFailedCallback = callback
	c.mu.Unlock()
}

// Connect joins sessionID through relayAddress ("host:port"). It blocks until the host accepts or denies the request, or ClientConnectionTimeoutMs passes, and reports whether the client joined.
func (c *NeonClient) Connect(sessionID int32, relayAddress string) bool {
	err := func() error {
		relayAddr, err := parseAddress(relayAddress)
		if err != nil {
			return err
		}
		c.sessionID = sessionID
		c.relayAddr = relayAddr
		c.relayHost, _, _ = splitAddress(relayAddress)
		c.hasRelayAddr = true
		if !IsValidName(c.name) {
			return fmt.Errorf("invalid player name")
		}
		return c.start(c.doStart)
	}()
	if err != nil {
		clientLogger.Warn("Connection failed", "error", err)
		return false
	}
	return true
}

func (c *NeonClient) doStart() error {
	s := c.sock()
	s.setExpectedPeer(&c.relayAddr)
	timeout := time.Duration(c.config.ClientConnectionTimeoutMs) * time.Millisecond
	if c.config.IsDTLSEnabled() {
		if err := s.performClientHandshake(c.config.DTLS, c.relayAddr, c.relayHost, timeout); err != nil {
			return err
		}
	}
	req := ConnectRequest{ClientVersion: VERSION, Name: c.name, SessionID: c.sessionID, GameID: 0}
	if err := s.sendPacket(NewNeonPacket(ConnectRequestType, c.nextSeq(), 0, 1, req), c.relayAddr); err != nil {
		return err
	}
	accept, err := c.awaitAccept(s, 0)
	if err != nil {
		return err
	}
	c.clientID.Store(int32(accept.ClientID))
	c.sessionToken.Store(accept.Token)
	c.lastPing.Store(time.Now().UnixMilli())
	clientLogger.Info("Connected", "clientId", accept.ClientID, "sessionId", c.sessionID)
	return nil
}

// awaitAccept waits for the CONNECT_ACCEPT (or CONNECT_DENY) answering a connect or reconnect request. Other packets are discarded. expectedID is the client ID the accept must carry, or 0 for any.
func (c *NeonClient) awaitAccept(s *neonSocket, expectedID uint8) (ConnectAccept, error) {
	deadline := time.Now().Add(time.Duration(c.config.ClientConnectionTimeoutMs) * time.Millisecond)
	for {
		remaining := time.Until(deadline)
		if remaining <= 0 {
			return ConnectAccept{}, fmt.Errorf("connection timed out")
		}
		packet, _, ok := s.receivePacketTimeout(remaining)
		if !ok {
			continue
		}
		switch p := packet.Payload.(type) {
		case ConnectAccept:
			idOK := p.ClientID == expectedID
			if expectedID == 0 {
				idOK = p.ClientID >= 2 && p.ClientID <= 254
			}
			if p.SessionID == c.sessionID && idOK {
				return p, nil
			}
		case ConnectDeny:
			return ConnectAccept{}, deniedError{p.Reason}
		}
	}
}

// Stop sends DISCONNECT_NOTICE and closes the socket.
func (c *NeonClient) Stop() error {
	return c.stop(func() error {
		s := c.sock()
		_ = s.sendPacket(NewNeonPacket(DisconnectNoticeType, c.nextSeq(), c.myID(), 0, DisconnectNotice{}), c.relayAddr)
		return s.close()
	})
}

// Close stops the client if it is running, otherwise just closes its socket.
func (c *NeonClient) Close() error {
	if c.running() {
		return c.Stop()
	}
	return c.sock().close()
}

// Run runs the client loop until the client stops. Intended to run on a dedicated goroutine.
func (c *NeonClient) Run() {
	sleep := time.Duration(c.config.ClientProcessingLoopSleepMs) * time.Millisecond
	for c.running() {
		safely(clientLogger.Warn, c.ProcessPackets)
		time.Sleep(sleep)
	}
}

// ProcessPackets handles every waiting packet, then sends the periodic ping and any due reliable resends. Call it from your own loop instead of Run if you prefer.
func (c *NeonClient) ProcessPackets() {
	if c.reconnecting.Load() {
		return
	}
	s := c.sock()
	for c.running() {
		packet, _, ok := s.receivePacket()
		if !ok {
			break
		}
		c.handlePacket(s, packet)
	}
	if c.running() {
		c.tick(s, time.Now())
	}
}

func (c *NeonClient) tick(s *neonSocket, now time.Time) {
	if now.UnixMilli()-c.lastPing.Load() >= int64(c.config.ClientPingIntervalMs) {
		c.lastPing.Store(now.UnixMilli())
		_ = s.sendPacket(NewNeonPacket(PingType, c.nextSeq(), c.myID(), 1, Ping{Timestamp: uint64(time.Now().UnixMilli())}), c.relayAddr)
	}
	resend, failed := c.reliable.process(now)
	for _, p := range resend {
		_ = s.sendPacket(p, c.relayAddr)
	}
	c.mu.Lock()
	cb := c.deliveryFailedCallback
	c.mu.Unlock()
	for _, seq := range failed {
		if cb != nil {
			cb(seq)
		}
	}
}

func (c *NeonClient) handlePacket(s *neonSocket, packet NeonPacket) {
	header := packet.Header
	if header.DestinationID != 0 && header.DestinationID != c.myID() {
		return
	}
	sender := header.ClientID
	c.mu.Lock()
	pongCB, configCB, registryCB := c.pongCallback, c.sessionConfigCallback, c.packetTypeRegistryCallback
	gameCB, disconnectCB := c.unhandledPacketCallback, c.disconnectCallback
	c.mu.Unlock()
	switch p := packet.Payload.(type) {
	case Pong:
		if pongCB != nil {
			pongCB(p)
		}
	case SessionConfig:
		if sender != 1 {
			return
		}
		sc := p
		c.sessionConfig.Store(&sc)
		_ = s.sendPacket(NewNeonPacket(AckType, c.nextSeq(), c.myID(), 1, Ack{Sequences: []uint16{header.Sequence}}), c.relayAddr)
		if configCB != nil {
			configCB(p)
		}
	case PacketTypeRegistry:
		if sender != 1 {
			return
		}
		if registryCB != nil {
			registryCB(p)
		}
	case Ping:
		if sender != 0 {
			_ = s.sendPacket(NewNeonPacket(PongType, c.nextSeq(), c.myID(), sender, Pong{OriginalTimestamp: p.Timestamp}), c.relayAddr)
		}
	case Ack:
		for _, seq := range p.Sequences {
			c.reliable.acknowledge(seq)
		}
	case DisconnectNotice:
		if disconnectCB != nil {
			disconnectCB(sender)
		}
	case GamePacket:
		if gameCB != nil {
			gameCB(header.PacketType, sender, p.RawPayload, header.Sequence)
		}
	}
}

// Reconnect rejoins the session using the stored token, for example after a network change or after Stop. Attempts are spaced by an exponential backoff starting at ClientInitialReconnectDelayMs; maxAttempts of 0 or less uses ClientMaxReconnectAttempts. A denial ends the attempts immediately. On success the client is running again; call Run again if its loop had exited. It reports whether the client rejoined.
func (c *NeonClient) Reconnect(maxAttempts int) bool {
	id, ok := c.ClientID()
	if !ok || !c.hasRelayAddr {
		clientLogger.Warn("Cannot reconnect: never connected")
		return false
	}
	if st := c.get(); st == StateStarting || st == StateStopping {
		return false
	}
	attempts := maxAttempts
	if attempts <= 0 {
		attempts = c.config.ClientMaxReconnectAttempts
	}
	c.reconnecting.Store(true)
	defer c.reconnecting.Store(false)
	delay := time.Duration(c.config.ClientInitialReconnectDelayMs) * time.Millisecond
	maxDelay := time.Duration(c.config.ClientMaxReconnectDelayMs) * time.Millisecond
	for attempt := 0; attempt < attempts; attempt++ {
		if attempt > 0 {
			time.Sleep(delay)
			delay = min(delay*2, maxDelay)
		}
		err := c.attemptReconnect(id)
		if err == nil {
			return true
		}
		var denied deniedError
		if errors.As(err, &denied) {
			clientLogger.Warn("Reconnect failed", "error", err)
			return false
		}
		clientLogger.Debug("Reconnect attempt failed", "error", err)
	}
	return false
}

func (c *NeonClient) attemptReconnect(id uint8) error {
	s := c.sock()
	if s.isClosed() || c.config.IsDTLSEnabled() {
		fresh, err := newNeonSocket(&net.UDPAddr{}, c.config)
		if err != nil {
			return err
		}
		fresh.setExpectedPeer(&c.relayAddr)
		if c.config.IsDTLSEnabled() {
			timeout := time.Duration(c.config.ClientConnectionTimeoutMs) * time.Millisecond
			if err := fresh.performClientHandshake(c.config.DTLS, c.relayAddr, c.relayHost, timeout); err != nil {
				_ = fresh.close()
				return err
			}
		}
		c.sockMu.Lock()
		c.socket = fresh
		c.sockMu.Unlock()
		if !s.isClosed() {
			_ = s.close()
		}
		s = fresh
	}
	req := ReconnectRequest{Token: c.sessionToken.Load(), SessionID: c.sessionID, PreviousClientID: id}
	if err := s.sendPacket(NewNeonPacket(ReconnectRequestType, c.nextSeq(), id, 1, req), c.relayAddr); err != nil {
		return err
	}
	accept, err := c.awaitAccept(s, id)
	if err != nil {
		return err
	}
	c.sessionToken.Store(accept.Token)
	c.lastPing.Store(time.Now().UnixMilli())
	c.set(StateRunning)
	clientLogger.Info("Reconnected", "clientId", id)
	return nil
}

// SendPacket sends a game packet of packetType (0x10-0xFF) to destID: 0 broadcasts to the whole session, 1 is the host, 2-254 a client. Once SESSION_CONFIG has arrived the payload must be at most its MaxPacketSize. It returns the packet's sequence number.
func (c *NeonClient) SendPacket(payload []byte, packetType uint8, destID uint8) (uint16, error) {
	packet, err := c.buildGamePacket(payload, packetType, destID)
	if err != nil {
		return 0, err
	}
	return packet.Header.Sequence, c.sock().sendPacket(packet, c.relayAddr)
}

// SendReliablePacket sends a game packet to one peer (1 is the host, 2-254 a client) and resends it until that peer acknowledges it with AcknowledgePacket. If it is never acknowledged, the delivery failed callback fires. It returns the packet's sequence number.
func (c *NeonClient) SendReliablePacket(payload []byte, packetType uint8, destID uint8) (uint16, error) {
	if destID == 0 {
		return 0, fmt.Errorf("reliable packets need a single destination (1-254)")
	}
	packet, err := c.buildGamePacket(payload, packetType, destID)
	if err != nil {
		return 0, err
	}
	if err := c.sock().sendPacket(packet, c.relayAddr); err != nil {
		return 0, err
	}
	c.reliable.track(packet, time.Now())
	return packet.Header.Sequence, nil
}

// AcknowledgePacket acknowledges a packet received from senderID, so a sender using SendReliablePacket stops resending it. It reports true the first time this packet is acknowledged and false for a duplicate.
func (c *NeonClient) AcknowledgePacket(senderID uint8, sequence uint16) (bool, error) {
	if _, ok := c.ClientID(); !ok {
		return false, fmt.Errorf("not connected")
	}
	err := c.sock().sendPacket(NewNeonPacket(AckType, c.nextSeq(), c.myID(), senderID, Ack{Sequences: []uint16{sequence}}), c.relayAddr)
	return c.duplicates.firstTime(senderID, sequence), err
}

func (c *NeonClient) buildGamePacket(payload []byte, packetType, destID uint8) (NeonPacket, error) {
	if _, ok := c.ClientID(); !ok {
		return NeonPacket{}, fmt.Errorf("not connected")
	}
	if packetType < 0x10 {
		return NeonPacket{}, fmt.Errorf("game packet types must be 0x10-0xFF")
	}
	if destID == 255 {
		return NeonPacket{}, fmt.Errorf("invalid destination: 255")
	}
	if sc := c.sessionConfig.Load(); sc != nil && len(payload) > int(sc.MaxPacketSize) {
		return NeonPacket{}, fmt.Errorf("payload of %d bytes exceeds maxPacketSize %d", len(payload), sc.MaxPacketSize)
	}
	data := append([]byte(nil), payload...)
	return NeonPacket{Header: NewPacketHeader(packetType, c.nextSeq(), c.myID(), destID), Payload: GamePacket{RawPayload: data}}, nil
}

// IsRunning reports whether the client is in the RUNNING state.
func (c *NeonClient) IsRunning() bool { return c.running() }

// State returns the client's lifecycle state.
func (c *NeonClient) State() State { return c.get() }

// ClientID returns the client ID assigned by the host, and false before the first successful connect.
func (c *NeonClient) ClientID() (uint8, bool) {
	id := c.clientID.Load()
	if id < 0 {
		return 0, false
	}
	return uint8(id), true
}

// SessionConfig returns the last SESSION_CONFIG received, and false if none has arrived yet.
func (c *NeonClient) SessionConfig() (SessionConfig, bool) {
	if sc := c.sessionConfig.Load(); sc != nil {
		return *sc, true
	}
	return SessionConfig{}, false
}

// LocalAddress returns the local address of the client's socket.
func (c *NeonClient) LocalAddress() *net.UDPAddr {
	return c.sock().localAddr()
}

func (c *NeonClient) myID() uint8 {
	id, _ := c.ClientID()
	return id
}

func (c *NeonClient) nextSeq() uint16 {
	return uint16(c.nextSequence.Add(1) - 1)
}
