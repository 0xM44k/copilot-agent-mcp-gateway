"""FSM state modules — one class per state."""
from .s01_security_enforcer import SecurityEnforcerState
from .s02_identity_broker import IdentityBrokerState
from .s03_rate_limiter import RateLimiterState
from .s04_budget_enforcer import BudgetEnforcerState
from .s05_circuit_breaker import CircuitBreakerState
from .s06_anomaly_detector import AnomalyDetectorState
from .s07_service_discovery import ServiceDiscoveryState
from .s08_token_exchange import TokenExchangeState
from .s09_reverse_proxy import ReverseProxyState
from .s10_billing_meter import BillingMeterState
from .s11_audit_logger import AuditLoggerState
from .s12_compliance import ComplianceReporterState

from .base_state import BaseState

ALL_STATE_CLASSES = {
    "S1_VALIDATE": SecurityEnforcerState,
    "S2_IDENTIFY": IdentityBrokerState,
    "S3_RATE_CHECK": RateLimiterState,
    "S4_BUDGET_CHECK": BudgetEnforcerState,
    "S5_CIRCUIT_CHECK": CircuitBreakerState,
    "S6_ANOMALY_SCAN": AnomalyDetectorState,
    "S7_DISCOVER": ServiceDiscoveryState,
    "S8_EXCHANGE": TokenExchangeState,
    "S9_FORWARD": ReverseProxyState,
    "S10_METER": BillingMeterState,
    "S11_LOG": AuditLoggerState,
    "S12_COMPLY": ComplianceReporterState,
}
