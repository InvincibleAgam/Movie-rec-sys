"""Users the models never trained on: BPR with fold-in vs the two-tower model.

Serving can't assume a user was in the training data (Movie Atlas users aren't in MovieLens), so
BPR needs a fold-in step there, while the two-tower model embeds any history as it is. This
compares the two on users held out of training.

Protocol (validation picks the fold-in step count, test reports):
  - The evaluated users are shuffled into FOLDS groups. For each group, every model is trained
    on the fit window minus that group's ratings. A user is scored "unseen" by the model that
    left their group out (BPR vectors from fold-in) and "seen" by the next group's model, which
    trained on them (BPR's learned vector). Every user is scored both ways, by models trained on
    the same amount of data.
  - Epochs for BPR and the two-tower model are the ones results/offline_eval.json selected.
  - The fold-in step count is picked from FOLD_IN_GRID by validation Recall@k over unseen users.
    Cold users get popularity whatever the step count, so they don't move the choice. The grid
    starts at 25: with 0 steps the user vector stays at its tiny random start and BPR ranks by its
    item bias alone, which is not personalisation. That is reported as its own arm instead (on
    validation it beat every real fold-in setting).

Usage: python -m movierec.unseen_users [--k 10] [--folds 2] [--seeds 3] [--device cpu]
Writes results/unseen_users.json and .md, updated after every seed.
"""
from __future__ import annotations

import argparse
import json

import numpy as np
import pandas as pd

from .baselines import BPR, Popularity
from .data import TemporalSplit, load_movielens, temporal_splits
from .evaluate import RESULTS_DIR, _iso, _log, _mean_over_seeds
from .metrics import HISTORY_BUCKETS, EvalTask, build_eval_task, summarize
from .two_tower import TwoTower, encode_histories

FOLD_IN_GRID = (25, 50, 100, 200, 400, 800, 1600, 3200)
ARMS = (
    ("popularity", "popularity, trained without the user"),
    ("bpr_seen", "BPR-MF, user in training (learned vector)"),
    ("bpr_unseen", "BPR-MF, user not in training (fold-in)"),
    ("bpr_bias_only", "BPR-MF, user not in training, 0 fold-in steps (~ item bias only)"),
    ("two_tower_seen", "two-tower, user in training"),
    ("two_tower_unseen", "two-tower, user not in training"),
    ("two_tower_unseen_no_demo", "two-tower, user not in training, no demographics (as serve.py)"),
)


def _fold_rows(num_users: int, folds: int) -> list[np.ndarray]:
    order = np.random.default_rng(0).permutation(num_users)
    return [np.sort(order[f::folds]) for f in range(folds)]


def _without(fit: pd.DataFrame, users: np.ndarray) -> pd.DataFrame:
    return fit[~fit.user.isin(users)]


def _rows(task: EvalTask, rows: np.ndarray) -> tuple[np.ndarray, list[np.ndarray]]:
    return task.users[rows], [task.histories[r] for r in rows]


def _pick_fold_in_steps(data, split: TemporalSplit, task: EvalTask, folds: list[np.ndarray], epochs: int,
                        k: int, device: str) -> tuple[int, dict]:
    models = []
    for rows in folds:
        model = BPR(seed=0, device=device)
        model.fit(data, _without(split.fit, task.users[rows]), epochs=epochs)
        models.append(model)
    curve = {}
    for steps in (0, *FOLD_IN_GRID):
        ranked = np.empty((len(task.users), k), dtype=np.int64)
        for rows, model in zip(folds, models):
            model.fold_in_steps = steps
            ranked[rows] = model.recommend(*_rows(task, rows), k)
        curve[steps] = summarize(ranked, task)["all"]["recall"]
        _log(f"  fold-in steps={steps}: validation Recall@{k} (unseen users) = {curve[steps]:.4f}")
    return max(FOLD_IN_GRID, key=curve.get), curve


def _two_tower_ranks(model: TwoTower, users: np.ndarray, histories: list[np.ndarray], k: int,
                     demographics: bool) -> np.ndarray:
    if demographics:
        return model.recommend(users, histories, k)
    vectors = encode_histories(model.net, histories, model.inference_history_len, None)
    return model.index.search(vectors, k, exclude=histories)[0]


def _test_run(data, split: TemporalSplit, task: EvalTask, folds: list[np.ndarray], epochs: dict, steps: int,
              k: int, seed: int, device: str) -> dict:
    """One seed: per-arm summaries. Model f leaves fold f out; fold f's "seen" scores come from model f+1."""
    bprs, towers, pops = [], [], []
    for f, rows in enumerate(folds):
        fit = _without(split.fit, task.users[rows])
        bpr = BPR(seed=seed, device=device)
        bpr.fit(data, fit, epochs=epochs["bpr"])
        tower = TwoTower(seed=seed, device=device)
        tower.fit(data, fit, epochs=epochs["two_tower"])
        pop = Popularity()
        pop.fit(data, fit)
        bprs.append(bpr), towers.append(tower), pops.append(pop)
        _log(f"  seed {seed} fold {f}: trained on {len(fit):,} of {len(split.fit):,} ratings")

    ranked = {arm: np.empty((len(task.users), k), dtype=np.int64) for arm, _ in ARMS}
    for f, rows in enumerate(folds):
        users, histories = _rows(task, rows)
        seen = (f + 1) % len(folds)
        ranked["popularity"][rows] = pops[f].recommend(users, histories, k)
        bprs[seen].fold_in_steps = None
        ranked["bpr_seen"][rows] = bprs[seen].recommend(users, histories, k)
        bprs[f].fold_in_steps = steps
        ranked["bpr_unseen"][rows] = bprs[f].recommend(users, histories, k)
        bprs[f].fold_in_steps = 0
        ranked["bpr_bias_only"][rows] = bprs[f].recommend(users, histories, k)
        ranked["two_tower_seen"][rows] = _two_tower_ranks(towers[seen], users, histories, k, demographics=True)
        ranked["two_tower_unseen"][rows] = _two_tower_ranks(towers[f], users, histories, k, demographics=True)
        ranked["two_tower_unseen_no_demo"][rows] = _two_tower_ranks(towers[f], users, histories, k,
                                                                    demographics=False)
    return {arm: summarize(ranked[arm], task) for arm, _ in ARMS}


