# Requirement-to-Code Matrix

Maps architecture and operational requirements for UC3 (Supplier Change) and UC4 (Parts Reorder) to the implementing code paths, current behavior, and verification status.

| Requirement | Implementation | Current Behavior | Verification |
|-------------|----------------|------------------|--------------|
| SaaSAppW hosts the user Copilot | `app.py` + `SaaSAppW/routes.py` (`:5090`) | POS UI at `/app/pos`; UC3/UC4 APIs | Documented; live UI |
| Active LLM proposes/explains; not authority | `SaaSAppW/llm_client.py` + ReAct loop | Ollama `llama3.2`; advisory only | Covered by live LLM probes |
| Protected reads: part, QS, where-used | Gateway tools → mcp-api / mcp-db | Real DB reads on `cloud_connector_verify` | UC3 LOW/MED/HIGH paths |
| Gateway business-policy severity | `assess_*` → `mcp_services/risk_policy.py` | HIGH / MEDIUM / LOW from live evidence | Policy-authority checks |
| Severity ≠ S6 anomaly | `modules/s06_anomaly_detector.py` | S6 not used for UC business risk | Documented in `S1_S12_STATUS.md` |
| LOW auto within permissions | UC3/UC4 gather → write | Auto `change_supplier` / reorder when LOW | UC3-LOW / UC4-LOW |
| MEDIUM/HIGH initiating-user HITL | `_require_initiating_user`; HITL sessions | Cross-user `403`; owner approve/reject | Cross-user + HITL UI |
| Review must not mutate primary state | Gather creates HITL session only | Pending leaves primary unchanged | MED/HIGH pending cases |
| Approve rechecks proposal + severity | Execute re-assess then write | Tamper refused; mcp-api recompute | Arg-tamper + approve-bound |
| Reject / cancel / expire → no write | Execute reject/cancel; HITL TTL | Reject/cancel leave DB unchanged | Reject/cancel cases |
| LLM call is real (not fixed text) | `llm_client.react_thought` → Ollama | Live inference when Ollama is warm | LLM digest / timing |
| Keycloak / AD / local remain distinct | Routes + `init.json` | OIDC primary; AD/SAML/local available | Login + IdP badges |
| Workload JWT ≠ user identity | STS mint; `sub`=agent SPIFFE; `act`=user | S1 verifies RS256 / iss / aud / groups | Gateway identity probes |
| S1–S12 status is accurate | `mcp_gateway/modules` + CC overrides | S1/S7/S9 strongly used; others thin/passthrough | `docs/S1_S12_STATUS.md` |
| Isolated verification database | Default `cloud_connector_verify` on `:3309` | Separate from lab `cloud_connector_db` | Env / health checks |
| Audit `product_count` from DB | mcp-api INSERT recompute | LOW=1 / HIGH=3 asserted in fixtures | Audit recompute cases |

## Operational Notes

- PoC STS (`zeroid_sts/sts_server.py`) is not started by `start-all.sh`; start it separately when exercising full SPIFFE/WIMSE OBO flows.
- See `docs/S1_S12_STATUS.md` for the authoritative per-state gateway classification.
