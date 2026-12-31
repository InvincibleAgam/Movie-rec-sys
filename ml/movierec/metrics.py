"""Evaluation task construction, top-k selection and ranking metrics."""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .data import LIKED_RATING, TemporalSplit, user_histories

# Users are bucketed by how many ratings they had before the cutoff. 20 is MovieLens'
# own inclusion floor, so "sparse" users are ones the dataset would normally filter out.
HISTORY_BUCKETS = (
    ("cold (0)", 0, 0),
    ("sparse (1-19)", 1, 19),
    ("active (20+)", 20, np.inf),
)


@dataclass
class EvalTask:
    users: np.ndarray  # users with at least one liked item in the evaluation window
    histories: list[np.ndarray]  # fit-window items per user, oldest first (also excluded from ranking)
    relevant: list[np.ndarray]  # items the user liked in the evaluation window
    candidates: np.ndarray  # bool mask over items seen in the fit window: the rankable universe

    def bucket_of(self) -> np.ndarray:
        sizes = np.array([len(h) for h in self.histories])
        labels = np.empty(len(sizes), dtype=object)
        for label, low, high in HISTORY_BUCKETS:
            labels[(sizes >= low) & (sizes <= high)] = label
        return labels


def build_eval_task(split: TemporalSplit, num_items: int) -> EvalTask:
    liked = split.future[split.future.rating >= LIKED_RATING]
    grouped = liked.groupby("user").item.unique()
    users = grouped.index.to_numpy(np.int64)
    candidates = np.zeros(num_items + 1, dtype=bool)
    candidates[split.fit.item.unique()] = True
    return EvalTask(
        users=users,
        histories=user_histories(split.fit, users),
        relevant=[np.asarray(items, dtype=np.int64) for items in grouped],
        candidates=candidates,
    )


def top_k(scores: np.ndarray, histories: list[np.ndarray], allowed: np.ndarray, k: int) -> np.ndarray:
    """Top-k item indices per row, skipping disallowed and already-seen items. Mutates scores."""
    scores[:, ~allowed] = -np.inf
    for row, seen in enumerate(histories):
        scores[row, seen] = -np.inf
    part = np.argpartition(-scores, k, axis=1)[:, :k]
    order = np.argsort(-np.take_along_axis(scores, part, axis=1), axis=1, kind="stable")
    return np.take_along_axis(part, order, axis=1)


def recall_at_k(ranked: np.ndarray, relevant: list[np.ndarray]) -> np.ndarray:
    return np.array([np.isin(row, rel).sum() / len(rel) for row, rel in zip(ranked, relevant)])


def ndcg_at_k(ranked: np.ndarray, relevant: list[np.ndarray]) -> np.ndarray:
    k = ranked.shape[1]
    discounts = 1.0 / np.log2(np.arange(2, k + 2))
    dcg = np.array([(np.isin(row, rel) * discounts).sum() for row, rel in zip(ranked, relevant)])
    idcg = np.array([discounts[: min(len(rel), k)].sum() for rel in relevant])
    return dcg / idcg


def summarize(ranked: np.ndarray, task: EvalTask) -> dict[str, dict[str, float]]:
    """Recall@k and NDCG@k averaged over all users and over each history bucket."""
    recall = recall_at_k(ranked, task.relevant)
    ndcg = ndcg_at_k(ranked, task.relevant)
    buckets = task.bucket_of()
    groups = {"all": np.ones(len(recall), dtype=bool)}
    groups.update({label: buckets == label for label, _, _ in HISTORY_BUCKETS})
    return {
        name: {"recall": float(recall[mask].mean()), "ndcg": float(ndcg[mask].mean()), "users": int(mask.sum())}
        for name, mask in groups.items()
        if mask.any()
    }
