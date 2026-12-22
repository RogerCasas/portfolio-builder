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


# ---- POST /portfolio on a synthetic market (no CNMV store in CI) -------------------------
from test_portfolio import synthetic_market  # noqa: E402
from test_scoring import middle  # noqa: E402

from portfolio_builder.main import get_market  # noqa: E402


def test_portfolio_end_to_end():
    app.dependency_overrides[get_market] = lambda: synthetic_market()
    try:
        r = client.post("/portfolio", json={"answers": middle()})
        assert r.status_code == 200
        body = r.json()
        assert body["profile"]["level"] == 3
        p = body["portfolio"]
        assert p["level"] == 3 and 0.30 <= p["block_weights"]["equity"] <= 0.55
        assert all(h["reason"] for h in p["holdings"])
        assert body["explanation"]["writer"] == "template"  # no PB_EXPLAINER in tests

        ca = client.post("/portfolio", json={"answers": middle(), "language": "ca"}).json()
        assert ca["explanation"]["language"] == "ca"
        assert (
            client.post("/portfolio", json={"answers": middle(), "language": "fr"}).status_code
            == 422
        )

        green = client.post("/portfolio", json={"answers": {**middle(), "Q14": "d"}}).json()
        assert any(n.startswith("ESG preference") for n in green["portfolio"]["notes"])

        pending = {**middle(), "Q1": "a", "Q10": "e", "Q11": "e", "Q12": "e", "Q13": "e"}
        held = client.post("/portfolio", json={"answers": pending}).json()
        assert held["portfolio"] is None and held["profile"]["pending_follow_ups"] == ["X1"]
        assert held["explanation"] is None

        assert client.post("/portfolio", json={"answers": {"Q1": "a"}}).status_code == 422
    finally:
        app.dependency_overrides.clear()


def test_portfolio_without_store_is_503(monkeypatch, tmp_path):
    import portfolio_builder.main as main

    monkeypatch.setattr(main, "STORE", tmp_path / "missing.sqlite")
    main._load_market.cache_clear()
    r = client.post("/portfolio", json={"answers": middle()})
    assert r.status_code == 503 and "build_store.py" in r.json()["detail"]
