"""Workers load the approved rule release themselves; a job without rules waits and retries (ticket 17)."""

import asyncio
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

from apps.jobs import worker
from apps.jobs.queue import MAX_RETRIES, is_transient, scrub_error
from integrations.ontology.audit_controls import AuditRulesUnavailable

NOW = datetime(2026, 12, 13, 12, 0, tzinfo=UTC)


class FakeIntegration:
    """Stands in for the per-process ontology integration."""

    def __init__(self, *, configured=True, loads=True, checked=None):
        self.configured, self.loads, self.last_checked_at = configured, loads, checked
        self.has_release, self.release_id, self.refreshes = False, None, 0

    async def refresh(self):
        self.refreshes += 1
        self.last_checked_at = NOW
        if self.loads:
            self.has_release, self.release_id = True, 23


def test_rules_unavailable_is_retried_not_failed_at_once():
    error = AuditRulesUnavailable("No approved ontology release has been loaded")
    assert is_transient(error)
    assert "Waiting for the approved Sales Audit rules" in scrub_error(error)
    assert MAX_RETRIES >= 1


def test_other_errors_still_fail_at_once():
    assert not is_transient(ValueError("bad data"))


def test_a_worker_with_no_release_loads_one_before_the_job():
    target = FakeIntegration()
    assert asyncio.run(worker.ensure_rules(target, now=NOW)) is True
    assert target.refreshes == 1 and target.release_id == 23


def test_a_worker_that_already_has_the_release_does_not_refresh():
    target = FakeIntegration()
    target.has_release = True
    assert asyncio.run(worker.ensure_rules(target, now=NOW)) is True
    assert target.refreshes == 0


def test_an_unreachable_studio_is_not_hit_for_every_job():
    target = FakeIntegration(loads=False)
    assert asyncio.run(worker.ensure_rules(target, now=NOW)) is False
    assert asyncio.run(worker.ensure_rules(target, now=NOW + timedelta(seconds=5))) is False
    assert target.refreshes == 1  # the second call is inside the recheck window
    later = NOW + timedelta(seconds=worker.RULES_RECHECK_SECONDS + 1)
    assert asyncio.run(worker.ensure_rules(target, now=later)) is False
    assert target.refreshes == 2


def test_an_unconfigured_worker_never_calls_studio():
    target = FakeIntegration(configured=False)
    assert asyncio.run(worker.ensure_rules(target, now=NOW)) is False
    assert target.refreshes == 0


def test_the_job_loop_asks_for_rules_before_running_a_real_job(monkeypatch):
    """run_once loads rules first for a real job kind, but not for the demo kind."""
    calls = []

    async def fake_ensure(*_args, **_kwargs):
        calls.append("ensure")
        return True

    async def fake_run_job(*_args, **_kwargs):
        calls.append("run")

    async def fake_pipeline(_db):
        return "jobs"

    class Session:
        async def __aenter__(self):
            return object()

        async def __aexit__(self, *_exc):
            return False

    monkeypatch.setattr(worker, "ensure_rules", fake_ensure)
    monkeypatch.setattr(worker, "run_job", fake_run_job)
    monkeypatch.setattr(worker, "audit_pipeline", fake_pipeline)
    monkeypatch.setattr(worker, "renew_lease", lambda *_a, **_k: None)

    for kind, expected in (("audit", ["ensure", "run"]), ("demo", ["run"])):
        calls.clear()
        monkeypatch.setattr(worker, "claim", lambda _db, _w, limit, kind=kind: _claim(kind))
        assert asyncio.run(worker.run_once(Session, "w1")) is True
        assert calls == expected


async def _claim(kind):
    job = SimpleNamespace(
        kind=kind, id="j1", attempts=0, store_id="9801", business_date="2026-12-07"
    )
    return [job]
