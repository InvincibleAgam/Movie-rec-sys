import numpy as np
import torch

from movierec.data import temporal_splits, user_histories
from movierec.two_tower import grouped_interactions, sample_histories


def test_temporal_split_never_lets_a_model_see_the_future(tiny_movielens):
    validation, test = temporal_splits(tiny_movielens.ratings)
    for split in (validation, test):
        assert split.fit.ts.max() < split.future.ts.min()
    assert validation.future.ts.max() < test.future.ts.min()
    assert len(test.fit) == len(validation.fit) + len(validation.future)


def test_user_histories_are_oldest_first(tiny_movielens):
    ratings = tiny_movielens.ratings
    histories = user_histories(ratings, np.array([3, 999]))
    expected = ratings[ratings.user == 3].sort_values("ts").item.to_numpy()
    assert histories[0].tolist() == expected.tolist()
    assert len(histories[1]) == 0


def _sample(ratings, num_users, history_len, empty_rate):
    items, users, first, count, position = (torch.as_tensor(a) for a in grouped_interactions(ratings, num_users))
    history = sample_histories(items, first, count, position, history_len, empty_rate)
    return items, users, history


def test_sampled_histories_hold_only_the_same_users_other_items(tiny_movielens):
    ratings = tiny_movielens.ratings
    torch.manual_seed(0)
    items, users, history = _sample(ratings, tiny_movielens.num_users, history_len=8, empty_rate=0.1)
    rated = {u: set(ratings[ratings.user == u].item) for u in range(tiny_movielens.num_users)}
    assert history.shape == (len(ratings), 8)
    for target, user, row in zip(items.tolist(), users.tolist(), history.tolist()):
        drawn = [i for i in row if i != 0]
        assert target not in drawn
        assert set(drawn) <= rated[user]
        # Padding only ever trails the drawn items.
        assert row == drawn + [0] * (8 - len(drawn))


def test_history_size_varies_and_empty_rate_is_respected(tiny_movielens):
    ratings = tiny_movielens.ratings
    torch.manual_seed(0)
    _, _, varied = _sample(ratings, tiny_movielens.num_users, history_len=8, empty_rate=0.0)
    sizes = (varied > 0).sum(1)
    assert sizes.min() >= 1 and len(set(sizes.tolist())) > 4
    _, _, empty = _sample(ratings, tiny_movielens.num_users, history_len=8, empty_rate=1.0)
    assert (empty == 0).all()
