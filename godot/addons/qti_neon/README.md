# QTI Neon: Godot Addon

Relay-based UDP multiplayer library for Godot 4.3 and newer, version 2.0.0.

A `NeonRelay` routes packets between a `NeonHost` and any number of `NeonClient`s. Clients never connect to each other directly, so NAT traversal is trivial and host addresses stay private. This addon is wire-compatible and behaviour-identical with the Java, Python, TypeScript and Go implementations, so any mix of them can share a session.

## Classes

| Class                | Role                                                    |
| -------------------- | ------------------------------------------------------- |
| `NeonRelay`          | Relay server, for example on a VPS                      |
| `NeonHost`           | Session host: admits clients, sends `SESSION_CONFIG`    |
| `NeonClient`         | Session client                                          |
| `NeonLifecycle`      | Lifecycle shared by the three above; `LIBRARY_VERSION`  |
| `NeonConfig`         | Options, shared by all implementations                  |
| `DtlsConfig`         | Optional DTLS 1.2 encryption                            |
| `GamePacketRegistry` | Game packet types (`0x10`-`0xFF`) advertised to clients |

## Quick start

Game packet callbacks receive `(type, sender, payload, sequence)`.

```gdscript
var host_thread := Thread.new()
var client_thread := Thread.new()

func start_host(session_id: int) -> void:
    var host := NeonHost.new(session_id, "relay.example.com:7777")
    host.set_client_connect_callback(func(id: int, name: String, sid: int) -> void:
        print(name, " joined as ", id))
    host.set_unhandled_packet_callback(func(type: int, sender: int, payload: PackedByteArray, seq: int) -> void:
        print("packet ", type, " from ", sender))
    host_thread.start(host.start_and_run)

func start_client(session_id: int) -> void:
    var client := NeonClient.new("PlayerName")
    client.set_unhandled_packet_callback(func(type: int, sender: int, payload: PackedByteArray, seq: int) -> void:
        if client.acknowledge_packet(sender, seq):  # for packets sent with send_reliable_packet
            print("packet ", type, " from ", sender))
    # join() is the client's connect(); Object already defines connect().
    if client.join(session_id, "relay.example.com:7777"):
        client_thread.start(client.run)
        client.send_packet(PackedByteArray([0x01, 0x02]), 0x10, 1)  # type 0x10 to the host
```

Instead of a thread, a component can be driven from a node's `_process` by calling `process_packets()` once a frame.

Sending returns the packet's sequence number, or `-1` if the packet is refused. Failures are reported with `push_error` and a `false` or `-1` return.

## Documentation

- [README](https://github.com/Quiet-Terminal-Interactive/QTINeon#readme): quick start for every implementation
- [ARCHITECTURE.md](https://github.com/Quiet-Terminal-Interactive/QTINeon/blob/main/ARCHITECTURE.md): the behaviour all implementations share
- [CONFIGURATION.md](https://github.com/Quiet-Terminal-Interactive/QTINeon/blob/main/godot/CONFIGURATION.md): every option

## License

MIT, see [LICENSE](LICENSE).
