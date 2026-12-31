"""Offline comparison of popularity, item-item CF, BPR-MF and the two-tower model.

Protocol:
  1. Validation: fit on ratings before the 80th-percentile timestamp, evaluate on the window
     up to the 90th. This picks item-item CF's neighbour count and the epoch count for BPR
     and the two-tower model, by Recall@k over all users (or, with --select-on warm, over users
     who have at least one rating before the cutoff: cold users get popularity in serving anyway,
     and they are 55% of validation but only 2% of test).
  2. Test: refit every model on ratings before the 90th-percentile timestamp with those
     settings and evaluate once on the remaining window. Neural models are averaged over seeds.

Usage: python -m movierec.evaluate [--k 10] [--max-epochs 20] [--seeds 3] [--device cpu] [--select-on all|warm]
Writes results/offline_eval.json and .md (results/offline_eval_warm.* with --select-on warm).
"""
from __future__ import annotations

import argparse
import json
import time
from datetime import datetime, timezone
from pathlib import Path

import numpy as np

from .baselines import BPR, ItemKNN, Popularity
from .data import LIKED_RATING, TemporalSplit, load_movielens, temporal_splits
from .metrics import HISTORY_BUCKETS, EvalTask, build_eval_task, summarize
from .two_tower import TwoTower

RESULTS_DIR = Path(__file__).resolve().parents[1] / "results"
KNN_GRID = (20, 50, 100, 200, 400)
PATIENCE = 2


