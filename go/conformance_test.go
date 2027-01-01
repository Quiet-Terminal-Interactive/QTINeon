package qtineon

import (
	"bytes"
	"encoding/hex"
	"encoding/json"
	"os"
	"reflect"
	"strconv"
	"testing"
)

type vectorFile struct {
	Valid   []vector `json:"valid"`
	Invalid []vector `json:"invalid"`
}

type vector struct {
	Name    string         `json:"name"`
	Bytes   string         `json:"bytes"`
	Header  map[string]int `json:"header"`
	Payload map[string]any `json:"payload"`
}

func loadVectors(t *testing.T) vectorFile {
	t.Helper()
	data, err := os.ReadFile("../conformance/vectors.json")
	if err != nil {
		t.Fatalf("read vectors: %v", err)
	}
	var vf vectorFile
	if err := json.Unmarshal(data, &vf); err != nil {
		t.Fatalf("parse vectors: %v", err)
	}
	return vf
}

func vInt(p map[string]any, k string) int { return int(p[k].(float64)) }

func vU64(t *testing.T, p map[string]any, k string) uint64 {
	n, err := strconv.ParseUint(p[k].(string), 10, 64)
	if err != nil {
		t.Fatalf("%s: %v", k, err)
	}
	return n
}

func vectorPayload(t *testing.T, p map[string]any) Payload {
	switch p["type"] {
	case "connect_request":
		return ConnectRequest{uint8(vInt(p, "client_version")), p["name"].(string), int32(vInt(p, "session_id")), int32(vInt(p, "game_id"))}
	case "connect_accept":
		return ConnectAccept{uint8(vInt(p, "client_id")), int32(vInt(p, "session_id")), vU64(t, p, "token")}
	case "connect_deny":
		return ConnectDeny{p["reason"].(string)}
	case "session_config":
		return SessionConfig{uint8(vInt(p, "version")), int16(vInt(p, "tick_rate")), int16(vInt(p, "max_packet_size"))}
	case "packet_type_registry":
		entries := []PacketTypeEntry{}
		for _, raw := range p["entries"].([]any) {
			e := raw.(map[string]any)
			entries = append(entries, PacketTypeEntry{uint8(vInt(e, "packet_id")), e["name"].(string), e["description"].(string)})
		}
		return PacketTypeRegistry{entries}
	case "host_register":
		return HostRegister{int32(vInt(p, "session_id")), vU64(t, p, "host_token")}
	case "ping":
		return Ping{vU64(t, p, "timestamp")}
	case "pong":
		return Pong{vU64(t, p, "original_timestamp")}
	case "disconnect_notice":
		return DisconnectNotice{}
	case "ack":
		seqs := []uint16{}
		for _, s := range p["sequences"].([]any) {
			seqs = append(seqs, uint16(s.(float64)))
		}
		return Ack{seqs}
	case "reconnect_request":
		return ReconnectRequest{vU64(t, p, "token"), int32(vInt(p, "session_id")), uint8(vInt(p, "previous_client_id"))}
	case "game_packet":
		b, _ := hex.DecodeString(p["payload"].(string))
		return GamePacket{b}
	}
	t.Fatalf("unknown payload type %v", p["type"])
	return nil
}

func TestConformanceValidVectors(t *testing.T) {
	for _, v := range loadVectors(t).Valid {
		t.Run(v.Name, func(t *testing.T) {
			data, _ := hex.DecodeString(v.Bytes)
			want := vectorPayload(t, v.Payload)
			got, err := NeonPacketFromBytes(data)
			if err != nil {
				t.Fatalf("decode: %v", err)
			}
			h := got.Header
			if int(h.PacketType) != v.Header["packet_type"] || int(h.Sequence) != v.Header["sequence"] ||
				int(h.ClientID) != v.Header["client_id"] || int(h.DestinationID) != v.Header["destination_id"] {
				t.Errorf("header = %+v, want %v", h, v.Header)
			}
			gotPayload := got.Payload
			if gp, ok := gotPayload.(GamePacket); ok && len(gp.RawPayload) == 0 {
				gotPayload = GamePacket{[]byte{}}
			}
			if !reflect.DeepEqual(gotPayload, want) {
				t.Errorf("payload = %#v, want %#v", gotPayload, want)
			}
			built := NeonPacket{NewPacketHeader(uint8(v.Header["packet_type"]), uint16(v.Header["sequence"]),
				uint8(v.Header["client_id"]), uint8(v.Header["destination_id"])), want}
			out, err := built.ToBytes()
			if err != nil {
				t.Fatalf("encode: %v", err)
			}
			if !bytes.Equal(out, data) {
				t.Errorf("encoded %x, want %x", out, data)
			}
		})
	}
}

func TestConformanceInvalidVectors(t *testing.T) {
	for _, v := range loadVectors(t).Invalid {
		t.Run(v.Name, func(t *testing.T) {
			data, _ := hex.DecodeString(v.Bytes)
			if _, err := NeonPacketFromBytes(data); err == nil {
				t.Error("decoded without error")
			}
		})
	}
}
