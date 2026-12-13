"""POST /api/chat end to end against an isolated database, with the model mocked."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from decimal import Decimal

import httpx
import main
import pytest
from apps.agents import llm
from apps.assistant import chat, deep_dive
from apps.security import authentication as auth
from apps.security import middleware
from database import get_db
from integrations.ontology import nimbus
from models import AuditEvent, Base, Case
from models import Exception as DBException
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


def make_case(cid, number, store, status="In Review", exposure="50", **extra):
    return Case(
        id=cid,
        case_number=number,
        case_type="Missing tender",
        business_date="2026-10-31",
        store_id=store,
        status=status,
        currency="USD",
        total_exception_amount=Decimal("100"),
        total_exposure=Decimal(exposure),
        **extra,
    )


def make_exception(cid, case_id):
    return DBException(
        id=f"exc-{cid}",
        case_id=case_id,
        exception_type="TRAN_OUT_BAL",
        exception_family="Transaction Audit",
        source_system="POS",
        detection_origin="Test",
        detection_rule_id="T",
        exception_amount=Decimal("100"),
        estimated_exposure=Decimal("50"),
        severity="Low",
        confidence="High",
        close_impact="No",
    )


class Harness:
    def __init__(self, monkeypatch):
        self.monkeypatch = monkeypatch
        self.engine = create_async_engine("sqlite+aiosqlite://", poolclass=StaticPool)
        self.sessions = async_sessionmaker(self.engine, expire_on_commit=False)
        self.user = {"user": "u@example.test", "role": "finance"}
        self.model_reply = (None, {"model": "m", "via": None})
        self.llm_calls = []
        self.seed_rows = []

    async def setup(self):
        async with self.engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
        async with self.sessions() as db:
            db.add_all(self.seed_rows)
            await db.commit()

    async def post(self, body, user=None):
        if user is not None:
            self.user = user

        async def identity():
            return self.user

        async def middleware_identity(_request, _authorization):
            return self.user

        async def get_test_db():
            async with self.sessions() as db:
                yield db

        async def fake_llm(context, history, message, persona=""):
            self.llm_calls.append((context, history, message, persona))
            return self.model_reply

        self.monkeypatch.setattr(middleware, "current_user", middleware_identity)
        self.monkeypatch.setitem(main.app.dependency_overrides, auth.current_user, identity)
        self.monkeypatch.setitem(main.app.dependency_overrides, get_db, get_test_db)
        self.monkeypatch.setattr(llm, "chat_with_meta", fake_llm)
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main.app), base_url="http://test"
        ) as client:
            return await client.post("/api/chat", json=body)

    async def audits(self):
        async with self.sessions() as db:
            return (
                (await db.execute(select(AuditEvent).where(AuditEvent.event_type == "CHAT_RUN")))
                .scalars()
                .all()
            )


def run(monkeypatch, seed, scenario):
    async def go():
        h = Harness(monkeypatch)
        h.seed_rows = seed
        await h.setup()
        try:
            return await scenario(h)
        finally:
            await h.engine.dispose()

    return asyncio.run(go())


def seed_two_stores():
    return [
        make_case("c1", "ZA-20261031-0001", "S1"),
        make_exception("1", "c1"),
        make_case("c2", "ZA-20261031-0002", "S2", exposure="900"),
        make_exception("2", "c2"),
    ]


# ---- request validation and auth ---------------------------------------------------------------


@pytest.mark.parametrize("message", ["", "   ", "\n\t "])
def test_blank_message_is_400(monkeypatch, message):
    async def s(h):
        r = await h.post({"message": message})
        assert r.status_code == 400
        assert h.llm_calls == []

    run(monkeypatch, [], s)


def test_message_length_limit(monkeypatch):
    async def s(h):
        assert (await h.post({"message": "a" * 4001})).status_code == 422
        assert (await h.post({"message": "hello " + "a" * 3994})).status_code == 200

    run(monkeypatch, [], s)


def test_history_limits_and_roles(monkeypatch):
    turn = {"role": "user", "content": "x"}

    async def s(h):
        assert (
            await h.post({"message": "status update", "history": [turn] * 11})
        ).status_code == 422
        assert (
            await h.post({"message": "status update", "history": [turn] * 10})
        ).status_code == 200
        bad = {"role": "system", "content": "x"}
        assert (await h.post({"message": "status update", "history": [bad]})).status_code == 422
        long = {"role": "user", "content": "a" * 4001}
        assert (await h.post({"message": "status update", "history": [long]})).status_code == 422
        assert (await h.post({"message": "status update", "case_id": "x" * 37})).status_code == 422
        assert (await h.post({})).status_code == 422

    run(monkeypatch, [], s)


@pytest.mark.parametrize(
    "role,status",
    [("finance", 200), ("analyst", 200), ("admin", 200), ("viewer", 403), ("it", 403)],
)
def test_role_gating(monkeypatch, role, status):
    async def s(h):
        r = await h.post({"message": "status update"}, user={"user": "u@x", "role": role})
        assert r.status_code == status
        assert (len(h.llm_calls) == 1) == (status == 200)
        assert (len(await h.audits()) == 1) == (status == 200)

    run(monkeypatch, [], s)


def test_unauthenticated_request_is_rejected(monkeypatch):
    async def go():
        monkeypatch.undo()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=main.app), base_url="http://test"
        ) as client:
            return await client.post("/api/chat", json={"message": "status update"})

    assert asyncio.run(go()).status_code in (401, 403, 503)


# ---- rule answers end to end -------------------------------------------------------------------


def test_response_shape_and_portfolio_answers(monkeypatch):
    async def s(h):
        body = (await h.post({"message": "What needs my decision?"})).json()
        assert set(body) >= {"answer", "source", "sources", "followups", "proposed_actions"}
        assert body["source"] == "rules"
        assert "2 case(s) are waiting" in body["answer"]
        assert {x["href"] for x in body["sources"]} == {"/cases/c1", "/cases/c2"}
        assert body["proposed_actions"] == []
        assert isinstance(body["followups"], list)
        # biggest exposure first
        assert body["sources"][0]["id"] == "c2"
        summary = (await h.post({"message": "Give me a summary"})).json()
        assert "**2 cases.**" in summary["answer"]
        assert "USD 200.00 open amount" in summary["answer"]

    run(monkeypatch, seed_two_stores(), s)


def test_snoozed_cases_do_not_count_as_needing_decision(monkeypatch):
    future = datetime.now(UTC) + timedelta(days=3)
    seed = [make_case("c1", "ZA-20261031-0001", "S1", snoozed_until=future)]

    async def s(h):
        body = (await h.post({"message": "what needs my decision"})).json()
        assert "Nothing is waiting" in body["answer"]

    run(monkeypatch, seed, s)


def test_case_scope_via_case_id(monkeypatch):
    async def s(h):
        body = (await h.post({"message": "What is the exposure?", "case_id": "c1"})).json()
        assert "ZA-20261031-0001" in body["answer"]
        assert "USD 50.00" in body["answer"]
        assert body["sources"][0]["href"] == "/cases/c1"
        assert [a["id"] for a in body["proposed_actions"]] == ["investigate"]
        assert body["proposed_actions"][0]["path"] == "/api/cases/c1/investigate"
        ev = (await h.post({"message": "how complete is the evidence", "case_id": "c1"})).json()
        assert "Evidence completeness" in ev["answer"]
        nxt = (await h.post({"message": "what should I do next", "case_id": "c1"})).json()
        assert "no recommendation yet" in nxt["answer"]

    run(monkeypatch, seed_two_stores(), s)


def test_case_reference_in_message_selects_that_case(monkeypatch):
    async def s(h):
        body = (await h.post({"message": "What is the exposure of za-20261031-0002?"})).json()
        assert "ZA-20261031-0002" in body["answer"]
        assert "USD 900.00" in body["answer"]
        # a mentioned reference wins over a conflicting case_id
        both = (await h.post({"message": "exposure for ZA-20261031-0002", "case_id": "c1"})).json()
        assert "ZA-20261031-0002" in both["answer"]

    run(monkeypatch, seed_two_stores(), s)


def test_unknown_case_id_falls_back_to_portfolio_context(monkeypatch):
    async def s(h):
        body = (await h.post({"message": "Why did this happen?", "case_id": "nope"})).json()
        assert "Which case do you mean?" in body["answer"]
        assert body["proposed_actions"] == []

    run(monkeypatch, seed_two_stores(), s)


def test_vague_reference_without_case_context(monkeypatch):
    async def s(h):
        body = (await h.post({"message": "should I approve this?"})).json()
        assert "Which case do you mean?" in body["answer"]
        assert body["sources"]

    run(monkeypatch, seed_two_stores(), s)


def test_ontology_exception_type_question(monkeypatch):
    async def s(h):
        body = (await h.post({"message": "what evidence does tran out bal need?"})).json()
        assert "TRAN_OUT_BAL" in body["answer"]
        assert body["sources"][0]["type"] == "ontology"
        assert body["proposed_actions"] == []

    run(monkeypatch, [], s)


# ---- store scope -------------------------------------------------------------------------------

SCOPED = {"user": "m@x", "role": "finance", "store_scoped": True, "stores": ["S1"]}


def test_scoped_user_cannot_read_another_stores_case_by_id(monkeypatch):
    async def s(h):
        body = (await h.post({"message": "exposure", "case_id": "c2"}, user=SCOPED)).json()
        assert "ZA-20261031-0002" not in body["answer"]
        assert "900" not in body["answer"]
        assert body["proposed_actions"] == []
        ctx, *_ = h.llm_calls[-1]
        assert "selected_case" not in ctx

    run(monkeypatch, seed_two_stores(), s)


def test_scoped_user_cannot_read_another_stores_case_by_reference(monkeypatch):
    async def s(h):
        body = (
            await h.post({"message": "exposure of ZA-20261031-0002", "case_id": "c1"}, user=SCOPED)
        ).json()
        ctx, *_ = h.llm_calls[-1]
        assert "mentioned_cases" not in ctx
        assert ctx["selected_case"]["id"] == "c1"
        assert "900" not in body["answer"]
        assert [a["path"] for a in body["proposed_actions"]] == ["/api/cases/c1/investigate"]

    run(monkeypatch, seed_two_stores(), s)


def test_scoped_user_portfolio_excludes_other_stores(monkeypatch):
    async def s(h):
        body = (await h.post({"message": "what needs my decision"}, user=SCOPED)).json()
        assert "1 case(s)" in body["answer"]
        assert [x["id"] for x in body["sources"]] == ["c1"]
        ctx, *_ = h.llm_calls[-1]
        assert ctx["cases_by_status"] == {"In Review": 1}

    run(monkeypatch, seed_two_stores(), s)


# ---- LLM path ----------------------------------------------------------------------------------


def test_model_text_is_used_and_labelled_llm(monkeypatch):
    async def s(h):
        h.model_reply = ("Two cases need a decision.", {"model": "m"})
        body = (await h.post({"message": "What needs my decision?", "persona": "finance"})).json()
        assert body["answer"] == "Two cases need a decision."
        assert body["source"] == "llm"
        assert body["sources"] and body["followups"]  # rule grounding is kept
        _ctx, history, message, persona = h.llm_calls[0]
        assert message == "What needs my decision?" and persona == "finance" and history == []

    run(monkeypatch, seed_two_stores(), s)


def test_history_is_passed_to_the_model(monkeypatch):
    async def s(h):
        hist = [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}]
        await h.post({"message": "status update", "history": hist})
        assert h.llm_calls[0][1] == hist

    run(monkeypatch, [], s)


def test_message_is_stripped_before_use(monkeypatch):
    async def s(h):
        await h.post({"message": "  status update  "})
        assert h.llm_calls[0][2] == "status update"

    run(monkeypatch, [], s)


def test_model_none_falls_back_to_rules(monkeypatch):
    async def s(h):
        h.model_reply = (None, {"model": "m"})
        body = (await h.post({"message": "give me a summary"})).json()
        assert body["source"] == "rules"
        assert "**2 cases.**" in body["answer"]

    run(monkeypatch, seed_two_stores(), s)


@pytest.mark.parametrize(
    "text",
    [
        "Request the receipt from the store.",
        "Ask the store to provide the missing source records.",
        "Please obtain the evidence first.",
    ],
)
def test_model_text_delegating_evidence_is_rejected(monkeypatch, text):
    async def s(h):
        h.model_reply = (text, {"model": "m"})
        body = (await h.post({"message": "give me a summary"})).json()
        assert body["source"] == "rules"
        assert text not in body["answer"]
        # the run still counts as a model answer for the audit record
        assert (await h.audits())[0].after_state["ok"] is True

    run(monkeypatch, seed_two_stores(), s)


# ---- CHAT_RUN audit ----------------------------------------------------------------------------


def test_chat_run_audit_has_metrics_and_no_question_or_answer(monkeypatch):
    question = "SECRET-QUESTION about what needs my decision"
    reply = "SECRET-ANSWER text"

    async def s(h):
        h.model_reply = (reply, {"model": "m1", "via": "api", "input_tokens": 3})
        await h.post(
            {
                "message": question,
                "case_id": "c1",
                "history": [{"role": "user", "content": "SECRET-HISTORY"}],
            }
        )
        events = await h.audits()
        assert len(events) == 1
        ev = events[0]
        after = ev.after_state
        assert after["ok"] is True
        assert after["case_scoped"] is True
        assert after["history_turns"] == 1
        assert isinstance(after["latency_ms"], int) and after["latency_ms"] >= 0
        assert after["model"] == "m1" and after["input_tokens"] == 3
        assert ev.actor == "nimbus-assistant"
        assert ev.object_id == "c1"
        blob = repr((ev.action_description, ev.before_state, after))
        for secret in ("SECRET-QUESTION", "SECRET-ANSWER", "SECRET-HISTORY"):
            assert secret not in blob

    run(monkeypatch, seed_two_stores(), s)


def test_chat_run_audit_for_portfolio_rules_answer(monkeypatch):
    async def s(h):
        await h.post({"message": "status update"})
        ev = (await h.audits())[0]
        assert ev.after_state["ok"] is False
        assert ev.after_state["case_scoped"] is False
        assert ev.after_state["history_turns"] == 0
        assert ev.object_id == "none"
        assert "from rules" in ev.action_description

    run(monkeypatch, [], s)


def test_audit_write_failure_never_blocks_the_answer(monkeypatch):
    def boom(*_a, **_k):
        raise RuntimeError("audit down")

    async def s(h):
        monkeypatch.setattr(nimbus, "audit", boom)
        r = await h.post({"message": "give me a summary"})
        assert r.status_code == 200
        assert "**2 cases.**" in r.json()["answer"]
        assert await h.audits() == []

    run(monkeypatch, seed_two_stores(), s)


def test_context_builder_is_called_with_the_user_and_message(monkeypatch):
    seen = {}

    async def fake_context(_db, case_id, message, user):
        seen.update(case_id=case_id, message=message, user=user["role"])
        return {"needs_decision": [], "cases_by_status": {}, "connectors": []}

    async def s(h):
        monkeypatch.setattr(chat, "build_context", fake_context)
        await h.post({"message": " status update ", "case_id": "c9"})
        assert seen == {"case_id": "c9", "message": "status update", "user": "finance"}

    run(monkeypatch, [], s)


# ---- proposed actions --------------------------------------------------------------------------


@pytest.mark.parametrize("status", ["Resolving", "Pending Validation", "Closed"])
def test_no_investigation_offered_for_settled_cases(monkeypatch, status):
    seed = [make_case("c1", "ZA-20261031-0001", "S1", status=status), make_exception("1", "c1")]

    async def s(h):
        body = (await h.post({"message": "exposure", "case_id": "c1"})).json()
        assert body["proposed_actions"] == []

    run(monkeypatch, seed, s)


def test_no_investigation_offered_without_exceptions(monkeypatch):
    seed = [make_case("c1", "ZA-20261031-0001", "S1")]

    async def s(h):
        body = (await h.post({"message": "exposure", "case_id": "c1"})).json()
        assert body["proposed_actions"] == []

    run(monkeypatch, seed, s)


@pytest.mark.parametrize("role,offered", [("finance", True), ("analyst", True), ("admin", True)])
def test_investigation_offered_to_permitted_roles(monkeypatch, role, offered):
    async def s(h):
        body = (
            await h.post(
                {"message": "exposure", "case_id": "c1"}, user={"user": "u@x", "role": role}
            )
        ).json()
        assert bool(body["proposed_actions"]) is offered
        action = body["proposed_actions"][0]
        assert action["method"] == "POST" and action["href"] == "/cases/c1"
        assert "Nothing is approved" in action["description"]

    run(monkeypatch, seed_two_stores(), s)


@pytest.mark.parametrize("role,persona", [("finance", "finance"), ("analyst", ""), ("admin", "")])
def test_persona_comes_from_the_users_own_role_not_the_request(monkeypatch, role, persona):
    async def s(h):
        # A client that still sends a persona cannot choose a different perspective.
        r = await h.post(
            {"message": "status update", "persona": "it"}, user={"user": "u@x", "role": role}
        )
        assert r.status_code == 200
        assert h.llm_calls[0][3] == persona

    run(monkeypatch, [], s)


# ---- saved replies for small talk ----------------------------------------------------------------


@pytest.mark.parametrize(
    "message",
    ["hi", "Hello!", "hey", "Good morning", "hello nexus", "thanks", "Thank you!", "bye"],
)
def test_small_talk_is_answered_without_a_model_call_or_context(monkeypatch, message):
    async def s(h):
        async def boom(*_a, **_k):
            raise AssertionError("context must not be built for small talk")

        monkeypatch.setattr(chat, "build_context", boom)
        r = await h.post({"message": message})
        assert r.status_code == 200
        body = r.json()
        assert body["source"] == "cache"
        assert body["proposed_actions"] == []
        assert body["answer"]
        assert h.llm_calls == []

    run(monkeypatch, [], s)


def test_small_talk_is_still_recorded_without_the_text(monkeypatch):
    async def s(h):
        await h.post({"message": "hello there"})
        (event,) = await h.audits()
        dump = json.dumps(event.after_state, default=str)
        assert "cache" in dump
        assert "hello there" not in dump

    run(monkeypatch, [], s)


@pytest.mark.parametrize(
    "message",
    ["hi, what needs my decision?", "hello there, why did this happen", "thanks, now the exposure"],
)
def test_a_question_that_starts_with_a_greeting_still_reaches_the_model(monkeypatch, message):
    async def s(h):
        r = await h.post({"message": message})
        assert r.json()["source"] != "cache"
        assert len(h.llm_calls) == 1

    run(monkeypatch, [], s)


# ---- documentation ---------------------------------------------------------------------------------


def test_how_to_question_is_answered_from_the_documentation_without_a_model(monkeypatch):
    async def s(h):
        r = await h.post({"message": "How are net sales calculated?"})
        body = r.json()
        assert body["source"] == "rules"
        assert "Sales, returns and net sales" in body["answer"]
        sources = [x for x in body["sources"] if x["type"] == "doc"]
        assert sources and sources[0]["href"].startswith("/user-guide")

    run(monkeypatch, [], s)


def test_the_model_receives_matching_documentation_in_its_context(monkeypatch):
    async def s(h):
        h.model_reply = ("**Net sales** are sales plus returns.", {"model": "m", "via": "x"})
        r = await h.post({"message": "how are net sales calculated"})
        body = r.json()
        context = h.llm_calls[0][0]
        assert context["documentation"][0]["title"]
        assert len(context["documentation"][0]["text"]) <= 905
        assert body["source"] == "llm"
        assert body["sources"] and body["sources"][0]["type"] == "doc"

    run(monkeypatch, [], s)


def test_unrelated_question_carries_no_documentation(monkeypatch):
    async def s(h):
        await h.post({"message": "why is the sky blue"})
        assert "documentation" not in h.llm_calls[0][0]

    run(monkeypatch, [], s)


def test_data_questions_still_use_the_data_not_the_documentation(monkeypatch):
    async def s(h):
        r = await h.post({"message": "what needs my decision?"})
        assert not any(x["type"] == "doc" for x in r.json()["sources"])

    run(monkeypatch, seed_two_stores(), s)


# ---- deep dive -----------------------------------------------------------------------------------


def test_broad_question_uses_parallel_readers_then_one_answer(monkeypatch):
    async def s(h):
        h.model_reply = ("**Deep answer**", {"model": "m", "via": "x"})
        r = await h.post({"message": "Give me a deep dive on all open cases"})
        body = r.json()
        assert body["source"] == "llm" and body["answer"] == "**Deep answer**"
        readers = body["deep_dive"]["readers"]
        assert readers >= 2
        assert len(h.llm_calls) == readers + 1
        assert "reader_notes" in h.llm_calls[-1][0]
        (event,) = await h.audits()
        assert event.after_state["deep_dive_readers"] == readers

    run(monkeypatch, seed_two_stores(), s)


def test_ordinary_question_stays_a_single_model_call(monkeypatch):
    async def s(h):
        h.model_reply = ("**Plain answer**", {"model": "m", "via": "x"})
        r = await h.post({"message": "what needs my decision?"})
        assert "deep_dive" not in r.json()
        assert len(h.llm_calls) == 1
        (event,) = await h.audits()
        assert event.after_state["deep_dive_readers"] == 0

    run(monkeypatch, seed_two_stores(), s)


def test_deep_dive_falls_back_to_rules_when_no_model_answers(monkeypatch):
    async def s(h):
        r = await h.post({"message": "deep dive on all open cases"})
        body = r.json()
        assert r.status_code == 200 and body["source"] == "rules"
        assert "deep_dive" not in body

    run(monkeypatch, seed_two_stores(), s)


def test_deep_dive_readers_respect_store_scope(monkeypatch):
    async def s(h):
        h.model_reply = ("**Scoped**", {"model": "m", "via": "x"})
        await h.post({"message": "deep dive on all open cases"}, user=SCOPED)
        seen = json.dumps([c[0] for c in h.llm_calls], default=str)
        assert "ZA-20261031-0001" in seen
        assert "ZA-20261031-0002" not in seen

    run(monkeypatch, seed_two_stores(), s)


def test_deep_dive_loads_at_most_the_case_limit_and_skips_closed_cases(monkeypatch):
    async def s(h):
        async with h.sessions() as db:
            wide = await deep_dive.wide_cases(db, {"user": "u", "role": "finance"})
        numbers = [c["case_number"] for c in wide]
        assert len(wide) == deep_dive.WIDE_CASE_LIMIT
        assert "CLOSED-1" not in numbers
        assert Decimal(wide[0]["loss_exposure"]) == Decimal("999")

    seed = [
        make_case(f"c{i}", f"N-{i}", f"S{i % 5}") for i in range(deep_dive.WIDE_CASE_LIMIT + 10)
    ]
    seed += [make_case("cz", "CLOSED-1", "S1", status="Closed", exposure="5000")]
    seed += [make_case("cbig", "BIG-1", "S2", exposure="999")]
    run(monkeypatch, seed, s)


def test_deep_dive_on_a_case_splits_the_case_not_the_portfolio(monkeypatch):
    async def s(h):
        h.model_reply = ("**Case deep dive**", {"model": "m", "via": "x"})
        r = await h.post({"message": "do a full review of this case", "case_id": "c1"})
        body = r.json()
        assert body["deep_dive"]["readers"] == 2
        reader_contexts = [c[0] for c in h.llm_calls[:-1]]
        assert all("cases" not in c for c in reader_contexts)
        assert [a["id"] for a in body["proposed_actions"]] == ["investigate"]

    run(monkeypatch, seed_two_stores(), s)


def test_a_failing_deep_dive_is_not_retried_as_a_single_call(monkeypatch):
    async def s(h):
        r = await h.post({"message": "deep dive on all open cases"})
        assert r.json()["source"] == "rules"
        reader_calls = len(h.llm_calls)
        assert reader_calls >= 2
        assert all(c[2].startswith("You are one of several readers") for c in h.llm_calls)
        (event,) = await h.audits()
        assert event.after_state["deep_dive_readers"] == 0
        assert event.after_state["deep_dive_attempted_readers"] == reader_calls

    run(monkeypatch, seed_two_stores(), s)


def test_a_greeting_never_starts_a_deep_dive(monkeypatch):
    async def s(h):
        r = await h.post({"message": "hello"})
        assert r.json()["source"] == "cache"
        assert h.llm_calls == []

    run(monkeypatch, seed_two_stores(), s)


# ---- dynamic follow-ups --------------------------------------------------------------------------


def test_followups_come_from_the_model_and_the_tag_never_reaches_the_user(monkeypatch):
    async def s(h):
        h.model_reply = (
            "**Direct.**\n\n- a\n\n[[followups]] Which store is worst? | Is the SLA at risk?",
            {"model": "m", "via": "x"},
        )
        body = (await h.post({"message": "what needs my decision?"})).json()
        assert body["followups"][:2] == ["Which store is worst?", "Is the SLA at risk?"]
        assert "[[" not in body["answer"] and "followups" not in body["answer"].lower()

    run(monkeypatch, seed_two_stores(), s)


def test_followups_skip_questions_already_asked_in_the_conversation(monkeypatch):
    async def s(h):
        h.model_reply = (
            "Answer.\n[[followups]] What is the exposure? | Who owns it?",
            {"model": "m", "via": "x"},
        )
        history = [
            {"role": "user", "content": "What is the exposure?"},
            {"role": "assistant", "content": "x"},
        ]
        body = (await h.post({"message": "next", "history": history})).json()
        assert "What is the exposure?" not in body["followups"]
        assert "Who owns it?" in body["followups"]

    run(monkeypatch, seed_two_stores(), s)


def test_rule_answers_also_avoid_repeating_suggestions(monkeypatch):
    async def s(h):
        body = (await h.post({"message": "what needs my decision?"})).json()
        assert "What needs my decision?" not in body["followups"]
        assert len(body["followups"]) == 3

    run(monkeypatch, seed_two_stores(), s)


def test_deep_dive_notes_do_not_carry_followup_tags_into_the_final_call(monkeypatch):
    async def s(h):
        h.model_reply = ("- fact\n[[followups]] Why? | Who?", {"model": "m", "via": "x"})
        body = (await h.post({"message": "deep dive on all open cases"})).json()
        notes = h.llm_calls[-1][0]["reader_notes"]
        assert all("[[" not in n["notes"] for n in notes)
        assert body["followups"][:2] == ["Why?", "Who?"]

    run(monkeypatch, seed_two_stores(), s)
