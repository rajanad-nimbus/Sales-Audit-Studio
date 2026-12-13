"""Nexus proposes actions; it never runs them, and proposes only what the user's role may do."""

from apps.assistant.routes import proposed_actions

CASE = {
    "id": "case-1",
    "case_number": "CASE-1",
    "status": "In Review",
    "exceptions": [{"type": "MISSING_TENDER"}],
}


def test_finance_is_offered_an_investigation_for_an_open_case():
    actions = proposed_actions({"selected_case": CASE}, {"role": "finance"})
    assert [a["id"] for a in actions] == ["investigate"]
    assert actions[0]["path"] == "/api/cases/case-1/investigate"


def test_viewer_is_not_offered_an_action_their_role_cannot_run():
    assert proposed_actions({"selected_case": CASE}, {"role": "viewer"}) == []


def test_no_action_for_closed_cases_or_without_a_case():
    assert (
        proposed_actions({"selected_case": {**CASE, "status": "Closed"}}, {"role": "finance"}) == []
    )
    assert proposed_actions({}, {"role": "finance"}) == []
