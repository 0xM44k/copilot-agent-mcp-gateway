"""Session-scoped fixture: ensure BEnd_DB_Svcs (MariaDB) is running before any test."""

import os
import subprocess
import time

import pymysql
import pytest


def _db_healthy():
    try:
        conn = pymysql.connect(
            host="127.0.0.1", port=3309,
            user="clouduser", password="cloudpass",
            database="cloud_connector_db",
            connect_timeout=2,
        )
        conn.close()
        return True
    except Exception:
        return False


@pytest.fixture(scope="session", autouse=True)
def ensure_db_container():
    if _db_healthy():
        yield
        return

    project_root = os.path.dirname(os.path.abspath(__file__))
    subprocess.run(
        ["docker", "compose", "-f", "compose/docker-compose-db-service.yml", "up", "-d"],
        cwd=project_root,
        check=True,
    )
    for _ in range(30):
        if _db_healthy():
            break
        time.sleep(2)
    else:
        pytest.fail("BEnd_DB_Svcs did not become healthy within 60s")

    yield
