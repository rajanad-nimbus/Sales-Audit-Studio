"""Generic query scoping remains inert for authenticated business roles."""

import asyncio
import json
from decimal import Decimal

import pytest
from fastapi import HTTPException
from models import Base, CashControl, StoreDay
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool

from apps.cash import routes as cash
from apps.security import authentication as auth
from apps.security import scope
from apps.store_days import routes as sd

D = Decimal


def mgr(stores=None):
    return {"user": "m@x", "role": "analyst"}


def controls(db, user, store_id=None):
    """The cash list routes take Query-object defaults; spell every filter out for a direct call."""
    return cash.list_controls(
        store_id=store_id,
        business_date=None,
        start_date=None,
        end_date=None,
        db=db,
        user=user,
        response=None,
        skip=0,
        limit=100,
        format="json",
    )


def deposits(db, user, store_id=None):
    return cash.list_deposits(
        store_id=store_id,
        business_date=None,
        start_date=None,
        end_date=None,
        db=db,
        user=user,
        response=None,
        skip=0,
        limit=100,
        format="json",
    )


FINANCE = {"user": "f@x", "role": "finance"}


# ---- identity no longer carries store scope ----------------------------------------------------------------------
def _identity(monkeypatch, user, headers=None):
    from starlette.requests import Request

    class Resp:
        status_code = 200

        def json(self):
            return {"user": user}

    class Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, *a, **k):
            return Resp()

    monkeypatch.setattr(auth, "ONTOLOGY_AUTH_URL", "http://ontology/auth/me")
    monkeypatch.setattr(auth.httpx, "AsyncClient", Client)
    raw = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    request = Request(
        {"type": "http", "method": "GET", "path": "/api/me", "headers": raw, "query_string": b""}
    )
    return asyncio.run(auth.current_user(request, "Bearer t"))


def test_sales_auditor_has_no_store_scope_even_when_identity_has_store_claim(monkeypatch):
    user = _identity(
        monkeypatch, {"email": "a@x", "role": "analyst", "stores": ["STORE-007"]}
    )
    assert user["role"] == "analyst"
    assert "store_scoped" not in user and "stores" not in user
    assert scope.allowed_stores(user) is None


def test_retired_store_role_claims_fall_back_to_viewer(monkeypatch):
    monkeypatch.setenv(
        "NIMBUS_ONTOLOGY_ROLE_MAP",
        "store_manager:analyst,store_staff:analyst",
    )
    for role in ("store_manager", "store_staff"):
        user = _identity(monkeypatch, {"email": "store@x", "role": role, "stores": ["S1"]})
        assert user["role"] == "viewer"
        assert "store_scoped" not in user


def test_admin_auditor_impersonation_has_no_store_scope(monkeypatch):
    user = _identity(
        monkeypatch,
        {"email": "root@x", "role": "admin"},
        {"x-impersonate-role": "analyst", "x-impersonate-stores": "S1,S2"},
    )
    assert user["role"] == "analyst" and user["impersonating"]
    assert "store_scoped" not in user and "stores" not in user


# ---- helpers ----------------------------------------------------------------------------------------------------
def test_legacy_scope_helpers_leave_business_roles_unrestricted():
    query = select(StoreDay)
    auditor = {"user": "a@x", "role": "analyst"}
    assert scope.allowed_stores(auditor) is None
    assert scope.restrict(query, auditor, StoreDay.store_id) is query
    scope.require_store(auditor, "ANY")
    assert scope.path_store("/api/store-days/S1/2026-10-01/close") == "S1"
    assert scope.path_store("/api/store-days/stores") is None


# ---- endpoints ----------------------------------------------------------------------------------------------------
async def session():
    engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    return async_sessionmaker(engine, expire_on_commit=False)


