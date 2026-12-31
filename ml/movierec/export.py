"""Train the serving two-tower model on every MovieLens 1M rating and export it for movierec.serve.

Writes to artifacts/:
  two_tower.pt       model weights and config
  items.json         servable items: model index, MovieLens movieId, IMDb id, title
  index_report.json  FAISS exact (flat) vs approximate (HNSW) agreement and per-query latency

The epoch count defaults to the one picked on the validation window by movierec.evaluate.

Usage: python -m movierec.export [--epochs N] [--device cpu]
"""
from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

import numpy as np

from .data import load_movielens, user_histories
from .evaluate import RESULTS_DIR
from .retrieval import ItemIndex
from .two_tower import TwoTower

ARTIFACT_DIR = Path(__file__).resolve().parents[1] / "artifacts"


def _latency_ms(index: ItemIndex, queries: np.ndarray, k: int) -> dict[str, float]:
    timings = []
    for query in queries:
        started = time.perf_counter()
        index.search(query[None, :], k)
        timings.append((time.perf_counter() - started) * 1000)
    return {"p50_ms": float(np.percentile(timings, 50)), "p99_ms": float(np.percentile(timings, 99))}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--epochs", type=int, help="defaults to the epoch count chosen by movierec.evaluate")
    parser.add_argument("--k", type=int, default=10)
    parser.add_argument("--device", default="cpu")
    args = parser.parse_args()

    epochs = args.epochs
    if epochs is None:
        results = json.loads((RESULTS_DIR / "offline_eval.json").read_text())
        epochs = results["models"]["two-tower"]["selected"]["epochs"]

    data = load_movielens()
    model = TwoTower(device=args.device)
    model.fit(data, data.ratings, epochs=epochs)

    ARTIFACT_DIR.mkdir(exist_ok=True)
    model.save(ARTIFACT_DIR / "two_tower.pt")
    items = [
        {"index": int(i), "movieId": int(data.item_movie_id[i]), "imdbId": data.item_imdb_id[i],
         "title": data.item_title[i]}
        for i in np.flatnonzero(model.allowed)
    ]
    (ARTIFACT_DIR / "items.json").write_text(json.dumps(items))

    # Serving check: query both index types with every user's full history.
    users = np.arange(data.num_users)
    histories = user_histories(data.ratings, users)
    queries = model.user_vectors(users, histories)
    flat, hnsw = model.build_index("flat"), model.build_index("hnsw")
    exact, _ = flat.search(queries, args.k, exclude=histories)
    approx, _ = hnsw.search(queries, args.k, exclude=histories)
    agreement = np.mean([len(np.intersect1d(a, b)) / args.k for a, b in zip(exact, approx)])
    sample = queries[:1000]
    report = {
        "items_indexed": len(flat),
        "embedding_dim": int(queries.shape[1]),
        "epochs": epochs,
        "k": args.k,
        "hnsw_recall_vs_exact": float(agreement),
        "flat_latency": _latency_ms(flat, sample, args.k),
        "hnsw_latency": _latency_ms(hnsw, sample, args.k),
    }
    (ARTIFACT_DIR / "index_report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