def _markdown(results: dict, k: int) -> str:
    arms = results["test"]
    counts = arms["popularity"]
    groups = [g for g in ["all"] + [label for label, _, _ in HISTORY_BUCKETS] if g in counts]
    header = " | ".join(f"{g} (n={counts[g]['users']})" for g in groups)
    p = results["protocol"]
    lines = [
        f"# Users the models never trained on (MovieLens 1M, k={k})",
        "",
        f"Test: fit before {p['test_cutoff']}, evaluate after. The {counts['all']['users']} evaluated users are split "
        f"into {p['folds']} groups; each model trains without one group (on {p['test_fit_share']} of the fit "
        f"ratings), scores that group as unseen users, and scores the next group as seen users. "
        f"Epochs from results/offline_eval.json: {p['epochs']}. Fold-in steps picked on validation: "
        f"{results['fold_in']['selected_steps']}. Seeds completed: {p['seeds_completed']}.",
        "",
    ]
    for metric, title in (("recall", f"Recall@{k}"), ("ndcg", f"NDCG@{k}")):
        lines += [f"## {title} (test window)", "", f"| arm | {header} |", "|---" * (len(groups) + 1) + "|"]
        for arm, label in ARMS:
            cells = []
            for g in groups:
                cell = f"{arms[arm][g][metric]:.4f}"
                if f"{metric}_std" in arms[arm][g]:
                    cell += f" ± {arms[arm][g][f'{metric}_std']:.4f}"
                cells.append(cell)
            lines.append(f"| {label} | " + " | ".join(cells) + " |")
        lines.append("")
    curve = ", ".join(f"{s}: {r:.4f}" for s, r in results["fold_in"]["validation_recall"].items())
    lines += [f"Validation Recall@{k} by fold-in steps (unseen users; 0 is the item-bias-only reference, not a "
              f"candidate): {curve}.", "",
              "± is the standard deviation over training seeds. Cold users have no history: BPR gives them "
              "popularity, the two-tower model embeds an empty history."]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--k", type=int, default=10)
    parser.add_argument("--folds", type=int, default=2)
    parser.add_argument("--seeds", type=int, default=3)
    parser.add_argument("--device", default="cpu")
    args = parser.parse_args()
    k = args.k

    selected = json.loads((RESULTS_DIR / "offline_eval.json").read_text())["models"]
    epochs = {"bpr": selected["BPR-MF"]["selected"]["epochs"], "two_tower": selected["two-tower"]["selected"]["epochs"]}

    data = load_movielens()
    validation, test = temporal_splits(data.ratings)
    val_task, test_task = build_eval_task(validation, data.num_items), build_eval_task(test, data.num_items)
    val_folds, test_folds = _fold_rows(len(val_task.users), args.folds), _fold_rows(len(test_task.users), args.folds)
    _log(f"epochs {epochs}; validation users {len(val_task.users)}, test users {len(test_task.users)}")

    steps, curve = _pick_fold_in_steps(data, validation, val_task, val_folds, epochs["bpr"], k, args.device)
    _log(f"fold-in steps selected: {steps}")

    held_out = [test.fit.user.isin(test_task.users[rows]).mean() for rows in test_folds]
    results = {
        "protocol": {
            "dataset": "MovieLens 1M",
            "k": k,
            "test_cutoff": _iso(test.fit.ts.max()),
            "folds": args.folds,
            "test_fit_share": f"{1 - np.mean(held_out):.1%}",
            "epochs": epochs,
            "seeds_completed": 0,
        },
        "fold_in": {"grid": list(FOLD_IN_GRID), "validation_recall": curve, "selected_steps": steps},
        "test": {},
        "test_runs": [],
    }
    RESULTS_DIR.mkdir(exist_ok=True)
    for seed in range(args.seeds):
        results["test_runs"].append(_test_run(data, test, test_task, test_folds, epochs, steps, k, seed, args.device))
        runs = results["test_runs"]
        results["test"] = {arm: _mean_over_seeds([run[arm] for run in runs]) for arm, _ in ARMS}
        results["protocol"]["seeds_completed"] = len(runs)
        (RESULTS_DIR / "unseen_users.json").write_text(json.dumps(results, indent=2) + "\n")
        (RESULTS_DIR / "unseen_users.md").write_text(_markdown(results, k))
        _log(f"seed {seed} done: " + ", ".join(f"{arm} {runs[-1][arm]['all']['recall']:.4f}" for arm, _ in ARMS))
    print(_markdown(results, k))


if __name__ == "__main__":
    main()
