"""Authentication endpoints: local/Google login, registration and profile."""

import hmac
import json
import logging
import os
from datetime import datetime, timedelta, timezone

from azure.core.exceptions import ResourceNotFoundError
from core.config import DEFAULT_TEAM, TABLE_USERS
from core.http import HttpRequest, HttpResponse, from_starlette, to_starlette
from fastapi import APIRouter, Request
from starlette.concurrency import run_in_threadpool
from utils import create_cors_response

from core import audit, operators, security, storage, team_access

router = APIRouter()


def auth_register(req: HttpRequest) -> HttpResponse:
    if req.method == "OPTIONS":
        return create_cors_response()

    body = req.get_json()
    try:
        username = body.get("username").lower()
        password = body.get("password")
        email = body.get("email")

        if not username or not password or not email:
            return HttpResponse(
                json.dumps({"error": "Username, password and email required"}),
                status_code=400,
                mimetype="application/json",
                headers={"Access-Control-Allow-Origin": "*"},
            )

        table_client = storage.get_table_client(TABLE_USERS)

        try:
            table_client.get_entity(partition_key="Operator", row_key=username)
            return HttpResponse(
                json.dumps({"error": "Username already exists"}),
                status_code=409,
                mimetype="application/json",
                headers={"Access-Control-Allow-Origin": "*"},
            )
        except Exception:
            # User doesn't exist, proceed
            pass

        import bcrypt

        hashed_password = bcrypt.hashpw(
            password.encode("utf-8"), bcrypt.gensalt()
        ).decode("utf-8")

        entity = {
            "PartitionKey": "Operator",
            "RowKey": username,
            "password": hashed_password,
            "email": email,
            "role": "PENDING",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "team": DEFAULT_TEAM,
        }

        table_client.create_entity(entity=entity)

        audit.log_audit(
            user=username,
            action="USER_REGISTER_REQUEST",
            target=username,
            details=f"user: {username}, email: {email}",
        )

        return HttpResponse(
            json.dumps({"success": True}),
            status_code=201,
            mimetype="application/json",
            headers={"Access-Control-Allow-Origin": "*"},
        )
    except Exception as e:
        logging.error(f"Registration error: {e}")
        return HttpResponse(
            json.dumps({"error": "Registration failed"}),
            status_code=500,
            mimetype="application/json",
            headers={"Access-Control-Allow-Origin": "*"},
        )


