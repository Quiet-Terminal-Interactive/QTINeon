"""DTLS configuration for Neon components.

DTLS uses the system OpenSSL 3 (``libssl`` and ``libcrypto``), loaded with ctypes the first time
a DTLS socket is opened. No Python package is needed.

Typical setup:

- **Relay**: `DtlsConfig.from_key_store` — has the certificate and private key.
- **Host / Client** (production): `DtlsConfig.with_trust_store` — trusts the
  relay certificate.
- **Host / Client** (development): `DtlsConfig.insecure_trust_all` — accepts
  any certificate. **Never use in production.**

Pass the resulting `DtlsConfig` to `NeonConfig` via the ``dtls_config``
parameter. The relay and client/host configs must be separate `NeonConfig`
instances — the relay uses server mode and peers use client mode.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class DtlsConfig:
    """DTLS configuration object.

    Do not construct directly — use the factory methods.
    """

    certfile: str | None
    """Path to the PEM certificate file (relay/server mode)."""
    keyfile: str | None
    """Path to the PEM private key file (relay/server mode)."""
    cafile: str | None
    """Path to the CA certificate file used to verify the relay (client mode)."""
    server_side: bool
    """``True`` for relay (server) mode, ``False`` for host/client mode."""
    insecure: bool
    """Skip certificate verification. **Development only.**"""

    # ------------------------------------------------------------------ #
    # Factory methods                                                      #
    # ------------------------------------------------------------------ #

    @classmethod
    def from_key_store(cls, certfile: str, keyfile: str) -> "DtlsConfig":
        """Create a relay (server-side) DTLS config.

        Args:
            certfile: Path to the PEM-encoded server certificate.
            keyfile: Path to the PEM-encoded private key.
        """
        return cls(certfile=certfile, keyfile=keyfile, cafile=None,
                   server_side=True, insecure=False)

    @classmethod
    def with_trust_store(cls, cafile: str) -> "DtlsConfig":
        """Create a host/client DTLS config that trusts a specific CA certificate.

        Use in production to pin the relay's certificate.

        Args:
            cafile: Path to the PEM-encoded CA certificate to trust.
        """
        return cls(certfile=None, keyfile=None, cafile=cafile,
                   server_side=False, insecure=False)

    @classmethod
    def insecure_trust_all(cls) -> "DtlsConfig":
        """Create a host/client DTLS config that accepts **any** certificate.

        **Never use this in production.** For local development and integration
        tests only.
        """
        return cls(certfile=None, keyfile=None, cafile=None,
                   server_side=False, insecure=True)
