"""Base class for all FSM state modules."""
import logging


class BaseState:
    """Base class for all 12 request states and 5 housekeep states.

    Every state class must implement execute(ctx, config) -> "CONTINUE" | "REJECT"
    On REJECT, set ctx.error and ctx.error_code before returning.
    """

    def __init__(self, config, store=None):
        self.config = config
        self.store = store
        self.log = logging.getLogger(f"fsm.{self.__class__.__name__}")

    def on_enter(self, ctx):
        """Called before execute. Override for pre-conditions."""
        pass

    def execute(self, ctx, state_config):
        """Main action routine. Must return CONTINUE or REJECT."""
        self.log.debug(f"[{ctx.request_id}] {self.__class__.__name__}: STUB")
        return "CONTINUE"

    def on_exit(self, ctx):
        """Called after execute on CONTINUE. Override for post-actions."""
        pass

    def on_reject(self, ctx):
        """Called after execute on REJECT. Override for cleanup."""
        pass
