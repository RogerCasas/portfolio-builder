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
    assert [f["id"] for f in r.json()["followups"]] == ["X1", "X2", "X3", "X4"]


# ---- POST /portfolio on a synthetic market (no CNMV store in CI) -------------------------
from test_scoring import middle  # noqa: E402

from portfolio_builder.demo import demo_market as synthetic_market  # noqa: E402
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


def test_page_is_served_and_uses_no_inner_html():
    r = client.get("/")
    assert r.status_code == 200 and "text/html" in r.headers["content-type"]
    assert "Investor questionnaire" in r.text
    assert "innerHTML" not in r.text  # server text is set with textContent only


def test_demo_market_switch(monkeypatch):
    monkeypatch.setenv("PB_DEMO_MARKET", "1")
    body = client.post("/portfolio", json={"answers": middle()}).json()
    assert all(h["name"].startswith("DEMO FUND") for h in body["portfolio"]["holdings"])


def test_questionnaire_in_catalan_and_unknown_language():
    r = client.get("/questionnaire", params={"language": "ca"})
    assert r.status_code == 200 and r.json()["questions"][0]["text"].startswith("Quan necessitaràs")
    assert client.get("/questionnaire", params={"language": "fr"}).status_code == 422
