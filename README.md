# Copilot Agent Architecture Using MCP Gateway

An identity-aware **Copilot Agent & MCP Gateway** reference implementation for enterprise supply-chain operations (**UC3 Supplier Change** and **UC4 Parts Reorder**), featuring deterministic gateway-side business-risk classification, Human-in-the-Loop (HITL) write protection, RFC 8693 On-Behalf-Of (OBO) delegation, and a unified Operations & Copilot web console.

---

## Table of Contents

1. [Architecture Overview](#1-architecture-overview)
2. [Service & Port Map](#2-service--port-map)
3. [Prerequisites](#3-prerequisites)
4. [Quick Start & Configuration](#4-quick-start--configuration)
5. [Keycloak Admin Portal & Realm State](#5-keycloak-admin-portal--realm-state)
6. [Running the Stack](#6-running-the-stack)
7. [Verification & Test Suite](#7-verification--test-suite)
8. [Repository Layout & Security Hygiene](#8-repository-layout--security-hygiene)
9. [Troubleshooting](#9-troubleshooting)

---

## 1. Architecture Overview

```text
                        ┌─────────────────────────────────────────┐
                        │         Browser / Operator Console      │
                        │   https://localhost:5090/  &  /app/pos  │
                        └───────────────┬─────────────────────────┘
                                        │
          ┌─────────────────────────────┼─────────────────────────────┐
          ▼                             ▼                             ▼
 ┌─────────────────┐         ┌─────────────────┐         ┌─────────────────┐
 │ Keycloak IDP    │         │ Local LLM       │         │ PoC STS         │
 │ :8543 / :8544   │         │ Ollama :11434   │         │ zeroid_sts:8693 │
 │ OIDC / SAML /AD │         │ llama3.2        │         │ SPIFFE + OBO    │
 │                 │         │ (advisory only) │         │ act delegation  │
 └─────────────────┘         └─────────────────┘         └────────┬────────┘
                                                                  │
                                                                  ▼
                                                     ┌────────────────────────┐
                                                     │ MCP Gateway :8090      │
                                                     │ S1–S12 + H1–H5 FSM     │
                                                     └───────────┬────────────┘
                                                                 │
                                                                 ▼
                                                     ┌────────────────────────┐
                                                     │ MCP Server :8100       │
                                                     │ JSON-RPC tool router   │
                                                     └───────────┬────────────┘
                                        ┌────────────────────────┼────────────────────────┐
                                        ▼                                                 ▼
                             ┌────────────────────┐                          ┌────────────────────┐
                             │ mcp-db :8202       │                          │ mcp-api :8201      │
                             │ risk_policy.py     │                          │ domain adapters    │
                             └─────────┬──────────┘                          └─────────┬──────────┘
                                       │                                               │
                                       └───────────────────┬───────────────────────────┘
                                                           ▼
                                              ┌────────────────────────┐
                                              │ MariaDB :3309          │
                                              │ cloud_connector_verify │
                                              └────────────────────────┘

Docker backends (optional path via CC Gateway LB :9090):
  BEnd_DB_Svcs · BEnd_API_Svcs · BEnd_CmdLine_Svcs · BEnd_Msg_Svcs · BEnd_File_Svcs · BEnd_AWS_Svcs
```

### Core Capabilities
- **Authoritative Risk Classification**: Severity (`LOW`, `MEDIUM`, `HIGH`) is evaluated deterministically on the MCP path (`mcp_services/risk_policy.py`) from live database records. The LLM provides planning and human-readable explanations only — it never grants permissions or overrides severity.
- **Multi-Factor Business Risk**: Combines documented dependency/supplier counts with configurable rules for unit-price delta, lead-time delta, and demand/stock coverage. Schema-absent fields (e.g., shipping charges, required delivery date) are explicitly surfaced as `UNAVAILABLE`.
- **HITL & Write Protection**: `LOW` changes may proceed within user permissions; `MEDIUM`/`HIGH` proposals pause for initiating-user approval with initiating-user binding, argument-tampering refusal, TTL expiry (`HTTP 410`), single-use consumption, and pre-write re-assessment (`HTTP 409` on material evidence drift).
- **Zero-Hardcoded-Path Portability**: Runtime paths resolve relative to the repository root (`os.path.dirname(os.path.abspath(__file__))`), and Keycloak realm configuration is exported/restored portably via `scripts/keycloak_realm_state.py`.

---

## 2. Service & Port Map

| Component | Type | Port(s) | Purpose |
| :--- | :--- | :--- | :--- |
| **Operations & Copilot UI** (`app.py`) | Host Python (Flask) | `5090` (HTTPS) | Operations Dashboard (`/`) & Copilot POS UI (`/app/pos`) |
| **MCP Gateway** (`mcp_gateway/cc_mcp_gateway.py`) | Host Python | `8090` | S1–S12 policy/OBO/discovery/proxy FSM + H1–H5 housekeeping |
| **MCP Server** (`mcp_server/mcp_server.py`) | Host Python | `8100` | JSON-RPC tool router |
| **MCP API / DB Services** | Host Python | `8201` / `8202` | Domain adapters & risk policy execution |
| **PoC STS** (`zeroid_sts/sts_server.py`) | Host Python | `8693` | SPIFFE/WIMSE agent JWT & OBO `act` token issuance |
| **Ollama LLM** | Host Daemon | `11434` | Local `llama3.2` advisory inference |
| **KeyCloak_IDP** | Docker | `8543` / `8544` | OIDC / SAML 2.0 Identity Provider & Admin Console |
| **CC_Gateway_LB** + Engines (x2) | Docker | `9090` | Load-balanced CloudConnector Gateway cluster |
| **BEnd_DB_Svcs** / **cc_mcp_store_db** | Docker (MariaDB) | `3309` / `3307` | Supply-chain DB & MCP store DB |
| **BEnd_API / CMD / MSG / FILE / AWS** | Docker | `9393`, `9083`, `9085`, `9088`, `9486` | Enterprise backend microservices |

---

## 3. Prerequisites

- **OS**: Linux (tested on Ubuntu)
- **Python**: 3.10+
- **Docker & Docker Compose** (current user in the `docker` group; see `setup-docker-group.sh`)
- **Ollama** (optional, for live LLM advisory calls):
  ```bash
  ollama pull llama3.2
  ```

---

## 4. Quick Start & Configuration

### 4.1 Clone, Set Script Permissions & Create Virtual Environment
```bash
git clone <your-repo-url>
cd copilot-agent-mcp-gateway

# Ensure shell and setup scripts are executable
chmod +x start-all.sh start-dashboard.sh setup-docker-group.sh cc-debug.sh scripts/*.py

python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### 4.2 Create Local Config Files & Certificates
Secrets, private keys, and machine-specific `.env` files are excluded from Git. Run the two bootstrap scripts to auto-detect your machine IP, populate `TRUSTED_HOSTS` in `compose/.env`, create `.env` and `init.json`, and generate all local TLS, Keycloak, STS, and agent certificates:
```bash
python3 scripts/setup_env.py
python3 scripts/setup_certs.py
```

Key settings to review in `init.json` and `.env`:

| Setting / Variable | Default / Example | Description |
| :--- | :--- | :--- |
| `DB_HOST` / `DB_PORT` | `127.0.0.1` / `3309` | MariaDB host & port |
| `DB_NAME` | `cloud_connector_verify` | Isolated verification database |
| `DB_USER` / `DB_PASS` | `clouduser` / `cloudpass` | Local dev DB credentials (change for non-lab use) |
| `CC_HITL_TTL_SECONDS` | `300` | HITL proposal expiry window (returns `HTTP 410` after expiry) |
| `OLLAMA_BASE_URL` | `http://127.0.0.1:11434` | Local Ollama endpoint |
| `LLM_MODEL` | `llama3.2` | Advisory LLM model |

### 4.3 Initialize Database Schema & Fixtures
With MariaDB running on port `3309`:
```bash
mysql --ssl=0 -h127.0.0.1 -P3309 -uclouduser -pcloudpass cloud_connector_verify \
  < schema/uc3_align_existing.sql

mysql --ssl=0 -h127.0.0.1 -P3309 -uclouduser -pcloudpass cloud_connector_verify \
  < publication_evidence_live/fixtures/verify_fixture.sql

mysql --ssl=0 -h127.0.0.1 -P3309 -uclouduser -pcloudpass cloud_connector_verify \
  < publication_evidence_live/fixtures/risk_factor_fixture.sql
```

### 4.4 Optional: AWS S3 Backend Integration
The `BEnd_AWS_Svcs` container is optional and not required for the core Copilot / MCP Gateway workflows. If you want to enable AWS S3 integration:
1. Create `aws_s3/credentials` (gitignored by default) using standard AWS credentials format (`[default]`, `aws_access_key_id`, `aws_secret_access_key`).
2. Update `DEFAULT_BUCKET` and `AWS_DEFAULT_REGION` in `compose/.env` to match your bucket and region.

---

## 5. Keycloak Admin Portal & Realm State

Keycloak runs in Docker (`KeyCloak_IDP`) and exposes the Admin Console at:
- **HTTPS**: `https://localhost:8543/admin`
- **HTTP**: `http://localhost:8544/admin`

Portable realm state (realm settings, clients, groups, identity providers, and LDAP federation) is stored in `keycloak/realm-state/realm-state.json` and managed via `scripts/keycloak_realm_state.py`:

```bash
# Restore saved realm state into a running Keycloak instance
python3 scripts/keycloak_realm_state.py import

# Import only if the target realm does not yet exist
python3 scripts/keycloak_realm_state.py import-if-missing

# Export live changes made in the Keycloak Admin Console back to realm-state.json
python3 scripts/keycloak_realm_state.py export
```

`start-all.sh` automatically imports `keycloak/realm-state/realm-state.json` after Keycloak starts.

---

## 6. Running the Stack

### Option A — Full Stack Launcher
```bash
./start-all.sh
```
Start the PoC STS separately when testing full SPIFFE/WIMSE OBO flows:
```bash
PORT=8693 .venv/bin/python zeroid_sts/sts_server.py
```

### Option B — Start Host Python Services Individually
With Docker containers and Ollama running:
```bash
source .venv/bin/activate

# 1. PoC STS (:8693)
PORT=8693 python zeroid_sts/sts_server.py &

# 2. MCP DB & API adapters (:8202, :8201)
DB_HOST=127.0.0.1 DB_PORT=3309 DB_USER=clouduser DB_PASS=cloudpass DB_NAME=cloud_connector_verify PORT=8202 \
  python mcp_services/mcp_db_service.py &
DB_HOST=127.0.0.1 DB_PORT=3309 DB_USER=clouduser DB_PASS=cloudpass DB_NAME=cloud_connector_verify PORT=8201 \
  python mcp_services/mcp_api_service.py &

# 3. MCP Server (:8100) & MCP Gateway (:8090)
PORT=8100 MCP_DB_URL=http://127.0.0.1:8202 MCP_API_URL=http://127.0.0.1:8201 \
  python mcp_server/mcp_server.py &
python mcp_gateway/cc_mcp_gateway.py &

# 4. Dashboard & Copilot UI (:5090)
python app.py
```

Open in your browser:
- **Operations Dashboard**: `https://localhost:5090/`
- **Copilot POS UI (UC3 & UC4)**: `https://localhost:5090/app/pos`

---

## 7. Verification & Test Suite

### Quick Health Check (All Host Services)
```bash
for u in \
  http://127.0.0.1:8090/health \
  http://127.0.0.1:8100/health \
  http://127.0.0.1:8201/health \
  http://127.0.0.1:8202/health \
  http://127.0.0.1:8693/health; do
  echo "=== $u ==="; curl -s "$u"; echo ""
done
```

### Unit Tests (`55` tests — S1–S12, H1–H5, Risk Policy, HITL)
```bash
source .venv/bin/activate
pytest -q mcp_services/test_risk_policy.py mcp_gateway/test_cc_mcp_gateway.py
```

### Live End-to-End Verification Harnesses
```bash
python -u publication_evidence_live/scripts/run_live_verification.py
python -u publication_evidence_live/scripts/run_risk_validation.py
```

---

## 8. Repository Layout & Security Hygiene

```text
.
├── app.py                        # Flask Operations Dashboard & security headers (:5090)
├── config.py                     # Auto-detected path & service configuration
├── static/
│   ├── style.css                 # Unified dark-glass theme, layout & responsive CSS
│   └── dashboard-ui.js           # Interactive motion, telemetry mesh & route transitions
├── templates/dashboard.html      # Operations Dashboard template
├── SaaSAppW/                     # Copilot POS application (/app/pos) & LLM ReAct loop
├── mcp_gateway/                  # MCP Gateway (:8090) — S1–S12 & H1–H5 FSM + tests
├── mcp_server/                   # MCP Server (:8100) — JSON-RPC tool router
├── mcp_services/                 # MCP API (:8201), MCP DB (:8202), risk_policy.py + tests
├── zeroid_sts/                   # PoC STS (:8693) — SPIFFE/WIMSE OBO JWT issuer
├── keycloak/realm-state/         # Portable Keycloak realm-state.json snapshot
├── scripts/                      # setup_env.py, setup_certs.py, keycloak_realm_state.py
├── integration_tests/            # Integration test suites & AD scripts
├── compose/ & dockerfiles/       # Docker Compose definitions & backend container builds
├── schema/ & saml/               # MariaDB schema SQL & SAML SP/attribute config
└── publication_evidence_live/    # Live E2E & business-risk verification scripts & fixtures
```

### Ignored by `.gitignore` (Never Committed)
- Local secrets & configs: `.env`, `compose/.env`, `init.json`, `.ad_config.json`
- Private keys & runtime certs/metadata: `*.key`, `*.key.pem`, `*private*`, `cc-docker-dashboard.crt`, `saml/idp_metadata.xml`, `saml/*.pem`
- Runtime & generated artifacts: `runtime/`, `*.log`, `*.pid`, `evidence/`, `.venv/`, `__pycache__/`, `.pytest_cache/`

---

## 9. Troubleshooting

- **SAML `idp_metadata.xml not found` in ConfigIDP**: Fetch the live descriptor from Keycloak into `saml/idp_metadata.xml`:
  ```bash
  curl -sk http://127.0.0.1:8544/realms/master/protocol/saml/descriptor -o saml/idp_metadata.xml
  ```
- **Backend services showing `Down` in Routing Table**: Check `docker ps -a` and start stopped backend containers:
  ```bash
  docker start BEnd_API_Svcs BEnd_CmdLine_Svcs BEnd_Msg_Svcs BEnd_File_Svcs BEnd_AWS_Svcs
  ```
- **Docker permission denied**: Run `./setup-docker-group.sh` and re-login so your user is in the `docker` group.
- **Ollama not responding**: Verify `ollama serve` is running and `ollama list` includes `llama3.2:latest`.
- **Browser warns about HTTPS / certificate**: The dashboard uses a locally generated certificate signed by the PoC CA (`SaaSAppW/certs/ca.crt`). To suppress the warning permanently on this machine, install that CA into the system trust store, then restart the browser:
  ```bash
  sudo ./scripts/trust_local_ca.sh
  ```
  Alternatively, choose **Advanced → Proceed to localhost** for a one-time bypass. Automated clients that cannot accept an untrusted certificate should either trust `SaaSAppW/certs/ca.crt` or invoke HTTPS with certificate verification disabled (for example `curl -sk https://localhost:5090/`).
