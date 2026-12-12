#!/usr/bin/env python3
"""Snapshot and restore Keycloak admin-console configuration.

Live persistence is the Docker volume ``cc-keycloak-data``. This file is the
portable copy: realm settings, clients, groups, identity providers, and LDAP
user-federation (plus mappers) so a wiped volume or a new machine can be
rebuilt.

On import, hostnames from the previous machine are rewritten to the current
``keycloak.public_host`` / ``machine_ip`` so redirect URIs stay valid.

Usage:
  python3 scripts/keycloak_realm_state.py export
  python3 scripts/keycloak_realm_state.py import
  python3 scripts/keycloak_realm_state.py import-if-missing

``start-all.sh`` runs ``import`` after Keycloak is up, on both start and
restart, so this file is what the server loads. The dashboard reads the live
realm and can write this file again after a change in the admin console or
on the Keycloak config page.
"""

from __future__ import annotations

import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

import requests
import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

ROOT = Path(__file__).resolve().parents[1]
STATE_DIR = ROOT / "keycloak" / "realm-state"
STATE_FILE = STATE_DIR / "realm-state.json"
USER_STORAGE_TYPE = "org.keycloak.storage.UserStorageProvider"
STATE_VERSION = 1


def _load_deployment() -> dict[str, Any]:
    path = ROOT / "deployment.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _base_url() -> str:
    override = (os.environ.get("KC_BOOTSTRAP_BASE_URL") or "").strip().rstrip("/")
    if override:
        return override
    data = _load_deployment()
    kc = data.get("keycloak") or {}
    host = str(kc.get("public_host") or data.get("machine_ip") or "127.0.0.1").strip()
    port = int(kc.get("host_port", 8543))
    proto = "https" if kc.get("tls_enabled", True) else "http"
    return f"{proto}://{host}:{port}"


def _realm() -> str:
    env = (os.environ.get("KC_BOOTSTRAP_REALM") or "").strip()
    if env:
        return env
    return str((_load_deployment().get("keycloak") or {}).get("realm") or "yellowhole").strip() or "yellowhole"


def _admin_user() -> str:
    env = (os.environ.get("KC_BOOTSTRAP_ADMIN_USER") or "").strip()
    if env:
        return env
    return str((_load_deployment().get("keycloak") or {}).get("admin_user") or "admin").strip() or "admin"


def _admin_password() -> str:
    value = (os.environ.get("KC_BOOTSTRAP_ADMIN_PASSWORD") or "").strip()
    if not value:
        value = str((_load_deployment().get("keycloak") or {}).get("admin_password") or "").strip()
    if not value:
        raise RuntimeError("KC_BOOTSTRAP_ADMIN_PASSWORD is required")
    return value


def current_hosts() -> tuple[str, str]:
    data = _load_deployment()
    kc = data.get("keycloak") or {}
    public_host = str(kc.get("public_host") or data.get("machine_ip") or "127.0.0.1").strip()
    machine_ip = str(data.get("machine_ip") or public_host).strip()
    return public_host, machine_ip


def replace_hosts(value: Any, old_hosts: list[str], new_host: str) -> Any:
    """Rewrite previous public IPs/hostnames to the current machine IP."""
    olds = [h for h in old_hosts if h and h not in {"127.0.0.1", "localhost", new_host}]
    if isinstance(value, str):
        out = value
        for old in olds:
            if old and old in out:
                out = out.replace(old, new_host)
        return out
    if isinstance(value, list):
        return [replace_hosts(item, olds, new_host) for item in value]
    if isinstance(value, dict):
        return {key: replace_hosts(item, olds, new_host) for key, item in value.items()}
    return value


def _session() -> tuple[requests.Session, str]:
    base = _base_url()
    session = requests.Session()
    session.verify = False
    resp = session.post(
        f"{base}/realms/master/protocol/openid-connect/token",
        data={
            "grant_type": "password",
            "client_id": "admin-cli",
            "username": _admin_user(),
            "password": _admin_password(),
        },
        timeout=15,
    )
    resp.raise_for_status()
    token = resp.json().get("access_token")
    if not token:
        raise RuntimeError("Keycloak admin token was empty")
    session.headers["Authorization"] = f"Bearer {token}"
    return session, base


def wait_ready(timeout_s: float = 180) -> None:
    base = _base_url()
    t0 = time.time()
    last = "not started"
    while time.time() - t0 < timeout_s:
        try:
            r = requests.get(f"{base}/", timeout=5, allow_redirects=False, verify=False)
            if r.status_code in (200, 302, 303):
                return
            last = f"root={r.status_code}"
        except Exception as exc:  # noqa: BLE001
            last = str(exc)
        time.sleep(2)
    raise RuntimeError(f"Keycloak not ready within {timeout_s}s ({last})")


