from fastapi.testclient import TestClient

import app.main as main_module


def fake_embed(texts):
    """Deterministic stand-in for sentence-transformers.encode()."""
    return [[float(len(t)), 0.0, 0.0] for t in texts]


def fake_predict_cluster(vector):
    return (0, "info")


def test_health():
    client = TestClient(main_module.app)
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_process_accepts_a_single_log(monkeypatch):
    monkeypatch.setattr(main_module, "embed", fake_embed)
    monkeypatch.setattr(main_module, "predict_cluster", fake_predict_cluster)
    client = TestClient(main_module.app)

    resp = client.post(
        "/process",
        json={"logs": {"id": 1, "text": "ERROR db timeout at 10.0.0.5", "source": "app"}},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["count"] == 1
    result = body["results"][0]
    assert result["id"] == 1
    assert result["cluster_id"] == 0
    assert result["severity"] == "info"
    assert "ip_address" in result["entities"]


def test_process_accepts_a_batch_of_logs(monkeypatch):
    monkeypatch.setattr(main_module, "embed", fake_embed)
    monkeypatch.setattr(main_module, "predict_cluster", fake_predict_cluster)
    client = TestClient(main_module.app)

    payload = {"logs": [{"text": "log one"}, {"text": "log two"}, {"text": "log three"}]}
    resp = client.post("/process", json=payload)
    assert resp.status_code == 200
    body = resp.json()
    assert body["count"] == 3
    assert len(body["results"]) == 3


def test_process_rejects_empty_batch(monkeypatch):
    monkeypatch.setattr(main_module, "embed", fake_embed)
    monkeypatch.setattr(main_module, "predict_cluster", fake_predict_cluster)
    client = TestClient(main_module.app)

    resp = client.post("/process", json={"logs": []})
    assert resp.status_code == 400


def test_process_handles_untrained_model_gracefully(monkeypatch):
    # predict_cluster() returns (None, "unknown") when no artifact has been
    # trained yet — /process must not blow up on a fresh deployment.
    monkeypatch.setattr(main_module, "embed", fake_embed)
    monkeypatch.setattr(main_module, "predict_cluster", lambda v: (None, "unknown"))
    client = TestClient(main_module.app)

    resp = client.post("/process", json={"logs": {"text": "some log line"}})
    assert resp.status_code == 200
    result = resp.json()["results"][0]
    assert result["cluster_id"] is None
    assert result["severity"] == "unknown"
