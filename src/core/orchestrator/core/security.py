"""Request authentication: session tokens, API keys and signed approval links."""

import base64
import hashlib
import hmac
import json
import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Optional

from core.config import APPROVAL_SECRET, DEFAULT_TEAM, SESSION_SECRET, TABLE_USERS
from core.http import HttpRequest, HttpResponse

from core import storage, team_access


def b64url_encode(data: bytes) -> str:
    # Base64 URL-safe without padding
    return base64.urlsafe_b64encode(data).decode("utf-8").rstrip("=")


def b64url_decode(s: str) -> bytes:
    # Decode Base64 URL-safe without padding
    pad = "=" * (-len(s) % 4)
    return base64.urlsafe_b64decode(s + pad)


def _signing_key(secret: str, name: str) -> bytes:
    """Signing key from config; never fall back to a guessable key in production."""
    if secret:
        return secret.encode("utf-8")
    if os.getenv("LOCAL_DEV", "false").lower() == "true":
        return f"local-dev-{name}".encode()
    raise RuntimeError(f"{name} is not configured")


def sign_payload_b64(payload_b64: str) -> str:
    # HMAC-SHA256 signature over base64url payload (no padding)
    key = _signing_key(APPROVAL_SECRET, "APPROVAL_SECRET")
    return hmac.new(key, payload_b64.encode("utf-8"), hashlib.sha256).hexdigest()


def verify_signed_payload(exec_id_path: str, p: str, s: str) -> tuple[bool, dict]:
    """
    Verify signature, parse payload (JSON), and basic invariants:
    - signature matches
    - exp not expired
    - execId in payload matches route
    Returns (ok, payload_dict_or_empty)
    """
    try:
        if not p or not s:
            return False, {}
        expected = sign_payload_b64(p)
        if not hmac.compare_digest(expected, s):
            return False, {}
        payload_raw = b64url_decode(p)
        payload = json.loads(payload_raw.decode("utf-8"))
        # Validate execId match
        if (payload.get("execId") or "").strip() != (exec_id_path or "").strip():
            return False, {}
        # Validate expiration
        exp_str = str(payload.get("exp") or "").replace(" ", "").replace("Z", "+00:00")
        exp_dt = datetime.fromisoformat(exp_str)
        if datetime.now(timezone.utc) > exp_dt.astimezone(timezone.utc):
            return False, {}
        return True, payload
    except Exception as e:
        logging.error(f"verify signed payload failed: {e}")
        return False, {}


