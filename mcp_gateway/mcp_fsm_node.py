"""FSM Node — formal definition of a state machine node.

Each node has:
  - name: unique identifier (e.g. S1_VALIDATE)
  - role: human-readable role name (e.g. Security Enforcer)
  - action_routine: callable that processes the context
  - enabled: whether this node is active (from config)
  - on_enter: optional pre-action hook
  - on_exit: optional post-action hook
  - on_reject: optional rejection handler
"""


class FSMNode:
    def __init__(self, name, role, action_routine=None, enabled=True):
        self.name = name
        self.role = role
        self.action_routine = action_routine
        self.enabled = enabled
        self.config = {}
        self.metrics = {
            "invocations": 0,
            "rejections": 0,
            "errors": 0,
            "total_ms": 0,
        }

    def configure(self, node_config):
        """Load node-specific configuration."""
        self.config = node_config or {}
        self.enabled = self.config.get("enabled", True)

    def on_enter(self, ctx):
        """Hook: called before action_routine. Override in subclass."""
        pass

    def on_exit(self, ctx):
        """Hook: called after action_routine (on CONTINUE). Override in subclass."""
        pass

    def on_reject(self, ctx):
        """Hook: called after action_routine (on REJECT). Override in subclass."""
        pass

    def execute(self, ctx):
        """Execute this node. Returns CONTINUE or REJECT."""
        if not self.enabled:
            return "SKIP"

        import time
        start = time.time()
        self.metrics["invocations"] += 1

        self.on_enter(ctx)

        if self.action_routine:
            result = self.action_routine(ctx, self.config)
        else:
            result = self._stub(ctx)

        elapsed_ms = (time.time() - start) * 1000
        self.metrics["total_ms"] += elapsed_ms

        if result == "REJECT":
            self.metrics["rejections"] += 1
            self.on_reject(ctx)
        else:
            self.on_exit(ctx)

        return result

    def _stub(self, ctx):
        """Default stub — passes through. Replace with real action routine."""
        return "CONTINUE"

    def __repr__(self):
        state = "ON" if self.enabled else "OFF"
        return f"<FSMNode {self.name} [{self.role}] {state}>"
