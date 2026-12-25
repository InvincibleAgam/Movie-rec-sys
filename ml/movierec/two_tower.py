"""Two-tower retrieval model trained with in-batch negatives.

User tower: mean of the features of the user's rated items + demographic embeddings
            -> MLP -> L2-normalised vector.
Item tower: item id + genre + release-year embeddings -> MLP -> L2-normalised vector.

Training predicts each rating from a random sample of the user's *other* ratings in the
training window (all of which precede the evaluation window), not from the ratings made
just before it. MovieLens users rate in bursts whose order mostly follows the site's UI,
so a "next rating" objective learns ordering artifacts. On the validation window it got
worse for active users with every epoch, while the sampled-history objective did not.
The sample size varies and some histories are empty, so the tower also learns sparse and
cold users. At inference the history is the user's most recent `inference_history_len` items.

There is no user-id embedding, so the user tower can embed any history without retraining:
users who joined after training, Movie Atlas users who are not in MovieLens, and (through
demographics) users with no history at all. Demographics are dropped at random during
training so the tower also works when they are unknown, as they are in the app.
"""
from __future__ import annotations

from pathlib import Path

import numpy as np
import pandas as pd
import torch
import torch.nn.functional as F
from torch import nn

from .baselines import EpochCallback
from .data import MovieLens
from .retrieval import ItemIndex


def _mlp(in_dim: int, hidden: int, out_dim: int, dropout: float) -> nn.Sequential:
    return nn.Sequential(nn.Linear(in_dim, hidden), nn.ReLU(), nn.Dropout(dropout), nn.Linear(hidden, out_dim))


class TwoTowerNet(nn.Module):
    def __init__(self, num_items: int, num_genres: int, num_year_buckets: int,
                 dim: int = 64, hidden: int = 256, id_dim: int = 64, side_dim: int = 16,
                 demo_dim: int = 8, dropout: float = 0.1):
        super().__init__()
        self.config = dict(num_items=num_items, num_genres=num_genres, num_year_buckets=num_year_buckets,
                           dim=dim, hidden=hidden, id_dim=id_dim, side_dim=side_dim, demo_dim=demo_dim,
                           dropout=dropout)
        # Row i holds item i's genres as a multi-hot vector normalised to sum to 1.
        self.register_buffer("genre_weights", torch.zeros(num_items + 1, num_genres + 1))
        self.register_buffer("item_year", torch.zeros(num_items + 1, dtype=torch.long))
        self.item_id = nn.Embedding(num_items + 1, id_dim, padding_idx=0)
        self.genre = nn.Embedding(num_genres + 1, side_dim, padding_idx=0)
        self.year = nn.Embedding(num_year_buckets + 1, side_dim, padding_idx=0)
        # Index 0 means "unknown" for every demographic field.
        self.gender = nn.Embedding(3, demo_dim, padding_idx=0)
        self.age = nn.Embedding(8, demo_dim, padding_idx=0)
        self.occupation = nn.Embedding(22, demo_dim, padding_idx=0)
        feature_dim = id_dim + 2 * side_dim
        self.item_mlp = _mlp(feature_dim, hidden, dim, dropout)
        self.user_mlp = _mlp(feature_dim + 3 * demo_dim, hidden, dim, dropout)

    def set_item_metadata(self, item_genres: np.ndarray, item_year: np.ndarray) -> None:
        """item_genres: [num_items + 1, max_genres] genre ids (0 = none); item_year: year buckets."""
        multi_hot = torch.zeros_like(self.genre_weights)
        multi_hot.scatter_(1, torch.as_tensor(item_genres, device=multi_hot.device), 1.0)
        multi_hot[:, 0] = 0.0
        self.genre_weights.copy_(multi_hot / multi_hot.sum(1, keepdim=True).clamp(min=1.0))
        self.item_year.copy_(torch.as_tensor(item_year))

    def feature_table(self) -> torch.Tensor:
        """Pre-MLP features of every item, [num_items + 1, feature_dim]. Row 0 (padding) is zero.

        Building the whole table once per step is far cheaper than gathering genre embeddings
        for every history position.
        """
        genres = self.genre_weights @ self.genre.weight
        return torch.cat([self.item_id.weight, genres, self.year(self.item_year)], dim=-1)

    def encode_items(self, items: torch.Tensor, table: torch.Tensor | None = None) -> torch.Tensor:
        table = self.feature_table() if table is None else table
        return F.normalize(self.item_mlp(table[items]), dim=-1)

    def encode_users(self, history: torch.Tensor, gender: torch.Tensor, age: torch.Tensor,
                     occupation: torch.Tensor, table: torch.Tensor | None = None) -> torch.Tensor:
        table = self.feature_table() if table is None else table
        # Mean over non-padding history items; an empty history pools to zeros.
        pooled = F.embedding_bag(history, table, mode="mean", padding_idx=0)
        demographics = torch.cat([self.gender(gender), self.age(age), self.occupation(occupation)], dim=-1)
        return F.normalize(self.user_mlp(torch.cat([pooled, demographics], dim=-1)), dim=-1)


