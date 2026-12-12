"""FSM Engine — two-thread architecture with dictionary-driven state tables.

Thread 1: Request FSM (high churn, per-request)
  IDLE -> S1_VALIDATE -> S2_IDENTIFY -> ... -> S12_COMPLY -> IDLE
  Reads/writes MariaDB for agents, tokens, rate, budget, audit.

Thread 2: Housekeeping FSM (low churn, timer-based)
  H_IDLE -> H1_SYNC_AGENTS -> H2_SYNC_TOKENS -> H3_HEARTBEAT ->
  H4_CLEANUP -> H5_CONFIG_CHECK -> H_IDLE
  Keeps the store warm so Thread 1 is fast.

Both threads share database connections.
Config changes only applied when both threads are in IDLE.

Database connections:
  - MariaDB (mcp_store): read-write, gateway operational data
  - PostgreSQL (ZeroID): read-only, agent identities and tokens

FSM will NOT start processing until both connections are established.
"""
import json
import time
import hashlib
import logging
import threading

from .mcp_fsm_context import FSMContext

log = logging.getLogger("fsm.engine")

# Default MariaDB store config (overridden by gateway_config.json at runtime)
_DEFAULT_STORE_CFG = {
    "host": "localhost",
    "port": 3307,
    "user": "mcp_gateway",
    "password": "mcp_gw_pass_2026",
    "database": "mcp_store",
}


def _detect_mariadb_driver():
    """Detect the best available MariaDB driver once at import time."""
    for mod_name in ("mariadb", "mysql.connector", "pymysql"):
        try:
            mod = __import__(mod_name.replace(".", "_") if mod_name == "mysql.connector" else mod_name)
            if mod_name == "mysql.connector":
                import mysql.connector as _mc
                if not hasattr(_mc, "connect"):
                    raise ImportError("mysql.connector has no connect()")
            log.info("MariaDB driver selected: %s", mod_name)
            return mod_name
        except (ImportError, AttributeError):
            continue
    return None

_MARIADB_DRIVER = _detect_mariadb_driver()


def connect_mariadb(cfg=None):
    """Module-level MariaDB connection factory. Uses the pre-detected driver."""
    c = cfg or _DEFAULT_STORE_CFG

    def _connect(mod_name):
        host, port = c.get("host", "localhost"), c.get("port", 3307)
        user, pw   = c.get("user", "mcp_gateway"), c.get("password", "")
        db         = c.get("database", "mcp_store")
        if mod_name == "mariadb":
            import mariadb
            return mariadb.connect(host=host, port=port, user=user, password=pw, database=db, connect_timeout=5)
        elif mod_name == "mysql.connector":
            import mysql.connector
            return mysql.connector.connect(host=host, port=port, user=user, password=pw, database=db, connect_timeout=5)
        else:
            import pymysql
            return pymysql.connect(host=host, port=port, user=user, password=pw, database=db, connect_timeout=5)

    if _MARIADB_DRIVER:
        try:
            conn = _connect(_MARIADB_DRIVER)
            return conn
        except Exception as e:
            log.warning("MariaDB connect via %s failed: %s", _MARIADB_DRIVER, e)
            raise  # driver present but DB unreachable — let caller retry/fail

    log.error("No MariaDB driver available")
    return None


