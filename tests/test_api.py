"""API smoke tests: the service starts and never leaks hidden points."""

from fastapi.testclient import TestClient

from portfolio_builder.main import app

client = TestClient(app)


def test_health():
    r = client.get("/health")
    assert r.status_code == 200
    assert r.json()["status"] == "ok"


def test_questionnaire_hides_points():
    r = client.get("/questionnaire")
    assert r.status_code == 200
    body = r.text
    assert '"points"' not in body and '"area"' not in body
    assert len(r.json()["questions"]) == 14
