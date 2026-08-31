"""
Loads the pickled clusterer artifact produced by train.py and assigns a
cluster_id + severity to a new embedding at inference time.

Hot reload (answers "how do we reload the model without rebuilding the
image?"): MODEL_PATH lives on a Docker *volume* (ml_model, mounted at
/app/models — see docker-compose.yml), not inside the image. load_clusterer()
checks the file's mtime on every call and only re-unpickles it when the file
on disk has actually changed. So the operator's workflow is just:

    python ml-service/app/train.py --input new_logs.txt --output models/clusterer.pkl
    # copy/rsync the new clusterer.pkl into the ml_model volume

...and the *running* container picks it up on the very next request — no
`docker compose build`, no restart. A lock guards the swap so concurrent
requests never see a half-written artifact.

KMeans vs. DBSCAN (this matters for correctness, not just style): KMeans has
a native .predict() for unseen points, so at inference we just call it.
DBSCAN has no such thing — it's transductive, it only labels the points it
was fit on. So for DBSCAN we fall back to "nearest centroid of a discovered
cluster", using centroids that train.py computed and saved into the artifact.
This is a reasonable approximation, but it means DBSCAN is better suited to
the *offline exploration* phase (discovering how many natural clusters your
logs have and roughly what they look like) while KMeans is the better choice
once you've settled on k and want fast, well-defined online inference.
"""
import os
import pickle
from threading import Lock
from typing import Optional, Tuple

import numpy as np

MODEL_PATH = os.getenv("MODEL_PATH", "/app/models/clusterer.pkl")

_lock = Lock()
_cache = {"mtime": None, "artifact": None}


def load_clusterer() -> Optional[dict]:
    with _lock:
        try:
            mtime = os.path.getmtime(MODEL_PATH)
        except FileNotFoundError:
            return None

        if _cache["mtime"] != mtime:
            with open(MODEL_PATH, "rb") as f:
                _cache["artifact"] = pickle.load(f)
            _cache["mtime"] = mtime

        return _cache["artifact"]


def predict_cluster(embedding) -> Tuple[Optional[int], str]:
    """Return (cluster_id, severity). If no model has been trained yet,
    returns (None, "unknown") rather than raising — a fresh deployment with
    no trained artifact should still ingest and store logs normally."""
    artifact = load_clusterer()
    if artifact is None:
        return None, "unknown"

    scaler = artifact["scaler"]
    model = artifact["model"]
    severity_map = artifact.get("severity_map", {})
    x = scaler.transform([embedding])

    if artifact.get("algorithm") == "kmeans":
        cluster_id = int(model.predict(x)[0])
    else:
        centroids = artifact.get("centroids")
        centroid_ids = artifact.get("centroid_ids", [])
        if centroids is None or len(centroids) == 0:
            return None, "unknown"
        dists = np.linalg.norm(np.asarray(centroids) - x, axis=1)
        cluster_id = centroid_ids[int(np.argmin(dists))]

    severity = severity_map.get(cluster_id, "unknown")
    return cluster_id, severity
