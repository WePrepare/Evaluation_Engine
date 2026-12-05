"""Regression for what the deployment clearance found (WePrepare/Deployment_Analysis FINDINGS B4).

CORS allowed every origin with the identity headers, so any website a student
had open could call this API on their machine and claim to be anyone. Browsers
reach it through a same-origin proxy, so only loopback origins are granted.
"""

from fastapi.testclient import TestClient

from backend_M13_Evaluation_Engine.app import app

PREFLIGHT = {
    "Access-Control-Request-Method": "GET",
    "Access-Control-Request-Headers": "x-role,x-candidate-id",
}


def test_a_foreign_website_gets_no_cors_grant():
    response = TestClient(app).options(
        "/health", headers={"Origin": "https://attacker.example", **PREFLIGHT}
    )
    assert "access-control-allow-origin" not in {k.lower() for k in response.headers}


def test_a_lookalike_origin_gets_no_cors_grant():
    response = TestClient(app).options(
        "/health", headers={"Origin": "http://localhost.attacker.example", **PREFLIGHT}
    )
    assert "access-control-allow-origin" not in {k.lower() for k in response.headers}


def test_the_local_dev_server_is_still_granted():
    response = TestClient(app).options(
        "/health", headers={"Origin": "http://localhost:5173", **PREFLIGHT}
    )
    assert response.headers.get("access-control-allow-origin") == "http://localhost:5173"
