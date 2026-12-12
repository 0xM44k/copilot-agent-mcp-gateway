"""CC Gateway Engine — Request Handlers.

Each handler module processes a specific prefix type:
    db_handler.py   — DB: prefix (MariaDB SQL queries)
    file_handler.py — FILE: prefix (File Storage operations)
    msg_handler.py  — MSG: prefix (Message Queue operations)
    http_handler.py — API:/CMD: prefix (REST API & CmdLine proxy)
"""

from .db_handler import DBHandler
from .file_handler import FileHandler
from .msg_handler import MsgHandler
from .http_handler import HTTPHandler

__all__ = ['DBHandler', 'FileHandler', 'MsgHandler', 'HTTPHandler']
