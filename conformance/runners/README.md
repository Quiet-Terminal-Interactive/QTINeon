# Behaviour runners

One small program per implementation, all speaking the same line protocol, so that `conformance/behaviour.py` can drive every implementation through the same scenarios and check that they behave identically on the wire.

```
<runner> relay [key=value ...]
<runner> host <session-id> <relay-host:port> [key=value ...]
<runner> client <name-hex> <session-id> <relay-host:port> [key=value ...]
```

`key=value` pairs set config options by their canonical camelCase name (`relayPort=0`, `enforceBufferSize=false`); each runner maps them to its language's spelling. `dtls=<spec>` turns on DTLS: `dtls=server:<cert.pem>:<key.pem>` for a relay (PEM certificate, PKCS#8 EC private key), `dtls=trust:<ca.pem>` for a host or client that verifies the relay against a CA, or `dtls=insecure` for one that trusts any certificate.

A host registers one game packet type: `0x10`, `POSITION`, `Player position`.

Strings (names, reasons, and the client name argument) are hex-encoded UTF-8, since some launchers trim or mangle arguments. Empty byte strings are written `-`.

## Events (stdout)

| Line                                             | Meaning                                              |
| ------------------------------------------------ | ---------------------------------------------------- |
| `READY <port>`                                   | relay or host started (its local UDP port)           |
| `READY <client-id>`                              | client joined                                        |
| `START_FAILED`                                   | start or join failed                                 |
| `CONNECT <id> <session-id> <name>`               | host: a client joined or rejoined                    |
| `DENY <name> <reason>`                           | host: a request by a known name was denied           |
| `DISCONNECT <id>`                                | host: a client left; client: a peer left             |
| `PING <id>`                                      | host: a client pinged                                |
| `CONFIG <version> <tick-rate> <max-packet-size>` | client: SESSION_CONFIG received                      |
| `REGISTRY <id>:<name>:<description>,...`         | client: PACKET_TYPE_REGISTRY received (`-` if empty) |
| `PONG <timestamp>`                               | client: PONG received                                |
| `PACKET <type> <sender> <sequence> <payload>`    | a game packet arrived                                |
| `FAILED <sequence>`                              | a reliable packet was never acknowledged             |

## Commands (stdin)

| Command                            | Reply                                                           |
| ---------------------------------- | --------------------------------------------------------------- |
| `send <type> <dest> <payload>`     | `SENT <sequence>` or `ERROR`                                    |
| `reliable <type> <dest> <payload>` | `SENT <sequence>` or `ERROR`                                    |
| `ack <sender> <sequence>`          | `ACKED 1` (first time) or `ACKED 0`                             |
| `clients`                          | host: `CLIENTS <id>:<name>,...` (`-` if none)                   |
| `reconnect <max-attempts>`         | client: `RECONNECTED <id>` or `RECONNECT_FAILED`                |
| `state`                            | `STATE <CREATED\|STARTING\|RUNNING\|STOPPING\|STOPPED\|FAILED>` |
| `stop`                             | `STOPPED` once stop returns (`ERROR` if it failed)              |
| `quit`                             | exits                                                           |

## Running the suite

```bash
mvn -q -f java/pom.xml compile          # the Java runner uses java/target/classes
npm --prefix js-ts run build            # the TypeScript runner uses js-ts/dist
GODOT=/path/to/godot python3 conformance/behaviour.py
python3 conformance/behaviour.py --langs java,go --only relay,dtls --interop quick
```

`--only` takes any of `relay`, `host`, `client`, `interop` and `dtls` (all by default). `--interop quick` uses only the first language as the relay. `GODOT` names the Godot binary (4.3 or newer) and `NEON_PYTHON` the interpreter for the Python runner (default: the one running the driver). The DTLS scenarios make their certificates with the `openssl` command line tool.
