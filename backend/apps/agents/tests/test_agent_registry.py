from apps.agents.routes import agent_registry


def test_reconciliation_engine_registry_matches_its_scheduled_and_scoped_triggers():
    agents = agent_registry(
        {
            "investigator_enabled": False,
            "auto_investigate": False,
            "model": "claude-sonnet-4-5",
            "tools": [],
        }
    )
    reconciliation = next(agent for agent in agents if agent["actor"] == "reconciliation-engine")

    assert len(reconciliation["role"]) <= 100
    assert "do not block or reopen Store Day close" in reconciliation["role"]
    assert any("POS/OMS controls" in step for step in reconciliation["can"])
    assert any("bank deposits by settlement date" in step for step in reconciliation["can"])
    assert "Change Store Day lifecycle status" in reconciliation["cannot"]
    assert "authorized reconciliation route" in reconciliation["limits"]["runs"]
    assert "scheduled sweep" in reconciliation["limits"]["runs"]
    assert "retry recent settlement dates" in reconciliation["limits"]["runs"]
    assert "Processor/Bank imports" in reconciliation["limits"]["runs"]
    assert "Create cases and exceptions" in reconciliation["can"]
    assert "Approve, correct or close anything" in reconciliation["cannot"]


def test_agent_registry_exposes_human_gates_and_store_day_reconciliation_boundary():
    agents = agent_registry(
        {
            "investigator_enabled": False,
            "auto_investigate": False,
            "model": "claude-sonnet-4-5",
            "tools": [],
        },
        auto_close=True,
    )
    by_actor = {agent["actor"]: agent for agent in agents}

    investigator = by_actor["investigation-agent"]
    assert any("case's own store and date" in capability for capability in investigator["can"])
    assert {
        "Change data",
        "Set confidence, disposition or authority",
        "Cite records it was not shown",
        "Approve or execute anything",
    } <= set(investigator["cannot"])

    policy = by_actor["policy-engine"]
    assert "Act on its own result" in policy["cannot"]
    orchestrator = by_actor["orchestrator"]
    assert "Approve recommendations" in orchestrator["cannot"]
    resolution = by_actor["resolution-agent"]
    assert "Run without a human approval" in resolution["cannot"]
    assert "Execute external actions" in resolution["cannot"]
    assert "Close cases without fresh evidence" in resolution["cannot"]
    assert "Record approved action completion" in resolution["can"]
    validation = by_actor["validation-agent"]
    assert "Close without fresh evidence" in validation["cannot"]
    assert "Verify exception types without a linked rule" in validation["cannot"]
    assert "audited waiver" in validation["role"]

    store_day = by_actor["store-day-agent"]
    assert any(
        "Close source-complete Store Days with current totals" in x for x in store_day["can"]
    )
    assert "Reconcile source, processor, bank or GL discrepancies" in store_day["cannot"]
    assert (
        "Close a day before its source boundary or with stale/missing totals" in store_day["cannot"]
    )
    assert store_day["limits"]["exact duplicate resolution"] == "On"
    assert (
        store_day["limits"]["duplicate exception types"]
        == "DUPLICATE_SALES, SHOPIFY_DUPLICATE_ORDER"
    )
    assert store_day["limits"]["daily duplicate resolution cap"] == 200


def test_agent_registry_reports_duplicate_autonomy_off_when_policy_or_cap_disables_it():
    agents = agent_registry(
        {
            "investigator_enabled": False,
            "auto_investigate": False,
            "act_duplicate_enabled": False,
            "act_daily_cap": 200,
            "model": "claude-sonnet-4-5",
            "tools": [],
        },
        auto_close=False,
    )
    store_day = next(agent for agent in agents if agent["actor"] == "store-day-agent")

    assert store_day["limits"]["automatic close"] == "Off"
    assert store_day["limits"]["exact duplicate resolution"] == "Off"
    assert store_day["limits"]["duplicate exception types"] == "None"
    assert store_day["limits"]["daily duplicate resolution cap"] == 0