def create_session_token(
    username: str, role: str, expires_at: str, team: str = DEFAULT_TEAM
) -> str:
    payload = json.dumps(
        {
            "username": username,
            "role": role,
            "team": team_access.normalize_team(team),
            "expires_at": expires_at,
        }
    ).encode("utf-8")
    payload_b64 = b64url_encode(payload)
    key = _signing_key(SESSION_SECRET, "SESSION_SECRET")
    sig = hmac.new(key, payload_b64.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{payload_b64}.{sig}"


def verify_session_token(token: str) -> tuple[bool, dict]:
    try:
        if not token or "." not in token:
            return False, {}
        p_b64, s = token.split(".", 1)
        key = _signing_key(SESSION_SECRET, "SESSION_SECRET")
        expected_s = hmac.new(key, p_b64.encode("utf-8"), hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected_s, s):
            return False, {}

        payload_raw = b64url_decode(p_b64)
        payload = json.loads(payload_raw.decode("utf-8"))

        exp_str = payload.get("expires_at")
        if not exp_str:
            return False, {}

        exp_dt = datetime.fromisoformat(exp_str)
        if datetime.now(timezone.utc) > exp_dt.astimezone(timezone.utc):
            return False, {}

        return True, payload
    except Exception as e:
        logging.warning(f"Session verification failed: {e}")
        return False, {}


API_TOKEN_HASH_PREFIX = "sha256:"


def hash_api_token(token: str) -> str:
    """API tokens are high-entropy random strings, so a plain SHA-256 is enough
    to keep a leaked table from being usable as credentials."""
    digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
    return f"{API_TOKEN_HASH_PREFIX}{digest}"


SESSION_TTL = timedelta(hours=8)  # keep in sync with the login routes


def _issued_before(session: dict, valid_after: str) -> bool:
    """True if the session token predates `valid_after` (or cannot be dated)."""
    try:
        expires = datetime.fromisoformat(str(session.get("expires_at")))
        floor = datetime.fromisoformat(str(valid_after))
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        if floor.tzinfo is None:
            floor = floor.replace(tzinfo=timezone.utc)
        return expires - SESSION_TTL < floor
    except Exception:
        return True


def refresh_session(session: dict) -> Optional[dict]:
    """Re-read role/team from the users table so a demoted or deleted user loses
    access immediately instead of when the (8h) session token expires."""
    username = session.get("username")
    if not username:
        return None
    try:
        entity = storage.get_table_client(TABLE_USERS).get_entity(
            partition_key="Operator", row_key=username
        )
    except Exception as e:
        logging.warning(f"Session refresh failed for {username}: {type(e).__name__}")
        return None
    valid_after = entity.get("sessions_valid_after")
    if valid_after and _issued_before(session, valid_after):
        logging.info(f"Session for {username} was revoked from the backoffice")
        return None
    refreshed = dict(session)
    refreshed["role"] = entity.get("role") or session.get("role")
    refreshed["team"] = team_access.normalize_team(entity.get("team"))
    return refreshed


def get_authenticated_user(
    req: HttpRequest,
) -> tuple[Optional[dict], Optional[HttpResponse]]:
    # 1. Check Bearer Token
    auth_header = req.headers.get("Authorization")
    if auth_header and auth_header.startswith("Bearer "):
        token = auth_header.split(" ", 1)[1]
        ok, session = verify_session_token(token)
        if ok:
            refreshed = refresh_session(session)
            if refreshed:
                return refreshed, None

    # 2. Check x-cloudo-key (Personal API Token or Global Secret)
    cloudo_key = req.headers.get("x-cloudo-key")
    if cloudo_key:
        # Check global secret
        expected_global_key = os.environ.get("CLOUDO_SECRET_KEY")
        if expected_global_key and hmac.compare_digest(
            cloudo_key.encode("utf-8"), expected_global_key.encode("utf-8")
        ):
            # If authenticated via global key, we might have a forwarded user from UI proxy or a direct caller
            forwarded_user = req.headers.get("x-cloudo-user")
            return {
                "user": forwarded_user or "api",
                "username": forwarded_user or "api",
                "role": "OPERATOR",
                "team": DEFAULT_TEAM,
            }, None

        # Check personal API tokens
        try:
            table_client = storage.get_table_client(TABLE_USERS)

            # This is not efficient (O(N)), but Table Storage doesn't support secondary indexes easily.
            # For a small number of users it's fine.
            # Alternatively, we could use a separate table for token lookup.
            hashed = hash_api_token(cloudo_key)
            if cloudo_key.startswith(API_TOKEN_HASH_PREFIX):
                # a stored hash must never work as a credential itself
                users = table_client.query_entities(
                    query_filter="api_token eq @hashed", parameters={"hashed": hashed}
                )
            else:
                # plain-text match keeps tokens issued before hashing working
                users = table_client.query_entities(
                    query_filter="api_token eq @hashed or api_token eq @token",
                    parameters={"hashed": hashed, "token": cloudo_key},
                )
            for u in users:
                return {
                    "username": f"{u.get('RowKey')}-api",
                    "role": u.get("role", "OPERATOR"),
                    "email": u.get("email"),
                    "team": team_access.normalize_team(u.get("team")),
                }, None
        except Exception as e:
            logging.error(f"Error verifying personal API token: {e}")

    # 3. Fallback to x-functions-key (Azure Actions or direct calls)
    action_key = req.params.get("x-cloudo-key")
    expected_action_key = os.environ.get("CLOUDO_SECRET_KEY")
    if (
        action_key
        and expected_action_key
        and hmac.compare_digest(
            action_key.encode("utf-8"), expected_action_key.encode("utf-8")
        )
    ):
        return {
            "user": "azure-action",
            "username": "azure-action",
            "role": "OPERATOR",
            "team": DEFAULT_TEAM,
        }, None

    return None, HttpResponse(
        json.dumps({"error": "Unauthorized: Missing or invalid credentials"}),
        status_code=401,
        mimetype="application/json",
        headers={"Access-Control-Allow-Origin": "*"},
    )
