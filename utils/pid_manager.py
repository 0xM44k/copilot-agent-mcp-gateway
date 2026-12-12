"""SupplierChangeCoPilot — PID Lock Manager.

Ensures only one instance of the dashboard runs at a time.
"""

import atexit
import os
import sys


def acquire_pid_lock(pid_file):
    """Ensure only one instance runs. Exits if another is alive.

    Args:
        pid_file: Absolute path to the PID lock file.
    """
    os.makedirs(os.path.dirname(pid_file) or '.', exist_ok=True)
    if os.path.exists(pid_file):
        try:
            with open(pid_file) as f:
                old_pid = int(f.read().strip())
            os.kill(old_pid, 0)
            print(f"Dashboard already running (PID {old_pid}). Exiting.")
            sys.exit(1)
        except (ProcessLookupError, ValueError):
            pass
    with open(pid_file, 'w') as f:
        f.write(str(os.getpid()))
    atexit.register(_remove_pid_lock, pid_file)


def _remove_pid_lock(pid_file):
    """Remove PID file on exit if it belongs to this process."""
    try:
        if os.path.exists(pid_file):
            with open(pid_file) as f:
                if int(f.read().strip()) == os.getpid():
                    os.remove(pid_file)
    except Exception:
        pass
