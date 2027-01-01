// Command runner is the behaviour runner for the Go implementation
package main

import (
	"bufio"
	"encoding/hex"
	"fmt"
	"io"
	"log/slog"
	"os"
	"reflect"
	"strconv"
	"strings"
	"sync"
	"time"

	qtineon "github.com/Quiet-Terminal-Interactive/QTINeon/go/v2"
)

var outMu sync.Mutex

func emit(format string, args ...any) {
	outMu.Lock()
	defer outMu.Unlock()
	fmt.Printf(format+"\n", args...)
}

func hx(b []byte) string {
	if len(b) == 0 {
		return "-"
	}
	return hex.EncodeToString(b)
}

func hs(s string) string { return hx([]byte(s)) }

func unhex(s string) []byte {
	if s == "-" {
		return nil
	}
	b, _ := hex.DecodeString(s)
	return b
}

func atoi(s string) int {
	n, _ := strconv.Atoi(s)
	return n
}

func dtls(spec string) *qtineon.DtlsConfig {
	p := strings.Split(spec, ":")
	var cfg *qtineon.DtlsConfig
	var err error
	switch p[0] {
	case "server":
		cfg, err = qtineon.FromKeyStore(p[1], p[2])
	case "trust":
		cfg, err = qtineon.WithTrustStore(p[1])
	case "insecure":
		cfg = qtineon.InsecureTrustAll()
	default:
		err = fmt.Errorf("unknown dtls mode %q", spec)
	}
	if err != nil {
		emit("START_FAILED")
		os.Exit(0)
	}
	return cfg
}

func config(args []string) *qtineon.NeonConfig {
	cfg := qtineon.DefaultConfig()
	v := reflect.ValueOf(cfg).Elem()
	for _, arg := range args {
		key, value, _ := strings.Cut(arg, "=")
		if key == "dtls" {
			cfg.DTLS = dtls(value)
			continue
		}
		f := v.FieldByName(strings.ToUpper(key[:1]) + key[1:])
		if !f.IsValid() {
			continue
		}
		switch f.Kind() {
		case reflect.Bool:
			f.SetBool(value == "true")
		case reflect.Int, reflect.Int16:
			n, _ := strconv.ParseInt(value, 10, 64)
			f.SetInt(n)
		}
	}
	return cfg
}

func commands(handle func(line []string) string) {
	in := bufio.NewScanner(os.Stdin)
	for in.Scan() {
		line := strings.Fields(in.Text())
		if len(line) == 0 {
			continue
		}
		if line[0] == "quit" {
			break
		}
		emit("%s", handle(line))
	}
	// Silence unused warning
	_ = in.Err()
	os.Exit(0)
}

func sent(seq uint16, err error) string {
	if err != nil {
		return "ERROR"
	}
	return fmt.Sprintf("SENT %d", seq)
}

func acked(first bool, err error) string {
	if err != nil {
		return "ERROR"
	}
	if first {
		return "ACKED 1"
	}
	return "ACKED 0"
}

func waitStarted(state func() qtineon.State) bool {
	for state() == qtineon.StateCreated || state() == qtineon.StateStarting {
		time.Sleep(5 * time.Millisecond)
	}
	return state() == qtineon.StateRunning
}

func main() {
	slog.SetDefault(slog.New(slog.NewTextHandler(io.Discard, nil)))
	args := os.Args[1:]
	switch args[0] {
	case "relay":
		relay(args[1:])
	case "host":
		host(args[1:])
	case "client":
		client(args[1:])
	}
}

func relay(args []string) {
	r, err := qtineon.NewRelay("127.0.0.1", config(args))
	if err != nil {
		emit("START_FAILED")
		return
	}
	go func() { _ = r.StartAndRun() }()
	if !waitStarted(r.State) {
		emit("START_FAILED")
		return
	}
	emit("READY %d", r.LocalAddress().Port)
	commands(func(line []string) string {
		switch line[0] {
		case "state":
			return "STATE " + r.State().String()
		case "stop":
			if r.Stop() != nil {
				return "ERROR"
			}
			return "STOPPED"
		}
		return "ERROR"
	})
}