def auth_login(req: HttpRequest) -> HttpResponse:
    if req.method == "OPTIONS":
        return create_cors_response()

    body = req.get_json()
    try:
        username = body.get("username").lower()
        password = body.get("password")

        if not username or not password:
            return HttpResponse(
                json.dumps({"error": "Username and password required"}),
                status_code=400,
                mimetype="application/json",
                headers={"Access-Control-Allow-Origin": "*"},
            )

        table_client = storage.get_table_client(TABLE_USERS)

        user_entity = table_client.get_entity(
            partition_key="Operator",
            row_key=operators.resolve_user_row_key(table_client, body.get("username")),
        )

        import bcrypt

        db_password = user_entity.get("password")
        is_valid = False

        if db_password:
            # Check if it's already hashed (bcrypt hashes start with $2b$ or $2a$)
            if db_password.startswith("$2b$") or db_password.startswith("$2a$"):
                try:
                    if bcrypt.checkpw(
                        password.encode("utf-8"), db_password.encode("utf-8")
                    ):
                        is_valid = True
                except Exception as e:
                    logging.error(f"Bcrypt check failed: {e}")
            else:
                # Fallback for plain text (for migration period)
                if hmac.compare_digest(
                    db_password.encode("utf-8"), password.encode("utf-8")
                ):
                    is_valid = True
                    # Optional: auto-migrate to hash here if we have the plain password
                    try:
                        hashed = bcrypt.hashpw(
                            password.encode("utf-8"), bcrypt.gensalt()
                        ).decode("utf-8")
                        user_entity["password"] = hashed
                        table_client.update_entity(entity=user_entity)
                        logging.debug(f"User {username} password migrated to hash")
                    except Exception as e:
                        logging.error(f"Failed to migrate password for {username}: {e}")

        if is_valid:
            if user_entity.get("role") == "PENDING":
                return HttpResponse(
                    json.dumps(
                        {"error": "Account pending approval. Contact administrator."}
                    ),
                    status_code=403,
                    mimetype="application/json",
                    headers={"Access-Control-Allow-Origin": "*"},
                )

            audit.log_audit(
                user=user_entity.get("RowKey"),
                action="USER_LOGIN_SUCCESS",
                target=user_entity.get("email"),
                details=f"user: {user_entity.get('RowKey')}, email: {user_entity.get('email')}, role: {user_entity.get('role')}",
            )
            # Token expiration (e.g. 8 hours)
            expires_at = (datetime.now(timezone.utc) + timedelta(hours=8)).isoformat()

            # Create session token
            session_token = security.create_session_token(
                username=user_entity.get("RowKey"),
                role=user_entity.get("role"),
                expires_at=expires_at,
                team=team_access.entity_team(user_entity),
            )

            return HttpResponse(
                json.dumps(
                    {
                        "success": True,
                        "user": {
                            "username": user_entity.get("RowKey"),
                            "email": user_entity.get("email"),
                            "role": user_entity.get("role"),
                            "team": team_access.entity_team(user_entity),
                        },
                        "expires_at": expires_at,
                        "token": session_token,
                    }
                ),
                status_code=200,
                mimetype="application/json",
                headers={"Access-Control-Allow-Origin": "*"},
            )
        else:
            return HttpResponse(
                json.dumps({"error": "Invalid credentials"}),
                status_code=401,
                mimetype="application/json",
                headers={"Access-Control-Allow-Origin": "*"},
            )
    except Exception as e:
        logging.error(f"Login error: {e}")
        audit.log_audit(
            user=body.get("username"),
            action="USER_LOGIN_FAILED",
            target=body.get("username"),
            details=f"user: {body.get('username')}",
        )

        return HttpResponse(
            json.dumps({"error": "Authentication failed"}),
            status_code=401,
            mimetype="application/json",
            headers={"Access-Control-Allow-Origin": "*"},
        )


