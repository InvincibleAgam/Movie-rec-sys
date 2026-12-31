"""A learned ranker over the four retrievers, trained offline on MovieLens.

Stage 1 (retrieval): the top CANDIDATES_PER_SOURCE movies from popularity, item-item CF, BPR-MF and
the two-tower model, merged per user.
Stage 2 (ranking): a model scores each (user, candidate) pair from FEATURES: every retriever's
score and reciprocal rank, the movie's popularity and release year, how well its genres match
the user's history, and the history length.

Labels are the evaluation window's liked ratings (4-5 stars). This is offline learning-to-rank on
future ratings, not on logged impressions: Movie Atlas has no traffic to log.

Protocol:
  - Retrievers are fit on the validation fit window with the settings results/offline_eval.json
    selected. The ranker trains on warm validation users (at least one rating before the cutoff
    and one liked candidate), 80% to fit and 20% for early stopping, split by user.
  - Retrievers are refit on the test fit window with the same settings and seed, and the trained
    ranker scores the test users. Cold users get popularity, as the ID-based models give them.
  - Features are standardised per split with that split's own candidate statistics; no labels
    are involved, and it keeps scores from models fit on different amounts of data comparable.
  - Compared on the same users: each retriever alone, reciprocal rank fusion (untrained), and a
    learned linear ranker and MLP. Ablations drop one retriever, both its candidates and its
    features, to measure what it adds to the final list.

Usage: python -m movierec.learned_ranker [--seeds 3] [--device cpu]
Writes results/learned_ranker.json and .md.
"""
from __future__ import annotations

import argparse
import copy
import json

import numpy as np
import torch
import torch.nn.functional as F

from .baselines import BPR, ItemKNN, Popularity
from .data import MovieLens, load_movielens, temporal_splits
from .evaluate import RESULTS_DIR, _iso, _log, _mean_over_seeds
from .metrics import HISTORY_BUCKETS, EvalTask, build_eval_task, summarize, top_k
from .two_tower import TwoTower, encode_items

K = 10
CANDIDATES_PER_SOURCE = 50
RRF_K = 60  # the usual reciprocal-rank-fusion constant
SOURCES = ("popularity", "item-item CF", "BPR-MF", "two-tower")
FEATURES = ("log popularity", "item-item CF score", "BPR score", "two-tower score",
            "popularity 1/rank", "item-item CF 1/rank", "BPR 1/rank", "two-tower 1/rank",
            "release year", "genre match", "log history length")
SOURCE_FEATURES = {"popularity": (0, 4), "item-item CF": (1, 5), "BPR-MF": (2, 6), "two-tower": (3, 7)}
MAX_EPOCHS, PATIENCE = 300, 20
ARMS = (
    ("learned linear", "linear", SOURCES),
    ("learned linear, no two-tower", "linear", ("popularity", "item-item CF", "BPR-MF")),
    ("learned linear, no BPR-MF", "linear", ("popularity", "item-item CF", "two-tower")),
    ("learned MLP", "mlp", SOURCES),
    ("learned MLP, no two-tower", "mlp", ("popularity", "item-item CF", "BPR-MF")),
    ("learned MLP, no BPR-MF", "mlp", ("popularity", "item-item CF", "two-tower")),
)


class SplitFeatures:
    """Candidates and features for the warm users of one split, with each retriever's lists."""

    def __init__(self, data: MovieLens, task: EvalTask, models: dict, device: str):
        self.task = task
        self.warm = np.array([len(h) > 0 for h in task.histories])
        rows = np.flatnonzero(self.warm)
        users, histories = task.users[rows], [task.histories[r] for r in rows]
        self.rows = rows
        self.relevant = [task.relevant[r] for r in rows]
        allowed = models["popularity"].allowed
        scores = _source_scores(data, models, users, histories, device)
        # Each source's own top list, with already-seen and never-rated movies removed.
        self.lists = {name: top_k(scores[name].copy(), histories, allowed, CANDIDATES_PER_SOURCE)
                      for name in SOURCES}
        rr = {}
        for name in SOURCES:
            table = np.zeros_like(scores[name])
            np.put_along_axis(table, self.lists[name],
                              1.0 / np.arange(1, CANDIDATES_PER_SOURCE + 1, dtype=np.float32)[None, :], axis=1)
            rr[name] = table
        genre_match = _genre_match(data, histories)
        log_pop = np.log1p(models["popularity"].counts)
        year = data.item_year / max(int(data.item_year.max()), 1)
        self.columns = [
            np.broadcast_to(log_pop, scores["popularity"].shape), scores["item-item CF"], scores["BPR-MF"],
            scores["two-tower"], rr["popularity"], rr["item-item CF"], rr["BPR-MF"], rr["two-tower"],
            np.broadcast_to(year, scores["popularity"].shape), genre_match,
            np.broadcast_to(np.log1p([len(h) for h in histories])[:, None], scores["popularity"].shape),
        ]

    def candidates(self, sources: tuple[str, ...]) -> list[np.ndarray]:
        stacked = np.concatenate([self.lists[name] for name in sources], axis=1)
        return [np.unique(row) for row in stacked]

    def feature_rows(self, sources: tuple[str, ...]) -> tuple[list[np.ndarray], list[np.ndarray], list[int]]:
        """Per user: the candidate ids and their standardised features, minus dropped sources' columns."""
        keep = [c for c in range(len(FEATURES))
                if not any(c in SOURCE_FEATURES[s] for s in SOURCES if s not in sources)]
        cands = self.candidates(sources)
        feats = [np.stack([self.columns[c][u, items] for c in keep], axis=1).astype(np.float32)
                 for u, items in enumerate(cands)]
        stacked = np.concatenate(feats)
        mean, std = stacked.mean(0), stacked.std(0) + 1e-6
        return cands, [(f - mean) / std for f in feats], keep

    def pool_recall(self, sources: tuple[str, ...]) -> float:
        """Mean fraction of each warm user's liked movies that reach the merged candidate pool."""
        return float(np.mean([np.isin(rel, c).mean() for rel, c in zip(self.relevant, self.candidates(sources))]))


