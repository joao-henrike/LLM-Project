import pickle
import time

import numpy as np
from sklearn.cluster import KMeans
from sklearn.preprocessing import StandardScaler

import app.clustering as clustering_module


def _make_kmeans_artifact(tmp_path):
    X = np.array([[0, 0], [0, 1], [10, 10], [10, 11]], dtype=float)
    scaler = StandardScaler().fit(X)
    model = KMeans(n_clusters=2, random_state=42, n_init="auto").fit(scaler.transform(X))

    artifact = {
        "scaler": scaler,
        "model": model,
        "centroids": model.cluster_centers_,
        "centroid_ids": list(range(2)),
        "severity_map": {0: "info", 1: "critical"},
        "algorithm": "kmeans",
    }
    path = tmp_path / "clusterer.pkl"
    with open(path, "wb") as f:
        pickle.dump(artifact, f)
    return path, model


def test_predict_cluster_kmeans_matches_nearest_group(tmp_path, monkeypatch):
    path, model = _make_kmeans_artifact(tmp_path)
    monkeypatch.setattr(clustering_module, "MODEL_PATH", str(path))
    clustering_module._cache["mtime"] = None  # force a fresh load for this test

    cluster_id, severity = clustering_module.predict_cluster([0, 0.5])  # near the (0,0)/(0,1) group
    assert cluster_id in (0, 1)
    assert severity == {0: "info", 1: "critical"}[cluster_id]

    far_cluster_id, far_severity = clustering_module.predict_cluster([10, 10.5])  # near the (10,10)/(10,11) group
    assert far_cluster_id != cluster_id
    assert far_severity == {0: "info", 1: "critical"}[far_cluster_id]


def test_predict_cluster_returns_unknown_when_no_model_trained(tmp_path, monkeypatch):
    monkeypatch.setattr(clustering_module, "MODEL_PATH", str(tmp_path / "does-not-exist.pkl"))
    clustering_module._cache["mtime"] = None

    cluster_id, severity = clustering_module.predict_cluster([0, 0])
    assert cluster_id is None
    assert severity == "unknown"


def test_hot_reload_picks_up_a_changed_artifact_without_restart(tmp_path, monkeypatch):
    path, _ = _make_kmeans_artifact(tmp_path)
    monkeypatch.setattr(clustering_module, "MODEL_PATH", str(path))
    clustering_module._cache["mtime"] = None

    first = clustering_module.load_clusterer()
    assert first["severity_map"] == {0: "info", 1: "critical"}

    # Simulate an operator dropping a freshly retrained artifact into the
    # ml_model volume while the container keeps running.
    time.sleep(0.01)  # ensure a distinct mtime from the first write
    first["severity_map"] = {0: "critical", 1: "info"}
    with open(path, "wb") as f:
        pickle.dump(first, f)

    second = clustering_module.load_clusterer()
    assert second["severity_map"] == {0: "critical", 1: "info"}
