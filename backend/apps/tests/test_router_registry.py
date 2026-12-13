from fastapi import FastAPI

from apps.router_registry import ROUTERS, register_routes


def test_register_routes_attaches_all_feature_routers():
    app = FastAPI()
    register_routes(app)

    registered_paths = {route.path for route in app.routes}
    expected_paths = {route.path for router in ROUTERS for route in router.routes}
    assert expected_paths <= registered_paths
    assert any(item.cls.__name__ == "BaseHTTPMiddleware" for item in app.user_middleware)
    assert not any(path.startswith("/api/gl/") for path in registered_paths)


def test_application_does_not_register_evidence_request_mutation_routes():
    app = FastAPI()
    register_routes(app)
    registered = {
        (method, route.path)
        for route in app.routes
        for method in getattr(route, "methods", ()) or ()
    }
    removed = {
        ("POST", "/api/cases/{case_id}/evidence-requests"),
        ("POST", "/api/cases/{case_id}/evidence/provide"),
        ("POST", "/api/cases/{case_id}/evidence-requests/{request_id}/reject"),
        ("POST", "/api/cases/{case_id}/evidence-requests/{request_id}/override"),
        ("POST", "/api/cases/{case_id}/evidence-requests/{request_id}/override/approve"),
    }
    assert registered.isdisjoint(removed)


def test_store_day_actions_are_served_at_their_public_paths():
    app = FastAPI()
    register_routes(app)
    paths = {route.path for route in app.routes}
    day = "/api/store-days/{store_id}/{business_date}"
    for action in (
        "/closure-requests",
        "/closure-requests/{request_id}/reject",
        "/close",
        "/reopen",
        "/retotal",
        "/variance-explanations",
    ):
        assert day + action in paths, action
    assert not any(path.startswith("/api/store-days/api/") for path in paths)


def test_retotal_http_contract_requires_a_reason():
    app = FastAPI()
    register_routes(app)
    operation = app.openapi()["paths"]["/api/store-days/{store_id}/{business_date}/retotal"][
        "post"
    ]

    assert operation["requestBody"]["required"] is True
    body_schema = operation["requestBody"]["content"]["application/json"]["schema"]
    assert body_schema["$ref"].endswith("RetotalStoreDayBody")