def _source_scores(data: MovieLens, models: dict, users: np.ndarray, histories: list[np.ndarray],
                   device: str) -> dict[str, np.ndarray]:
    knn, bpr, tower = models["item-item CF"], models["BPR-MF"], models["two-tower"]
    seen = np.zeros((len(users), data.num_items + 1), dtype=np.float32)
    for row, items in enumerate(histories):
        seen[row, items] = 1.0
    with torch.no_grad():
        user_vecs = bpr.user_emb.weight[torch.as_tensor(users, device=device)]
        bpr_scores = (user_vecs @ bpr.item_emb.weight.T + bpr.item_bias.weight.T).cpu().numpy()
    item_vecs = encode_items(tower.net, np.arange(data.num_items + 1))
    return {
        "popularity": np.tile(models["popularity"].counts, (len(users), 1)),
        "item-item CF": seen @ knn.pruned,
        "BPR-MF": bpr_scores,
        "two-tower": tower.user_vectors(users, histories) @ item_vecs.T,
    }


def _genre_match(data: MovieLens, histories: list[np.ndarray]) -> np.ndarray:
    """Cosine between each movie's genres and the genre mix of the user's history."""
    multi_hot = np.zeros((data.num_items + 1, data.num_genres + 1), dtype=np.float32)
    np.put_along_axis(multi_hot, data.item_genres, 1.0, axis=1)
    multi_hot[:, 0] = 0.0
    items = multi_hot / np.maximum(np.linalg.norm(multi_hot, axis=1, keepdims=True), 1e-6)
    profiles = np.stack([multi_hot[h].mean(0) for h in histories])
    profiles /= np.maximum(np.linalg.norm(profiles, axis=1, keepdims=True), 1e-6)
    return profiles @ items.T


def _pad(feats: list[np.ndarray], labels: list[np.ndarray]):
    width = max(len(f) for f in feats)
    x = np.zeros((len(feats), width, feats[0].shape[1]), dtype=np.float32)
    y = np.zeros((len(feats), width), dtype=np.float32)
    mask = np.zeros((len(feats), width), dtype=bool)
    for i, (f, lab) in enumerate(zip(feats, labels)):
        x[i, :len(f)], y[i, :len(f)], mask[i, :len(f)] = f, lab, True
    return torch.as_tensor(x), torch.as_tensor(y), torch.as_tensor(mask)


def listwise_loss(scores: torch.Tensor, labels: torch.Tensor, mask: torch.Tensor) -> torch.Tensor:
    """Softmax over each user's candidates; the loss is the mean -log p of their liked movies."""
    log_p = F.log_softmax(scores.masked_fill(~mask, float("-inf")), dim=1).masked_fill(~mask, 0.0)
    positives = labels * mask
    return (-(log_p * positives).sum(1) / positives.sum(1).clamp(min=1.0)).mean()


def _hits_recall(scores: torch.Tensor, labels: torch.Tensor, mask: torch.Tensor, denominators: torch.Tensor) -> float:
    top = scores.masked_fill(~mask, float("-inf")).topk(min(K, scores.shape[1]), dim=1).indices
    return float((labels.gather(1, top).sum(1) / denominators).mean())


def make_ranker(kind: str, num_features: int) -> torch.nn.Module:
    if kind == "linear":
        return torch.nn.Linear(num_features, 1)
    return torch.nn.Sequential(torch.nn.Linear(num_features, 32), torch.nn.ReLU(),
                               torch.nn.Linear(32, 16), torch.nn.ReLU(), torch.nn.Linear(16, 1))