def grouped_interactions(fit: pd.DataFrame, num_users: int):
    """Every interaction, grouped by user: (item, user, user's first row, user's row count, row within user)."""
    ordered = fit.sort_values(["user", "ts"], kind="stable")
    users = ordered.user.to_numpy().copy()
    items = ordered.item.to_numpy().copy()
    counts = np.bincount(users, minlength=num_users)
    first = np.concatenate([[0], np.cumsum(counts)[:-1]])
    return items, users, first[users], counts[users], np.arange(len(users)) - first[users]


def sample_histories(items: torch.Tensor, first: torch.Tensor, count: torch.Tensor, position: torch.Tensor,
                     history_len: int, empty_rate: float) -> torch.Tensor:
    """Per example, a zero-padded history of up to `history_len` of the same user's other items.

    Items are drawn with replacement from the user's rows, skipping the example's own row.
    The history size is uniform in 1..history_len, and an `empty_rate` share of histories
    (plus those of users with a single rating) are empty.
    """
    n = len(first)
    others = (count - 1).clamp(min=0)
    draw = (torch.rand(n, history_len, device=items.device) * others.unsqueeze(1)).long()
    draw = draw + (draw >= position.unsqueeze(1)).long()
    history = items[(first.unsqueeze(1) + draw).clamp(max=len(items) - 1)]
    size = torch.randint(1, history_len + 1, (n, 1), device=items.device)
    empty = (torch.rand(n, 1, device=items.device) < empty_rate) | (others.unsqueeze(1) == 0)
    size = size.masked_fill(empty, 0)
    return history.masked_fill(torch.arange(history_len, device=items.device).unsqueeze(0) >= size, 0)


def in_batch_mask(positives: torch.Tensor, users: torch.Tensor, known: torch.Tensor | None) -> torch.Tensor:
    """Cells of the in-batch score matrix to leave out of the softmax (True = masked).

    Row i's own positive sits on the diagonal and is never masked. Off the diagonal, a column is
    masked if it holds the same movie as row i's positive (a duplicate) or, when `known` is given,
    any movie that row i's user rated in the training data (a false negative).
    """
    masked = positives.unsqueeze(1) == positives.unsqueeze(0)
    if known is not None:
        masked |= known[users][:, positives]
    masked.fill_diagonal_(False)
    return masked


def pad_recent(histories: list[np.ndarray], history_len: int) -> np.ndarray:
    padded = np.zeros((len(histories), history_len), dtype=np.int64)
    for row, items in enumerate(histories):
        recent = np.asarray(items)[-history_len:]
        if len(recent):
            padded[row, history_len - len(recent):] = recent
    return padded


@torch.no_grad()
def encode_histories(net: TwoTowerNet, histories: list[np.ndarray], history_len: int,
                     demographics: np.ndarray | None = None) -> np.ndarray:
    """User-tower vectors for item histories (oldest first). demographics: [n, 3] or None for unknown."""
    net.eval()
    device = net.item_year.device
    history = torch.as_tensor(pad_recent(histories, history_len), device=device)
    if demographics is None:
        demo = torch.zeros(len(histories), 3, dtype=torch.long, device=device)
    else:
        demo = torch.as_tensor(demographics, device=device)
    return net.encode_users(history, demo[:, 0], demo[:, 1], demo[:, 2]).cpu().numpy()


@torch.no_grad()
def encode_items(net: TwoTowerNet, items: np.ndarray) -> np.ndarray:
    net.eval()
    return net.encode_items(torch.as_tensor(items, device=net.item_year.device)).cpu().numpy()