def auth_google(req: HttpRequest) -> HttpResponse:
    if req.method == "OPTIONS":
        return create_cors_response()

    try:
        body = req.get_json()
        access_token = body.get("access_token")
        if not access_token:
            return HttpResponse(
                json.dumps({"error": "Google access token required"}),
                status_code=400,
                mimetype="application/json",
                headers={"Access-Control-Allow-Origin": "*"},
            )

        import requests

        # Verify token and get user info from Google
        google_res = requests.get(
            "https://www.googleapis.com/oauth2/v3/userinfo",
            headers={"Authorization": f"Bearer {access_token}"},
            timeout=10,
        )

        if not google_res.ok:
            return HttpResponse(
                json.dumps({"error": "Invalid Google token"}),
                status_code=401,
                mimetype="application/json",
                headers={"Access-Control-Allow-Origin": "*"},
            )

        google_user = google_res.json()
        email = google_user.get("email")
        picture = google_user.get("picture")

        if not email:
            return HttpResponse(
                json.dumps({"error": "Email not provided by Google"}),
                status_code=400,
                mimetype="application/json",
                headers={"Access-Control-Allow-Origin": "*"},
            )
        email = str(email).strip().lower()

        # An unverified or out-of-domain address must never map onto a local account.
        allowed_domains = {
            d.strip().lower().lstrip("@")
            for d in os.getenv("GOOGLE_ALLOWED_DOMAINS", "").split(",")
            if d.strip()
        }
        if google_user.get("email_verified") not in (True, "true") or (
            allowed_domains and email.rsplit("@", 1)[-1] not in allowed_domains
        ):
            return HttpResponse(
                json.dumps({"error": "Google account not allowed"}),
                status_code=403,
                mimetype="application/json",
                headers={"Access-Control-Allow-Origin": "*"},
            )

        table_client = storage.get_table_client(TABLE_USERS)

        username = email.split("@")[0].lower()

        try:
            user_entity = table_client.get_entity(
                partition_key="Operator", row_key=username
            )
            stored_email = str(user_entity.get("email") or "").strip().lower()
            if stored_email != email:
                # Same local-part, different identity: never log into that account.
                audit.log_audit(
                    user=username,
                    action="USER_LOGIN_SSO_EMAIL_MISMATCH",
                    target=email,
                    details="Google email does not match the stored account email",
                )
                return HttpResponse(
                    json.dumps({"error": "Google account not allowed"}),
                    status_code=403,
                    mimetype="application/json",
                    headers={"Access-Control-Allow-Origin": "*"},
                )
            # Update picture if changed
            updated = False
            if picture and user_entity.get("picture") != picture:
                user_entity["picture"] = picture
                updated = True

            # Ensure sso_provider is set even for existing users who login via Google
            if user_entity.get("sso_provider") != "google":
                user_entity["sso_provider"] = "google"
                updated = True

            if updated:
                table_client.update_entity(entity=user_entity)
        except ResourceNotFoundError:
            user_entity = {
                "PartitionKey": "Operator",
                "RowKey": username,
                "email": email,
                "role": "VIEWER",
                "picture": picture,
                "created_at": datetime.now(timezone.utc).isoformat(),
                "sso_provider": "google",
                "team": DEFAULT_TEAM,
            }
            table_client.create_entity(entity=user_entity)
            audit.log_audit(
                user=username,
                action="USER_PROVISIONED_SSO",
                target=email,
                details=f"Provider: Google, role: {user_entity.get('role')}",
            )

        if user_entity.get("role") == "PENDING":
            audit.log_audit(
                user=user_entity.get("RowKey"),
                action="USER_LOGIN_PENDING",
                target=user_entity.get("email"),
                details=f"Provider: Google, user: {user_entity.get('RowKey')}",
            )
            return HttpResponse(
                json.dumps({"error": "Account pending approval."}),
                status_code=403,
                mimetype="application/json",
                headers={"Access-Control-Allow-Origin": "*"},
            )

        expires_at = (datetime.now(timezone.utc) + timedelta(hours=8)).isoformat()
        session_token = security.create_session_token(
            username=user_entity.get("RowKey"),
            role=user_entity.get("role"),
            expires_at=expires_at,
            team=team_access.entity_team(user_entity),
        )

        audit.log_audit(
            user=user_entity.get("RowKey"),
            action="USER_LOGIN_SUCCESS",
            target=user_entity.get("email"),
            details=f"Provider: Google, user: {user_entity.get('RowKey')}, email: {user_entity.get('email')}, role: {user_entity.get('role')}",
        )

        return HttpResponse(
            json.dumps(
                {
                    "success": True,
                    "user": {
                        "username": user_entity.get("RowKey"),
                        "email": user_entity.get("email"),
                        "role": user_entity.get("role"),
                        "team": team_access.entity_team(user_entity),
                        "picture": user_entity.get("picture"),
                    },
                    "expires_at": expires_at,
                    "token": session_token,
                }
            ),
            status_code=200,
            mimetype="application/json",
            headers={"Access-Control-Allow-Origin": "*"},
        )

    except Exception as e:
        logging.error(f"Google Auth error: {e}")
        return HttpResponse(
            json.dumps({"error": "Internal server error during Google SSO"}),
            status_code=500,
            mimetype="application/json",
            headers={"Access-Control-Allow-Origin": "*"},
        )


