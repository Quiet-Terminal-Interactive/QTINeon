// Package qtineon is a minimal, game-agnostic, relay-based UDP multiplayer protocol library.
//
// Clients never communicate directly. The relay routes packets by destination ID in the packet header, keeping NAT traversal trivial and host addresses private.
// The host is just another participant; it has no special network position, only a special protocol role.
//
// # Quick start
//
// Run a relay:
//
//	relay, err := qtineon.NewRelay("0.0.0.0", qtineon.DefaultConfig())
//	if err != nil {
//		log.Fatal(err)
//	}
//	go relay.StartAndRun()
//
// Start a host:
//
//	host, err := qtineon.NewHost(42, "relay.example.com:7777", qtineon.DefaultConfig())
//	if err != nil {
//		log.Fatal(err)
//	}
//	host.SetClientConnectCallback(func(id uint8, name string, sessionID int32) {
//		log.Printf("%s joined as %d", name, id)
//	})
//	go host.StartAndRun()
//
// Connect a client:
//
//	client, err := qtineon.NewClient("player1", qtineon.DefaultConfig())
//	if err != nil {
//		log.Fatal(err)
//	}
//	client.SetUnhandledPacketCallback(func(packetType, sender uint8, payload []byte, seq uint16) {
//		// handle game packets
//	})
//	if client.Connect(42, "relay.example.com:7777") {
//		go client.Run()
//	}
//
// Send a game packet (types 0x10-0xFF) to everyone in the session:
//
//	client.SendPacket(encodePosition(x, y, z), 0x10, 0) // 0 = broadcast
//
// Send one that is resent until the receiver acknowledges it:
//
//	host.SendReliablePacket(data, 0x11, clientID)
//	// on the receiving client, inside the game packet callback:
//	if first, _ := client.AcknowledgePacket(sender, seq); first {
//		apply(payload)
//	}
//
// See PROTOCOL.md, ARCHITECTURE.md and CONFIGURATION.md in the repository root for the wire format, topology, and configuration reference shared by every language implementation.
package qtineon
