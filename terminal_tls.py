"""Generate HTTPS credentials for a new local monitor installation."""
import argparse
import csv
from datetime import datetime, timedelta, timezone
import ipaddress
import json
import os
from pathlib import Path
import subprocess
import sys

from monitor import CONFIG, local_networks
from ssh_terminal import DEFAULT_CERTIFICATE, DEFAULT_PRIVATE_KEY


def uses_default_terminal(config):
    if not config.exists():
        return True
    settings = json.loads(config.read_text(encoding="utf-8-sig"))
    return isinstance(settings, dict) and settings.get("ssh_terminal") is None


def prepare_certificate(config, address):
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa
    from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

    certificate = config.parent / DEFAULT_CERTIFICATE
    private_key = config.parent / DEFAULT_PRIVATE_KEY
    if certificate.exists() and private_key.exists():
        return
    if certificate.exists() or private_key.exists():
        raise ValueError("Uzupełnij istniejącą parę plików panel.pem i panel-key.pem w katalogu tls.")

    addresses = {ipaddress.IPv4Address("127.0.0.1")}
    addresses.update({address} if address else local_networks())
    now = datetime.now(timezone.utc)
    ca_name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Stan PC Local CA")])
    names = [x509.IPAddress(ip) for ip in sorted(addresses)]
    ca_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    panel_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    signing_usage = x509.KeyUsage(
        digital_signature=False, content_commitment=False, key_encipherment=False,
        data_encipherment=False, key_agreement=False, key_cert_sign=True,
        crl_sign=True, encipher_only=False, decipher_only=False,
    )
    ca = (
        x509.CertificateBuilder().subject_name(ca_name).issuer_name(ca_name)
        .public_key(ca_key.public_key()).serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=825))
        .add_extension(x509.BasicConstraints(ca=True, path_length=0), critical=True)
        .add_extension(signing_usage, critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )
    panel = (
        x509.CertificateBuilder()
        .subject_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Stan PC")]))
        .issuer_name(ca.subject).public_key(panel_key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5)).not_valid_after(now + timedelta(days=730))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.SubjectAlternativeName(names), critical=False)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(ca_key.public_key()), critical=False)
        .sign(ca_key, hashes.SHA256())
    )

    directory = certificate.parent
    directory.mkdir(mode=0o700, exist_ok=True)
    files = {
        directory / "root-ca.pem": ca.public_bytes(serialization.Encoding.PEM),
        directory / "root-ca.cer": ca.public_bytes(serialization.Encoding.DER),
        private_key: panel_key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        ),
        certificate: panel.public_bytes(serialization.Encoding.PEM),
    }
    installed = []
    try:
        for target, data in files.items():
            secret = target == private_key
            # Keep current custom credentials and publish the server certificate last.
            fd = os.open(target, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600 if secret else 0o644)
            installed.append(target)
            with os.fdopen(fd, "wb") as stream:
                if secret and os.name == "nt":
                    restrict_windows_key(target)
                stream.write(data)
    except (OSError, ValueError, subprocess.SubprocessError):
        for target in installed:
            target.unlink(missing_ok=True)
        raise
    print(f"Certyfikat zaufania dla przeglądarek: {directory / 'root-ca.cer'}")


def restrict_windows_key(path):
    identity = subprocess.check_output(["whoami.exe", "/user", "/fo", "csv", "/nh"],
                                       text=True, errors="replace")
    record = next(csv.reader(identity.splitlines()), [])
    if len(record) < 2 or not record[1].startswith("S-1-"):
        raise ValueError("Nie można ustalić identyfikatora właściciela klucza TLS.")
    sid = record[1]
    subprocess.run(["icacls.exe", str(path), "/inheritance:r", "/grant:r",
                    f"*{sid}:F", "*S-1-5-18:F"], check=True, stdout=subprocess.DEVNULL)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=CONFIG)
    parser.add_argument("--bind", type=ipaddress.IPv4Address)
    parser.add_argument("--check-default", action="store_true")
    args = parser.parse_args()
    try:
        use_defaults = uses_default_terminal(args.config)
        if args.check_default:
            return 0 if use_defaults else 2
        if use_defaults:
            prepare_certificate(args.config, args.bind)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"Konfiguracja HTTPS: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