def _get(session: requests.Session, base: str, path: str) -> Any:
    r = session.get(f"{base}{path}", timeout=20)
    r.raise_for_status()
    if not r.content:
        return None
    return r.json()


def _post(session: requests.Session, base: str, path: str, payload: dict[str, Any]) -> requests.Response:
    return session.post(f"{base}{path}", json=payload, timeout=30)


def _put(session: requests.Session, base: str, path: str, payload: dict[str, Any]) -> requests.Response:
    return session.put(f"{base}{path}", json=payload, timeout=30)


def _delete(session: requests.Session, base: str, path: str) -> requests.Response:
    return session.delete(f"{base}{path}", timeout=30)


def _strip_ids(obj: Any) -> Any:
    if isinstance(obj, list):
        return [_strip_ids(item) for item in obj]
    if isinstance(obj, dict):
        skip = {"id", "internalId", "containerId"}
        return {k: _strip_ids(v) for k, v in obj.items() if k not in skip}
    return obj


def export_state(session: requests.Session, base: str, realm: str) -> dict[str, Any]:
    public_host, machine_ip = current_hosts()
    realm_rep = _get(session, base, f"/admin/realms/{quote(realm)}")
    clients = _get(session, base, f"/admin/realms/{quote(realm)}/clients") or []
    exported_clients = []
    for client in clients:
        item = dict(client)
        cid = item.get("id")
        if cid and not item.get("publicClient"):
            try:
                secret = _get(session, base, f"/admin/realms/{quote(realm)}/clients/{cid}/client-secret")
                if isinstance(secret, dict) and secret.get("value"):
                    item["secret"] = secret["value"]
            except Exception:
                pass
        if cid:
            try:
                item["protocolMappers"] = _get(
                    session, base, f"/admin/realms/{quote(realm)}/clients/{cid}/protocol-mappers/models"
                ) or []
            except Exception:
                pass
        exported_clients.append(_strip_ids(item))

    groups = _get(session, base, f"/admin/realms/{quote(realm)}/groups") or []
    idps = _get(session, base, f"/admin/realms/{quote(realm)}/identity-provider/instances") or []
    idp_bundle = []
    for idp in idps:
        alias = idp.get("alias")
        mappers = []
        if alias:
            try:
                mappers = _get(
                    session,
                    base,
                    f"/admin/realms/{quote(realm)}/identity-provider/instances/{quote(alias)}/mappers",
                ) or []
            except Exception:
                mappers = []
        idp_bundle.append({"provider": _strip_ids(idp), "mappers": _strip_ids(mappers)})

    all_components = _get(session, base, f"/admin/realms/{quote(realm)}/components") or []
    if not isinstance(all_components, list):
        all_components = []
    storage = []
    for component in all_components:
        if str(component.get("providerType")) != USER_STORAGE_TYPE:
            continue
        cid = str(component.get("id") or "")
        mappers = [
            row for row in all_components
            if cid and str(row.get("parentId")) == cid
        ]
        storage.append({"provider": _strip_ids(component), "mappers": _strip_ids(mappers)})

    return {
        "version": STATE_VERSION,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "realm": realm,
        "public_host": public_host,
        "machine_ip": machine_ip,
        "realm_settings": _strip_ids(realm_rep),
        "clients": exported_clients,
        "groups": _strip_ids(groups),
        "identity_providers": idp_bundle,
        "user_storage": storage,
    }


