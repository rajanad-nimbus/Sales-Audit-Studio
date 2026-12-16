"""Shared test fixtures."""

import asyncio
import os
import sys
from types import ModuleType, SimpleNamespace

import pytest
from models import Base
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool


def pytest_configure():
    # `.env` opts local app runs into a development auth bypass. Tests should exercise
    # verified identity behavior unless a test explicitly opts into the bypass.
    os.environ["NIMBUS_DEV_AUTH_BYPASS"] = "0"


@pytest.fixture
def claude_sdk_stub(monkeypatch):
    """Provide the small SDK surface used by unit tests when the private SDK isn't installed."""
    sdk = ModuleType("claude_agent_sdk")

    def tool(name, _description, _input_schema):
        def decorate(handler):
            handler.name = name
            handler.handler = handler
            return handler

        return decorate

    class ResultMessage:
        def __init__(self, **values):
            vars(self).update(values)

    class AssistantMessage:
        def __init__(self, **values):
            vars(self).update(values)

    class TextBlock:
        def __init__(self, **values):
            vars(self).update(values)

    sdk.tool = tool
    sdk.ResultMessage = ResultMessage
    sdk.AssistantMessage = AssistantMessage
    sdk.TextBlock = TextBlock
    sdk.ClaudeAgentOptions = lambda **values: SimpleNamespace(**values)
    sdk.create_sdk_mcp_server = lambda name, tools: SimpleNamespace(name=name, tools=tools)
    sdk.query = None
    monkeypatch.setitem(sys.modules, "claude_agent_sdk", sdk)
    return sdk


@pytest.fixture
def offline_investigation(monkeypatch):
    """Run case investigations without the model: deterministic evidence and outcome only.

    For tests of flows that investigate as a side effect; the model itself is tested elsewhere.
    """
    from apps.agents import investigation_service

    async def nothing(*_args, **_kwargs):
        return None

    monkeypatch.setattr(investigation_service.investigator, "run", nothing)
    monkeypatch.setattr(investigation_service.llm, "narrate", nothing)


@pytest.fixture(autouse=True)
def middleware_database(monkeypatch, tmp_path_factory):
    """Give middleware tests an isolated DB that is safe across their separate asyncio.run loops."""
    from apps.admin import routes as admin_routes
    from apps.security import middleware

    database_dir = tmp_path_factory.mktemp("middleware-db")
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{database_dir / 'middleware.sqlite'}", poolclass=NullPool
    )
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def create_schema():
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

    asyncio.run(create_schema())
    monkeypatch.setattr(middleware, "async_session", sessions)
    # Authentication refreshes the configurable screen list through the admin module's
    # independently imported session factory. Keep that read on the same isolated test DB.
    monkeypatch.setattr(admin_routes, "async_session", sessions)
    yield
    asyncio.run(engine.dispose())


@pytest.fixture(autouse=True)
def current_audit_pipeline(monkeypatch):
    """Tests written for the in-process pipeline keep it; jobs-mode tests set the option.

    The shipped default is "jobs" (see test_pipeline_parity.py); the in-process path stays
    covered until it is removed.
    """
    from apps.system import options

    monkeypatch.setattr(options, "DEFAULT_AUDIT_PIPELINE", "current")


@pytest.fixture(autouse=True)
def install_controls(monkeypatch):
    """Stand in for an approved Ontology Studio release.

    Audit rules exist only in the ontology, so every test starts with a release that defines the policy
    limits and no rules. A test installs rules with ``install_controls(total_rules=[...])`` or the
    unavailable case with ``install_controls(None)``.
    """
    from decimal import Decimal

    from integrations.ontology import audit_controls as ac
    from integrations.ontology.ontology_integration import integration

    state: dict = {}

    def install(
        controls="default",
        *,
        total_rules=(),
        transaction_rules=(),
        register_event_rules=None,
        transaction_count_rules=(),
        autonomy="1000",
        timing="250",
        currency="USD",
    ):
        if register_event_rules is None:
            from integrations.ontology.audit_controls import RegisterEventRule

            register_event_rules = (
                RegisterEventRule(
                    id="test-no-sale-threshold",
                    name="No Sale count threshold",
                    event_type="no_sale",
                    error_code="NOSALE_EXCESS",
                    balance_level="Register",
                    comparison="GT",
                    threshold=5,
                ),
            )
        state["controls"] = (
            None
            if controls is None
            else ac.AuditControls(
                release_id=1,
                total_rules=tuple(total_rules),
                transaction_rules=tuple(transaction_rules),
                register_event_rules=tuple(register_event_rules),
                transaction_count_rules=tuple(transaction_count_rules),
                limits={
                    "autonomy_limit": Decimal(autonomy),
                    "timing_autonomy_limit": Decimal(timing),
                },
                limit_currency=currency,
            )
        )

    def audit_controls():
        if state["controls"] is None:
            raise ac.AuditRulesUnavailable("No approved ontology release has been loaded")
        return state["controls"]

    monkeypatch.setattr(integration, "audit_controls", audit_controls)
    install()
    return install
