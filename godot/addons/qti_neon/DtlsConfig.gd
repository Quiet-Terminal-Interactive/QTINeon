## TLS/DTLS configuration for encrypted relay connections.
##
## Use the static constructors rather than instantiating directly.
## Pass the result to [member NeonConfig.dtls_config].
## If no [DtlsConfig] is provided, connections use plain UDP without encryption.
class_name DtlsConfig
extends RefCounted

## Controls how TLS options are constructed when [method build_tls_options] is called.
enum Mode {
	## The relay is acting as a TLS server using a certificate and private key.
	SERVER,
	## The client verifies the server against a trusted CA certificate.
	CLIENT_TRUSTED,
	## The client accepts any server certificate without verification.
	CLIENT_INSECURE,
}

## The active mode for this configuration.
var mode: Mode
var _cert_path: String
var _key_path: String
var _ca_path: String

## Creates a server-side config from a PEM certificate and private key.
##
## Use this when configuring a [NeonRelay].
## [param cert_path] Path to the PEM certificate file ([code]res://[/code], [code]user://[/code] or absolute).
## [param key_path] Path to the PEM private key file.
static func from_key_store(cert_path: String, key_path: String) -> DtlsConfig:
	var cfg := DtlsConfig.new()
	cfg.mode = Mode.SERVER
	cfg._cert_path = cert_path
	cfg._key_path = key_path
	return cfg

## Creates a client-side config that verifies the server against a CA certificate.
##
## [param ca_path] Path to the PEM CA certificate file.
static func with_trust_store(ca_path: String) -> DtlsConfig:
	var cfg := DtlsConfig.new()
	cfg.mode = Mode.CLIENT_TRUSTED
	cfg._ca_path = ca_path
	return cfg

## Creates a client-side config that accepts any server certificate without verification.
##
## @experimental Use only for development and testing. Not safe for production.
static func insecure_trust_all() -> DtlsConfig:
	var cfg := DtlsConfig.new()
	cfg.mode = Mode.CLIENT_INSECURE
	return cfg

## Builds a Godot [TLSOptions] object from this configuration.
##
## [param relay_hostname] Required for client modes to perform hostname verification.
func build_tls_options(relay_hostname: String = "") -> TLSOptions:
	match mode:
		Mode.SERVER:
			var key := CryptoKey.new()
			var cert := X509Certificate.new()
			if key.load(_key_path) != OK or cert.load(_cert_path) != OK:
				push_error("DtlsConfig: cannot load certificate or key")
			return TLSOptions.server(key, cert)
		Mode.CLIENT_TRUSTED:
			var ca := X509Certificate.new()
			if ca.load(_ca_path) != OK:
				push_error("DtlsConfig: cannot load CA certificate '%s'" % _ca_path)
			return TLSOptions.client(ca, relay_hostname)
		Mode.CLIENT_INSECURE:
			return _insecure_options()
	return _insecure_options()


## Godot 4.3 skips certificate verification for [method TLSOptions.client_unsafe] only when it is
## given a trusted chain (without one it still verifies against the system CAs). Any certificate
## does; it is never used, since nothing is verified. Godot 4.4 and newer do the opposite: given a
## chain they verify against it, and without one they skip verification, so they get no chain.
const _PLACEHOLDER_CERTIFICATE := """-----BEGIN CERTIFICATE-----
MIIBhjCCASygAwIBAgIUM9639af8d7FR7G56NtjLDdi/wVswCgYIKoZIzj0EAwIw
KDEmMCQGA1UEAwwdUVRJIE5lb24gaW5zZWN1cmUgcGxhY2Vob2xkZXIwIBcNMjYx
MjMxMjMyMzAyWhgPMjEyNjEyMDcyMzIzMDJaMCgxJjAkBgNVBAMMHVFUSSBOZW9u
IGluc2VjdXJlIHBsYWNlaG9sZGVyMFkwEwYHKoZIzj0CAQYIKoZIzj0DAQcDQgAE
+v6gEP/dykKlSjfHiInzuawafoly6XZ63OOph23k6mwMo1yzrw6VSNgVOsdgRB7X
ME7szP3bz8O0Y6VFNkKSkqMyMDAwHQYDVR0OBBYEFOJrd8ccV+O6iC548ywmMC2m
CTImMA8GA1UdEwEB/wQFMAMBAf8wCgYIKoZIzj0EAwIDSAAwRQIhALyJDApStKYW
veoMkBPfPvMiNPdshFMZ0n6LZZTE6GzpAiASqeqo5aWAqZH0fg22qGuSat8sIEg9
JLjdof9Ux4yjNg==
-----END CERTIFICATE-----"""


static func _insecure_options() -> TLSOptions:
	if Engine.get_version_info()["hex"] >= 0x040400:
		return TLSOptions.client_unsafe()
	var placeholder := X509Certificate.new()
	placeholder.load_from_string(_PLACEHOLDER_CERTIFICATE)
	return TLSOptions.client_unsafe(placeholder)
