"""Nimbus authorization delegated to Ontology Studio."""

import os

import httpx
from fastapi import Depends, Header, HTTPException, Request

ONTOLOGY_AUTH_URL = os.getenv("NIMBUS_ONTOLOGY_AUTH_URL", "").rstrip("/")
AUTH_ENABLED = bool(ONTOLOGY_AUTH_URL)
IMPERSONABLE = {
    "finance",
    "it",
    "analyst",
}
RETIRED_ONTOLOGY_ROLES = {"store_manager", "store_staff", "auditor", "sales_audit_manager"}
# The business roles an administrator can give a verified person. Ontology Studio expresses only a coarse role
# (admin, user, editor, viewer), so these are assigned here, keyed to Studio's stable identity. Administrators
# are never assigned: Studio stays authoritative for them.
ASSIGNABLE_ROLES = (
    "finance",
    "it",
    "analyst",
)


def display_name(identity: dict, fallback: str | None = None) -> str | None:
    """What to call this person on screen: their name, else their username, else the part of the email before the @."""
    for key in ("name", "full_name", "username"):
        value = str(identity.get(key) or "").strip()
        if value:
            return value
    return fallback.split("@")[0] if fallback and "@" in fallback else fallback


def _role_map() -> dict[str, str]:
    raw = os.getenv(
        "NIMBUS_ONTOLOGY_ROLE_MAP",
        "admin:admin,owner:admin,finance:finance,it:it,analyst:analyst",
    )
    return dict(item.split(":", 1) for item in raw.split(",") if ":" in item)


def dev_auth_bypass_enabled() -> bool:
    """Opt-in local testing switch (NIMBUS_DEV_AUTH_BYPASS=1). Never honored when ENVIRONMENT=production."""
    if os.getenv("ENVIRONMENT", "development").lower() == "production":
        return False
    return os.getenv("NIMBUS_DEV_AUTH_BYPASS", "").lower() in {"1", "true", "yes"}


async def current_user(request: Request, authorization: str | None = Header(default=None)) -> dict:
    """Ask Ontology Studio to validate the submitted user JWT."""
    verified_user = getattr(request.state, "user", None)
    if verified_user is not None:
        return verified_user
    if dev_auth_bypass_enabled():
        # TEMPORARY: local testing without signing in. Acts as NIMBUS_DEV_AUTH_BYPASS_ROLE (default admin).
        return normalize_identity(
            {
                "email": "dev-bypass@local.test",
                "name": "Dev bypass",
                "role": os.getenv("NIMBUS_DEV_AUTH_BYPASS_ROLE", "admin"),
                "id": "dev-bypass",
            },
            request,
        )
    if not ONTOLOGY_AUTH_URL:
        raise HTTPException(status_code=503, detail="Ontology authentication is not configured")
    headers = identity_request_headers(request, authorization)
    response = await fetch_verified_identity(request, headers)
    identity = parse_identity_response(response)
    return normalize_identity(identity, request)


def identity_request_headers(request: Request, authorization: str | None) -> dict[str, str]:
    """Choose the explicitly supplied bearer token or shared Ontology session cookie."""
    headers: dict[str, str] = {}
    if authorization and authorization.lower().startswith("bearer "):
        headers["Authorization"] = authorization
    elif session := request.cookies.get("app_session_id"):
        # Ontology Studio's HTTP-only cookie is shared by localhost services.
        # Forward it only to the configured Ontology Studio identity endpoint.
        headers["Cookie"] = f"app_session_id={session}"
    else:
        raise HTTPException(
            status_code=401,
            detail="Sign in through Ontology Studio or provide its bearer token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return headers


async def fetch_verified_identity(request: Request, headers: dict[str, str]) -> httpx.Response:
    """Call the configured identity endpoint using the app-scoped pooled client when available."""
    try:
        app = request.scope.get("app")
        client = getattr(getattr(app, "state", None), "identity_http_client", None)
        if client is not None:
            response = await client.get(ONTOLOGY_AUTH_URL, headers=headers)
        else:
            async with httpx.AsyncClient(timeout=5.0) as owned_client:
                response = await owned_client.get(ONTOLOGY_AUTH_URL, headers=headers)
    except httpx.HTTPError:
        raise HTTPException(
            status_code=503, detail="Ontology authentication service is unavailable"
        ) from None
    if response.status_code in (401, 403):
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired Ontology Studio token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if response.status_code != 200:
        raise HTTPException(
            status_code=503, detail="Ontology authentication service could not verify the token"
        )
    return response


def parse_identity_response(response: httpx.Response) -> dict:
    """Validate upstream status and extract its user object."""
    if response.status_code in (401, 403):
        raise HTTPException(
            status_code=401,
            detail="Invalid or expired Ontology Studio token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if response.status_code != 200:
        raise HTTPException(
            status_code=503, detail="Ontology authentication service could not verify the token"
        )
    try:
        identity = response.json()["user"]
        if not isinstance(identity, dict):
            raise TypeError("Ontology user must be an object")
    except (ValueError, KeyError, TypeError):
        raise HTTPException(
            status_code=503, detail="Ontology authentication response was invalid"
        ) from None
    return identity


def normalize_identity(identity: dict, request: Request) -> dict:
    """Map verified Ontology identity and permitted role impersonation."""
    ontology_role = str(identity.get("role") or "").lower()
    real_role = (
        "viewer"
        if ontology_role in RETIRED_ONTOLOGY_ROLES
        else _role_map().get(ontology_role, "viewer")
    )
    requested_role = (request.headers.get("x-impersonate-role") or "").lower()
    role = requested_role if real_role == "admin" and requested_role in IMPERSONABLE else real_role
    email = identity.get("email") or identity.get("username") or identity.get("open_id")
    return {
        "user": email,
        "name": display_name(identity, email),
        "role": role,
        "real_role": real_role,
        "impersonating": role != real_role,
        "ontology_role": ontology_role,
        "ontology_user_id": identity.get("id"),
    }


def role_allowed(role: str, roles: tuple[str, ...], method: str, path: str) -> bool:
    """Derive the extra roles from how each endpoint is already declared.

    finance-only endpoints are approvals and stay finance-only; endpoints open to both finance and it are shared
    work, which analysts may do.
    """
    if role == "admin" or role in roles:
        return True
    shared = "finance" in roles and "it" in roles
    if role == "analyst":
        return shared
    return False


def _path_is_within(path: str, prefix: str) -> bool:
    """Match an API area at a path-segment boundary, never a neighboring name."""
    return path == prefix or path.startswith(f"{prefix}/")


def require_role(*roles: str):
    async def dep(request: Request, user: dict = Depends(current_user)) -> dict:
        if not role_allowed(user["role"], roles, request.method, request.url.path):
            raise HTTPException(status_code=403, detail=f"Requires role: {', '.join(roles)}")
        return user

    dep.roles = roles  # read by tests that compare each endpoint with the screen access map
    return dep
