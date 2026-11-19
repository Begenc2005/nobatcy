"""HTTPS for the engine.

On first start the engine makes its own small certificate authority and a server
certificate signed by it. The consoles trust that authority: the installer adds it to the
trusted roots of the computer the engine runs on, and each station adds it once (see
installer/trust-server.ps1). Private keys stay on the engine's computer, encrypted.

The server certificate names every address the engine can be reached at. It is renewed
by itself when an address changes or the end of its validity comes near, without a
restart: the stations keep trusting it because the authority stays the same.
"""
from __future__ import annotations

import hashlib
import ipaddress
import logging
import os
import secrets
import socket
import subprocess

NO_WINDOW = 0x08000000 if os.name == "nt" else 0  # CREATE_NO_WINDOW
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

log = logging.getLogger(__name__)
CA_YEARS, LEAF_DAYS, RENEW_DAYS = 20, 800, 60


def local_names() -> tuple[list[str], list[str]]:
    """Host names and IP addresses this computer answers to."""
    host = socket.gethostname()
    names = {"localhost", host}
    try:
        fqdn = socket.getfqdn()
        if fqdn and "." in fqdn:
            names.add(fqdn)
    except OSError:
        pass
    ips = {"127.0.0.1", "::1"}
    try:
        for info in socket.getaddrinfo(host, None):
            ips.add(info[4][0].split("%")[0])
    except OSError:
        pass
    for probe in ("10.255.255.255", "192.168.255.255", "172.31.255.255"):  # which address would be used on a LAN
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
                s.connect((probe, 1))
                ips.add(s.getsockname()[0])
        except OSError:
            pass
    # Names the engine cannot see by itself (the host's address when it runs in a container, a DNS alias).
    for extra in os.environ.get("FR_TLS_NAMES", "").replace(";", ",").split(","):
        extra = extra.strip()
        if not extra:
            continue
        try:
            ipaddress.ip_address(extra)
            ips.add(extra)
        except ValueError:
            names.add(extra)
    good = []
    for ip in sorted(ips):
        try:
            if not ipaddress.ip_address(ip).is_unspecified:
                good.append(ip)
        except ValueError:
            pass
    return sorted(n for n in names if n and len(n) < 250), good


