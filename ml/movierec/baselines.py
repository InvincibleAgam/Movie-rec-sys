"""Baselines the two-tower model is compared against: popularity, item-item CF and BPR-MF.

Every model exposes fit(data, fit_frame, ...) and recommend(users, histories, k). Users with
an empty history fall back to popularity for the ID-based models, as they would in serving.
"""
from __future__ import annotations

from typing import Callable

import numpy as np
import pandas as pd
import torch
import torch.nn.functional as F

from .data import LIKED_RATING, MovieLens
from .metrics import top_k

EpochCallback = Callable[[int], bool]  # receives the finished epoch, returns False to stop


def _popularity(data: MovieLens, fit: pd.DataFrame) -> np.ndarray:
    return np.bincount(fit.item.to_numpy(), minlength=data.num_items + 1).astype(np.float32)


def _fill_cold_rows(scores: np.ndarray, histories: list[np.ndarray], popularity: np.ndarray) -> np.ndarray:
    cold = np.array([len(h) == 0 for h in histories])
    scores[cold] = popularity
    return scores


class Popularity:
    name = "popularity"

    def fit(self, data: MovieLens, fit: pd.DataFrame) -> None:
        self.counts = _popularity(data, fit)
        self.allowed = self.counts > 0

    def recommend(self, users: np.ndarray, histories: list[np.ndarray], k: int) -> np.ndarray:
        scores = np.tile(self.counts, (len(users), 1))
        return top_k(scores, histories, self.allowed, k)


class ItemKNN:
    """Item-item CF over cosine-normalised co-occurrence.

    Co-occurrence uses the inverse-user-frequency weight and the "both liked it" bonus from
    CollaborativeFilteringService: each user contributes 1 / log2(2 + |items|) per pair, x1.5
    when both items were rated 4+. Only the top `neighbors` similarities per item are kept.
    """

    name = "item-item CF"

    def __init__(self, neighbors: int = 100):
        self.neighbors = neighbors

    def fit(self, data: MovieLens, fit: pd.DataFrame) -> None:
        self.popularity = _popularity(data, fit)
        self.allowed = self.popularity > 0
        shape = (data.num_users, data.num_items + 1)
        rated = np.zeros(shape, dtype=np.float32)
        rated[fit.user, fit.item] = 1.0
        liked_rows = fit[fit.rating >= LIKED_RATING]
        liked = np.zeros(shape, dtype=np.float32)
        liked[liked_rows.user, liked_rows.item] = 1.0

        user_weight = 1.0 / np.log2(2.0 + rated.sum(axis=1, keepdims=True))
        co = (rated * user_weight).T @ rated + 0.5 * (liked * user_weight).T @ liked
        norm = np.sqrt(np.diag(co))
        with np.errstate(divide="ignore", invalid="ignore"):
            similarity = np.nan_to_num(co / np.outer(norm, norm))
        np.fill_diagonal(similarity, 0.0)
        self.similarity = similarity
        self.set_neighbors(self.neighbors)

    def set_neighbors(self, neighbors: int) -> None:
        self.neighbors = neighbors
        keep = np.argpartition(-self.similarity, neighbors, axis=1)[:, :neighbors]
        pruned = np.zeros_like(self.similarity)
        np.put_along_axis(pruned, keep, np.take_along_axis(self.similarity, keep, axis=1), axis=1)
        self.pruned = pruned

    def recommend(self, users: np.ndarray, histories: list[np.ndarray], k: int) -> np.ndarray:
        seen = np.zeros((len(users), self.pruned.shape[0]), dtype=np.float32)
        for row, items in enumerate(histories):
            seen[row, items] = 1.0
        scores = _fill_cold_rows(seen @ self.pruned, histories, self.popularity)
        return top_k(scores, histories, self.allowed, k)


