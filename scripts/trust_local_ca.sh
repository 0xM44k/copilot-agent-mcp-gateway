#!/usr/bin/env bash
# Install the PoC local CA into the system trust store so browsers accept
# https://localhost:5090 without a certificate warning.
# Linux (Debian/Ubuntu). Usage: sudo ./scripts/trust_local_ca.sh

set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CA="$ROOT/SaaSAppW/certs/ca.crt"

if [[ ! -f "$CA" ]]; then
  echo "Missing $CA — run: python3 scripts/setup_certs.py"
  exit 1
fi

if [[ "$(id -u)" -ne 0 ]]; then
  echo "Re-run with sudo so the CA can be installed system-wide."
  exit 1
fi

install -m 0644 "$CA" /usr/local/share/ca-certificates/copilot-agent-mcp-gateway-ca.crt
update-ca-certificates
echo "Installed local CA. Restart your browser, then open https://localhost:5090"
echo "macOS: sudo security add-trusted-cert -d -r trustRoot -k /Library/Keychains/System.keychain \"$CA\""
echo "Windows: import SaaSAppW/certs/ca.crt into Trusted Root Certification Authorities"