def test_sales_auditor_store_day_queries_cover_all_stores():
    async def go():
        Session = await session()
        async with Session() as db:
            for i, store in enumerate(("S1", "S2", "S3")):
                db.add(
                    StoreDay(
                        id=f"d{i}",
                        store_id=store,
                        business_date="2026-10-01",
                        status="Auditing",
                        audit_version=1,
                    )
                )
            await db.commit()
            auditor = {"user": "auditor", "role": "analyst"}
            from apps.security.authentication import role_allowed

            assert not role_allowed("viewer", ("finance", "it"), "GET", "/api/store-days")
            rows = await sd.list_store_days(None, 100, db, FINANCE)
            assert sorted(row["store_id"] for row in rows) == ["S1", "S2", "S3"]
            assert await sd.store_selector(db, FINANCE) == ["S1", "S2", "S3"]

    asyncio.run(go())


def test_cash_reads_cover_all_stores_for_auditor():
    async def go():
        Session = await session()
        async with Session() as db:
            for store in ("S1", "S2"):
                db.add(
                    CashControl(
                        id=f"c-{store}",
                        store_id=store,
                        business_date="2026-10-01",
                        tender_type="Cash",
                        declared_cash=D("10"),
                        paid_out=D("0"),
                        safe_drop=D("0"),
                        declared_by="x",
                    )
                )
            await db.commit()
            rows = await controls(db, {"user": "auditor", "role": "analyst"})
            assert sorted(row["store_id"] for row in rows) == ["S1", "S2"]

    asyncio.run(go())


def test_cash_writes_require_an_open_store_day_and_reject_closed_days():
    async def go():
        Session = await session()
        async with Session() as db:
            db.add_all(
                [
                    StoreDay(
                        id="open-day", store_id="S1", business_date="2026-10-01", status="Auditing"
                    ),
                    StoreDay(
                        id="closed-day", store_id="S1", business_date="2026-10-02", status="Closed"
                    ),
                ]
            )
            await db.commit()

            declaration = cash.CashControlBody(
                store_id="S1", business_date="2026-10-01", declared_cash=D("5")
            )
            await cash.declare_cash(declaration, db, FINANCE)
            deposit = cash.CashDepositBody(
                store_id="S1",
                business_date="2026-10-01",
                deposit_reference="DEP-1",
                deposited_amount=D("5"),
            )
            await cash.record_deposit(deposit, db, FINANCE)

            missing = cash.CashControlBody(
                store_id="S1", business_date="2026-10-03", declared_cash=D("5")
            )
            with pytest.raises(HTTPException) as error:
                await cash.declare_cash(missing, db, FINANCE)
            assert error.value.status_code == 409

            closed_declaration = cash.CashControlBody(
                store_id="S1", business_date="2026-10-02", declared_cash=D("5")
            )
            with pytest.raises(HTTPException) as error:
                await cash.declare_cash(closed_declaration, db, FINANCE)
            assert error.value.status_code == 409 and "Reopen" in error.value.detail

            closed_deposit = cash.CashDepositBody(
                store_id="S1",
                business_date="2026-10-02",
                deposit_reference="DEP-2",
                deposited_amount=D("5"),
            )
            with pytest.raises(HTTPException) as error:
                await cash.record_deposit(closed_deposit, db, FINANCE)
            assert error.value.status_code == 409 and "Reopen" in error.value.detail

    asyncio.run(go())


# ---- the middleware, before any handler runs ---------------------------------------------------------------------
def _call(monkeypatch, user, path, method="GET"):
    from starlette.requests import Request
    from starlette.responses import PlainTextResponse

    from apps.security import middleware

    async def no_hidden_screen_refresh():
        return None

    monkeypatch.setattr("apps.admin.routes.refresh_hidden_screens", no_hidden_screen_refresh)

    async def fake_user(request, authorization=None):
        return user

    monkeypatch.setattr(middleware, "current_user", fake_user)
    request = Request(
        {
            "type": "http",
            "method": method,
            "path": path,
            "headers": [],
            "query_string": b"",
            "scheme": "http",
            "server": ("t", 80),
            "client": ("c", 1),
        }
    )
    reached = []

    async def call_next(_):
        reached.append(1)
        return PlainTextResponse("ok")

    r = asyncio.run(middleware.ontology_authentication(request, call_next))
    return (
        r.status_code,
        bool(reached),
        (json.loads(r.body)["detail"] if r.status_code != 200 else None),
    )


