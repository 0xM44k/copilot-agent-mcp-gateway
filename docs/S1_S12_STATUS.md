# MCP Gateway S1–S12 Status

Classification legend: **implemented_and_tested** | **implemented_untested** | **partial** | **deferred** | **absent**

Runtime path: `cc_mcp_gateway._build_fsm()` registers `modules.ALL_STATE_CLASSES`, with CloudConnector overrides for S1, S7, and S9. Configuration may still label some handlers as `stub_s*`, but the live request path uses the module classes below.

| State | Name | Primary Code | Status | Evidence / Notes |
|-------|------|--------------|--------|------------------|
| S1 | Agent identity validation | `cc_s01_security_enforcer.py` (+ `modules/s01_*`) | **implemented_and_tested** | Token absence, garbage, expired, wrong issuer/audience, bad signature, forged groups, bad SPIFFE, and valid RS256 covered by `test_cc_mcp_gateway.py` |
| S2 | OBO chain resolution | `modules/s02_identity_broker.py` | **partial** | Claims/`act` processed; STS mints an OBO-style token; not a full multi-hop RFC 8693 demonstration |
| S3 | Rate limiter | `modules/s03_rate_limiter.py` | **partial** | Implementation present; no dedicated throttle-forcing harness case |
| S4 | Token budget | `modules/s04_budget_enforcer.py` | **partial** | Implementation present; limited live evidence coverage |
| S5 | Circuit breaker | `modules/s05_circuit_breaker.py` | **partial** | Mostly in-memory; no forced backend-outage study packaged |
| S6 | Anomaly detection | `modules/s06_anomaly_detector.py` | **implemented_untested** | Not business-severity classification; kept separate from `risk_policy` |
| S7 | Service discovery | `cc_s07_service_discovery.py` | **implemented_and_tested** | Routes tools to mcp-api / mcp-db |
| S8 | Scope attenuation | `modules/s08_token_exchange.py` | **partial** | Often passthrough in this PoC; commercial attenuation is not demonstrated |
| S9 | Reverse proxy | `cc_s09_reverse_proxy.py` | **implemented_and_tested** | JSON-RPC forwarding to `:8100/rpc` with gateway audit snapshot |
| S10 | Billing meter | `modules/s10_billing_meter.py` | **partial** | Thin meter; not a publication claim |
| S11 | Audit logger | `modules/s11_audit_logger.py` + gateway `/audit` | **partial** | Ring/snapshot present; not a full compliance archive |
| S12 | Compliance report | `modules/s12_compliance.py` | **partial** | Thin reporting path; **not** HITL approval |

## Protocol Note

The MCP server dispatcher uses a JSON-RPC-style PoC forwarding path (`/rpc`). Do not claim full MCP JSON-RPC 2.0 / lifecycle conformance from a version label alone.

## Scope Required for This PoC

- S1 (identity), S7 (routing), and S9 (proxy), plus business severity via `assess_*` / `risk_policy` (not an S-number).
- HITL initiating-user binding lives in SaaSAppW and mcp-api recompute — not S12.
