package qtineon

import (
	"strings"
	"testing"
)

func TestRegistryRules(t *testing.T) {
	r := NewGamePacketRegistry()
	if !r.IsEmpty() {
		t.Fatal("new registry is not empty")
	}
	mustRegister := func(id uint8, name, desc string) {
		t.Helper()
		if err := r.Register(id, name, desc); err != nil {
			t.Fatalf("Register(0x%02x, %q): %v", id, name, err)
		}
	}
	mustRefuse := func(what string, id uint8, name, desc string) {
		t.Helper()
		if err := r.Register(id, name, desc); err == nil {
			t.Fatalf("%s: Register(0x%02x) succeeded", what, id)
		}
	}
	mustRegister(0x10, "POSITION", "Player position")
	mustRefuse("duplicate id", 0x10, "AGAIN", "")
	mustRefuse("core id", 0x0F, "LOW", "")
	mustRefuse("long name", 0x11, strings.Repeat("n", 65), "")
	mustRegister(0x11, "", "")
	mustRefuse("long description", 0x12, "D", strings.Repeat("d", 256))
	for id := 0x12; id < 0x12+98; id++ {
		mustRegister(uint8(id), "T", "")
	}
	if n := len(r.Descriptors()); n != 100 {
		t.Fatalf("len(Descriptors()) = %d, want 100", n)
	}
	mustRefuse("101st entry", 0xF0, "MORE", "")
	if name := r.Descriptors()[0].Name; name != "POSITION" {
		t.Fatalf("first descriptor = %q, want POSITION (registration order)", name)
	}
}

func TestRegistryRejectsTextThatIsNotValidUnicode(t *testing.T) {
	r := NewGamePacketRegistry()
	bad := "bad\xff"
	if err := r.Register(0x10, bad, ""); err == nil || err.Error() != "name is not valid Unicode" {
		t.Fatalf("name: err = %v", err)
	}
	if err := r.Register(0x10, "OK", bad); err == nil || err.Error() != "description is not valid Unicode" {
		t.Fatalf("description: err = %v", err)
	}
	if !r.IsEmpty() {
		t.Fatal("registry is not empty")
	}
}