func host(args []string) {
	sid, _ := strconv.ParseInt(args[0], 10, 32)
	h, err := qtineon.NewHost(int32(sid), args[1], config(args[2:]))
	if err != nil {
		emit("START_FAILED")
		return
	}
	registry := qtineon.NewGamePacketRegistry()
	_ = registry.Register(0x10, "POSITION", "Player position")
	h.SetGamePacketRegistry(registry)
	h.SetClientConnectCallback(func(id uint8, name string, sid int32) { emit("CONNECT %d %d %s", id, sid, hs(name)) })
	h.SetClientDenyCallback(func(name, reason string) { emit("DENY %s %s", hs(name), hs(reason)) })
	h.SetClientDisconnectCallback(func(id uint8) { emit("DISCONNECT %d", id) })
	h.SetPingReceivedCallback(func(id uint8) { emit("PING %d", id) })
	h.SetUnhandledPacketCallback(func(t, s uint8, p []byte, seq uint16) { emit("PACKET %d %d %d %s", t, s, seq, hx(p)) })
	h.SetDeliveryFailedCallback(func(seq uint16) { emit("FAILED %d", seq) })
	go func() { _ = h.StartAndRun() }()
	if !waitStarted(h.State) {
		emit("START_FAILED")
		return
	}
	emit("READY %d", h.LocalAddress().Port)
	commands(func(line []string) string {
		switch line[0] {
		case "send":
			return sent(h.SendPacket(unhex(line[3]), uint8(atoi(line[1])), uint8(atoi(line[2]))))
		case "reliable":
			return sent(h.SendReliablePacket(unhex(line[3]), uint8(atoi(line[1])), uint8(atoi(line[2]))))
		case "ack":
			return acked(h.AcknowledgePacket(uint8(atoi(line[1])), uint16(atoi(line[2]))))
		case "clients":
			var items []string
			for _, c := range h.ConnectedClients() {
				items = append(items, fmt.Sprintf("%d:%s", c.ID, hs(c.Name)))
			}
			if len(items) == 0 {
				return "CLIENTS -"
			}
			return "CLIENTS " + strings.Join(items, ",")
		case "state":
			return "STATE " + h.State().String()
		case "stop":
			if h.Stop() != nil {
				return "ERROR"
			}
			return "STOPPED"
		}
		return "ERROR"
	})
}

func client(args []string) {
	c, err := qtineon.NewClient(string(unhex(args[0])), config(args[3:]))
	if err != nil {
		emit("START_FAILED")
		return
	}
	c.SetPongCallback(func(p qtineon.Pong) { emit("PONG %d", p.OriginalTimestamp) })
	c.SetSessionConfigCallback(func(sc qtineon.SessionConfig) {
		emit("CONFIG %d %d %d", sc.Version, sc.TickRate, sc.MaxPacketSize)
	})
	c.SetPacketTypeRegistryCallback(func(r qtineon.PacketTypeRegistry) {
		var items []string
		for _, e := range r.Entries {
			items = append(items, fmt.Sprintf("%d:%s:%s", e.PacketID, hs(e.Name), hs(e.Description)))
		}
		if len(items) == 0 {
			emit("REGISTRY -")
			return
		}
		emit("REGISTRY %s", strings.Join(items, ","))
	})
	c.SetUnhandledPacketCallback(func(t, s uint8, p []byte, seq uint16) { emit("PACKET %d %d %d %s", t, s, seq, hx(p)) })
	c.SetDisconnectCallback(func(id uint8) { emit("DISCONNECT %d", id) })
	c.SetDeliveryFailedCallback(func(seq uint16) { emit("FAILED %d", seq) })
	sid, _ := strconv.ParseInt(args[1], 10, 32)
	if !c.Connect(int32(sid), args[2]) {
		emit("START_FAILED")
		return
	}
	go func() {
		for {
			if c.IsRunning() {
				c.ProcessPackets()
			}
			time.Sleep(5 * time.Millisecond)
		}
	}()
	id, _ := c.ClientID()
	emit("READY %d", id)
	commands(func(line []string) string {
		switch line[0] {
		case "send":
			return sent(c.SendPacket(unhex(line[3]), uint8(atoi(line[1])), uint8(atoi(line[2]))))
		case "reliable":
			return sent(c.SendReliablePacket(unhex(line[3]), uint8(atoi(line[1])), uint8(atoi(line[2]))))
		case "ack":
			return acked(c.AcknowledgePacket(uint8(atoi(line[1])), uint16(atoi(line[2]))))
		case "reconnect":
			if c.Reconnect(atoi(line[1])) {
				id, _ := c.ClientID()
				return fmt.Sprintf("RECONNECTED %d", id)
			}
			return "RECONNECT_FAILED"
		case "state":
			return "STATE " + c.State().String()
		case "stop":
			if c.Stop() != nil {
				return "ERROR"
			}
			return "STOPPED"
		}
		return "ERROR"
	})
}