def test_middleware_does_not_apply_store_path_filter_to_auditors(monkeypatch):
    u = {"user": "a@x", "role": "analyst", "real_role": "analyst"}
    for store in ("S1", "S2"):
        status, reached, _ = _call(monkeypatch, u, f"/api/store-days/{store}/2026-10-01")
        assert status == 200 and reached


def test_retired_store_roles_are_refused_by_middleware(monkeypatch):
    for role in ("store_manager", "store_staff"):
        status, reached, _ = _call(
            monkeypatch,
            {"user": "old-role", "role": role, "real_role": role},
            "/api/store-days/S1/2026-10-01",
        )
        assert status == 403 and not reached


# ---- display name -------------------------------------------------------------------------------------------------
@pytest.mark.parametrize(
    "identity,expected",
    [
        ({"name": "Rajan Adhikari", "email": "rajan@x.com", "username": "rajan"}, "Rajan Adhikari"),
        (
            {"name": "  ", "username": "radhikari", "email": "r@x.com"},
            "radhikari",
        ),  # blank name falls back to the username
        ({"email": "rajan.adhikari@x.com"}, "rajan.adhikari"),  # last resort: the part before the @
        ({}, None),
    ],
)
def test_display_name_prefers_the_persons_name_and_never_replaces_the_audit_identifier(
    identity, expected
):
    assert auth.display_name(identity, identity.get("email")) == expected


def test_me_carries_both_the_name_and_the_email(monkeypatch):
    u = _identity(
        monkeypatch, {"email": "rajan@x.com", "name": "Rajan Adhikari", "role": "finance"}
    )
    assert (
        u["name"] == "Rajan Adhikari" and u["user"] == "rajan@x.com"
    )  # actions are still recorded against the email


# ---- sign out -----------------------------------------------------------------------------------------------------
def _logout(monkeypatch, cookie="abc", upstream_ok=True):
    from starlette.requests import Request

    from apps.security import routes as ri

    calls = []

    class Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, headers=None):
            calls.append((url, headers))
            if not upstream_ok:
                raise ri.httpx.ConnectError("down")
            return type("R", (), {"status_code": 200})()

    monkeypatch.setattr(auth, "ONTOLOGY_AUTH_URL", "http://ontology:8000/api/v1/auth/me")
    monkeypatch.setattr(ri.httpx, "AsyncClient", Client)
    raw = [(b"cookie", f"app_session_id={cookie}".encode())] if cookie else []
    request = Request(
        {
            "type": "http",
            "method": "POST",
            "path": "/api/auth/logout",
            "headers": raw,
            "query_string": b"",
        }
    )
    response = asyncio.run(ri.logout(request, {"user": "a@x", "role": "finance"}))
    return response, calls


def test_logout_ends_the_ontology_session_and_clears_the_shared_cookie(monkeypatch):
    response, calls = _logout(monkeypatch)
    assert json.loads(response.body) == {"success": True, "ontology_session_ended": True}
    assert calls == [("http://ontology:8000/api/v1/auth/logout", {"Cookie": "app_session_id=abc"})]
    cookie = response.headers["set-cookie"]
    assert (
        cookie.startswith("app_session_id=") and "Max-Age=0" in cookie and "Path=/" in cookie
    )  # the browser deletes it


def test_logout_still_signs_the_browser_out_when_ontology_is_down(monkeypatch):
    response, _ = _logout(monkeypatch, upstream_ok=False)
    assert (
        json.loads(response.body)["ontology_session_ended"] is False
        and "Max-Age=0" in response.headers["set-cookie"]
    )
    response, calls = _logout(
        monkeypatch, cookie=None
    )  # no session cookie (for example a bearer-token client): nothing to forward
    assert calls == [] and json.loads(response.body)["success"] is True
