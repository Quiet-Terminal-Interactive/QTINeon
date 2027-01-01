package qtineon

import (
	"errors"
	"fmt"
	"net"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"
)

const (
	// maxDatagramBytes is the largest UDP payload.
	maxDatagramBytes = 65535
	// receiveBufferBytes is the kernel receive buffer requested for every socket (SO_RCVBUF).
	receiveBufferBytes = 4 * 1024 * 1024
	// inboundQueueSize is how many accepted datagrams wait for the owner's loop; more are dropped.
	inboundQueueSize = 4096
)

type rawPacket struct {
	data []byte
	addr net.UDPAddr
}

// splitAddress checks the format of "host:port" without resolving the host.
func splitAddress(address string) (string, int, error) {
	idx := strings.LastIndex(address, ":")
	if idx <= 0 || idx == len(address)-1 {
		return "", 0, fmt.Errorf("address must be host:port, got %q", address)
	}
	portText := address[idx+1:]
	for _, c := range portText {
		if c < '0' || c > '9' {
			return "", 0, fmt.Errorf("invalid port in %q", address)
		}
	}
	port, err := strconv.Atoi(portText)
	if err != nil || port < 1 || port > 65535 {
		return "", 0, fmt.Errorf("port must be 1-65535, got %s", portText)
	}
	return address[:idx], port, nil
}

// parseAddress parses "host:port" and resolves the host to an IPv4 address.
func parseAddress(address string) (net.UDPAddr, error) {
	host, port, err := splitAddress(address)
	if err != nil {
		return net.UDPAddr{}, err
	}
	addr, err := net.ResolveUDPAddr("udp4", net.JoinHostPort(host, strconv.Itoa(port)))
	if err != nil {
		return net.UDPAddr{}, err
	}
	return *addr, nil
}

// neonSocket is a UDP socket wrapper with optional per-peer DTLS encryption.
//
// In plaintext mode it is a thin wrapper around *net.UDPConn. When DTLS is enabled, each peer address gets its own piondtls.Conn multiplexed over the shared socket via a pipeConn shim, the Go analogue of the per-peer SSLEngine/BIO architecture used by the Java/Python implementations.
//
// A single background goroutine continuously drains the underlying *net.UDPConn and classifies each datagram as a plaintext Neon packet or a DTLS record; this also drives pion's internal handshake/retransmit timers, which need continuous reading regardless of whether a caller is actively polling.
//
// Datagrams are discarded when they are empty or shorter than a header, longer than BufferSize while EnforceBufferSize is set, from a source other than the expected peer, or plaintext while DTLS is in use.
type neonSocket struct {
	conn             *net.UDPConn
	bufferSize       int
	enforce          bool
	handshakeTimeout time.Duration

	inbound      chan rawPacket
	closed       atomic.Bool
	dtlsRequired atomic.Bool
	expectedPeer atomic.Pointer[string]

	mu           sync.Mutex
	dtlsConfig   *DtlsConfig
	isDTLSServer bool
	dtlsSessions map[string]*dtlsSession
	pendingPipes map[string]*pipeConn
}

func newNeonSocket(bindAddr *net.UDPAddr, cfg *NeonConfig) (*neonSocket, error) {
	conn, err := net.ListenUDP("udp4", bindAddr)
	if err != nil {
		return nil, err
	}
	_ = conn.SetReadBuffer(receiveBufferBytes)

	s := &neonSocket{
		conn:             conn,
		bufferSize:       cfg.BufferSize,
		enforce:          cfg.EnforceBufferSize,
		handshakeTimeout: time.Duration(cfg.RelayClientTimeoutMs) * time.Millisecond,
		inbound:          make(chan rawPacket, inboundQueueSize),
		dtlsSessions:     make(map[string]*dtlsSession),
		pendingPipes:     make(map[string]*pipeConn),
	}
	go s.readLoop()
	return s, nil
}

// setExpectedPeer makes the socket discard every datagram that does not come from peer (nil accepts any source).
func (s *neonSocket) setExpectedPeer(peer *net.UDPAddr) {
	if peer == nil {
		s.expectedPeer.Store(nil)
		return
	}
	key := peer.String()
	s.expectedPeer.Store(&key)
}