class BPR:
    """Matrix factorisation trained with the BPR pairwise loss and uniform negative sampling."""

    name = "BPR-MF"

    def __init__(self, dim: int = 64, lr: float = 1e-3, reg: float = 1e-4, batch_size: int = 4096,
                 fold_in_steps: int | None = None, seed: int = 0, device: str = "cpu"):
        self.dim, self.lr, self.reg = dim, lr, reg
        self.batch_size, self.seed, self.device = batch_size, seed, device
        # When set, recommend() ignores the trained user table and fits each user's vector from the
        # history it is given (fold-in), as serving must for users who weren't in the training data.
        self.fold_in_steps = fold_in_steps

    def fit(self, data: MovieLens, fit: pd.DataFrame, epochs: int, on_epoch: EpochCallback | None = None) -> None:
        torch.manual_seed(self.seed)
        rng = np.random.default_rng(self.seed)
        self.popularity = _popularity(data, fit)
        self.allowed = self.popularity > 0
        self.negatives_pool = negatives_pool = np.flatnonzero(self.allowed)

        self.user_emb = torch.nn.Embedding(data.num_users, self.dim).to(self.device)
        self.item_emb = torch.nn.Embedding(data.num_items + 1, self.dim).to(self.device)
        self.item_bias = torch.nn.Embedding(data.num_items + 1, 1).to(self.device)
        for table in (self.user_emb, self.item_emb):
            torch.nn.init.normal_(table.weight, std=0.01)
        torch.nn.init.zeros_(self.item_bias.weight)
        params = [*self.user_emb.parameters(), *self.item_emb.parameters(), *self.item_bias.parameters()]
        optimizer = torch.optim.Adam(params, lr=self.lr)

        users = torch.tensor(fit.user.to_numpy(), device=self.device)
        items = torch.tensor(fit.item.to_numpy(), device=self.device)
        for epoch in range(1, epochs + 1):
            order = torch.as_tensor(rng.permutation(len(users)), device=self.device)
            for start in range(0, len(order), self.batch_size):
                batch = order[start: start + self.batch_size]
                u, i = users[batch], items[batch]
                j = torch.as_tensor(negatives_pool[rng.integers(len(negatives_pool), size=len(batch))],
                                    device=self.device)
                pu, qi, qj = self.user_emb(u), self.item_emb(i), self.item_emb(j)
                margin = (pu * (qi - qj)).sum(-1) + (self.item_bias(i) - self.item_bias(j)).squeeze(-1)
                l2 = pu.pow(2).sum() + qi.pow(2).sum() + qj.pow(2).sum()
                loss = -F.logsigmoid(margin).mean() + self.reg * l2 / len(batch)
                optimizer.zero_grad()
                loss.backward()
                optimizer.step()
            if on_epoch is not None and not on_epoch(epoch):
                break

    def fold_in(self, histories: list[np.ndarray], steps: int) -> torch.Tensor:
        """Vectors for users the model never trained on, fitted from their histories alone.

        Every item vector and bias stays frozen and only the new users' vectors move, under the
        same per-pair objective as fit: the BPR loss plus L2 on the user vector. Each Adam step
        uses every (user, rated item) pair once with a fresh uniform negative, so the step count
        plays the role fit's epoch count plays: it is the only regularisation beyond the weak L2.
        """
        rng = np.random.default_rng(self.seed)
        generator = torch.Generator().manual_seed(self.seed)
        vectors = (torch.randn(len(histories), self.dim, generator=generator) * 0.01).to(self.device)
        sizes = [len(h) for h in histories]
        if steps == 0 or sum(sizes) == 0:
            return vectors
        vectors.requires_grad_()
        rows = torch.as_tensor(np.repeat(np.arange(len(histories)), sizes), device=self.device)
        items = torch.as_tensor(np.concatenate(histories), device=self.device)
        optimizer = torch.optim.Adam([vectors], lr=self.lr)
        with torch.enable_grad():
            q_pos = self.item_emb.weight[items].detach()
            b_pos = self.item_bias.weight[items, 0].detach()
            for _ in range(steps):
                neg = torch.as_tensor(self.negatives_pool[rng.integers(len(self.negatives_pool), size=len(items))],
                                      device=self.device)
                pu = vectors[rows]
                margin = ((pu * (q_pos - self.item_emb.weight[neg].detach())).sum(-1)
                          + b_pos - self.item_bias.weight[neg, 0].detach())
                loss = (-F.logsigmoid(margin) + self.reg * pu.pow(2).sum(-1)).mean()
                optimizer.zero_grad()
                loss.backward()
                optimizer.step()
        return vectors.detach()

    @torch.no_grad()
    def recommend(self, users: np.ndarray, histories: list[np.ndarray], k: int) -> np.ndarray:
        if self.fold_in_steps is None:
            user_vecs = self.user_emb.weight[torch.tensor(users, device=self.device)]
        else:
            user_vecs = self.fold_in(histories, self.fold_in_steps)
        scores = (user_vecs @ self.item_emb.weight.T + self.item_bias.weight.T).cpu().numpy()
        scores = _fill_cold_rows(scores, histories, self.popularity)
        return top_k(scores, histories, self.allowed, k)