def auth_profile(req: HttpRequest) -> HttpResponse:
    if req.method == "OPTIONS":
        return create_cors_response()

    session, error_res = security.get_authenticated_user(req)
    if error_res:
        return error_res

    username = session.get("username")
    from azure.data.tables import UpdateMode

    table_client = storage.get_table_client(TABLE_USERS)

    try:
        user_entity = table_client.get_entity(
            partition_key="Operator", row_key=username
        )
    except Exception:
        return HttpResponse(
            json.dumps({"error": "User profile not found"}),
            status_code=404,
            mimetype="application/json",
            headers={"Access-Control-Allow-Origin": "*"},
        )

    if req.method == "GET":
        return HttpResponse(
            json.dumps(
                {
                    "username": user_entity.get("RowKey"),
                    "email": user_entity.get("email"),
                    "role": user_entity.get("role"),
                    "picture": user_entity.get("picture"),
                    "created_at": user_entity.get("created_at"),
                    "api_token": None,
                    "has_api_token": bool(user_entity.get("api_token")),
                    "sso_provider": user_entity.get("sso_provider"),
                    "team": team_access.entity_team(user_entity),
                }
            ),
            status_code=200,
            mimetype="application/json",
            headers={"Access-Control-Allow-Origin": "*"},
        )

    if req.method == "POST":
        try:
            body = req.get_json()
            new_email = body.get("email")
            new_password = body.get("password")
            generate_token = body.get("generate_token")
            requested_team = body.get("team")

            if requested_team is not None and not team_access.is_admin(session):
                return HttpResponse(
                    json.dumps({"error": "Only administrators can assign teams"}),
                    status_code=403,
                    mimetype="application/json",
                )
            if requested_team is not None:
                user_entity["team"] = team_access.normalize_team(requested_team)

            # Check if user is SSO (Google)
            is_sso = user_entity.get("sso_provider") == "google"

            if new_email:
                if is_sso and new_email != user_entity.get("email"):
                    return HttpResponse(
                        json.dumps({"error": "Email cannot be modified for SSO users"}),
                        status_code=403,
                        mimetype="application/json",
                        headers={"Access-Control-Allow-Origin": "*"},
                    )
                user_entity["email"] = new_email

            if new_password:
                if is_sso:
                    return HttpResponse(
                        json.dumps(
                            {"error": "Password cannot be modified for SSO users"}
                        ),
                        status_code=403,
                        mimetype="application/json",
                        headers={"Access-Control-Allow-Origin": "*"},
                    )
                import bcrypt

                hashed_password = bcrypt.hashpw(
                    new_password.encode("utf-8"), bcrypt.gensalt()
                ).decode("utf-8")
                user_entity["password"] = hashed_password

            if generate_token:
                import secrets

                new_api_token = f"cloudo_{secrets.token_urlsafe(32)}"
                user_entity["api_token"] = security.hash_api_token(new_api_token)

            table_client.update_entity(entity=user_entity, mode=UpdateMode.REPLACE)

            audit.log_audit(
                user=username,
                action="USER_PROFILE_UPDATE",
                target=username,
                details=f"Updated profile for {username} (generate_token={generate_token})",
            )

            return HttpResponse(
                json.dumps(
                    {
                        "success": True,
                        "api_token": new_api_token if generate_token else None,
                    }
                ),
                status_code=200,
                mimetype="application/json",
                headers={"Access-Control-Allow-Origin": "*"},
            )
        except Exception as e:
            logging.error(f"Profile update error: {e}")
            return HttpResponse(
                json.dumps({"error": "Failed to update profile"}),
                status_code=500,
                mimetype="application/json",
                headers={"Access-Control-Allow-Origin": "*"},
            )


@router.api_route("/auth/register", methods=["POST", "OPTIONS"], name="auth_register")
async def auth_register_route(request: Request):
    req = await from_starlette(request)

    def _work():
        return to_starlette(auth_register(req))

    return await run_in_threadpool(_work)


@router.api_route("/auth/login", methods=["POST", "OPTIONS"], name="auth_login")
async def auth_login_route(request: Request):
    req = await from_starlette(request)

    def _work():
        return to_starlette(auth_login(req))

    return await run_in_threadpool(_work)


@router.api_route("/auth/google", methods=["POST", "OPTIONS"], name="auth_google")
async def auth_google_route(request: Request):
    req = await from_starlette(request)

    def _work():
        return to_starlette(auth_google(req))

    return await run_in_threadpool(_work)


@router.api_route(
    "/auth/profile", methods=["GET", "POST", "OPTIONS"], name="auth_profile"
)
async def auth_profile_route(request: Request):
    req = await from_starlette(request)

    def _work():
        return to_starlette(auth_profile(req))

    return await run_in_threadpool(_work)
