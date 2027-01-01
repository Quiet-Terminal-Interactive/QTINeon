package qtineon

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"fmt"
	"io"
	"net"
	"os"
	"sync"
	"sync/atomic"
	"time"

	piondtls "github.com/pion/dtls/v2"
)

// dtls12Range and dtls13Range are the DTLS 1.2 content-type bytes (0x14-0x17) and DTLS 1.3 unified header range (0x20-0x3F). A first byte in either range identifies an incoming datagram as a DTLS record rather than a plaintext Neon packet.
func isDTLSRecord(firstByte byte) bool {
	return (firstByte >= 0x14 && firstByte <= 0x17) || (firstByte >= 0x20 && firstByte <= 0x3F)
}

// DtlsConfig holds DTLS 1.2 settings for a NeonRelay (server-side, certificate + key) or a NeonHost/NeonClient (client-side, trust store).
//
// Relay-terminated: each peer performs its own handshake with the relay. Encryption is transparent to game code once established.
type DtlsConfig struct {
	config *piondtls.Config
	// roots, when set, is the trust store the relay certificate is verified against.
	roots *x509.CertPool
}

// FromKeyStore builds a server-side DtlsConfig from a PEM certificate and private key file. Used by the relay.
func FromKeyStore(certFile, keyFile string) (*DtlsConfig, error) {
	cert, err := tls.LoadX509KeyPair(certFile, keyFile)
	if err != nil {
		return nil, fmt.Errorf("loading DTLS key pair: %w", err)
	}
	return &DtlsConfig{
		config: &piondtls.Config{
			Certificates: []tls.Certificate{cert},
		},
	}, nil
}

// WithTrustStore builds a client-side DtlsConfig that trusts the PEM CA certificates in caFile. Used by hosts and clients: the relay's certificate must chain to one of them and match the relay host name or IP address.
func WithTrustStore(caFile string) (*DtlsConfig, error) {
	pem, err := os.ReadFile(caFile)
	if err != nil {
		return nil, fmt.Errorf("loading DTLS trust store: %w", err)
	}
	pool := x509.NewCertPool()
	if !pool.AppendCertsFromPEM(pem) {
		return nil, fmt.Errorf("loading DTLS trust store: no certificates in %s", caFile)
	}
	return &DtlsConfig{
		config: &piondtls.Config{
			InsecureSkipVerify: true,
		},
		roots: pool,
	}, nil
}

// InsecureTrustAll builds a client-side DtlsConfig that accepts any certificate presented by the relay.
//
// For development and testing only; it accepts any certificate.
// For production, use WithTrustStore.
func InsecureTrustAll() *DtlsConfig {
	return &DtlsConfig{
		config: &piondtls.Config{
			InsecureSkipVerify: true,
		},
	}
}

type timeoutError struct{}

func (timeoutError) Error() string   { return "i/o timeout" }
func (timeoutError) Timeout() bool   { return true }
func (timeoutError) Temporary() bool { return true }

type pipeConn struct {
	local  net.Addr
	remote net.Addr
	in     chan []byte
	write  func([]byte) (int, error)

	closeOnce sync.Once
	closed    chan struct{}

	lastActive atomic.Int64

	deadlineMu      sync.Mutex
	deadline        time.Time
	deadlineChanged chan struct{}
}

func newPipeConn(local, remote net.Addr, write func([]byte) (int, error)) *pipeConn {
	p := &pipeConn{
		local:           local,
		remote:          remote,
		in:              make(chan []byte, 32),
		write:           write,
		closed:          make(chan struct{}),
		deadlineChanged: make(chan struct{}),
	}
	p.lastActive.Store(time.Now().UnixMilli())
	return p
}

// push enqueues an inbound datagram for this peer. Non-blocking, drops the datagram if the queue is full, matching UDP's unreliable-delivery semantics.
func (p *pipeConn) push(data []byte) {
	p.lastActive.Store(time.Now().UnixMilli())
	select {
	case p.in <- data:
	default:
	}
}

