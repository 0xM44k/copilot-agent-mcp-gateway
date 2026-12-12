"""FSM Context — carries state across all nodes in a single request lifecycle.

Formal variable organization:
  - Section per node (S1..S12)
  - Each variable prefixed with its section
  - Immutable input fields set at creation
  - Mutable state fields set by nodes
"""
import time
import uuid


class FSMContext:
    def __init__(self, request=None, tool_name=""):
        # --- Immutable: set at creation ---
        self.request_id = uuid.uuid4().hex[:8]
        self.created_at = time.time()
        self.request = request
        self.tool_name = tool_name

        # --- S1: Security Enforcer ---
        self.s1_raw_token = ""
        self.s1_jwt_header = {}
        self.s1_jwt_claims = {}
        self.s1_valid = False

        # --- S1: DPoP (RFC 9449) ---
        self.s1_dpop_scheme = False     # True when Authorization: DPoP <token>
        self.s1_dpop_proof = None       # raw DPoP proof JWT string
        self.s1_dpop_pub_key = None     # JWK dict extracted from proof header
        self.s1_dpop_verified = False   # True after proof verified + cnf.jkt matched

        # --- S2: Identity Broker (identify phase) ---
        self.s2_agent_id = ""
        self.s2_agent_sub = ""          # WIMSE URI
        self.s2_agent_wimse_uri = ""    # alias for s2_agent_sub
        self.s2_identity_type = ""      # agent/service/mcp_server
        self.s2_sub_type = ""           # orchestrator/tool_agent/etc
        self.s2_trust_level = ""        # first_party/verified_third_party/unverified
        self.s2_scopes = []             # scopes from JWT
        self.s2_delegation_depth = 0
        self.s2_act_chain = []          # delegation chain
        self.s2_framework = ""          # agent framework (langchain, crewai, etc)
        self.s2_version = ""            # agent version
        self.s2_publisher = ""          # agent publisher
        self.s2_trust_verified = False  # True if trust cross-checked against store

        # --- S3: Rate Limiter ---
        self.s3_rate_limit = 0
        self.s3_rate_remaining = 0
        self.s3_rate_blocked = False

        # --- S4: Budget Enforcer ---
        self.s4_budget_max = 0
        self.s4_budget_used = 0
        self.s4_budget_remaining = 0
        self.s4_model_downgraded = False
        self.s4_model_original = ""
        self.s4_model_used = ""

        # --- S5: Circuit Breaker ---
        self.s5_consecutive_calls = 0
        self.s5_circuit_state = "closed"  # closed/open/half-open
        self.s5_tripped = False

        # --- S6: Anomaly Detector ---
        self.s6_anomaly_score = 0.0
        self.s6_anomaly_flags = []
        self.s6_anomaly_blocked = False

        # --- S7: Service Discovery + Tool Router ---
        self.s7_server_id = ""
        self.s7_server_url = ""
        self.s7_tool_type = ""          # read/write/execute
        self.s7_routing_source = ""     # static/llm/failover
        self.s7_requested_scope = ""

        # --- S8: Identity Broker (exchange phase) ---
        self.s8_exchanged_token = ""
        self.s8_scope_attenuated = False
        self.s8_exchanged_depth = 0

        # --- S9: Reverse Proxy ---
        self.s9_mcp_response = {}
        self.s9_mcp_status = 0
        self.s9_elapsed_ms = 0

        # --- S10: Billing Meter ---
        self.s10_llm_tokens_input = 0
        self.s10_llm_tokens_output = 0
        self.s10_model_used = ""
        self.s10_cost_usd = 0.0

        # --- S11: Audit Logger ---
        self.s11_audit_id = ""
        self.s11_logged = False

        # --- S12: Compliance Reporter ---
        self.s12_report_category = ""
        self.s12_tagged = False

        # --- Result ---
        self.error = None
        self.error_code = 0
        self.completed = False

    def elapsed_ms(self):
        return int((time.time() - self.created_at) * 1000)

    def to_dict(self):
        """Serialize context to dict for audit/reporting."""
        return {k: v for k, v in self.__dict__.items()
                if not k.startswith("_") and k != "request"}