def train_ranker(kind: str, feats: list[np.ndarray], labels: list[np.ndarray], denominators: list[int],
                 seed: int) -> torch.nn.Module:
    """Full-batch Adam on the listwise loss; keeps the epoch with the best held-out Recall@K."""
    usable = [i for i, lab in enumerate(labels) if lab.any()]
    order = np.random.default_rng(seed).permutation(usable)
    held = order[: max(1, len(order) // 5)]
    fit = order[len(held):]
    x, y, m = _pad([feats[i] for i in fit], [labels[i] for i in fit])
    hx, hy, hm = _pad([feats[i] for i in held], [labels[i] for i in held])
    hd = torch.as_tensor([denominators[i] for i in held], dtype=torch.float32)
    torch.manual_seed(seed)
    model = make_ranker(kind, x.shape[2])
    optimizer = torch.optim.Adam(model.parameters(), lr=1e-2 if kind == "linear" else 3e-3, weight_decay=1e-4)
    best, best_state, bad = -1.0, copy.deepcopy(model.state_dict()), 0
    for _ in range(MAX_EPOCHS):
        model.train()
        optimizer.zero_grad()
        listwise_loss(model(x).squeeze(-1), y, m).backward()
        optimizer.step()
        model.eval()
        with torch.no_grad():
            recall = _hits_recall(model(hx).squeeze(-1), hy, hm, hd)
        if recall > best + 1e-9:
            best, best_state, bad = recall, copy.deepcopy(model.state_dict()), 0
        else:
            bad += 1
            if bad >= PATIENCE:
                break
    model.load_state_dict(best_state)
    model.eval()
    return model


def _full_ranking(split: SplitFeatures, popular: np.ndarray, warm_lists: list[np.ndarray]) -> np.ndarray:
    """Top-K for every evaluated user: the given lists for warm users, popularity for cold ones."""
    ranked = np.tile(popular, (len(split.task.users), 1))
    for row, items in zip(split.rows, warm_lists):
        ranked[row] = items[:K]
    return ranked


def _rrf_lists(split: SplitFeatures, sources: tuple[str, ...]) -> list[np.ndarray]:
    out = []
    for u, items in enumerate(split.candidates(sources)):
        score = np.zeros(len(items))
        for name in sources:
            ranks = {item: r for r, item in enumerate(split.lists[name][u].tolist(), start=1)}
            score += np.array([1.0 / (RRF_K + ranks[i]) if i in ranks else 0.0 for i in items.tolist()])
        out.append(items[np.argsort(-score, kind="stable")])
    return out


def _ranked_by(model: torch.nn.Module, cands: list[np.ndarray], feats: list[np.ndarray]) -> list[np.ndarray]:
    with torch.no_grad():
        return [c[np.argsort(-model(torch.as_tensor(f)).squeeze(-1).numpy(), kind="stable")]
                for c, f in zip(cands, feats)]


def _fit_retrievers(data, fit, epochs: dict, neighbors: int, seed: int, device: str) -> dict:
    pop = Popularity()
    pop.fit(data, fit)
    knn = ItemKNN(neighbors)
    knn.fit(data, fit)
    bpr = BPR(seed=seed, device=device)
    bpr.fit(data, fit, epochs=epochs["bpr"])
    tower = TwoTower(seed=seed, device=device)
    tower.fit(data, fit, epochs=epochs["two_tower"])
    return {"popularity": pop, "item-item CF": knn, "BPR-MF": bpr, "two-tower": tower}


def run_seed(data, validation, test, val_task, test_task, epochs, neighbors, seed, device) -> dict:
    val_models = _fit_retrievers(data, validation.fit, epochs, neighbors, seed, device)
    val = SplitFeatures(data, val_task, val_models, device)
    test_models = _fit_retrievers(data, test.fit, epochs, neighbors, seed, device)
    tst = SplitFeatures(data, test_task, test_models, device)
    _log(f"  seed {seed}: retrievers fit; {len(val.rows)} warm validation users, {len(tst.rows)} warm test users")

    popular = test_models["popularity"].recommend(np.array([0]), [np.empty(0, dtype=np.int64)], K)[0]
    run = {"summaries": {}, "pool_recall": {}, "linear_weights": None}
    for name in SOURCES:  # each retriever alone, exactly as offline_eval scores it
        run["summaries"][name] = summarize(test_models[name].recommend(test_task.users, test_task.histories, K),
                                           test_task)
    run["summaries"]["reciprocal rank fusion (untrained)"] = summarize(
        _full_ranking(tst, popular, _rrf_lists(tst, SOURCES)), test_task)
    for label, kind, sources in ARMS:
        cands, feats, keep = val.feature_rows(sources)
        labels = [np.isin(c, rel).astype(np.float32) for c, rel in zip(cands, val.relevant)]
        model = train_ranker(kind, feats, labels, [len(rel) for rel in val.relevant], seed)
        t_cands, t_feats, _ = tst.feature_rows(sources)
        run["summaries"][label] = summarize(_full_ranking(tst, popular, _ranked_by(model, t_cands, t_feats)), test_task)
        if label == "learned linear":
            run["linear_weights"] = {FEATURES[c]: float(w) for c, w in zip(keep, model.weight.detach()[0].tolist())}
        _log(f"  seed {seed} {label}: test Recall@{K} {run['summaries'][label]['all']['recall']:.4f}")
    for sources in (SOURCES, ARMS[1][2], ARMS[2][2]):
        missing = [s for s in SOURCES if s not in sources]
        run["pool_recall"]["all four" if not missing else f"without {missing[0]}"] = tst.pool_recall(sources)
    return run


def _markdown(results: dict) -> str:
    groups = ["all"] + [label for label, _, _ in HISTORY_BUCKETS]
    arms = results["test"]
    first = next(iter(arms.values()))
    header = " | ".join(f"{g} (n={first[g]['users']})" for g in groups if g in first)
    p = results["protocol"]
    lines = [
        f"# Learned ranker over four retrievers (MovieLens 1M, k={K})",
        "",
        f"Candidates: the top {CANDIDATES_PER_SOURCE} from each retriever, merged. The ranker trains on warm "
        f"validation users (fit before {p['validation_cutoff']}) with liked-in-window labels and is scored on "
        f"test users (fit before {p['test_cutoff']}). Retriever settings from offline_eval.json: {p['settings']}. "
        f"Cold users get popularity in every merged arm. Seeds completed: {p['seeds_completed']}.",
        "",
    ]
    for metric, title in (("recall", f"Recall@{K}"), ("ndcg", f"NDCG@{K}")):
        lines += [f"## {title} (test window)", "", f"| arm | {header} |", "|---" * (len(groups) + 1) + "|"]
        for name, summary in arms.items():
            cells = [f"{summary[g][metric]:.4f} ± {summary[g][f'{metric}_std']:.4f}" for g in groups if g in summary]
            lines.append(f"| {name} | " + " | ".join(cells) + " |")
        lines.append("")
    lines += ["## Candidate pool recall (warm test users)", "",
              "Share of each user's liked movies that reach the merged pool: the ceiling for any ranker.", ""]
    lines += [f"- {name}: {value:.4f}" for name, value in results["pool_recall"].items()]
    lines += ["", "## Learned linear weights (standardised features, mean over seeds)", ""]
    lines += [f"- {name}: {value:+.3f}" for name, value in
              sorted(results["linear_weights"].items(), key=lambda kv: -abs(kv[1]))]
    lines += ["", "± is the standard deviation over seeds (retriever training and ranker initialisation)."]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--seeds", type=int, default=3)
    parser.add_argument("--device", default="cpu")
    args = parser.parse_args()

    selected = json.loads((RESULTS_DIR / "offline_eval.json").read_text())["models"]
    epochs = {"bpr": selected["BPR-MF"]["selected"]["epochs"], "two_tower": selected["two-tower"]["selected"]["epochs"]}
    neighbors = selected["item-item CF"]["selected"]["neighbors"]
    data = load_movielens()
    validation, test = temporal_splits(data.ratings)
    val_task, test_task = build_eval_task(validation, data.num_items), build_eval_task(test, data.num_items)
    _log(f"settings: epochs {epochs}, neighbours {neighbors}")

    runs = []
    results = {"protocol": {"validation_cutoff": _iso(validation.fit.ts.max()), "test_cutoff": _iso(test.fit.ts.max()),
                            "settings": {**epochs, "neighbors": neighbors}, "seeds_completed": 0}}
    RESULTS_DIR.mkdir(exist_ok=True)
    for seed in range(args.seeds):
        runs.append(run_seed(data, validation, test, val_task, test_task, epochs, neighbors, seed, args.device))
        results["protocol"]["seeds_completed"] = len(runs)
        results["test"] = {name: _mean_over_seeds([r["summaries"][name] for r in runs]) for name in runs[0]["summaries"]}
        results["pool_recall"] = {name: float(np.mean([r["pool_recall"][name] for r in runs]))
                                  for name in runs[0]["pool_recall"]}
        results["linear_weights"] = {name: float(np.mean([r["linear_weights"][name] for r in runs]))
                                     for name in runs[0]["linear_weights"]}
        results["test_runs"] = runs
        (RESULTS_DIR / "learned_ranker.json").write_text(json.dumps(results, indent=2) + "\n")
        (RESULTS_DIR / "learned_ranker.md").write_text(_markdown(results))
    print(_markdown(results))


if __name__ == "__main__":
    main()
