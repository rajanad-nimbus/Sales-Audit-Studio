import asyncio

from apps.jobs import health
from apps.system.routes import health_check


class HealthDatabase:
    def __init__(self):
        self.executed = []

    async def execute(self, statement):
        self.executed.append(statement)


def quiet_pipeline(monkeypatch, **over):
    figures = {
        "queue_by_kind": {},
        "oldest_pending_seconds": None,
        "running": 0,
        "workers_alive": 0,
        "failed": 0,
        "found_by_sweep": 0,
        **over,
    }

    async def pipeline_figures(_db, now=None):
        return figures

    monkeypatch.setattr(health, "pipeline_figures", pipeline_figures)


def test_public_health_response_exposes_only_database_availability(monkeypatch):
    quiet_pipeline(monkeypatch)

    async def run():
        db = HealthDatabase()

        response = await health_check(db)

        assert response == {"status": "healthy", "database": "healthy"}
        assert len(db.executed) == 1

    asyncio.run(run())


def test_public_health_response_says_degraded_without_saying_why(monkeypatch):
    quiet_pipeline(monkeypatch, failed=3, oldest_pending_seconds=7200)

    response = asyncio.run(health_check(HealthDatabase()))

    assert response == {"status": "degraded", "database": "healthy"}
