"""MovieLens 1M loading and the global time-based split shared by every model.

Index conventions used across the package:
  * users are 0..num_users-1 (row order of users.dat)
  * items are 1..num_items; index 0 is reserved for padding in history sequences
"""
from __future__ import annotations

import re
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import pandas as pd

ML1M_URL = "https://files.grouplens.org/datasets/movielens/ml-1m.zip"
# ML-1M has no IMDb ids. MovieLens keeps movieIds stable across releases, so the
# links.csv shipped with ml-latest-small maps most ML-1M movies to IMDb.
LINKS_URL = "https://files.grouplens.org/datasets/movielens/ml-latest-small.zip"
DEFAULT_DATA_DIR = Path(__file__).resolve().parents[1] / "data"

# A future rating of 4 or 5 counts as a relevant item at evaluation time.
LIKED_RATING = 4

_AGE_CODES = (1, 18, 25, 35, 45, 50, 56)
_YEAR_PATTERN = re.compile(r"\((\d{4})\)\s*$")


@dataclass
class MovieLens:
    ratings: pd.DataFrame  # user, item, rating, ts (package indices, not raw ids)
    num_users: int
    num_items: int  # excludes padding row 0
    num_genres: int
    num_year_buckets: int
    item_movie_id: np.ndarray  # [num_items + 1] raw MovieLens movieId, 0 for padding
    item_imdb_id: list[str | None]  # [num_items + 1] "tt0133093"-style id when known
    item_title: list[str]  # [num_items + 1]
    item_genres: np.ndarray  # [num_items + 1, max_genres] genre ids, 0 = none
    item_year: np.ndarray  # [num_items + 1] 5-year release bucket, 0 = unknown
    user_gender: np.ndarray  # [num_users] 1..2
    user_age: np.ndarray  # [num_users] 1..7
    user_occupation: np.ndarray  # [num_users] 1..21


@dataclass
class TemporalSplit:
    name: str
    fit: pd.DataFrame  # everything before the cutoff: the only data a model may learn from
    future: pd.DataFrame  # the evaluation window after the cutoff


def _download_and_unzip(url: str, data_dir: Path, folder: str) -> Path:
    target = data_dir / folder
    if target.exists():
        return target
    data_dir.mkdir(parents=True, exist_ok=True)
    archive = data_dir / f"{folder}.zip"
    urllib.request.urlretrieve(url, archive)
    with zipfile.ZipFile(archive) as zf:
        zf.extractall(data_dir)
    return target


def _read_dat(path: Path, names: list[str]) -> pd.DataFrame:
    return pd.read_csv(path, sep="::", engine="python", names=names, encoding="latin-1")


def load_movielens(data_dir: Path = DEFAULT_DATA_DIR) -> MovieLens:
    ml1m = _download_and_unzip(ML1M_URL, data_dir, "ml-1m")
    links_dir = _download_and_unzip(LINKS_URL, data_dir, "ml-latest-small")

    ratings = _read_dat(ml1m / "ratings.dat", ["user_id", "movie_id", "rating", "ts"])
    movies = _read_dat(ml1m / "movies.dat", ["movie_id", "title", "genres"])
    users = _read_dat(ml1m / "users.dat", ["user_id", "gender", "age", "occupation", "zip"])
    links = pd.read_csv(links_dir / "links.csv", dtype={"imdbId": str})

    movie_index = {mid: idx + 1 for idx, mid in enumerate(movies.movie_id)}
    user_index = {uid: idx for idx, uid in enumerate(users.user_id)}
    num_items = len(movies)

    genre_lists = movies.genres.str.split("|")
    genre_vocab = {g: i + 1 for i, g in enumerate(sorted({g for gs in genre_lists for g in gs}))}
    max_genres = max(len(gs) for gs in genre_lists)
    item_genres = np.zeros((num_items + 1, max_genres), dtype=np.int64)
    for row, gs in enumerate(genre_lists, start=1):
        item_genres[row, : len(gs)] = [genre_vocab[g] for g in gs]

    years = movies.title.str.extract(_YEAR_PATTERN)[0].astype(float)
    item_year = np.zeros(num_items + 1, dtype=np.int64)
    item_year[1:] = np.where(years.isna(), 0, np.clip((years.fillna(1915) - 1915) // 5, 0, None) + 1)

    imdb_by_movie = dict(zip(links.movieId, "tt" + links.imdbId))
    item_movie_id = np.zeros(num_items + 1, dtype=np.int64)
    item_movie_id[1:] = movies.movie_id.to_numpy()

    frame = pd.DataFrame({
        "user": ratings.user_id.map(user_index).to_numpy(np.int64),
        "item": ratings.movie_id.map(movie_index).to_numpy(np.int64),
        "rating": ratings.rating.to_numpy(np.int64),
        "ts": ratings.ts.to_numpy(np.int64),
    })

    return MovieLens(
        ratings=frame,
        num_users=len(users),
        num_items=num_items,
        num_genres=len(genre_vocab),
        num_year_buckets=int(item_year.max()),
        item_movie_id=item_movie_id,
        item_imdb_id=[None] + [imdb_by_movie.get(mid) for mid in movies.movie_id],
        item_title=[""] + movies.title.tolist(),
        item_genres=item_genres,
        item_year=item_year,
        user_gender=users.gender.map({"F": 1, "M": 2}).to_numpy(np.int64),
        user_age=users.age.map({code: i + 1 for i, code in enumerate(_AGE_CODES)}).to_numpy(np.int64),
        user_occupation=users.occupation.to_numpy(np.int64) + 1,
    )


def temporal_splits(
        ratings: pd.DataFrame,
        val_quantile: float = 0.8,
        test_quantile: float = 0.9,
) -> tuple[TemporalSplit, TemporalSplit]:
    """Global time-based split: one wall-clock cutoff for every user, so no model sees the future.

    validation: fit on [start, t_val),  evaluate on [t_val, t_test)  -> picks hyperparameters
    test:       fit on [start, t_test), evaluate on [t_test, end]   -> reported numbers
    """
    t_val, t_test = np.quantile(ratings.ts, [val_quantile, test_quantile])
    validation = TemporalSplit(
        "validation",
        fit=ratings[ratings.ts < t_val],
        future=ratings[(ratings.ts >= t_val) & (ratings.ts < t_test)],
    )
    test = TemporalSplit("test", fit=ratings[ratings.ts < t_test], future=ratings[ratings.ts >= t_test])
    return validation, test


def user_histories(fit: pd.DataFrame, users: np.ndarray) -> list[np.ndarray]:
    """Items each user interacted with in the fit window, oldest first."""
    ordered = fit.sort_values(["user", "ts"], kind="stable")
    items = ordered.item.to_numpy()
    keys, starts, counts = np.unique(ordered.user.to_numpy(), return_index=True, return_counts=True)
    spans = {u: (s, s + c) for u, s, c in zip(keys.tolist(), starts.tolist(), counts.tolist())}
    empty = np.empty(0, dtype=np.int64)
    return [items[slice(*spans[u])] if u in spans else empty for u in np.asarray(users).tolist()]