func (p *pipeConn) Read(b []byte) (int, error) {
	for {
		p.deadlineMu.Lock()
		dl, changed := p.deadline, p.deadlineChanged
		p.deadlineMu.Unlock()

		var timeoutCh <-chan time.Time
		var timer *time.Timer
		if !dl.IsZero() {
			d := time.Until(dl)
			if d <= 0 {
				return 0, timeoutError{}
			}
			timer = time.NewTimer(d)
			timeoutCh = timer.C
		}

		select {
		case data, ok := <-p.in:
			stopTimer(timer)
			if !ok {
				return 0, io.EOF
			}
			return copy(b, data), nil
		case <-timeoutCh:
			return 0, timeoutError{}
		case <-p.closed:
			stopTimer(timer)
			return 0, io.EOF
		case <-changed:
			stopTimer(timer)
		}
	}
}

func stopTimer(t *time.Timer) {
	if t != nil {
		t.Stop()
	}
}

func (p *pipeConn) Write(b []byte) (int, error) {
	return p.write(b)
}

func (p *pipeConn) Close() error {
	p.closeOnce.Do(func() { close(p.closed) })
	return nil
}

func (p *pipeConn) LocalAddr() net.Addr  { return p.local }
func (p *pipeConn) RemoteAddr() net.Addr { return p.remote }

func (p *pipeConn) SetDeadline(t time.Time) error {
	return p.SetReadDeadline(t)
}

func (p *pipeConn) SetReadDeadline(t time.Time) error {
	p.deadlineMu.Lock()
	p.deadline = t
	close(p.deadlineChanged)
	p.deadlineChanged = make(chan struct{})
	p.deadlineMu.Unlock()
	return nil
}

func (p *pipeConn) SetWriteDeadline(t time.Time) error {
	return nil
}

// dtlsSession is one peer's DTLS connection. By the time it is stored in a neonSocket's session map the handshake has already completed, both newClientDTLSSession and the server-side accept path block until piondtls.Client/Server returns.
type dtlsSession struct {
	pipe *pipeConn
	conn *piondtls.Conn
}

// handshakeServer performs a server-side DTLS handshake over pipe, blocking until it completes or timeout elapses.
func handshakeServer(pipe *pipeConn, cfg *DtlsConfig, timeout time.Duration) (*piondtls.Conn, error) {
	ctx, cancel := context.WithTimeout(context.Background(), timeout)
	defer cancel()
	return piondtls.ServerWithContext(ctx, pipe, cfg.config)
}

// handshakeClient performs a client-side DTLS handshake over pipe, blocking until it completes or timeout elapses. The relay's certificate must match serverName unless cfg trusts everything.
func handshakeClient(pipe *pipeConn, cfg *DtlsConfig, serverName string, timeout time.Duration) (*piondtls.Conn, error) {
	ctx, cancel := context.WithTimeout(context.Background(), timeout)
	defer cancel()
	conf := *cfg.config
	conf.ServerName = serverName
	if cfg.roots != nil {
		roots := cfg.roots
		conf.VerifyPeerCertificate = func(raw [][]byte, _ [][]*x509.Certificate) error {
			return verifyRelayCertificate(raw, roots, serverName)
		}
	}
	return piondtls.ClientWithContext(ctx, pipe, &conf)
}

// verifyRelayCertificate checks that the relay's certificate chains to roots and matches serverName, a DNS name or an IP literal.
func verifyRelayCertificate(raw [][]byte, roots *x509.CertPool, serverName string) error {
	if len(raw) == 0 {
		return fmt.Errorf("relay sent no certificate")
	}
	certs := make([]*x509.Certificate, len(raw))
	for i, der := range raw {
		c, err := x509.ParseCertificate(der)
		if err != nil {
			return fmt.Errorf("parsing relay certificate: %w", err)
		}
		certs[i] = c
	}
	intermediates := x509.NewCertPool()
	for _, c := range certs[1:] {
		intermediates.AddCert(c)
	}
	_, err := certs[0].Verify(x509.VerifyOptions{
		Roots:         roots,
		Intermediates: intermediates,
		DNSName:       serverName,
		KeyUsages:     []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth},
	})
	return err
}
