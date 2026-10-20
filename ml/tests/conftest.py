import numpy as np
import pandas as pd
import pytest

from movierec.data import MovieLens

NUM_USERS = 30
NUM_ITEMS = 40


@pytest.fixture
def tiny_movielens() -> MovieLens:
    """A small MovieLens-shaped dataset: 30 users x 12 ratings each over 40 movies."""
    rng = np.random.default_rng(0)
    rows = []
    for user in range(NUM_USERS):
        for item in rng.choice(np.arange(1, NUM_ITEMS + 1), size=12, replace=False):
            rows.append((user, int(item), int(rng.integers(1, 6)), int(rng.integers(0, 100_000))))
    ratings = pd.DataFrame(rows, columns=["user", "item", "rating", "ts"])
    item_genres = np.zeros((NUM_ITEMS + 1, 2), dtype=np.int64)
    item_genres[1:, 0] = rng.integers(1, 4, NUM_ITEMS)
    imdb_ids = [None] + [f"tt{i:07d}" for i in range(1, NUM_ITEMS + 1)]
    imdb_ids[NUM_ITEMS] = None  # one movie with no IMDb link, like ~25% of ML-1M
    return MovieLens(
        ratings=ratings,
        num_users=NUM_USERS,
        num_items=NUM_ITEMS,
        num_genres=3,
        num_year_buckets=5,
        item_movie_id=np.arange(NUM_ITEMS + 1),
        item_imdb_id=imdb_ids,
        item_title=[""] + [f"Movie {i}" for i in range(1, NUM_ITEMS + 1)],
        item_genres=item_genres,
        item_year=np.concatenate([[0], rng.integers(1, 6, NUM_ITEMS)]),
        user_gender=rng.integers(1, 3, NUM_USERS),
        user_age=rng.integers(1, 8, NUM_USERS),
        user_occupation=rng.integers(1, 22, NUM_USERS),
    )
