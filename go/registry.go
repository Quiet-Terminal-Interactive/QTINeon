package qtineon

import (
	"fmt"
	"sync"
	"unicode/utf8"
)

// GamePacketDescriptor describes one registered game packet type.
type GamePacketDescriptor struct {
	// PacketID is the wire type byte, 0x10-0xFF.
	PacketID uint8
	// Name is a short name.
	Name string
	// Description is a description for debugging and tooling.
	Description string
}

// GamePacketRegistry holds application-defined game packet types, advertised to clients in a PACKET_TYPE_REGISTRY packet. Safe for concurrent use.
//
//	registry := qtineon.NewGamePacketRegistry()
//	registry.Register(0x10, "POSITION", "Player position update")
//	host.SetGamePacketRegistry(registry)
type GamePacketRegistry struct {
	mu          sync.Mutex
	descriptors []GamePacketDescriptor
}

// NewGamePacketRegistry creates an empty GamePacketRegistry.
func NewGamePacketRegistry() *GamePacketRegistry {
	return &GamePacketRegistry{}
}

// Register adds a game packet type. It returns an error if packetID is below 0x10 or already registered, name is over 64 UTF-8 bytes, description is over 255 UTF-8 bytes, or 100 types are already registered.
func (r *GamePacketRegistry) Register(packetID uint8, name, description string) error {
	if packetID < 0x10 {
		return fmt.Errorf("packetID must be 0x10-0xFF, got 0x%02x", packetID)
	}
	if !utf8.ValidString(name) {
		return fmt.Errorf("name is not valid Unicode")
	}
	if !utf8.ValidString(description) {
		return fmt.Errorf("description is not valid Unicode")
	}
	if len(name) > MaxNameLength {
		return fmt.Errorf("name must be at most 64 UTF-8 bytes")
	}
	if len(description) > MaxDescriptionLength {
		return fmt.Errorf("description must be at most 255 UTF-8 bytes")
	}
	r.mu.Lock()
	defer r.mu.Unlock()
	for _, d := range r.descriptors {
		if d.PacketID == packetID {
			return fmt.Errorf("packetID 0x%02x is already registered", packetID)
		}
	}
	if len(r.descriptors) >= MaxEntryCount {
		return fmt.Errorf("at most 100 packet types can be registered")
	}
	r.descriptors = append(r.descriptors, GamePacketDescriptor{packetID, name, description})
	return nil
}

// Descriptors returns a snapshot of the registered types in registration order.
func (r *GamePacketRegistry) Descriptors() []GamePacketDescriptor {
	r.mu.Lock()
	defer r.mu.Unlock()
	return append([]GamePacketDescriptor(nil), r.descriptors...)
}

// BuildRegistry builds the PACKET_TYPE_REGISTRY payload from the registered types.
func (r *GamePacketRegistry) BuildRegistry() PacketTypeRegistry {
	r.mu.Lock()
	defer r.mu.Unlock()
	entries := make([]PacketTypeEntry, len(r.descriptors))
	for i, d := range r.descriptors {
		entries[i] = PacketTypeEntry{PacketID: d.PacketID, Name: d.Name, Description: d.Description}
	}
	return PacketTypeRegistry{Entries: entries}
}

// IsEmpty reports whether no types have been registered.
func (r *GamePacketRegistry) IsEmpty() bool {
	r.mu.Lock()
	defer r.mu.Unlock()
	return len(r.descriptors) == 0
}