def save_state(state: dict[str, Any], path: Path = STATE_FILE) -> Path:
    """Atomically replace the portable snapshot.

    A power loss or process interruption while exporting must not leave a
    partially-written JSON file that could later be used for recovery.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    payload = json.dumps(state, indent=2) + "\n"
    with tmp.open("w", encoding="utf-8") as handle:
        handle.write(payload)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)
    return path


def load_state(path: Path = STATE_FILE) -> dict[str, Any] | None:
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def _find_client(session: requests.Session, base: str, realm: str, client_id: str) -> dict[str, Any] | None:
    rows = _get(session, base, f"/admin/realms/{quote(realm)}/clients?clientId={quote(client_id)}") or []
    return rows[0] if rows else None


def _ensure_group(session: requests.Session, base: str, realm: str, name: str) -> str:
    rows = _get(
        session, base,
        f"/admin/realms/{quote(realm)}/groups?search={quote(name)}&exact=true&briefRepresentation=true",
    ) or []
    match = next((g for g in rows if str(g.get("name")) == name and g.get("id")), None)
    if match:
        return str(match["id"])
    created = _post(session, base, f"/admin/realms/{quote(realm)}/groups", {"name": name})
    if created.status_code not in (201, 204, 409):
        raise RuntimeError(f"group {name}: {created.status_code} {created.text[:200]}")
    rows = _get(
        session, base,
        f"/admin/realms/{quote(realm)}/groups?search={quote(name)}&exact=true&briefRepresentation=true",
    ) or []
    match = next((g for g in rows if str(g.get("name")) == name and g.get("id")), None)
    if not match:
        raise RuntimeError(f"group {name}: created but not found")
    return str(match["id"])


def _ensure_local_users(session: requests.Session, base: str, realm: str, users: list[dict[str, Any]]) -> None:
    """Create realm users with a local password and group membership.

    LDAP-linked records are replaced. An existing local user keeps its password
    and is only joined to the listed groups.
    """
    components = _get(session, base, f"/admin/realms/{quote(realm)}/components") or []
    for component in components:
        if str(component.get("providerType")) != "org.keycloak.storage.UserStorageProvider":
            continue
        if not component.get("id"):
            continue
        session.post(
            f"{base}/admin/realms/{quote(realm)}/user-storage/{quote(component['id'])}/remove-imported-users",
            timeout=30,
        )
    for spec in users:
        username = str(spec.get("username") or "").strip()
        if not username:
            continue
        found = _get(
            session, base,
            f"/admin/realms/{quote(realm)}/users?username={quote(username)}&exact=true",
        ) or []
        existing = next((row for row in found if str(row.get("username") or "").lower() == username.lower()), None)
        if existing and existing.get("federationLink"):
            _delete(session, base, f"/admin/realms/{quote(realm)}/users/{quote(existing['id'])}")
            existing = None
        payload = {
            "username": username,
            "email": spec.get("email") or f"{username}@yellowhole.com",
            "firstName": spec.get("firstName") or username,
            "lastName": spec.get("lastName") or "",
            "enabled": True,
            "emailVerified": True,
        }
        if existing is None:
            created = _post(session, base, f"/admin/realms/{quote(realm)}/users", payload)
            if created.status_code not in (201, 204, 409):
                raise RuntimeError(f"user {username}: {created.status_code} {created.text[:200]}")
            found = _get(
                session, base,
                f"/admin/realms/{quote(realm)}/users?username={quote(username)}&exact=true",
            ) or []
            existing = next((row for row in found if str(row.get("username") or "").lower() == username.lower()), None)
            if not existing:
                raise RuntimeError(f"user {username}: created but not found")
        else:
            payload["id"] = existing["id"]
            updated = _put(session, base, f"/admin/realms/{quote(realm)}/users/{quote(existing['id'])}", payload)
            if updated.status_code not in (200, 204):
                raise RuntimeError(f"user {username} update: {updated.status_code} {updated.text[:200]}")
        user_id = str(existing["id"])
        password = str(spec.get("password") or "")
        creds = _get(session, base, f"/admin/realms/{quote(realm)}/users/{quote(user_id)}/credentials") or []
        has_password = any(str(item.get("type")) == "password" for item in creds)
        if password and not has_password:
            reset = _put(
                session, base,
                f"/admin/realms/{quote(realm)}/users/{quote(user_id)}/reset-password",
                {"type": "password", "value": password, "temporary": False},
            )
            if reset.status_code not in (200, 204):
                raise RuntimeError(f"user {username} password: {reset.status_code} {reset.text[:200]}")
        for group_name in spec.get("groups") or []:
            group_id = _ensure_group(session, base, realm, str(group_name))
            joined = session.put(
                f"{base}/admin/realms/{quote(realm)}/users/{quote(user_id)}/groups/{quote(group_id)}",
                timeout=15,
            )
            if joined.status_code not in (200, 204):
                raise RuntimeError(f"user {username} group {group_name}: {joined.status_code} {joined.text[:200]}")


def _ensure_client(session: requests.Session, base: str, realm: str, client: dict[str, Any]) -> None:
    client_id = str(client.get("clientId") or "").strip()
    if not client_id:
        return
    payload = dict(client)
    existing = _find_client(session, base, realm, client_id)
    if existing is None:
        created = _post(session, base, f"/admin/realms/{quote(realm)}/clients", payload)
        if created.status_code not in (201, 204):
            raise RuntimeError(f"client {client_id}: {created.status_code} {created.text[:200]}")
        created_client = _find_client(session, base, realm, client_id)
        if created_client and created_client.get("id"):
            _ensure_protocol_mappers(session, base, realm, created_client["id"], payload)
        return
    cid = existing.get("id")
    merged = dict(existing)
    for key in (
        "enabled",
        "protocol",
        "publicClient",
        "secret",
        "redirectUris",
        "webOrigins",
        "attributes",
        "adminUrl",
        "baseUrl",
        "rootUrl",
        "directAccessGrantsEnabled",
        "standardFlowEnabled",
        "serviceAccountsEnabled",
    ):
        if key in payload:
            merged[key] = payload[key]
    updated = _put(session, base, f"/admin/realms/{quote(realm)}/clients/{cid}", merged)
    if updated.status_code not in (200, 204):
        raise RuntimeError(f"client update {client_id}: {updated.status_code} {updated.text[:200]}")
    _ensure_protocol_mappers(session, base, realm, cid, payload)


def _ensure_protocol_mappers(
    session: requests.Session,
    base: str,
    realm: str,
    client_uuid: str,
    client: dict[str, Any],
) -> None:
    """Create or update the protocol mappers stored on a client snapshot."""
    wanted = client.get("protocolMappers") or []
    if not wanted or not client_uuid:
        return
    path = f"/admin/realms/{quote(realm)}/clients/{quote(client_uuid)}/protocol-mappers/models"
    current = _get(session, base, path) or []
    by_name = {str(row.get("name")): row for row in current}
    for mapper in wanted:
        name = str(mapper.get("name") or "").strip()
        if not name:
            continue
        payload = {
            "name": name,
            "protocol": mapper.get("protocol"),
            "protocolMapper": mapper.get("protocolMapper"),
            "consentRequired": bool(mapper.get("consentRequired")),
            "config": mapper.get("config") or {},
        }
        existing = by_name.get(name)
        if existing and existing.get("id"):
            payload["id"] = existing["id"]
            updated = _put(session, base, f"{path}/{quote(existing['id'])}", payload)
            if updated.status_code not in (200, 204):
                raise RuntimeError(f"mapper {name}: {updated.status_code} {updated.text[:200]}")
            continue
        created = _post(session, base, path, payload)
        if created.status_code not in (201, 204, 409):
            raise RuntimeError(f"mapper {name}: {created.status_code} {created.text[:200]}")


def _ensure_idp(session: requests.Session, base: str, realm: str, bundle: dict[str, Any]) -> None:
    provider = dict(bundle.get("provider") or {})
    alias = str(provider.get("alias") or "").strip()
    if not alias:
        return
    existing = session.get(
        f"{base}/admin/realms/{quote(realm)}/identity-provider/instances/{quote(alias)}",
        timeout=15,
    )
    if existing.status_code == 404:
        created = _post(session, base, f"/admin/realms/{quote(realm)}/identity-provider/instances", provider)
        if created.status_code not in (201, 204):
            raise RuntimeError(f"idp {alias}: {created.status_code} {created.text[:200]}")
    elif existing.status_code == 200:
        merged = dict(existing.json())
        merged.update(provider)
        updated = _put(
            session,
            base,
            f"/admin/realms/{quote(realm)}/identity-provider/instances/{quote(alias)}",
            merged,
        )
        if updated.status_code not in (200, 204):
            raise RuntimeError(f"idp update {alias}: {updated.status_code} {updated.text[:200]}")
    for mapper in bundle.get("mappers") or []:
        name = str(mapper.get("name") or "")
        current = _get(
            session,
            base,
            f"/admin/realms/{quote(realm)}/identity-provider/instances/{quote(alias)}/mappers",
        ) or []
        if any(str(m.get("name")) == name for m in current):
            continue
        created = _post(
            session,
            base,
            f"/admin/realms/{quote(realm)}/identity-provider/instances/{quote(alias)}/mappers",
            mapper,
        )
        if created.status_code not in (201, 204, 409):
            raise RuntimeError(f"idp mapper {name}: {created.status_code} {created.text[:200]}")


def _ensure_user_storage(session: requests.Session, base: str, realm: str, bundle: dict[str, Any]) -> None:
    provider = dict(bundle.get("provider") or {})
    name = str(provider.get("name") or "").strip()
    if not name:
        return
    provider["providerType"] = provider.get("providerType") or USER_STORAGE_TYPE
    realm_rep = session.get(f"{base}/admin/realms/{quote(realm)}", timeout=15)
    realm_id = realm
    if realm_rep.status_code == 200:
        realm_id = str(realm_rep.json().get("id") or realm)
    provider["parentId"] = realm_id

    def _storage_rows() -> list[dict[str, Any]]:
        rows = _get(session, base, f"/admin/realms/{quote(realm)}/components") or []
        return [
            row for row in rows
            if str(row.get("providerType")) == USER_STORAGE_TYPE and str(row.get("name")) == name
        ]

    match = next(iter(_storage_rows()), None)
    if match is None:
        created = _post(session, base, f"/admin/realms/{quote(realm)}/components", provider)
        if created.status_code not in (201, 204):
            raise RuntimeError(f"user storage {name}: {created.status_code} {created.text[:200]}")
        match = next(iter(_storage_rows()), None)
    else:
        cid = match.get("id")
        merged = dict(match)
        merged["parentId"] = realm_id
        merged["config"] = provider.get("config") or merged.get("config") or {}
        merged["providerId"] = provider.get("providerId") or merged.get("providerId")
        updated = _put(session, base, f"/admin/realms/{quote(realm)}/components/{cid}", merged)
        if updated.status_code not in (200, 204):
            raise RuntimeError(f"user storage update {name}: {updated.status_code} {updated.text[:200]}")
    if not match:
        return
    parent = match.get("id")
    all_rows = _get(session, base, f"/admin/realms/{quote(realm)}/components") or []
    have = [row for row in all_rows if str(row.get("parentId")) == str(parent)]
    by_name = {str(row.get("name")): row for row in have}
    for mapper in bundle.get("mappers") or []:
        mapper_name = str(mapper.get("name") or "")
        if not mapper_name:
            continue
        payload = dict(mapper)
        payload["parentId"] = parent
        existing_mapper = by_name.get(mapper_name)
        if existing_mapper and existing_mapper.get("id"):
            merged_mapper = dict(existing_mapper)
            merged_mapper["config"] = payload.get("config") or merged_mapper.get("config") or {}
            merged_mapper["providerId"] = payload.get("providerId") or merged_mapper.get("providerId")
            updated = _put(
                session,
                base,
                f"/admin/realms/{quote(realm)}/components/{quote(existing_mapper['id'])}",
                merged_mapper,
            )
            if updated.status_code not in (200, 204):
                raise RuntimeError(f"storage mapper {mapper_name}: {updated.status_code} {updated.text[:200]}")
            continue
        created = _post(session, base, f"/admin/realms/{quote(realm)}/components", payload)
        if created.status_code not in (201, 204, 409):
            raise RuntimeError(f"storage mapper {mapper_name}: {created.status_code} {created.text[:200]}")


def apply_state(session: requests.Session, base: str, state: dict[str, Any]) -> None:
    realm = str(state.get("realm") or _realm())
    public_host, _machine_ip = current_hosts()
    rewritten = replace_hosts(
        state,
        [str(state.get("public_host") or ""), str(state.get("machine_ip") or "")],
        public_host,
    )
    existing = session.get(f"{base}/admin/realms/{quote(realm)}", timeout=15)
    settings = dict(rewritten.get("realm_settings") or {})
    settings["realm"] = realm
    settings["enabled"] = True
    if existing.status_code == 404:
        created = _post(session, base, "/admin/realms", settings)
        if created.status_code not in (201, 204):
            created = _post(session, base, "/admin/realms", {"realm": realm, "enabled": True})
            if created.status_code not in (201, 204):
                raise RuntimeError(f"create realm: {created.status_code} {created.text[:200]}")
    elif existing.status_code == 200:
        merged = dict(existing.json())
        for key in ("smtpServer", "loginWithEmailAllowed", "registrationAllowed", "resetPasswordAllowed", "rememberMe", "internationalizationEnabled"):
            if key in settings:
                merged[key] = settings[key]
        frontend = str((settings.get("attributes") or {}).get("frontendUrl") or "").strip()
        if frontend:
            attrs = dict(merged.get("attributes") or {})
            attrs["frontendUrl"] = frontend
            merged["attributes"] = attrs
        _put(session, base, f"/admin/realms/{quote(realm)}", merged)

    for group in rewritten.get("groups") or []:
        name = str(group.get("name") or "").strip()
        if name:
            _ensure_group(session, base, realm, name)
    for client in rewritten.get("clients") or []:
        if str(client.get("clientId") or "").startswith("account"):
            continue
        if str(client.get("clientId") or "") in {"admin-cli", "broker", "realm-management", "security-admin-console"}:
            continue
        _ensure_client(session, base, realm, client)
    for idp in rewritten.get("identity_providers") or []:
        _ensure_idp(session, base, realm, idp)
    for storage in rewritten.get("user_storage") or []:
        _ensure_user_storage(session, base, realm, storage)
    _ensure_local_users(session, base, realm, list(rewritten.get("local_users") or []))


def _first_cfg(config: dict[str, Any] | None, key: str) -> str:
    values = (config or {}).get(key) or []
    if isinstance(values, list) and values:
        return str(values[0])
    if isinstance(values, str):
        return values
    return ""


def _redacted(value: str) -> bool:
    text = (value or "").strip()
    return not text or set(text) <= {"*"}


def preserve_secrets(new_state: dict[str, Any], old_state: dict[str, Any] | None) -> dict[str, Any]:
    """Keep passwords Keycloak hides when an export replaces the snapshot."""
    if not old_state:
        return new_state
    old_secrets = {
        str(client.get("clientId")): str(client.get("secret") or "")
        for client in (old_state.get("clients") or [])
    }
    for client in new_state.get("clients") or []:
        client_id = str(client.get("clientId") or "")
        if _redacted(str(client.get("secret") or "")) and not _redacted(old_secrets.get(client_id, "")):
            client["secret"] = old_secrets[client_id]
    old_storage = {
        str((bundle.get("provider") or {}).get("name")): bundle
        for bundle in (old_state.get("user_storage") or [])
    }
    for bundle in new_state.get("user_storage") or []:
        provider = bundle.setdefault("provider", {})
        previous = old_storage.get(str(provider.get("name") or ""))
        if not previous:
            continue
        config = provider.setdefault("config", {})
        current = _first_cfg(config, "bindCredential")
        previous_secret = _first_cfg((previous.get("provider") or {}).get("config"), "bindCredential")
        if _redacted(current) and not _redacted(previous_secret):
            config["bindCredential"] = [previous_secret]
    if old_state.get("local_users") and not new_state.get("local_users"):
        new_state["local_users"] = old_state["local_users"]
    return new_state


def _parse_ldap_url(url: str) -> tuple[str, int, bool]:
    text = (url or "").strip()
    use_ssl = text.startswith("ldaps://")
    host = text.split("://", 1)[-1] if "://" in text else text
    if ":" in host:
        name, _, port_text = host.rpartition(":")
        try:
            return name, int(port_text), use_ssl
        except ValueError:
            return host, 636 if use_ssl else 389, use_ssl
    return host, 636 if use_ssl else 389, use_ssl


def _bind_user_label(bind_dn: str) -> str:
    text = (bind_dn or "").strip()
    if text.upper().startswith("CN="):
        return text.split(",", 1)[0][3:]
    return text


def summarize_state(state: dict[str, Any], source: str) -> dict[str, Any]:
    """Fields the Keycloak config page shows. The full snapshot stays in the file."""
    oidc = next((c for c in (state.get("clients") or []) if c.get("clientId") == "cloudconnector-dashboard"), {})
    saml = next((c for c in (state.get("clients") or []) if c.get("clientId") == "cloudconnector-saml-sp"), {})
    saml_attrs = saml.get("attributes") or {}
    storage = (state.get("user_storage") or [{}])[0]
    provider = storage.get("provider") or {}
    config = provider.get("config") or {}
    connection_url = _first_cfg(config, "connectionUrl")
    server, port, use_ssl = _parse_ldap_url(connection_url)
    bind_dn = _first_cfg(config, "bindDn")
    frontend = str(((state.get("realm_settings") or {}).get("attributes") or {}).get("frontendUrl") or "")
    realm = str(state.get("realm") or "yellowhole")
    issuer_base = frontend.rstrip("/") or "https://localhost:8543"
    groups = [str(group.get("name")) for group in (state.get("groups") or []) if group.get("name")]
    return {
        "source": source,
        "path": "keycloak/realm-state/realm-state.json",
        "realm": realm,
        "frontend_url": frontend,
        "issuer": f"{issuer_base}/realms/{realm}",
        "exported_at": state.get("exported_at") or "",
        "oidc": {
            "client_id": str(oidc.get("clientId") or "cloudconnector-dashboard"),
            "client_secret": str(oidc.get("secret") or ""),
            "redirect_uris": list(oidc.get("redirectUris") or []),
        },
        "saml": {
            "client_id": str(saml.get("clientId") or "cloudconnector-saml-sp"),
            "acs_url": str(saml_attrs.get("saml.assertion.consumer.url.post") or saml.get("adminUrl") or ""),
            "slo_url": str(saml_attrs.get("saml.single.logout.service.url.post") or ""),
            "name_id_format": str(saml_attrs.get("saml_name_id_format") or ""),
            "admin_url": str(saml.get("adminUrl") or ""),
        },
        "ldap": {
            "name": str(provider.get("name") or "yellowhole-ad-ldap"),
            "connection_url": connection_url,
            "server": server,
            "port": port,
            "use_ssl": use_ssl,
            "users_dn": _first_cfg(config, "usersDn"),
            "bind_dn": bind_dn,
            "bind_user": _bind_user_label(bind_dn),
            "bind_password": _first_cfg(config, "bindCredential"),
            "enabled": _first_cfg(config, "enabled").lower() != "false",
        },
        "group_count": len(groups),
        "groups": groups,
    }


def _bind_dn(bind_user: str, users_dn: str) -> str:
    text = (bind_user or "").strip()
    if not text:
        return ""
    if text.upper().startswith("CN=") or "," in text:
        return text
    container = (users_dn or "").strip()
    if container.upper().startswith("CN="):
        return f"CN={text},{container}"
    if container.upper().startswith("DC="):
        return f"CN={text},CN=Users,{container}"
    return text


def merge_dashboard_config(state: dict[str, Any], edits: dict[str, Any]) -> dict[str, Any]:
    """Apply the Keycloak config page fields onto the portable snapshot."""
    edits = edits or {}
    realm_name = str(edits.get("realm") or state.get("realm") or "yellowhole").strip() or "yellowhole"
    state["realm"] = realm_name
    settings = state.setdefault("realm_settings", {})
    settings["realm"] = realm_name
    settings["enabled"] = True
    frontend = str(edits.get("frontend_url") or "").strip()
    if frontend:
        attrs = settings.setdefault("attributes", {})
        attrs["frontendUrl"] = frontend

    oidc_id = str(edits.get("client_id") or "cloudconnector-dashboard").strip()
    for client in state.get("clients") or []:
        if str(client.get("clientId")) in {oidc_id, "cloudconnector-dashboard"}:
            if oidc_id:
                client["clientId"] = oidc_id
            secret = str(edits.get("client_secret") or "").strip()
            if secret and not _redacted(secret):
                client["secret"] = secret
            redirects = edits.get("redirect_uris") or []
            if isinstance(redirects, list) and redirects:
                client["redirectUris"] = [str(item) for item in redirects if str(item).strip()]
            break

    saml_edit = edits.get("saml") or {}
    for client in state.get("clients") or []:
        if str(client.get("clientId")) != "cloudconnector-saml-sp":
            continue
        attrs = client.setdefault("attributes", {})
        acs = str(saml_edit.get("acs_url") or "").strip()
        slo = str(saml_edit.get("slo_url") or "").strip()
        if acs:
            client["adminUrl"] = acs
            redirects = [acs]
            alt = acs.replace("://localhost:", "://127.0.0.1:")
            if alt != acs:
                redirects.append(alt)
            client["redirectUris"] = redirects
            attrs["saml.assertion.consumer.url.post"] = acs
        if slo:
            attrs["saml.single.logout.service.url.post"] = slo
        name_id = str(saml_edit.get("name_id_format") or "").strip()
        if name_id:
            attrs["saml_name_id_format"] = name_id
        break

    ldap_edit = edits.get("ldap") or {}
    if ldap_edit and state.get("user_storage"):
        provider = state["user_storage"][0].setdefault("provider", {})
        config = provider.setdefault("config", {})
        name = str(ldap_edit.get("name") or "").strip()
        if name:
            provider["name"] = name
        server = str(ldap_edit.get("server") or "").strip()
        if server:
            port = int(ldap_edit.get("port") or 389)
            scheme = "ldaps" if ldap_edit.get("use_ssl") else "ldap"
            config["connectionUrl"] = [f"{scheme}://{server}:{port}"]
        users_dn = str(ldap_edit.get("users_dn") or "").strip()
        if users_dn:
            config["usersDn"] = [users_dn]
        bind_dn = _bind_dn(str(ldap_edit.get("bind_user") or ""), users_dn or _first_cfg(config, "usersDn"))
        if bind_dn:
            config["bindDn"] = [bind_dn]
        password = str(ldap_edit.get("bind_password") or "").strip()
        if password and not _redacted(password):
            config["bindCredential"] = [password]
        if "enabled" in ldap_edit:
            config["enabled"] = ["true" if ldap_edit.get("enabled") else "false"]
    state["exported_at"] = datetime.now(timezone.utc).isoformat()
    return state


def read_summary(prefer_live: bool = True) -> dict[str, Any]:
    """Live Keycloak when it answers, otherwise the saved snapshot."""
    saved = load_state() or {}
    if prefer_live:
        try:
            wait_ready(timeout_s=8)
            session, base = _session()
            live = preserve_secrets(export_state(session, base, _realm()), saved)
            summary = summarize_state(live, "live")
            summary["reachable"] = True
            return summary
        except Exception as exc:  # noqa: BLE001
            if not saved:
                raise RuntimeError(str(exc)) from exc
            summary = summarize_state(saved, "file")
            summary["reachable"] = False
            summary["live_error"] = str(exc)
            return summary
    if not saved:
        raise RuntimeError(f"no snapshot at {STATE_FILE}")
    summary = summarize_state(saved, "file")
    summary["reachable"] = False
    return summary


def export_live_to_file() -> dict[str, Any]:
    """Write the current Keycloak admin configuration into realm-state.json."""
    wait_ready(timeout_s=20)
    session, base = _session()
    state = preserve_secrets(export_state(session, base, _realm()), load_state())
    save_state(state)
    summary = summarize_state(state, "live")
    summary["reachable"] = True
    summary["saved"] = True
    return summary


def save_dashboard_config(edits: dict[str, Any]) -> dict[str, Any]:
    """Merge the config page into the snapshot, store it, and load it into Keycloak."""
    state = load_state()
    if not state:
        raise RuntimeError(f"no snapshot at {STATE_FILE}")
    merged = merge_dashboard_config(state, edits or {})
    save_state(merged)
    imported = False
    import_error = ""
    try:
        wait_ready(timeout_s=20)
        session, base = _session()
        apply_state(session, base, merged)
        imported = True
    except Exception as exc:  # noqa: BLE001
        import_error = str(exc)
    summary = summarize_state(load_state() or merged, "file")
    summary["reachable"] = imported
    summary["saved"] = True
    summary["imported"] = imported
    if import_error:
        summary["import_error"] = import_error
    return summary


def cmd_export() -> int:
    wait_ready()
    session, base = _session()
    state = export_state(session, base, _realm())
    path = save_state(state)
    print(f"keycloak_realm_state: exported {state['realm']} -> {path}")
    print(f"  clients={len(state.get('clients') or [])} groups={len(state.get('groups') or [])} "
          f"idps={len(state.get('identity_providers') or [])} ldap={len(state.get('user_storage') or [])}")
    return 0


def heal_if_needed() -> bool:
    """Restore the realm snapshot when a Keycloak restart dropped its users.

    A recreated container has no data volume, so OIDC and SAML login fail
    until this snapshot is imported again. A healthy realm is left as it is.
    """
    try:
        wait_ready(timeout_s=12)
        session, base = _session()
    except Exception:
        return False
    realm = _realm()
    probe = session.get(f"{base}/admin/realms/{quote(realm)}", timeout=8)
    if probe.status_code == 200:
        found = session.get(
            f"{base}/admin/realms/{quote(realm)}/users",
            params={"username": "james.rose", "exact": "true"},
            timeout=8,
        )
        rows = found.json() if found.status_code == 200 else []
        if not isinstance(rows, list):
            rows = []
        if any(str(row.get("username") or "").lower() == "james.rose" and row.get("enabled") for row in rows):
            return False
    state = load_state()
    if not state:
        return False
    apply_state(session, base, state)
    return True


def cmd_import() -> int:
    state = load_state()
    if not state:
        print(f"keycloak_realm_state: no snapshot at {STATE_FILE} (skip import)")
        return 0
    wait_ready()
    session, base = _session()
    apply_state(session, base, state)
    print(f"keycloak_realm_state: imported snapshot from {STATE_FILE}")
    return 0


def cmd_import_if_missing() -> int:
    """Restore the portable snapshot only when the configured realm is absent.

    This is the safe startup mode. The named Docker volume is the authoritative
    live store, so an existing realm is never overwritten by an older snapshot.
    If the volume was wiped/new and the realm is missing, a matching snapshot is
    restored before the normal idempotent project bootstrap runs.
    """
    wait_ready()
    session, base = _session()
    target_realm = _realm()
    response = session.get(
        f"{base}/admin/realms/{quote(target_realm)}",
        timeout=15,
    )
    if response.status_code == 200:
        print(
            f"keycloak_realm_state: live realm '{target_realm}' already exists; "
            "preserving volume state and skipping snapshot import"
        )
        return 0
    if response.status_code != 404:
        raise RuntimeError(
            f"realm probe {target_realm}: {response.status_code} {response.text[:200]}"
        )

    state = load_state()
    if not state:
        print(
            f"keycloak_realm_state: realm '{target_realm}' is missing and no snapshot "
            f"exists at {STATE_FILE}; bootstrap will create a fresh realm"
        )
        return 0

    snapshot_realm = str(state.get("realm") or "").strip()
    if snapshot_realm and snapshot_realm != target_realm:
        print(
            f"keycloak_realm_state: realm '{target_realm}' is missing, but snapshot "
            f"belongs to '{snapshot_realm}'; refusing automatic cross-realm restore"
        )
        return 0

    apply_state(session, base, state)
    print(
        f"keycloak_realm_state: restored missing realm '{target_realm}' "
        f"from {STATE_FILE}"
    )
    return 0


def main() -> int:
    action = (sys.argv[1] if len(sys.argv) > 1 else "export").strip().lower()
    if action not in {"export", "import", "import-if-missing"}:
        print(
            "Usage: keycloak_realm_state.py [export|import|import-if-missing]",
            file=sys.stderr,
        )
        return 2
    try:
        if action == "export":
            return cmd_export()
        if action == "import-if-missing":
            return cmd_import_if_missing()
        return cmd_import()
    except Exception as exc:  # noqa: BLE001
        print(f"keycloak_realm_state: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
