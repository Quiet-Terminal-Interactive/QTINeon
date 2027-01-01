# QTI Neon

Minimal, game-agnostic, relay-based UDP multiplayer protocol library.

```
Client A ←──── UDP ────→ Relay ←──── UDP ────→ Host
Client B ←──── UDP ────→ Relay
```

Clients never communicate directly. The relay routes packets by destination ID in the packet header, keeping NAT traversal trivial and host addresses private. The host is just another participant — it has no special network position, only a special protocol role.

## Features

- Relay-mediated UDP with automatic NAT traversal
- Connection handshake with host-assigned client IDs and session tokens
- Token-based reconnection (5-minute window by default)
- Opt-in reliable delivery with retransmit and duplicate detection
- Per-source rate limiting (100 pps default)
- Auto-ping keepalive
- Optional DTLS 1.2 encryption, relay-terminated and transparent to game code, with relay certificate verification
- Zero game-specific logic in the relay or library

## Implementations

Each language implementation lives in its own subdirectory at the repository root, alongside its generated documentation under `docs/<language>/`.

All implementations are version 2.0.0 and behave identically: same options and defaults, same validation, same wire behaviour. A client or host written in any language is fully interoperable with a relay or peer written in any other, and the conformance suite checks it (see [Conformance](#conformance)).

See [PROTOCOL.md](PROTOCOL.md) for the wire format specification that all implementations share.

## Documentation

See [ARCHITECTURE.md](ARCHITECTURE.md) for a full description of the relay topology, session lifecycle, and reconnect flow.

See [PROTOCOL.md](PROTOCOL.md) for the wire format specification.

See [CONFIGURATION.md](CONFIGURATION.md) for the complete configuration reference.

API documentation for each implementation is generated from source and lives under `docs/<language>/`.

## Quick Start

### 1. Run a relay

<details>
<summary>Java</summary>

```java
NeonRelay relay = new NeonRelay("0.0.0.0", NeonConfig.defaults()); // port 7777
Thread.ofVirtual().start(() -> {
    try { relay.startAndRun(); } catch (Exception e) { e.printStackTrace(); }
});
```

</details>

<details>
<summary>Python</summary>

```python
import threading
from qti_neon import NeonRelay, NeonConfig

relay = NeonRelay("0.0.0.0", NeonConfig())  # port 7777
threading.Thread(target=relay.start_and_run, daemon=True).start()
```

</details>

<details>
<summary>TypeScript</summary>

```typescript
import { NeonRelay } from "qti-neon";

const relay = new NeonRelay("0.0.0.0"); // port 7777
void relay.startAndRun(); // resolves when the relay stops
```

</details>

<details>
<summary>Godot</summary>

```gdscript
var relay := NeonRelay.new("0.0.0.0")  # port 7777
var thread := Thread.new()
thread.start(relay.start_and_run)
```

</details>

<details>
<summary>Go</summary>

```go
relay, err := qtineon.NewRelay("0.0.0.0", qtineon.DefaultConfig()) // port 7777
if err != nil {
    log.Fatal(err)
}
go relay.StartAndRun()
```

</details>

### 2. Start a host

Game packet callbacks receive `(type, sender, payload, sequence)`.

<details>
<summary>Java</summary>

```java
NeonHost host = new NeonHost(42, "relay.example.com:7777", NeonConfig.defaults());
host.setClientConnectCallback((id, name, sid) -> System.out.println(name + " joined as " + (id & 0xFF)));
host.setUnhandledPacketCallback((type, from, payload, seq) -> handleGamePacket(type, from, payload));
Thread.ofVirtual().start(() -> {
    try { host.startAndRun(); } catch (Exception e) { e.printStackTrace(); }
});
```

</details>

<details>
<summary>Python</summary>

```python
from qti_neon import NeonHost

host = NeonHost(42, "relay.example.com:7777")
host.set_client_connect_callback(lambda cid, name, sid: print(f"{name} joined as {cid}"))
host.set_unhandled_packet_callback(lambda ptype, sender, payload, seq: handle_game_packet(ptype, sender, payload))
threading.Thread(target=host.start_and_run, daemon=True).start()
```

</details>

<details>
<summary>TypeScript</summary>

```typescript
import { NeonHost } from "qti-neon";

const host = new NeonHost(42, "relay.example.com:7777");
host.setClientConnectCallback((id, name, sid) => console.log(`${name} joined as ${id}`));
host.setUnhandledPacketCallback((type, from, payload, seq) => handleGamePacket(type, from, payload));
void host.startAndRun();
```

</details>

<details>
<summary>Godot</summary>

```gdscript
var host := NeonHost.new(42, "relay.example.com:7777")
host.set_client_connect_callback(func(id: int, name: String, sid: int) -> void: print(name, " joined as ", id))
host.set_unhandled_packet_callback(func(type: int, from: int, payload: PackedByteArray, seq: int) -> void:
    handle_game_packet(type, from, payload))
var thread := Thread.new()
thread.start(host.start_and_run)
```

</details>

<details>
<summary>Go</summary>

```go
host, err := qtineon.NewHost(42, "relay.example.com:7777", qtineon.DefaultConfig())
if err != nil {
    log.Fatal(err)
}
host.SetClientConnectCallback(func(id uint8, name string, sid int32) {
    fmt.Println(name, "joined as", id)
})
host.SetUnhandledPacketCallback(func(ptype, from uint8, payload []byte, seq uint16) {
    handleGamePacket(ptype, from, payload)
})
go host.StartAndRun()
```

</details>

### 3. Connect a client

<details>
<summary>Java</summary>

```java
NeonClient client = new NeonClient("player1", NeonConfig.defaults());
client.setSessionConfigCallback(sc -> System.out.println("Tick rate: " + sc.tickRate()));
client.setUnhandledPacketCallback((type, from, payload, seq) -> handleGamePacket(type, from, payload));

if (client.connect(42, "relay.example.com:7777")) {
    Thread.ofVirtual().start(client::run);
}
```

</details>

<details>
<summary>Python</summary>

```python
from qti_neon import NeonClient

client = NeonClient("player1")
client.set_session_config_callback(lambda sc: print("Tick rate:", sc.tick_rate))
client.set_unhandled_packet_callback(lambda ptype, sender, payload, seq: handle_game_packet(ptype, sender, payload))

if client.connect(42, "relay.example.com:7777"):
    threading.Thread(target=client.run, daemon=True).start()
```

</details>

<details>
<summary>TypeScript</summary>

```typescript
import { NeonClient } from "qti-neon";

const client = new NeonClient("player1");
client.setSessionConfigCallback((sc) => console.log("Tick rate:", sc.tickRate));
client.setUnhandledPacketCallback((type, from, payload, seq) => handleGamePacket(type, from, payload));

if (await client.connect(42, "relay.example.com:7777")) {
  void client.run();
}
```

</details>

<details>
<summary>Godot</summary>

```gdscript
var client := NeonClient.new("player1")
client.set_session_config_callback(func(sc: Dictionary) -> void: print("Tick rate: ", sc["tick_rate"]))
client.set_unhandled_packet_callback(func(type: int, from: int, payload: PackedByteArray, seq: int) -> void:
    handle_game_packet(type, from, payload))

# join() is GDScript's name for connect(), which Object already defines.
if client.join(42, "relay.example.com:7777"):
    var thread := Thread.new()
    thread.start(client.run)
```

</details>

<details>
<summary>Go</summary>

```go
client, err := qtineon.NewClient("player1", qtineon.DefaultConfig())
if err != nil {
    log.Fatal(err)
}
client.SetSessionConfigCallback(func(sc qtineon.SessionConfig) {
    fmt.Println("Tick rate:", sc.TickRate)
})
client.SetUnhandledPacketCallback(func(ptype, from uint8, payload []byte, seq uint16) {
    handleGamePacket(ptype, from, payload)
})

if client.Connect(42, "relay.example.com:7777") {
    go client.Run()
}
```

</details>

### 4. Send a packet

Game packet types are `0x10`-`0xFF`. Destination 0 broadcasts to the session, 1 is the host, and 2-254 are clients. Every send returns the packet's sequence number.

<details>
<summary>Java</summary>

```java
int seq = client.sendPacket(encodePosition(x, y, z), (byte) 0x10, (byte) 0); // 0 = broadcast
```

</details>

<details>
<summary>Python</summary>

```python
seq = client.send_packet(encode_position(x, y, z), 0x10, 0)  # 0 = broadcast
```

</details>

<details>
<summary>TypeScript</summary>

```typescript
const seq = client.sendPacket(encodePosition(x, y, z), 0x10, 0); // 0 = broadcast
```

</details>

<details>
<summary>Godot</summary>

```gdscript
var seq := client.send_packet(encode_position(x, y, z), 0x10, 0)  # 0 = broadcast; -1 if refused
```

</details>

<details>
<summary>Go</summary>

```go
seq, err := client.SendPacket(encodePosition(x, y, z), 0x10, 0) // 0 = broadcast
```

</details>

### 5. Reliable delivery

`sendReliablePacket` resends a packet to one peer until that peer acknowledges it. The receiver calls `acknowledgePacket` from its game packet callback, which returns `false` for a duplicate. If no acknowledgement arrives after `reliablePacketMaxRetries` resends, the sender's delivery-failed callback fires.

<details>
<summary>Java</summary>

```java
host.setDeliveryFailedCallback(seq -> System.out.println("lost " + seq));
host.sendReliablePacket(data, (byte) 0x11, clientId);

// receiving client
client.setUnhandledPacketCallback((type, from, payload, seq) -> {
    try {
        if (client.acknowledgePacket(from, seq)) apply(payload);
    } catch (IOException e) { /* ... */ }
});
```

</details>

<details>
<summary>Python</summary>

```python
host.set_delivery_failed_callback(lambda seq: print("lost", seq))
host.send_reliable_packet(data, 0x11, client_id)

# receiving client
def on_packet(ptype, sender, payload, seq):
    if client.acknowledge_packet(sender, seq):
        apply(payload)
client.set_unhandled_packet_callback(on_packet)
```

</details>

<details>
<summary>TypeScript</summary>

```typescript
host.setDeliveryFailedCallback((seq) => console.log("lost", seq));
host.sendReliablePacket(data, 0x11, clientId);

// receiving client
client.setUnhandledPacketCallback((type, from, payload, seq) => {
  if (client.acknowledgePacket(from, seq)) apply(payload);
});
```

</details>

<details>
<summary>Godot</summary>

```gdscript
host.set_delivery_failed_callback(func(seq: int) -> void: print("lost ", seq))
host.send_reliable_packet(data, 0x11, client_id)

# receiving client
client.set_unhandled_packet_callback(func(type: int, from: int, payload: PackedByteArray, seq: int) -> void:
    if client.acknowledge_packet(from, seq):
        apply(payload))
```

</details>

<details>
<summary>Go</summary>

```go
host.SetDeliveryFailedCallback(func(seq uint16) { log.Println("lost", seq) })
host.SendReliablePacket(data, 0x11, clientID)

// receiving client
client.SetUnhandledPacketCallback(func(t, from uint8, payload []byte, seq uint16) {
    if first, _ := client.AcknowledgePacket(from, seq); first {
        apply(payload)
    }
})
```

</details>

### 6. Reconnect after a drop

The client rejoins with its stored token and keeps its client ID. `reconnect()` uses `clientMaxReconnectAttempts`, and `reconnect(n)` uses `n` attempts. A denial ends the attempts at once.

<details>
<summary>Java</summary>

```java
boolean ok = client.reconnect();
```

</details>

<details>
<summary>Python</summary>

```python
ok = client.reconnect()
```

</details>

<details>
<summary>TypeScript</summary>

```typescript
const ok = await client.reconnect();
```

</details>

<details>
<summary>Godot</summary>

```gdscript
var ok := client.reconnect()
```

</details>

<details>
<summary>Go</summary>

```go
ok := client.Reconnect(0) // 0 = ClientMaxReconnectAttempts
```

</details>

## Custom Relay Packet Handling

The relay needs no extra code by default. To add custom behaviour, hook in before the default handling: the hook sees every packet that passes rate limiting and returns `true` to consume it (skipping default handling) or `false` to let the relay handle it as usual. Use the relay's `send` method to reply.

<details>
<summary>Java</summary>

```java
NeonRelay relay = new NeonRelay("0.0.0.0", cfg) {
    @Override
    protected boolean onPacket(NeonPacket packet, SocketAddress source) throws IOException {
        return packet.header().packetType() == 0x42; // drop this type
    }
};
```

</details>

<details>
<summary>Python</summary>

```python
class MyRelay(NeonRelay):
    def on_packet(self, packet, source):
        return packet.header.packet_type == 0x42  # drop this type

relay = MyRelay("0.0.0.0", NeonConfig())
```

</details>

<details>
<summary>TypeScript</summary>

```typescript
class MyRelay extends NeonRelay {
  protected override onPacket(packet: NeonPacket, source: Address): boolean {
    return packet.header.packetType === 0x42; // drop this type
  }
}

const relay = new MyRelay('0.0.0.0');
```

</details>

<details>
<summary>Godot</summary>

```gdscript
# my_relay.gd
extends NeonRelay

func _on_packet(packet: Dictionary, source: String) -> bool:
    return packet["type"] == 0x42  # drop this type
```

</details>

<details>
<summary>Go</summary>

```go
relay, _ := qtineon.NewRelay("0.0.0.0", cfg)
relay.SetPacketHandler(func(packet qtineon.NeonPacket, source net.UDPAddr) bool {
	return packet.Header.PacketType == 0x42 // drop this type
})
```

</details>

## DTLS Encryption

DTLS is opt-in — the relay, host, and client handle the handshake automatically before any Neon packets are exchanged.

<details>
<summary>Java</summary>

```java
// Relay — load a PKCS12 keystore with the relay's certificate
KeyStore ks = KeyStore.getInstance("PKCS12");
try (var is = new FileInputStream("relay.p12")) {
    ks.load(is, "password".toCharArray());
}
SSLContext relayCtx = DtlsConfig.fromKeyStore(ks, "password".toCharArray());

NeonConfig relayCfg = NeonConfig.builder()
    .sslContext(relayCtx)
    .build();

// Host / Client — trust the relay certificate (or use a proper TrustManager)
SSLContext clientCtx = DtlsConfig.insecureTrustAll(); // dev only
NeonConfig clientCfg = NeonConfig.builder()
    .sslContext(clientCtx)
    .build();
```

</details>

<details>
<summary>Python</summary>

```python
from qti_neon import DtlsConfig, NeonConfig, NeonRelay, NeonClient

# Relay — load certificate and private key
relay_cfg = NeonConfig(dtls_config=DtlsConfig.from_key_store("relay.crt", "relay.key"))
relay = NeonRelay("0.0.0.0", relay_cfg)

# Host / Client — trust the relay certificate (or supply a proper trust store)
client_cfg = NeonConfig(dtls_config=DtlsConfig.insecure_trust_all())  # dev only
client = NeonClient("player1", client_cfg)
```

</details>

<details>
<summary>TypeScript</summary>

```typescript
import { DtlsConfig, NeonConfig, NeonRelay, NeonClient } from 'qti-neon';

// Relay — load certificate and private key
const relayCfg = new NeonConfig({ dtlsConfig: DtlsConfig.fromKeyStore('relay.crt', 'relay.key') });
const relay = new NeonRelay('0.0.0.0', relayCfg);

// Host / Client — trust the relay certificate (or supply a proper trust store)
const clientCfg = new NeonConfig({ dtlsConfig: DtlsConfig.insecureTrustAll() }); // dev only
const client = new NeonClient('player1', clientCfg);
```

</details>

<details>
<summary>Godot</summary>

```gdscript
# Relay — load certificate and private key (PEM files)
var relay_cfg := NeonConfig.new({dtls_config = DtlsConfig.from_key_store("relay.crt", "relay.key")})
var relay := NeonRelay.new("0.0.0.0", relay_cfg)

# Host / Client — trust the relay certificate (or use insecure for dev)
var client_cfg := NeonConfig.new({dtls_config = DtlsConfig.insecure_trust_all()})  # dev only
var client := NeonClient.new("player1", client_cfg)
```

</details>

<details>
<summary>Go</summary>

```go
// Relay — load a PEM certificate and private key
relayCfg := qtineon.DefaultConfig()
relayCfg.DTLS, _ = qtineon.FromKeyStore("relay.pem", "relay-key.pem")
relay, _ := qtineon.NewRelay("0.0.0.0", relayCfg)

// Host / Client — trust the relay certificate (or supply a proper trust store)
clientCfg := qtineon.DefaultConfig()
clientCfg.DTLS = qtineon.InsecureTrustAll() // dev only
client, _ := qtineon.NewClient("player1", clientCfg)
```

</details>

`insecure_trust_all()` / `insecureTrustAll()` / `InsecureTrustAll()` is for development and testing only — it accepts any certificate.
For production, supply a trust manager that pins the relay's certificate.

When DTLS is not configured (the default), packets are sent in plaintext.

## Installation

<details>
<summary>Java (Maven)</summary>

```xml
<dependency>
    <groupId>com.quietterminal</groupId>
    <artifactId>qti-neon</artifactId>
    <version>2.0.0</version>
</dependency>
```

</details>

<details>
<summary>Python (pip)</summary>

```bash
pip install qti-neon
```

DTLS uses the system OpenSSL 3 (`libssl.so.3`, `libssl.3.dylib` or `libssl-3-x64.dll`); no
extra package is needed.

</details>

<details>
<summary>TypeScript (npm)</summary>

```bash
npm install qti-neon
```

With DTLS support:

```bash
npm install koffi
```

`koffi` loads the system OpenSSL 3, the same libraries the Python implementation uses.

</details>

<details>
<summary>Godot (Asset Library / manual)</summary>

Copy (or symlink) `godot/addons/qti_neon/` into your project's `addons/` directory, then enable the plugin in **Project → Project Settings → Plugins**.

No package manager step is required — the implementation is pure GDScript with no external dependencies.

</details>

<details>
<summary>Go (go get)</summary>

```bash
go get github.com/Quiet-Terminal-Interactive/QTINeon/go/v2
```

DTLS support (`github.com/pion/dtls/v2`) is a direct dependency and requires no extra installation step.

</details>

## Building

<details>
<summary>Java</summary>

```bash
mvn verify
```

Tests that open UDP sockets (most of them) must run outside a sandbox:

```bash
mvn test
```

Generate docs:

```bash
mvn javadoc:javadoc
# output: target/reports/apidocs/index.html
```

</details>

<details>
<summary>Python</summary>

```bash
cd python
pip install -e ".[dev]"
pytest
```

Generate docs:

```bash
pdoc src/qti_neon --output-dir ../docs/python
# output: ../docs/python/qti_neon.html
```

</details>

<details>
<summary>TypeScript</summary>

```bash
cd js-ts
npm install
npm test
```

Generate docs:

```bash
npm run docs
# output: ../docs/ts/index.html
```

</details>

<details>
<summary>Godot</summary>

No build step: the implementation is pure GDScript (Godot 4.3 or newer). Run the tests headless:

```bash
godot --headless --path godot -s res://tests/run_tests.gd
```

</details>

<details>
<summary>Go</summary>

```bash
cd go
go build ./...
go vet ./...
```

Tests open real UDP sockets on loopback:

```bash
go test ./...
```

Generate docs:

```bash
gomarkdoc ./... --output ../docs/go/README.md
# output: ../docs/go/README.md
```

</details>

## Conformance

Every implementation is tested against the same packet vectors (`conformance/vectors.json`).
`conformance/behaviour.py` drives all five through the same relay, host and client scenarios over
raw UDP, then runs every relay against every host with a client from each implementation:

```bash
mvn -q -f java/pom.xml compile && npm --prefix js-ts run build
GODOT=/path/to/godot python3 conformance/behaviour.py
```

## Client IDs

| ID      | Role                   |
| ------- | ---------------------- |
| `0`     | Broadcast / unassigned |
| `1`     | Host                   |
| `2–254` | Connected clients      |
| `255`   | Reserved               |

## License

MIT — see [LICENSE](LICENSE).