class TwoTower:
    name = "two-tower"

    def __init__(self, dim: int = 64, history_len: int = 50, inference_history_len: int = 200,
                 empty_history_rate: float = 0.1, temperature: float = 0.05, lr: float = 1e-3,
                 batch_size: int = 1024, demographic_dropout: float = 0.25, logq_correction: bool = True,
                 mask_known_positives: bool = False, seed: int = 0, device: str = "cpu"):
        self.dim, self.temperature, self.lr = dim, temperature, lr
        self.history_len, self.inference_history_len = history_len, inference_history_len
        self.empty_history_rate = empty_history_rate
        self.batch_size, self.demographic_dropout = batch_size, demographic_dropout
        self.logq_correction, self.seed, self.device = logq_correction, seed, device
        # Also mask in-batch negatives that the row's user rated in the training data, not only
        # copies of the row's own positive. Off by default so the committed results reproduce.
        self.mask_known_positives = mask_known_positives

    def fit(self, data: MovieLens, fit: pd.DataFrame, epochs: int, on_epoch: EpochCallback | None = None) -> None:
        torch.manual_seed(self.seed)
        rng = np.random.default_rng(self.seed)
        device = self.device
        self.data = data
        self.net = TwoTowerNet(data.num_items, data.num_genres, data.num_year_buckets, dim=self.dim).to(device)
        self.net.set_item_metadata(data.item_genres, data.item_year)
        frequency = np.bincount(fit.item.to_numpy(), minlength=data.num_items + 1)
        self.allowed = frequency > 0

        target, user, first, count, position = (torch.as_tensor(a, device=device)
                                                for a in grouped_interactions(fit, data.num_users))
        demographics = torch.as_tensor(
            np.stack([data.user_gender, data.user_age, data.user_occupation], axis=1), device=device)
        # logQ correction: in-batch negatives are sampled in proportion to item frequency, which
        # over-penalises popular items. Subtracting log(sampling probability) removes that bias.
        log_q = torch.as_tensor(np.log(np.maximum(frequency, 1) / frequency.sum()), dtype=torch.float32,
                                device=device)
        # Who rated what in the training data, as a dense user x movie lookup: 6,040 x 3,884
        # booleans (~23 MB) for MovieLens 1M. A catalogue in the millions would need a sparse one.
        known = None
        if self.mask_known_positives:
            known = torch.zeros(data.num_users, data.num_items + 1, dtype=torch.bool, device=device)
            known[user, target] = True
        optimizer = torch.optim.Adam(self.net.parameters(), lr=self.lr)

        for epoch in range(1, epochs + 1):
            self.net.train()
            order = torch.as_tensor(rng.permutation(len(target)), device=device)
            for begin in range(0, len(order), self.batch_size):
                batch = order[begin: begin + self.batch_size]
                history = sample_histories(target, first[batch], count[batch], position[batch],
                                           self.history_len, self.empty_history_rate)
                demo = demographics[user[batch]]
                drop = torch.rand(len(batch), 1, device=device) < self.demographic_dropout
                demo = demo.masked_fill(drop, 0)
                positives = target[batch]

                table = self.net.feature_table()
                user_vecs = self.net.encode_users(history, demo[:, 0], demo[:, 1], demo[:, 2], table)
                item_vecs = self.net.encode_items(positives, table)
                logits = user_vecs @ item_vecs.T / self.temperature
                if self.logq_correction:
                    logits = logits - log_q[positives].unsqueeze(0)
                # The same movie can be the positive for several rows; don't treat it as a negative
                # (and, with mask_known_positives, nor any other movie the row's user rated).
                logits = logits.masked_fill(in_batch_mask(positives, user[batch], known), float("-inf"))
                loss = F.cross_entropy(logits, torch.arange(len(batch), device=device))

                optimizer.zero_grad()
                loss.backward()
                optimizer.step()
            self.index = self.build_index()
            if on_epoch is not None and not on_epoch(epoch):
                break

    def build_index(self, kind: str = "flat") -> ItemIndex:
        items = np.flatnonzero(self.allowed)
        return ItemIndex(items, encode_items(self.net, items), kind=kind)

    def user_vectors(self, users: np.ndarray, histories: list[np.ndarray]) -> np.ndarray:
        demographics = np.stack([self.data.user_gender[users], self.data.user_age[users],
                                 self.data.user_occupation[users]], axis=1)
        return encode_histories(self.net, histories, self.inference_history_len, demographics)

    def recommend(self, users: np.ndarray, histories: list[np.ndarray], k: int) -> np.ndarray:
        ids, _ = self.index.search(self.user_vectors(users, histories), k, exclude=histories)
        return ids

    def save(self, path: Path) -> None:
        torch.save({"config": self.net.config, "inference_history_len": self.inference_history_len,
                    "state_dict": self.net.state_dict()}, path)


def load_net(path: Path, device: str = "cpu") -> tuple[TwoTowerNet, int]:
    """Returns the network and how many of the most recent history items it should be given."""
    checkpoint = torch.load(path, map_location=device)
    net = TwoTowerNet(**checkpoint["config"]).to(device)
    net.load_state_dict(checkpoint["state_dict"])
    net.eval()
    return net, checkpoint["inference_history_len"]
