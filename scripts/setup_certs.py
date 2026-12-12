#!/usr/bin/env python3
"""Generate all local TLS, Keycloak, CA, STS, and SPIFFE/WIMSE agent certificates.

Automatically detects the host OS, current user, hostname, LAN IP, and repository
root so any developer can bootstrap a fresh clone without committing private keys.

Usage:
    python3 scripts/setup_certs.py           # Generate any missing certificates
    python3 scripts/setup_certs.py --force   # Regenerate all certificates
    python3 scripts/setup_certs.py --check   # Verify existing certificates only
"""

import argparse
import getpass
import os
import platform
import shutil
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DAYS_CA = 1825
DAYS_LEAF = 825


def detect_lan_ip() -> str:
    """Return the host's primary non-loopback IPv4 address, or 127.0.0.1."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"


def set_perms(path: Path, mode: int) -> None:
    if platform.system() != "Windows":
        os.chmod(path, mode)


def run_openssl(args: list[str]) -> None:
    res = subprocess.run(
        ["openssl", *args],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        raise RuntimeError(f"openssl {' '.join(args[:3])} failed:\n{res.stderr.strip()}")


def write_san_ext(path: Path, dns_names: list[str], ip_addrs: list[str], is_client: bool = False) -> None:
    entries = [f"DNS.{i+1} = {d}" for i, d in enumerate(dict.fromkeys(dns_names))]
    entries += [f"IP.{i+1} = {ip}" for i, ip in enumerate(dict.fromkeys(ip_addrs))]
    eku = "serverAuth, clientAuth" if is_client else "serverAuth"
    content = (
        "basicConstraints = CA:FALSE\n"
        "keyUsage = digitalSignature, keyEncipherment\n"
        f"extendedKeyUsage = {eku}\n"
        "subjectAltName = @alt_names\n\n"
        "[alt_names]\n"
        + "\n".join(entries)
        + "\n"
    )
    path.write_text(content, encoding="utf-8")


def ensure_ca(ca_cert: Path, ca_key: Path, force: bool) -> None:
    if ca_cert.exists() and ca_key.exists() and not force:
        print(f"  [skip] CA already exists: {ca_cert.relative_to(REPO_ROOT)}")
        return
    ca_cert.parent.mkdir(parents=True, exist_ok=True)
    run_openssl(["genrsa", "-out", str(ca_key), "4096"])
    run_openssl([
        "req", "-x509", "-new", "-nodes",
        "-key", str(ca_key),
        "-sha256", "-days", str(DAYS_CA),
        "-subj", "/CN=Copilot-MCP-PoC-Root-CA/O=CopilotAgent/OU=Security",
        "-out", str(ca_cert),
    ])
    set_perms(ca_key, 0o600)
    set_perms(ca_cert, 0o644)
    print(f"  [ok]   Created CA: {ca_cert.relative_to(REPO_ROOT)}")


def ensure_signed_cert(
    cert_path: Path,
    key_path: Path,
    ca_cert: Path,
    ca_key: Path,
    cn: str,
    dns_names: list[str],
    ip_addrs: list[str],
    force: bool,
    is_client: bool = False,
) -> None:
    if cert_path.exists() and key_path.exists() and not force:
        print(f"  [skip] Already exists: {cert_path.relative_to(REPO_ROOT)}")
        return
    cert_path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        tmp_dir = Path(tmp)
        csr = tmp_dir / "req.csr"
        ext = tmp_dir / "ext.cnf"
        write_san_ext(ext, dns_names, ip_addrs, is_client=is_client)
        run_openssl(["genrsa", "-out", str(key_path), "2048"])
        run_openssl([
            "req", "-new",
            "-key", str(key_path),
            "-subj", f"/CN={cn}/O=CopilotAgent",
            "-out", str(csr),
        ])
        run_openssl([
            "x509", "-req",
            "-in", str(csr),
            "-CA", str(ca_cert),
            "-CAkey", str(ca_key),
            "-CAcreateserial",
            "-out", str(cert_path),
            "-days", str(DAYS_LEAF),
            "-sha256",
            "-extfile", str(ext),
        ])
    set_perms(key_path, 0o600)
    set_perms(cert_path, 0o644)
    print(f"  [ok]   Created: {cert_path.relative_to(REPO_ROOT)} & {key_path.relative_to(REPO_ROOT)}")


def check_all(targets: list[tuple[Path, Path]]) -> int:
    missing = 0
    for cert_path, key_path in targets:
        ok = cert_path.exists() and key_path.exists()
        status = "OK" if ok else "MISSING"
        print(f"  [{status:7s}] {cert_path.relative_to(REPO_ROOT)}")
        if not ok:
            missing += 1
    return 0 if missing == 0 else 1


def main() -> int:
    parser = argparse.ArgumentParser(description="Generate local TLS, Keycloak, STS, and agent certificates.")
    parser.add_argument("--force", action="store_true", help="Overwrite existing certificates and keys.")
    parser.add_argument("--check", action="store_true", help="Check whether all required certificates exist.")
    args = parser.parse_args()

    os_name = platform.system()
    user = getpass.getuser()
    hostname = socket.gethostname()
    lan_ip = detect_lan_ip()

    print(f"Environment: OS={os_name} | User={user} | Host={hostname} | IP={lan_ip}")
    print(f"Repo Root  : {REPO_ROOT}")

    ca_cert = REPO_ROOT / "SaaSAppW" / "certs" / "ca.crt"
    ca_key = REPO_ROOT / "SaaSAppW" / "certs" / "ca.key"

    targets = [
        (REPO_ROOT / "cc-docker-dashboard.crt", REPO_ROOT / "cc-docker-dashboard.key"),
        (REPO_ROOT / "keycloak" / "certs" / "server.crt.pem", REPO_ROOT / "keycloak" / "certs" / "server.key.pem"),
        (REPO_ROOT / "SaaSAppW" / "certs" / "zeroid_sts.cert.pem", REPO_ROOT / "SaaSAppW" / "certs" / "zeroid_sts.key.pem"),
        (REPO_ROOT / "SaaSAppW" / "certs" / "saasappw_agent.cert.pem", REPO_ROOT / "SaaSAppW" / "certs" / "saasappw_agent.key.pem"),
        (REPO_ROOT / "SaaSAppW" / "certs" / "supplier_change_agent.cert.pem", REPO_ROOT / "SaaSAppW" / "certs" / "supplier_change_agent.key.pem"),
        (REPO_ROOT / "SaaSAppW" / "certs" / "cc_autonomous_agent.cert.pem", REPO_ROOT / "SaaSAppW" / "certs" / "cc_autonomous_agent.key.pem"),
    ]

    if args.check:
        return check_all([(ca_cert, ca_key), *targets])

    if not shutil.which("openssl"):
        print("ERROR: 'openssl' was not found in PATH. Install OpenSSL and re-run.", file=sys.stderr)
        return 1

    base_dns = ["localhost", hostname]
    base_ips = ["127.0.0.1", lan_ip]

    ensure_ca(ca_cert, ca_key, args.force)

    specs = [
        (targets[0][0], targets[0][1], "localhost", base_dns, base_ips, False),
        (targets[1][0], targets[1][1], "localhost", [*base_dns, "keycloak", "KeyCloak_IDP"], base_ips, False),
        (targets[2][0], targets[2][1], "zeroid-sts.yellowholeorg.com", base_dns, base_ips, True),
        (targets[3][0], targets[3][1], "SaaSAppW_Agent", base_dns, base_ips, True),
        (targets[4][0], targets[4][1], "SupplierChange_Agent", base_dns, base_ips, True),
        (targets[5][0], targets[5][1], "CCAutonomous_Agent", base_dns, base_ips, True),
    ]

    for cert_path, key_path, cn, dns, ips, is_client in specs:
        ensure_signed_cert(cert_path, key_path, ca_cert, ca_key, cn, dns, ips, args.force, is_client=is_client)

    print("All certificates are ready (private keys are chmod 600 and excluded by .gitignore).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