class Tls:
    def __init__(self, data_dir: Path, vault):
        self.dir, self.vault = data_dir / "tls", vault
        self.dir.mkdir(parents=True, exist_ok=True)
        self.ca_cert, self.ca_key = self.dir / "ca.cer", self.dir / "ca.key"
        self.cert, self.key, self.secret = self.dir / "server.pem", self.dir / "server.key", self.dir / "server.pass"

    # ------------------------------------------------------------- authority
    def _load_ca(self):
        cert = x509.load_der_x509_certificate(self.ca_cert.read_bytes())
        key = serialization.load_der_private_key(self.vault.open(self.ca_key.read_bytes()), None)
        return cert, key

    def _make_ca(self):
        key = ec.generate_private_key(ec.SECP256R1())
        name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"Face Recognition engine ({socket.gethostname()})"[:64]),
                          x509.NameAttribute(NameOID.ORGANIZATION_NAME, "Face Recognition")])
        now = datetime.now(timezone.utc)
        cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
                .serial_number(x509.random_serial_number()).not_valid_before(now - timedelta(days=1))
                .not_valid_after(now + timedelta(days=365 * CA_YEARS))
                .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
                .add_extension(x509.KeyUsage(digital_signature=True, key_cert_sign=True, crl_sign=True, content_commitment=False,
                                             key_encipherment=False, data_encipherment=False, key_agreement=False,
                                             encipher_only=False, decipher_only=False), critical=True)
                .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
                .sign(key, hashes.SHA256()))
        self.ca_cert.write_bytes(cert.public_bytes(serialization.Encoding.DER))
        self.ca_key.write_bytes(self.vault.seal(key.private_bytes(serialization.Encoding.DER, serialization.PrivateFormat.PKCS8,
                                                                  serialization.NoEncryption())))
        return cert, key

    # ------------------------------------------------------------ server cert
    def _leaf_ok(self, names: list[str], ips: list[str]) -> bool:
        try:
            cert = x509.load_pem_x509_certificate(self.cert.read_bytes())
            san = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
            have = set(san.get_values_for_type(x509.DNSName)) | {str(i) for i in san.get_values_for_type(x509.IPAddress)}
            left = cert.not_valid_after_utc - datetime.now(timezone.utc)
            issuer_ok = cert.issuer == x509.load_der_x509_certificate(self.ca_cert.read_bytes()).subject
            return issuer_ok and left > timedelta(days=RENEW_DAYS) and set(names) | set(ips) <= have \
                and self.key.exists() and self.secret.exists()
        except Exception:  # noqa: BLE001
            return False

    def _make_leaf(self, ca_cert, ca_key, names: list[str], ips: list[str]) -> None:
        key = ec.generate_private_key(ec.SECP256R1())
        now = datetime.now(timezone.utc)
        san = [x509.DNSName(n) for n in names] + [x509.IPAddress(ipaddress.ip_address(i)) for i in ips]
        cert = (x509.CertificateBuilder()
                .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, socket.gethostname()[:64] or "engine")]))
                .issuer_name(ca_cert.subject).public_key(key.public_key()).serial_number(x509.random_serial_number())
                .not_valid_before(now - timedelta(days=1)).not_valid_after(now + timedelta(days=LEAF_DAYS))
                .add_extension(x509.SubjectAlternativeName(san), critical=False)
                .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
                .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
                .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_cert.public_key()), critical=False)
                .sign(ca_key, hashes.SHA256()))
        password = secrets.token_urlsafe(32)
        self.secret.write_bytes(self.vault.seal(password.encode()))
        self.key.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                               serialization.BestAvailableEncryption(password.encode())))
        if os.name != "nt":
            for f in (self.key, self.secret, self.ca_key):
                os.chmod(f, 0o600)
        self.cert.write_bytes(cert.public_bytes(serialization.Encoding.PEM) + ca_cert.public_bytes(serialization.Encoding.PEM))

    def ensure(self) -> bool:
        """Make whatever is missing or out of date. True when the server certificate was (re)made."""
        try:
            ca_cert, ca_key = self._load_ca()
        except Exception:  # noqa: BLE001 - first start
            ca_cert, ca_key = self._make_ca()
        names, ips = local_names()
        if self._leaf_ok(names, ips):
            return False
        try:
            self._make_leaf(ca_cert, ca_key, names, ips)
        except OSError:
            # The folder is not writable for this user: go on with the certificate that is there.
            if self.cert.exists() and self.key.exists() and self.secret.exists():
                log.exception("could not renew the server certificate")
                return False
            raise
        log.info("server certificate made for %s", ", ".join(names + ips))
        return True

    def password(self) -> str:
        return self.vault.open(self.secret.read_bytes()).decode()

    def fingerprint(self) -> str:
        """SHA-256 of the authority certificate, as Windows shows it when the certificate is opened."""
        digest = hashlib.sha256(self.ca_cert.read_bytes()).hexdigest().upper()
        return ":".join(digest[i:i + 2] for i in range(0, len(digest), 2))

    def thumbprint(self) -> str:
        """SHA-1 thumbprint: the name of the certificate in the Windows certificate stores."""
        return hashlib.sha1(self.ca_cert.read_bytes()).hexdigest().upper()  # noqa: S324 - an identifier, not security

    # ------------------------------------------------------ Windows trust store
    def trust(self) -> bool:
        """Add the authority to this computer's trusted roots (needs administrator rights)."""
        r = subprocess.run(["certutil", "-addstore", "-f", "Root", str(self.ca_cert)], capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
        return r.returncode == 0

    def untrust(self) -> bool:
        r = subprocess.run(["certutil", "-delstore", "Root", self.thumbprint()], capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
        return r.returncode == 0
