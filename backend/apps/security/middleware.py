"""Authentication and row-level authorization middleware for API requests."""

from collections.abc import Awaitable, Callable
from datetime import timedelta

from database import async_session
from fastapi import HTTPException, Request
from fastapi.responses import JSONResponse
from model_base import utcnow
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from starlette.responses import Response

from apps.security import access
from apps.security.authentication import ASSIGNABLE_ROLES, current_user
from apps.security.models import UserRoleAssignment, VerifiedStoreUser


async def record_verified_identity(db, user: dict, assignment_identifier: str) -> None:
    """Keep a minimal directory of verified identities for business-role assignment."""
    identifier = str(user.get("user") or "").strip().casefold()
    if not identifier:
        return
    now = utcnow()
    values = {
        "assignment_identifier": assignment_identifier,
        "user_identifier": identifier,
        "identity_id": str(user["ontology_user_id"]) if user.get("ontology_user_id") else None,
        "display_name": str(user.get("name") or identifier)[:255],
        "role": user["role"],
        "first_seen_at": now,
        "last_seen_at": now,
    }
    refresh_before = now - timedelta(minutes=15)
    insert = postgres_insert if db.get_bind().dialect.name == "postgresql" else sqlite_insert
    statement = insert(VerifiedStoreUser).values(**values)
    statement = statement.on_conflict_do_update(
        index_elements=[VerifiedStoreUser.assignment_identifier],
        set_={
            "identity_id": statement.excluded.identity_id,
            "display_name": statement.excluded.display_name,
            "role": statement.excluded.role,
            "last_seen_at": statement.excluded.last_seen_at,
        },
        where=VerifiedStoreUser.last_seen_at < refresh_before,
    )
    await db.execute(statement)
    await db.commit()


async def ontology_authentication(
    request: Request,
    call_next: Callable[[Request], Awaitable[Response]],
) -> Response:
    """Require an Ontology Studio identity and enforce API permissions."""
    if (
        not request.url.path.startswith("/api/")
        or request.url.path in {"/api/health", "/api/exports/_sink", "/api/ingest/shopify/webhook"}
        or request.method == "OPTIONS"
    ):
        return await call_next(request)
    try:
        request.state.user = await current_user(request, request.headers.get("authorization"))
    except HTTPException as exc:
        return JSONResponse(
            status_code=exc.status_code, content={"detail": exc.detail}, headers=exc.headers or {}
        )

    user = request.state.user
    user["role_source"] = "identity"
    if user.get("real_role") != "admin":
        # Studio authenticates; Nimbus decides the business role. An assignment applies to everyone but
        # Studio administrators, whose own role (and any impersonation they choose) is left alone.
        key = str(user.get("ontology_user_id") or user.get("user") or "").strip().casefold()
        if key:
            async with async_session() as db:
                assignment = await db.get(UserRoleAssignment, key)
                if assignment is not None and assignment.role in ASSIGNABLE_ROLES:
                    user["role"] = assignment.role
                    user["role_source"] = "assignment"
                await record_verified_identity(db, user, key)

    from apps.admin.routes import refresh_hidden_screens

    await refresh_hidden_screens()
    allowed, screens = access.api_allowed(user["role"], request.url.path)
    if not allowed:
        role = user["role"]
        label = access.ROLE_LABELS.get(role, role)
        return JSONResponse(
            status_code=403,
            content={"detail": f"Your role ({label}) cannot use {' or '.join(screens)}."},
        )

    return await call_next(request)