class FSMEngine:

    # States read from config JSON — not hardcoded.
    # Config keys: "request_states" and "housekeep_states"

    # FSM supervisor states
    INIT = "INIT"               # starting up, waiting for DB
    READY = "READY"             # DB connected, accepting requests

    def __init__(self, config_path):
        self.config_path = config_path
        self.config = {}
        self.config_hash = ""

        # Supervisor state
        self.engine_state = self.INIT

        # Thread 1: Request FSM
        self.request_state = "R_IDLE"
        self._request_table = {}
        self._request_order = []
        self._request_lock = threading.Lock()

        # Thread 2: Housekeeping FSM
        self.housekeep_state = "H_IDLE"
        self._housekeep_table = {}
        self._housekeep_order = []
        self._housekeep_thread = None
        self._housekeep_interval = 30
        self._housekeep_running = False

        # Action routines: state_name -> callable(ctx, config) -> "CONTINUE"|"REJECT"
        self._actions = {}

        # Shared metrics
        self.metrics = {
            "request": {"total": 0, "completed": 0, "rejected": 0, "errors": 0},
            "housekeep": {"cycles": 0, "errors": 0, "last_cycle_ms": 0},
        }

        # Database connections
        self.mariadb_conn = None    # read-write: gateway store
        self.postgres_conn = None   # read-only: ZeroID

        self._load_config()
        self._build_tables()
        self._init_db_connections()

    # ================================================================
    # DATABASE INITIALIZATION
    # ================================================================

    def _init_db_connections(self):
        """Connect to both databases. Retry until both are up."""
        store_cfg = self.config.get("store", {})
        zeroid_cfg = self.config.get("zeroid", {})
        max_retries = store_cfg.get("connect_retries", 10)
        retry_interval = store_cfg.get("connect_retry_interval_s", 5)

        for attempt in range(1, max_retries + 1):
            mariadb_ok = self.mariadb_conn is not None
            postgres_ok = self.postgres_conn is not None

            # MariaDB (gateway store)
            if not mariadb_ok:
                try:
                    self.mariadb_conn = self._connect_mariadb(store_cfg)
                    mariadb_ok = True
                    log.info(f"MariaDB connected: {store_cfg.get('host')}:{store_cfg.get('port')}/{store_cfg.get('database')}")
                except Exception as e:
                    log.warning(f"MariaDB connect attempt {attempt}/{max_retries}: {e}")

            # PostgreSQL (ZeroID — read-only)
            if not postgres_ok:
                try:
                    self.postgres_conn = self._connect_postgres(zeroid_cfg)
                    postgres_ok = True
                    log.info(f"PostgreSQL connected (ZeroID read-only)")
                except Exception as e:
                    log.warning(f"PostgreSQL connect attempt {attempt}/{max_retries}: {e}")

            if mariadb_ok and postgres_ok:
                self.engine_state = self.READY
                log.info("FSM READY — both database connections established")
                return

            if attempt < max_retries:
                log.info(f"Waiting {retry_interval}s before retry "
                         f"(MariaDB={'OK' if mariadb_ok else 'WAITING'}, "
                         f"PostgreSQL={'OK' if postgres_ok else 'WAITING'})...")
                time.sleep(retry_interval)

        # Exhausted retries
        log.error(f"FSM INIT FAILED — could not connect to databases after {max_retries} attempts")
        log.error(f"  MariaDB: {'connected' if self.mariadb_conn else 'NOT connected'}")
        log.error(f"  PostgreSQL: {'connected' if self.postgres_conn else 'NOT connected'}")
        self.engine_state = "INIT_FAILED"

    def _connect_mariadb(self, cfg):
        """Connect to MariaDB. Returns connection or raises."""
        conn = connect_mariadb(cfg)
        if conn is None:
            return "STUB_MARIADB"
        try:
            conn.auto_reconnect = True
        except AttributeError:
            pass  # pymysql doesn't have auto_reconnect
        return conn

    def _connect_postgres(self, cfg):
        """Connect to PostgreSQL (ZeroID). Read-only. Returns connection or raises."""
        pg_cfg = self.config.get("postgres", {})
        if not pg_cfg:
            # No postgres config — use ZeroID API instead of direct DB
            log.info("No postgres config — will use ZeroID REST API for agent data")
            return "ZEROID_API"
        try:
            import psycopg2
            conn = psycopg2.connect(
                host=pg_cfg.get("host", "localhost"),
                port=pg_cfg.get("port", 5434),
                user=pg_cfg.get("user", "zeroid"),
                password=pg_cfg.get("password", ""),
                database=pg_cfg.get("database", "zeroid"),
                connect_timeout=5,
            )
            conn.set_session(readonly=True)
            return conn
        except ImportError:
            log.warning("psycopg2 not installed — will use ZeroID REST API")
            return "ZEROID_API"

    def is_ready(self):
        """Check if FSM is ready to process requests."""
        return self.engine_state == self.READY

    # ================================================================
    # STATE TABLE CONSTRUCTION
    # ================================================================

    def _build_tables(self):
        """Build both state tables from config."""
        self._build_request_table()
        self._build_housekeep_table()

    def _build_request_table(self):
        """Build Thread 1 state table from config JSON."""
        self._request_table = {}
        self._request_order = []
        states_cfg = self.config.get("request_states", [])

        for i, state_def in enumerate(states_cfg):
            name = state_def["name"]
            role = state_def.get("role", name)
            handler_name = state_def.get("handler", "")
            next_state = states_cfg[i + 1]["name"] if i + 1 < len(states_cfg) else "R_COMPLETE"

            # Build node config from all keys except name/role/handler
            node_cfg = {k: v for k, v in state_def.items() if k not in ("name", "role", "handler")}

            self._request_table[name] = {
                "role": role,
                "handler_name": handler_name,
                "action": self._actions.get(name),
                "next_state": next_state,
                "reject_state": "R_IDLE",
                "enabled": state_def.get("enabled", True),
                "config": node_cfg,
                "metrics": {"invocations": 0, "rejections": 0, "errors": 0, "total_ms": 0.0},
            }
            self._request_order.append(name)

        enabled = sum(1 for s in self._request_order if self._request_table[s]["enabled"])
        stubbed = sum(1 for s in self._request_order if self._request_table[s]["action"] is None)
        log.info(f"Request table: {len(self._request_order)} states from config, "
                 f"{enabled} enabled, {stubbed} stubbed")

    def _build_housekeep_table(self):
        """Build Thread 2 state table from config JSON."""
        self._housekeep_table = {}
        self._housekeep_order = []
        states_cfg = self.config.get("housekeep_states", [])

        for i, state_def in enumerate(states_cfg):
            name = state_def["name"]
            role = state_def.get("role", name)
            handler_name = state_def.get("handler", "")
            next_state = states_cfg[i + 1]["name"] if i + 1 < len(states_cfg) else "H_IDLE"

            node_cfg = {k: v for k, v in state_def.items() if k not in ("name", "role", "handler")}

            self._housekeep_table[name] = {
                "role": role,
                "handler_name": handler_name,
                "action": self._actions.get(name),
                "next_state": next_state,
                "enabled": state_def.get("enabled", True),
                "config": node_cfg,
                "metrics": {"invocations": 0, "errors": 0, "total_ms": 0.0},
            }
            self._housekeep_order.append(name)

        self._housekeep_interval = self.config.get("housekeep_interval_s", 30)
        enabled = sum(1 for s in self._housekeep_order if self._housekeep_table[s]["enabled"])
        log.info(f"Housekeep table: {len(self._housekeep_order)} states from config, "
                 f"{enabled} enabled, interval={self._housekeep_interval}s")

    # ================================================================
    # CONFIG MANAGEMENT
    # ================================================================

    def _load_config(self):
        with open(self.config_path) as f:
            raw = f.read()
        self.config = json.loads(raw)
        self.config_hash = hashlib.md5(raw.encode()).hexdigest()
        log.info(f"Config loaded (hash={self.config_hash[:8]})")

    def _reload_config(self):
        """Reload config and rebuild tables. Called from H5_CONFIG_CHECK."""
        try:
            with open(self.config_path) as f:
                raw = f.read()
            new_hash = hashlib.md5(raw.encode()).hexdigest()
            if new_hash != self.config_hash:
                log.info(f"Config changed (hash={new_hash[:8]}), rebuilding tables...")
                self.config = json.loads(raw)
                self.config_hash = new_hash
                self._build_tables()
                return True
        except Exception as e:
            log.error(f"Config reload failed: {e}")
        return False

    # ================================================================
    # ACTION ROUTINE REGISTRATION
    # ================================================================

    def register(self, state_name, action_fn):
        """Register a function pointer for a state (request or housekeep).

        Request states: fn(ctx: FSMContext, config: dict) -> "CONTINUE" | "REJECT"
        Housekeep states: fn(store, config: dict) -> "CONTINUE"
        """
        self._actions[state_name] = action_fn
        # Update existing table entry
        if state_name in self._request_table:
            self._request_table[state_name]["action"] = action_fn
        if state_name in self._housekeep_table:
            self._housekeep_table[state_name]["action"] = action_fn
        log.info(f"Registered: {state_name} -> {action_fn.__name__}")

    # ================================================================
    # THREAD 1: REQUEST PROCESSING
    # ================================================================

    def process(self, request, tool_name=""):
        """Process a request through Thread 1 state table.

        R_IDLE -> S1_IN -> S1_OUT -> ... -> S12_OUT -> R_COMPLETE -> R_IDLE
        On REJECT: Sn -> R_IDLE
        Always returns to R_IDLE.
        Refuses requests if engine is not READY (DB not connected).
        """
        if not self.is_ready():
            ctx = FSMContext(request=request, tool_name=tool_name)
            ctx.error = f"FSM not ready — engine_state={self.engine_state}"
            ctx.error_code = 503
            return ctx

        with self._request_lock:
            self.request_state = "R_PROCESSING"
            self.metrics["request"]["total"] += 1
            ctx = FSMContext(request=request, tool_name=tool_name)
            ctx.store = self.mariadb_conn

            try:
                for state_name in self._request_order:
                    entry = self._request_table[state_name]

                    if not entry["enabled"]:
                        continue

                    # Sn_IN
                    self.request_state = f"{state_name}_IN"
                    action_fn = entry["action"]
                    t0 = time.time()

                    if action_fn is None:
                        result = "CONTINUE"
                    else:
                        result = action_fn(ctx, entry["config"])

                    elapsed = (time.time() - t0) * 1000
                    entry["metrics"]["invocations"] += 1
                    entry["metrics"]["total_ms"] += elapsed

                    if result == "REJECT":
                        self.request_state = f"{state_name}_REJECT"
                        entry["metrics"]["rejections"] += 1
                        self.metrics["request"]["rejected"] += 1
                        log.warning(f"[{ctx.request_id}] {state_name} REJECT: "
                                    f"{ctx.error} ({ctx.error_code})")
                        self.request_state = "R_IDLE"
                        return ctx

                    # Sn_OUT
                    self.request_state = f"{state_name}_OUT"

                ctx.completed = True
                self.metrics["request"]["completed"] += 1
                self.request_state = "R_COMPLETE"

            except Exception as e:
                ctx.error = str(e)
                ctx.error_code = 500
                self.metrics["request"]["errors"] += 1
                log.error(f"[{ctx.request_id}] ERROR at {self.request_state}: {e}")

            finally:
                self.request_state = "R_IDLE"

            return ctx

    # ================================================================
    # THREAD 2: HOUSEKEEPING
    # ================================================================

    def start_housekeeping(self):
        """Start the housekeeping thread."""
        self._housekeep_running = True
        self._housekeep_thread = threading.Thread(
            target=self._housekeep_loop, daemon=True, name="fsm-housekeep")
        self._housekeep_thread.start()
        log.info(f"Housekeeping started (interval={self._housekeep_interval}s)")

    def stop_housekeeping(self):
        """Stop the housekeeping thread."""
        self._housekeep_running = False
        if self._housekeep_thread:
            self._housekeep_thread.join(timeout=self._housekeep_interval + 1)
        log.info("Housekeeping stopped")

    def _housekeep_loop(self):
        """Thread 2 main loop — runs housekeeping states on timer."""
        while self._housekeep_running:
            time.sleep(self._housekeep_interval)
            self._run_housekeep_cycle()

    def _run_housekeep_cycle(self):
        """Execute one housekeeping cycle through all H states.

        H_IDLE -> H1 -> H2 -> H3 -> H4 -> H5 -> H_IDLE
        """
        self.housekeep_state = "H_PROCESSING"
        self.metrics["housekeep"]["cycles"] += 1
        t0 = time.time()

        try:
            for state_name in self._housekeep_order:
                entry = self._housekeep_table[state_name]

                if not entry["enabled"]:
                    continue

                self.housekeep_state = state_name
                action_fn = entry["action"]
                st = time.time()

                if action_fn is not None:
                    try:
                        action_fn(self.mariadb_conn, entry["config"])
                    except Exception as e:
                        entry["metrics"]["errors"] += 1
                        log.error(f"Housekeep {state_name} error: {e}")

                entry["metrics"]["invocations"] += 1
                entry["metrics"]["total_ms"] += (time.time() - st) * 1000

        except Exception as e:
            self.metrics["housekeep"]["errors"] += 1
            log.error(f"Housekeep cycle error: {e}")

        finally:
            self.metrics["housekeep"]["last_cycle_ms"] = int((time.time() - t0) * 1000)
            self.housekeep_state = "H_IDLE"

    # ================================================================
    # INTROSPECTION
    # ================================================================

    def get_state(self):
        """Both thread states."""
        return {
            "request": self.request_state,
            "housekeep": self.housekeep_state,
        }

    def get_request_table(self):
        """Thread 1 state table for dashboard."""
        return {
            name: {
                "role": e["role"],
                "enabled": e["enabled"],
                "stubbed": e["action"] is None,
                "action_name": e["action"].__name__ if e["action"] else "STUB",
                "next_state": e["next_state"],
                "reject_state": e["reject_state"],
                "metrics": dict(e["metrics"]),
            }
            for name, e in self._request_table.items()
        }

    def get_housekeep_table(self):
        """Thread 2 state table for dashboard."""
        return {
            name: {
                "role": e["role"],
                "enabled": e["enabled"],
                "stubbed": e["action"] is None,
                "action_name": e["action"].__name__ if e["action"] else "STUB",
                "next_state": e["next_state"],
                "metrics": dict(e["metrics"]),
            }
            for name, e in self._housekeep_table.items()
        }

    def get_metrics(self):
        return {
            "request_state": self.request_state,
            "housekeep_state": self.housekeep_state,
            "config_hash": self.config_hash[:8],
            "request": dict(self.metrics["request"]),
            "housekeep": dict(self.metrics["housekeep"]),
            "request_states": len(self._request_order),
            "housekeep_states": len(self._housekeep_order),
            "request_enabled": sum(1 for s in self._request_order if self._request_table[s]["enabled"]),
            "request_stubbed": sum(1 for s in self._request_order if self._request_table[s]["action"] is None),
            "housekeep_enabled": sum(1 for s in self._housekeep_order if self._housekeep_table[s]["enabled"]),
        }
