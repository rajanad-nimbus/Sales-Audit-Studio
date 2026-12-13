"""Export synthetic case activity without raw tool arguments or unrelated cases."""

import asyncio
import json
import os
from pathlib import Path

from database import async_session
from sqlalchemy import select

from apps.audit.models import AuditEvent
from apps.cases.evidence import specialist_activity
from apps.cases.models import Case, Recommendation
from apps.development.scenario_expectations import (
    compare_scenario_result,
    scenario_comparison_result,
    scenario_expectations,
    scenario_run_diagnostics,
)


async def main():
    async with async_session() as db:
        cases = (
            (
                await db.execute(
                    select(Case)
                    .where(
                        Case.case_number.like("DEMO-SC-%"),
                        select(AuditEvent.id)
                        .where(
                            AuditEvent.case_id == Case.id,
                            AuditEvent.event_type == "DEMO_SCENARIO_CREATED",
                            AuditEvent.actor == "demo.seed",
                        )
                        .exists(),
                    )
                    .order_by(Case.case_number)
                )
            )
            .scalars()
            .all()
        )
        recommendations = (
            (
                await db.execute(
                    select(Recommendation)
                    .where(Recommendation.case_id.in_([case.id for case in cases]))
                    .order_by(Recommendation.created_at, Recommendation.id)
                )
            )
            .scalars()
            .all()
            if cases
            else []
        )
        recommendations_by_case = {}
        for recommendation in recommendations:
            recommendations_by_case[recommendation.case_id] = recommendation
        data = []
        for case in cases:
            events = (
                (
                    await db.execute(
                        select(AuditEvent)
                        .where(
                            AuditEvent.case_id == case.id,
                            AuditEvent.event_type.in_(
                                [
                                    "DEMO_SCENARIO_CREATED",
                                    "SPECIALIST_ROUTING_PLAN",
                                    "SPECIALIST_AGENT_RUN",
                                    "AGENT_RUN",
                                    "AGENT_EVIDENCE_FALLBACK",
                                    "INVESTIGATION_COMPLETED",
                                ]
                            ),
                        )
                        .order_by(AuditEvent.seq, AuditEvent.created_at, AuditEvent.id)
                    )
                )
                .scalars()
                .all()
            )
            creation = next((e for e in events if e.event_type == "DEMO_SCENARIO_CREATED"), None)
            scenario_id = (creation.after_state or {}).get("scenario_id") if creation else None
            comparison_result, comparison_source = scenario_comparison_result(events)
            recommendation = recommendations_by_case.get(case.id)
            data.append(
                {
                    "case_number": case.case_number,
                    "case_id": case.id,
                    "investigation_status": case.investigation_status,
                    "actual_recommendation_action": (
                        recommendation.action_class if recommendation else None
                    ),
                    "scenario": scenario_id,
                    "expected": scenario_expectations(scenario_id),
                    "comparison_source": comparison_source,
                    "run_diagnostics": scenario_run_diagnostics(events),
                    "expectation_review": compare_scenario_result(
                        scenario_id,
                        comparison_result,
                        actual_investigation_status=case.investigation_status,
                        actual_recommendation_action=(
                            recommendation.action_class if recommendation else None
                        ),
                        state_evaluated=comparison_result is not None,
                    ),
                    "events": [
                        {
                            "event_type": e.event_type,
                            "agent_run_id": (e.after_state or {}).get("agent_run_id")
                            if isinstance(e.after_state, dict)
                            else None,
                            "investigation_id": (e.after_state or {}).get("investigation_id")
                            if isinstance(e.after_state, dict)
                            else None,
                            "actor": e.actor,
                            "description": e.action_description,
                            "created_at": e.created_at.isoformat(),
                            "activity": specialist_activity(e),
                        }
                        for e in events
                    ],
                }
            )
        destination = (
            Path(os.getenv("NIMBUS_EXPORT_DIR", str(Path(__file__).parents[3] / "exports")))
            / "demo-agent-activity.json"
        )
        temporary = destination.with_suffix(".json.tmp")
        temporary.write_text(json.dumps({"synthetic": True, "cases": data}, indent=2) + "\n")
        temporary.replace(destination)
        print(f"Exported {len(cases)} synthetic cases to {destination}")


if __name__ == "__main__":
    asyncio.run(main())
