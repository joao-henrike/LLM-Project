"""
Offline training script for the log clusterer.

Usage:
    python train.py --input sample_logs.txt --output models/clusterer.pkl \
        --algorithm kmeans --k 8

Reads one log line per row from --input, embeds them with the same
sentence-transformers model used at inference time (embeddings.py), fits a
clusterer, derives per-cluster centroids, and — interactively, unless
--auto-label is passed — asks you to assign a severity label to each
discovered cluster by showing a few representative lines from it. The result
is pickled to --output, ready to be dropped into the ml_model volume that
the running ml-service container watches (see clustering.py).

Run this from your machine (with the ml-service/requirements.txt installed)
or with:
    docker compose run --rm ml-service python app/train.py --input ...
"""
import argparse
import os
import pickle
from typing import Dict, List

import numpy as np
from sentence_transformers import SentenceTransformer
from sklearn.cluster import DBSCAN, KMeans
from sklearn.preprocessing import StandardScaler


def load_lines(path: str) -> List[str]:
    with open(path, "r", encoding="utf-8") as f:
        return [line.strip() for line in f if line.strip()]


def compute_centroids(X: np.ndarray, labels: np.ndarray) -> Dict[int, np.ndarray]:
    """DBSCAN has no notion of a centroid, so we compute one per discovered
    cluster (excluding label -1, which DBSCAN uses for noise/outliers)."""
    centroids = {}
    for label in sorted(set(labels)):
        if label == -1:
            continue
        centroids[int(label)] = X[labels == label].mean(axis=0)
    return centroids


def representative_lines(lines: List[str], labels: np.ndarray, cluster_id: int, n: int = 3) -> List[str]:
    idx = [i for i, l in enumerate(labels) if l == cluster_id]
    return [lines[i] for i in idx[:n]]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--input", required=True, help="Text file, one log line per row")
    parser.add_argument("--output", default="models/clusterer.pkl")
    parser.add_argument("--algorithm", choices=["kmeans", "dbscan"], default="kmeans")
    parser.add_argument("--k", type=int, default=8, help="Number of clusters (KMeans only)")
    parser.add_argument("--eps", type=float, default=0.5, help="Neighborhood radius (DBSCAN only)")
    parser.add_argument("--min-samples", type=int, default=5, help="Min points per neighborhood (DBSCAN only)")
    parser.add_argument("--embedding-model", default=os.getenv("EMBEDDING_MODEL_NAME", "all-MiniLM-L6-v2"))
    parser.add_argument(
        "--auto-label",
        action="store_true",
        help="Skip the interactive labeling prompt; mark every cluster as 'unclassified' "
        "(useful for CI / non-interactive runs — relabel later by editing the pickle "
        "or re-running without this flag).",
    )
    args = parser.parse_args()

    print(f"Loading embedding model: {args.embedding_model}")
    embedder = SentenceTransformer(args.embedding_model)

    lines = load_lines(args.input)
    if len(lines) < 2:
        raise SystemExit(f"Need at least 2 non-empty lines in {args.input}, got {len(lines)}")
    print(f"Embedding {len(lines)} log lines...")
    X = np.array(embedder.encode(lines, show_progress_bar=True))

    scaler = StandardScaler()
    X_scaled = scaler.fit_transform(X)

    if args.algorithm == "kmeans":
        k = min(args.k, len(lines))  # can't ask for more clusters than data points
        clusterer = KMeans(n_clusters=k, random_state=42, n_init="auto")
        labels = clusterer.fit_predict(X_scaled)
        centroid_map = {i: clusterer.cluster_centers_[i] for i in range(k)}
    else:
        clusterer = DBSCAN(eps=args.eps, min_samples=args.min_samples)
        labels = clusterer.fit_predict(X_scaled)
        centroid_map = compute_centroids(X_scaled, labels)
        n_noise = int((labels == -1).sum())
        print(f"DBSCAN found {len(centroid_map)} cluster(s) and {n_noise} noise point(s)")
        if not centroid_map:
            raise SystemExit(
                "DBSCAN found zero clusters (everything is noise). Try a larger --eps "
                "or a smaller --min-samples, or switch --algorithm kmeans."
            )

    severity_map: Dict[int, str] = {}
    for cid in sorted(centroid_map.keys()):
        count = int((labels == cid).sum())
        print(f"\n--- Cluster {cid} ({count} lines) ---")
        for example in representative_lines(lines, labels, cid):
            print(f"  {example[:120]}")

        if args.auto_label:
            severity_map[cid] = "unclassified"
        else:
            raw = input("Severity for this cluster [info/warning/critical/ignore] (default info): ").strip().lower()
            severity_map[cid] = raw or "info"

    centroid_ids = sorted(centroid_map.keys())
    centroids_array = np.array([centroid_map[cid] for cid in centroid_ids])

    artifact = {
        "scaler": scaler,
        "model": clusterer,
        "centroids": centroids_array,
        "centroid_ids": centroid_ids,
        "severity_map": severity_map,
        "embedding_model_name": args.embedding_model,
        "algorithm": args.algorithm,
    }

    os.makedirs(os.path.dirname(args.output) or ".", exist_ok=True)
    with open(args.output, "wb") as f:
        pickle.dump(artifact, f)

    print(f"\nSaved trained clusterer -> {args.output}")
    print("Copy/rsync this file into the ml_model Docker volume to hot-reload the running service.")


if __name__ == "__main__":
    main()