def _log(message: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {message}", flush=True)


def _score(model, task: EvalTask, k: int) -> dict:
    return summarize(model.recommend(task.users, task.histories, k), task)


def selection_recall(summary: dict, select_on: str) -> float:
    """The validation number settings are chosen by: Recall over all users, or over warm users only.

    Recall is a per-user mean, so the warm value is the user-weighted mean of the non-cold buckets.
    """
    if select_on == "all":
        return summary["all"]["recall"]
    warm = [summary[label] for label, low, _ in HISTORY_BUCKETS if low > 0 and label in summary]
    return sum(g["recall"] * g["users"] for g in warm) / sum(g["users"] for g in warm)


def _select_epochs(make_model, data, split: TemporalSplit, task: EvalTask, k: int, max_epochs: int,
                   select_on: str = "all"):
    """Train on the validation fit window, scoring after every epoch; stop after PATIENCE bad epochs."""
    model = make_model()
    curve: list[float] = []

    def on_epoch(epoch: int) -> bool:
        curve.append(selection_recall(_score(model, task, k), select_on))
        _log(f"  {model.name} epoch {epoch}: validation Recall@{k} = {curve[-1]:.4f}")
        return epoch - (int(np.argmax(curve)) + 1) < PATIENCE

    model.fit(data, split.fit, epochs=max_epochs, on_epoch=on_epoch)
    return int(np.argmax(curve)) + 1, curve


def _mean_over_seeds(runs: list[dict]) -> dict:
    merged = {}
    for group, first in runs[0].items():
        merged[group] = {"users": first["users"]}
        for metric in ("recall", "ndcg"):
            values = [run[group][metric] for run in runs]
            merged[group][metric] = float(np.mean(values))
            merged[group][f"{metric}_std"] = float(np.std(values))
    return merged


def _iso(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime("%Y-%m-%d")


def _markdown(results: dict, k: int) -> str:
    groups = ["all"] + [label for label, _, _ in HISTORY_BUCKETS]
    counts = results["models"]["popularity"]["test"]
    header = " | ".join(f"{g} (n={counts[g]['users']})" for g in groups)
    protocol = results["protocol"]
    lines = [
        f"# Offline evaluation (MovieLens 1M, k={k})",
        "",
        f"Global time-based split. Validation: fit before {protocol['validation_cutoff']}, evaluate until "
        f"{protocol['test_cutoff']}. Test: fit before {protocol['test_cutoff']}, evaluate on everything after. "
        f"Relevant = a future rating >= {LIKED_RATING}. Users are bucketed by ratings before the test cutoff. "
        f"Cold users fall back to popularity for item-item CF and BPR-MF.",
        "",
    ]
    for metric, title in (("recall", f"Recall@{k}"), ("ndcg", f"NDCG@{k}")):
        lines += [f"## {title} (test window)", "", f"| model | {header} |", "|---" * (len(groups) + 1) + "|"]
        for name, entry in results["models"].items():
            cells = []
            for g in groups:
                cell = f"{entry['test'][g][metric]:.4f}"
                if f"{metric}_std" in entry["test"][g]:
                    cell += f" ± {entry['test'][g][f'{metric}_std']:.4f}"
                cells.append(cell)
            lines.append(f"| {name} | " + " | ".join(cells) + " |")
        lines.append("")
    lines += ["## Settings picked on the validation window", ""]
    for name, entry in results["models"].items():
        if entry.get("selected"):
            settings = ", ".join(f"{key}={value}" for key, value in entry["selected"].items())
            lines.append(f"- {name}: {settings}")
    lines.append("")
    if "all users" not in results["protocol"]["selection_metric"]:
        lines.append(f"Settings were chosen by {results['protocol']['selection_metric']}.")
    lines.append("± is the standard deviation over training seeds.")
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--k", type=int, default=10)
    parser.add_argument("--max-epochs", type=int, default=20)
    parser.add_argument("--seeds", type=int, default=3)
    parser.add_argument("--device", default="cpu")
    parser.add_argument("--select-on", choices=("all", "warm"), default="all",
                        help="validation users that settings are chosen on (default: all)")
    args = parser.parse_args()
    k = args.k

    data = load_movielens()
    validation, test = temporal_splits(data.ratings)
    val_task = build_eval_task(validation, data.num_items)
    test_task = build_eval_task(test, data.num_items)
    _log(f"validation users: {len(val_task.users)}, test users: {len(test_task.users)}")

    results = {
        "protocol": {
            "dataset": "MovieLens 1M",
            "k": k,
            "relevance": f"rating >= {LIKED_RATING} in the evaluation window",
            "validation_cutoff": _iso(validation.fit.ts.max()),
            "test_cutoff": _iso(test.fit.ts.max()),
            "selection_metric": f"validation Recall@{k} ({'all' if args.select_on == 'all' else 'warm'} users)",
            "seeds": args.seeds,
        },
        "models": {},
    }

    popularity = Popularity()
    popularity.fit(data, test.fit)
    results["models"][popularity.name] = {"selected": {}, "test": _score(popularity, test_task, k)}
    _log(f"popularity: {results['models'][popularity.name]['test']['all']}")

    knn = ItemKNN()
    knn.fit(data, validation.fit)
    knn_curve = {}
    for neighbors in KNN_GRID:
        knn.set_neighbors(neighbors)
        knn_curve[neighbors] = selection_recall(_score(knn, val_task, k), args.select_on)
        _log(f"  item-item CF neighbors={neighbors}: validation Recall@{k} = {knn_curve[neighbors]:.4f}")
    best_neighbors = max(knn_curve, key=knn_curve.get)
    knn = ItemKNN(best_neighbors)
    knn.fit(data, test.fit)
    results["models"][knn.name] = {
        "selected": {"neighbors": best_neighbors},
        "validation_recall": knn_curve,
        "test": _score(knn, test_task, k),
    }
    _log(f"item-item CF: {results['models'][knn.name]['test']['all']}")

    neural = (
        lambda seed: BPR(seed=seed, device=args.device),
        lambda seed: TwoTower(seed=seed, device=args.device),
    )
    for make in neural:
        epochs, curve = _select_epochs(lambda: make(0), data, validation, val_task, k, args.max_epochs,
                                       args.select_on)
        runs = []
        for seed in range(args.seeds):
            model = make(seed)
            model.fit(data, test.fit, epochs=epochs)
            runs.append(_score(model, test_task, k))
            _log(f"  {model.name} seed {seed}: test {runs[-1]['all']}")
        results["models"][model.name] = {
            "selected": {"epochs": epochs},
            "validation_recall": curve,
            "test": _mean_over_seeds(runs),
            "test_runs": runs,
        }

    RESULTS_DIR.mkdir(exist_ok=True)
    stem = "offline_eval" if args.select_on == "all" else "offline_eval_warm"
    (RESULTS_DIR / f"{stem}.json").write_text(json.dumps(results, indent=2) + "\n")
    report = _markdown(results, k)
    (RESULTS_DIR / f"{stem}.md").write_text(report)
    print(report)


if __name__ == "__main__":
    main()