func (s *neonSocket) readLoop() {
	buf := make([]byte, maxDatagramBytes+1)
	for {
		n, addr, err := s.conn.ReadFromUDP(buf)
		if err != nil {
			if s.closed.Load() || errors.Is(err, net.ErrClosed) {
				return
			}
			continue
		}
		if n == 0 || n > maxDatagramBytes {
			continue
		}
		if s.enforce && n > s.bufferSize {
			continue
		}
		if peer := s.expectedPeer.Load(); peer != nil && addr.String() != *peer {
			continue
		}

		data := buf[:n]
		if isDTLSRecord(data[0]) {
			cp := make([]byte, n)
			copy(cp, data)
			s.handleDTLS(cp, *addr)
			continue
		}

		if s.dtlsRequired.Load() || n < HeaderSize {
			continue
		}
		cp := make([]byte, n)
		copy(cp, data)
		s.enqueue(rawPacket{cp, *addr})
	}
}

func (s *neonSocket) enqueue(p rawPacket) {
	select {
	case s.inbound <- p:
	default:
	}
}

func (s *neonSocket) handleDTLS(data []byte, addr net.UDPAddr) {
	key := addr.String()

	s.mu.Lock()
	if session, ok := s.dtlsSessions[key]; ok {
		s.mu.Unlock()
		session.pipe.push(data)
		return
	}
	if pipe, ok := s.pendingPipes[key]; ok {
		s.mu.Unlock()
		pipe.push(data)
		return
	}
	if !s.isDTLSServer || s.dtlsConfig == nil {
		s.mu.Unlock()
		return
	}

	addrCopy := addr
	pipe := newPipeConn(s.conn.LocalAddr(), &addrCopy, func(b []byte) (int, error) {
		return s.conn.WriteToUDP(b, &addrCopy)
	})
	s.pendingPipes[key] = pipe
	cfg := s.dtlsConfig
	s.mu.Unlock()

	pipe.push(data)

	go func() {
		conn, err := handshakeServer(pipe, cfg, s.handshakeTimeout)

		s.mu.Lock()
		current := s.pendingPipes[key] == pipe
		if current {
			delete(s.pendingPipes, key)
		}
		if err != nil || !current {
			s.mu.Unlock()
			pipe.Close()
			if conn != nil {
				_ = conn.Close()
			}
			return
		}
		session := &dtlsSession{pipe: pipe, conn: conn}
		s.dtlsSessions[key] = session
		s.mu.Unlock()

		s.readSessionLoop(key, addrCopy, session)
	}()
}

func (s *neonSocket) readSessionLoop(key string, addr net.UDPAddr, session *dtlsSession) {
	buf := make([]byte, maxDatagramBytes+1)
	for {
		n, err := session.conn.Read(buf)
		if err != nil {
			s.mu.Lock()
			if s.dtlsSessions[key] == session {
				delete(s.dtlsSessions, key)
			}
			s.mu.Unlock()
			return
		}
		if n < HeaderSize {
			continue
		}
		data := make([]byte, n)
		copy(data, buf[:n])
		s.enqueue(rawPacket{data, addr})
	}
}

// enableServerDTLS configures server-side DTLS.
//
// Called by the relay before entering its processing loop. Inbound DTLS handshakes from new peers are initiated automatically when a DTLS record arrives from an unknown address.
func (s *neonSocket) enableServerDTLS(cfg *DtlsConfig) {
	s.mu.Lock()
	s.dtlsConfig = cfg
	s.isDTLSServer = true
	s.mu.Unlock()
	s.dtlsRequired.Store(true)
}

// performClientHandshake performs a DTLS client-side handshake with peer, blocking until it completes or timeout elapses. serverName is the relay host as given in the relay address.
func (s *neonSocket) performClientHandshake(cfg *DtlsConfig, peer net.UDPAddr, serverName string, timeout time.Duration) error {
	s.dtlsRequired.Store(true)
	key := peer.String()
	peerCopy := peer
	pipe := newPipeConn(s.conn.LocalAddr(), &peerCopy, func(b []byte) (int, error) {
		return s.conn.WriteToUDP(b, &peerCopy)
	})

	s.mu.Lock()
	s.pendingPipes[key] = pipe
	s.mu.Unlock()

	conn, err := handshakeClient(pipe, cfg, serverName, timeout)

	s.mu.Lock()
	delete(s.pendingPipes, key)
	if err != nil {
		s.mu.Unlock()
		pipe.Close()
		return err
	}
	session := &dtlsSession{pipe: pipe, conn: conn}
	s.dtlsSessions[key] = session
	s.mu.Unlock()

	go s.readSessionLoop(key, peerCopy, session)
	return nil
}

