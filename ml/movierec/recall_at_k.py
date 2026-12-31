"""Recall at the candidate-pool size: how each model does as a retrieval stage, not a final list.

In the app every generator returns max(4 x limit, 24) candidates, 24 at the default limit of 6,
and the ranker reorders them. So for retrieval the question is whether a liked movie reaches the
pool, which Recall@24 answers; Recall@10 is stricter than that stage needs.

Protocol: the test refit of results/offline_eval.json, unchanged. The same settings (picked on
validation by Recall@10), the same seeds, every model scored at each k by its own top-k call.
Recall@10 must therefore reproduce offline_eval.json, which the report checks.

Usage: python -m movierec.recall_at_k [--ks 10 24 50] [--seeds 3] [--device cpu]
Writes results/recall_at_k.json and .md.
"""
from __future__ import annotations

import argparse
import json

import numpy as np

from .baselines import BPR, ItemKNN, Popularity
from .data import load_movielens, temporal_splits
from .evaluate import RESULTS_DIR, _log, _mean_over_seeds
from .metrics import HISTORY_BUCKETS, build_eval_task, summarize
from .two_tower import TwoTower


def _scores(model, task, ks: list[int]) -> dict:
    return {str(k): summarize(model.recommend(task.users, task.histories, k), task) for k in ks}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--ks", type=int, nargs="+", default=[10, 24, 50])
    parser.add_argument("--seeds", type=int, default=3)
    parser.add_argument("--device", default="cpu")
    args = parser.parse_args()
    ks = sorted(set(args.ks))

    committed = json.loads((RESULTS_DIR / "offline_eval.json").read_text())
    selected = committed["models"]
    data = load_movielens()
    _, test = temporal_splits(data.ratings)
    task = build_eval_task(test, data.num_items)

    results = {}
    popularity = Popularity()
    popularity.fit(data, test.fit)
    results["popularity"] = _scores(popularity, task, ks)
    knn = ItemKNN(selected["item-item CF"]["selected"]["neighbors"])
    knn.fit(data, test.fit)
    results["item-item CF"] = _scores(knn, task, ks)
    _log("popularity and item-item CF scored")
    for name, make in (("BPR-MF", lambda s: BPR(seed=s, device=args.device)),
                       ("two-tower", lambda s: TwoTower(seed=s, device=args.device))):
        runs = []
        for seed in range(args.seeds):
            model = make(seed)
            model.fit(data, test.fit, epochs=selected[name]["selected"]["epochs"])
            runs.append(_scores(model, task, ks))
            _log(f"{name} seed {seed}: " + ", ".join(f"R@{k} {runs[-1][str(k)]['all']['recall']:.4f}" for k in ks))
        results[name] = {str(k): _mean_over_seeds([run[str(k)] for run in runs]) for k in ks}

    # Recall@10 here must match the committed evaluation, or this isn't the same experiment.
    check = {name: (results[name]["10"]["all"]["recall"], selected[name]["test"]["all"]["recall"])
             for name in results if "10" in results[name]}
    out = {"ks": ks, "pool_size_in_app": 24, "seeds": args.seeds, "test": results,
           "recall_at_10_vs_offline_eval": check}
    RESULTS_DIR.mkdir(exist_ok=True)
    (RESULTS_DIR / "recall_at_k.json").write_text(json.dumps(out, indent=2) + "\n")

    groups = ["all"] + [label for label, _, _ in HISTORY_BUCKETS]
    counts = results["popularity"][str(ks[0])]
    header = " | ".join(f"{g} (n={counts[g]['users']})" for g in groups)
    lines = ["# Recall at the candidate-pool size (MovieLens 1M, test window)", "",
             "Same models, settings and seeds as offline_eval.md; only k changes. The app's generators each "
             "return 24 candidates at the default limit, so Recall@24 is the retrieval-stage number.", ""]
    for k in ks:
        lines += [f"## Recall@{k}", "", f"| model | {header} |", "|---" * (len(groups) + 1) + "|"]
        for name, by_k in results.items():
            cells = []
            for g in groups:
                cell = f"{by_k[str(k)][g]['recall']:.4f}"
                if "recall_std" in by_k[str(k)][g]:
                    cell += f" ± {by_k[str(k)][g]['recall_std']:.4f}"
                cells.append(cell)
            lines.append(f"| {name} | " + " | ".join(cells) + " |")
        lines.append("")
    if check:
        lines.append("Recall@10 vs offline_eval.json: " + "; ".join(
            f"{name} {mine:.4f} vs {theirs:.4f}" for name, (mine, theirs) in check.items()) + ".")
    lines.append("± is the standard deviation over training seeds.")
    report = "\n".join(lines) + "\n"
    (RESULTS_DIR / "recall_at_k.md").write_text(report)
    print(report)


if __name__ == "__main__":
    main()
