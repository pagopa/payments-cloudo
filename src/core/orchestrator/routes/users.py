"""Operator (user) management endpoints."""

import json
from datetime import datetime, timezone

from azure.core.exceptions import ResourceNotFoundError
from core.config import DEFAULT_TEAM, TABLE_USERS
from core.http import HttpRequest, HttpResponse, from_starlette, to_starlette
from fastapi import APIRouter, Request
from starlette.concurrency import run_in_threadpool
from utils import create_cors_response

from core import audit, operators, security, storage, team_access

router = APIRouter()


def users_management(req: HttpRequest) -> HttpResponse:
    if req.method == "OPTIONS":
        return create_cors_response()

    # Security: check session token
    session, error_res = security.get_authenticated_user(req)
    if error_res:
        return error_res

    if session.get("role") not in ["ADMIN", "OPERATOR", "VIEWER"]:
        return HttpResponse(
            json.dumps(
                {"error": "Unauthorized: Admin, Operator or Viewer role required"}
            ),
            status_code=403,
            mimetype="application/json",
            headers={"Access-Control-Allow-Origin": "*"},
        )

    if req.method in ["POST", "DELETE"] and session.get("role") == "VIEWER":
        return HttpResponse(
            json.dumps({"error": "Unauthorized: Viewer cannot modify users"}),
            status_code=403,
            mimetype="application/json",
            headers={"Access-Control-Allow-Origin": "*"},
        )

    from azure.data.tables import UpdateMode

    table_client = storage.get_table_client(TABLE_USERS)

    def _role_forbidden(requested_role, existing_user=None):
        """Only admins may grant ADMIN or touch an existing ADMIN account."""
        if team_access.is_admin(session):
            return None
        existing_role = str((existing_user or {}).get("role") or "").upper()
        if str(requested_role or "").upper() == "ADMIN" or existing_role == "ADMIN":
            return HttpResponse(
                json.dumps({"error": "Only administrators can manage ADMIN users"}),
                status_code=403,
                headers={"Access-Control-Allow-Origin": "*"},
            )
        return None

    if req.method == "GET":
        try:
            entities = table_client.query_entities(
                query_filter="PartitionKey eq 'Operator'"
            )
            if not team_access.is_admin(session):
                entities = team_access.filter_entities_by_team(
                    list(entities), req, session
                )
            users = []
            for e in entities:
                users.append(
                    {
                        "username": e.get("RowKey"),
                        "email": e.get("email"),
                        "role": e.get("role"),
                        "created_at": e.get("created_at"),
                        "picture": e.get("picture"),
                        "sso_provider": e.get("sso_provider"),
                        "team": team_access.entity_team(e),
                    }
                )
            return HttpResponse(
                json.dumps(users),
                status_code=200,
                mimetype="application/json",
                headers={"Access-Control-Allow-Origin": "*"},
            )
        except Exception:
            return HttpResponse(
                json.dumps([]),
                status_code=200,
                headers={"Access-Control-Allow-Origin": "*"},
            )

    if req.method == "POST":
        try:
            body = req.get_json()
            username = body.get("username")
            if not username:
                return HttpResponse("Missing username", status_code=400)
            username = operators.resolve_user_row_key(table_client, username)

            # Check if user exists to preserve created_at
            try:
                existing_user = table_client.get_entity(
                    partition_key="Operator", row_key=username
                )
                if team_access.entity_team(existing_user) not in {
                    DEFAULT_TEAM,
                    team_access.session_team(session),
                } and not team_access.is_admin(session):
                    return HttpResponse(
                        json.dumps({"error": "User belongs to another team"}),
                        status_code=403,
                    )
                forbidden = _role_forbidden(body.get("role", "OPERATOR"), existing_user)
                if forbidden:
                    return forbidden
                created_at = existing_user.get("created_at")

                # Check if user is SSO (Google)
                is_sso = existing_user.get("sso_provider") == "google"

                # If password is not provided in body, keep the old one
                password = body.get("password")
                if is_sso:
                    # For SSO users, never update email or password via this endpoint
                    email = existing_user.get("email")
                    password = existing_user.get("password")
                else:
                    email = body.get("email") or existing_user.get("email")
                    password = password or existing_user.get("password")

                sso_provider = existing_user.get("sso_provider")
                picture = existing_user.get("picture")
            except ResourceNotFoundError:
                existing_user = None
                forbidden = _role_forbidden(body.get("role", "OPERATOR"))
                if forbidden:
                    return forbidden
                created_at = datetime.now(timezone.utc).isoformat()
                email = body.get("email")
                password = body.get("password")
                sso_provider = None
                picture = None

            team, team_error = team_access.requested_write_team(
                body, session, existing_user
            )
            if team_error:
                return HttpResponse(json.dumps({"error": team_error}), status_code=403)

            import bcrypt

            # If password is provided and doesn't look like a bcrypt hash, hash it
            if password and not (
                password.startswith("$2b$") or password.startswith("$2a$")
            ):
                password = bcrypt.hashpw(
                    password.encode("utf-8"), bcrypt.gensalt()
                ).decode("utf-8")

            entity = {
                "PartitionKey": "Operator",
                "RowKey": username,
                "password": password,
                "email": email,
                "role": body.get("role", "OPERATOR"),
                "created_at": created_at,
                "sso_provider": sso_provider,
                "picture": picture,
                "team": team,
            }
            table_client.upsert_entity(entity=entity, mode=UpdateMode.REPLACE)

            # Audit log
            audit.log_audit(
                user=session.get("username") or "SYSTEM",
                action="USER_ENROLL" if not body.get("created_at") else "USER_UPDATE",
                target=username,
                details=f"Role: {body.get('role')}, Email: {body.get('email')}",
            )

            return HttpResponse(
                json.dumps({"success": True}),
                status_code=200,
                headers={"Access-Control-Allow-Origin": "*"},
            )
        except Exception as e:
            return HttpResponse(
                json.dumps({"error": str(e)}),
                status_code=500,
                headers={"Access-Control-Allow-Origin": "*"},
            )

    if req.method == "DELETE":
        try:
            username = req.params.get("username")
            if not username:
                return HttpResponse("Missing username", status_code=400)
            username = operators.resolve_user_row_key(table_client, username)
            existing_user = table_client.get_entity(
                partition_key="Operator", row_key=username
            )
            forbidden = _role_forbidden(None, existing_user)
            if forbidden:
                return forbidden
            if team_access.entity_team(existing_user) not in {
                DEFAULT_TEAM,
                team_access.session_team(session),
            } and not team_access.is_admin(session):
                return HttpResponse(
                    json.dumps({"error": "User belongs to another team"}),
                    status_code=403,
                )
            table_client.delete_entity(partition_key="Operator", row_key=username)

            # Audit log
            audit.log_audit(
                user=session.get("username") or "SYSTEM",
                action="USER_REVOKE",
                target=username,
                details="Identity destroyed",
            )

            return HttpResponse(
                json.dumps({"success": True}),
                status_code=200,
                headers={"Access-Control-Allow-Origin": "*"},
            )
        except Exception as e:
            return HttpResponse(
                json.dumps({"error": str(e)}),
                status_code=500,
                headers={"Access-Control-Allow-Origin": "*"},
            )


@router.api_route(
    "/users",
    methods=["GET", "POST", "DELETE", "OPTIONS"],
    name="users_management",
)
async def users_management_route(request: Request):
    req = await from_starlette(request)

    def _work():
        return to_starlette(users_management(req))

    return await run_in_threadpool(_work)