// expireDTLSSessions discards DTLS sessions, handshaking or established, that have received nothing for idle. The relay calls it on every cleanup pass. It returns how many it discarded.
func (s *neonSocket) expireDTLSSessions(idle time.Duration) int {
	cutoff := time.Now().Add(-idle).UnixMilli()
	s.mu.Lock()
	defer s.mu.Unlock()
	expired := 0
	for key, session := range s.dtlsSessions {
		if session.pipe.lastActive.Load() < cutoff {
			delete(s.dtlsSessions, key)
			_ = session.conn.Close()
			session.pipe.Close()
			expired++
		}
	}
	for key, pipe := range s.pendingPipes {
		if pipe.lastActive.Load() < cutoff {
			delete(s.pendingPipes, key)
			pipe.Close()
			expired++
		}
	}
	return expired
}

// removeDTLSSession discards the DTLS session for addr when a peer disconnects.
func (s *neonSocket) removeDTLSSession(addr net.UDPAddr) {
	key := addr.String()
	s.mu.Lock()
	session, ok := s.dtlsSessions[key]
	delete(s.dtlsSessions, key)
	s.mu.Unlock()
	if ok {
		_ = session.conn.Close()
	}
}

// send sends data to address, encrypting via DTLS if a session exists.
func (s *neonSocket) send(data []byte, address net.UDPAddr) error {
	s.mu.Lock()
	session, ok := s.dtlsSessions[address.String()]
	s.mu.Unlock()
	if ok {
		_, err := session.conn.Write(data)
		return err
	}
	_, err := s.conn.WriteToUDP(data, &address)
	return err
}

// sendPacket serialises packet and sends it to address.
func (s *neonSocket) sendPacket(packet NeonPacket, address net.UDPAddr) error {
	data, err := packet.ToBytes()
	if err != nil {
		return err
	}
	return s.send(data, address)
}

// receive returns the next available (data, address) pair without blocking.
func (s *neonSocket) receive() ([]byte, net.UDPAddr, bool) {
	select {
	case pkt := <-s.inbound:
		return pkt.data, pkt.addr, true
	default:
		return nil, net.UDPAddr{}, false
	}
}

// receiveTimeout returns the next available (data, address) pair, blocking up to timeout.
func (s *neonSocket) receiveTimeout(timeout time.Duration) ([]byte, net.UDPAddr, bool) {
	timer := time.NewTimer(timeout)
	defer timer.Stop()
	select {
	case pkt := <-s.inbound:
		return pkt.data, pkt.addr, true
	case <-timer.C:
		return nil, net.UDPAddr{}, false
	}
}

// receivePacket returns the next valid (NeonPacket, address) pair without blocking. Malformed packets are discarded.
func (s *neonSocket) receivePacket() (NeonPacket, net.UDPAddr, bool) {
	for {
		data, addr, ok := s.receive()
		if !ok {
			return NeonPacket{}, net.UDPAddr{}, false
		}
		if packet, err := NeonPacketFromBytes(data); err == nil {
			return packet, addr, true
		}
	}
}

// receivePacketTimeout returns the next valid (NeonPacket, address) pair, blocking up to timeout.
func (s *neonSocket) receivePacketTimeout(timeout time.Duration) (NeonPacket, net.UDPAddr, bool) {
	deadline := time.Now().Add(timeout)
	for {
		remaining := time.Until(deadline)
		if remaining <= 0 {
			return NeonPacket{}, net.UDPAddr{}, false
		}
		data, addr, ok := s.receiveTimeout(remaining)
		if !ok {
			return NeonPacket{}, net.UDPAddr{}, false
		}
		if packet, err := NeonPacketFromBytes(data); err == nil {
			return packet, addr, true
		}
	}
}

// localAddr returns the bound local address.
func (s *neonSocket) localAddr() *net.UDPAddr {
	return s.conn.LocalAddr().(*net.UDPAddr)
}

// isClosed reports whether close has been called.
func (s *neonSocket) isClosed() bool {
	return s.closed.Load()
}

// close closes the underlying socket and any DTLS sessions.
func (s *neonSocket) close() error {
	if !s.closed.CompareAndSwap(false, true) {
		return nil
	}
	s.mu.Lock()
	for _, session := range s.dtlsSessions {
		_ = session.conn.Close()
	}
	s.dtlsSessions = make(map[string]*dtlsSession)
	for _, pipe := range s.pendingPipes {
		pipe.Close()
	}
	s.pendingPipes = make(map[string]*pipeConn)
	s.mu.Unlock()
	return s.conn.Close()
}
