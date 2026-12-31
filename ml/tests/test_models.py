import numpy as np
import pytest
import torch

from movierec.baselines import BPR, ItemKNN, Popularity
from movierec.data import user_histories
from movierec.two_tower import TwoTower, encode_histories, in_batch_mask, load_net

K = 5


def _check_recommendations(ranked, histories, allowed):
    assert ranked.shape == (len(histories), K)
    for row, seen in zip(ranked, histories):
        assert len(set(row.tolist())) == K
        assert not np.isin(row, seen).any()
        assert allowed[row].all()


@pytest.mark.parametrize("make", [
    Popularity,
    lambda: ItemKNN(neighbors=10),
])
def test_baselines_rank_unseen_known_items(tiny_movielens, make):
    model = make()
    model.fit(tiny_movielens, tiny_movielens.ratings)
    users = np.arange(tiny_movielens.num_users)
    histories = user_histories(tiny_movielens.ratings, users)
    _check_recommendations(model.recommend(users, histories, K), histories, model.allowed)


@pytest.mark.parametrize("make", [
    lambda: BPR(dim=8, batch_size=64),
    lambda: TwoTower(dim=8, history_len=4, batch_size=64),
    lambda: TwoTower(dim=8, history_len=4, batch_size=64, mask_known_positives=True),
])
def test_trained_models_rank_unseen_known_items_and_report_each_epoch(tiny_movielens, make):
    model = make()
    finished = []
    model.fit(tiny_movielens, tiny_movielens.ratings, epochs=3, on_epoch=lambda e: finished.append(e) or e < 2)
    assert finished == [1, 2]
    users = np.arange(tiny_movielens.num_users)
    histories = user_histories(tiny_movielens.ratings, users)
    # An empty history must still get recommendations (popularity or demographics).
    histories[0] = np.empty(0, dtype=np.int64)
    _check_recommendations(model.recommend(users, histories, K), histories, model.allowed)


def test_bpr_fold_in_fits_users_it_never_trained_on(tiny_movielens):
    ratings = tiny_movielens.ratings
    held_out = np.arange(5)
    model = BPR(dim=8, lr=1e-2, batch_size=64, fold_in_steps=200)
    model.fit(tiny_movielens, ratings[~ratings.user.isin(held_out)], epochs=20)
    histories = user_histories(ratings, held_out)
    _check_recommendations(model.recommend(held_out, histories, K), histories, model.allowed)

    def history_margin(vectors: torch.Tensor) -> float:
        """Mean score of each user's rated movies minus their mean score over all rankable movies."""
        scores = (vectors @ model.item_emb.weight.T + model.item_bias.weight.T).detach().numpy()
        return float(np.mean([scores[row, items].mean() - scores[row, model.allowed].mean()
                              for row, items in enumerate(histories)]))

    # Only the new users' vectors move, and they move toward the movies those users rated.
    items_before = model.item_emb.weight.detach().clone()
    assert history_margin(model.fold_in(histories, steps=200)) > history_margin(model.fold_in(histories, steps=0))
    assert torch.equal(model.item_emb.weight, items_before)


def test_two_tower_round_trips_through_save_and_load(tiny_movielens, tmp_path):
    model = TwoTower(dim=8, history_len=4, inference_history_len=6, batch_size=64)
    model.fit(tiny_movielens, tiny_movielens.ratings, epochs=1)
    model.save(tmp_path / "two_tower.pt")
    net, history_len = load_net(tmp_path / "two_tower.pt")
    histories = [np.array([1, 2, 3]), np.empty(0, dtype=np.int64)]
    before = encode_histories(model.net, histories, model.inference_history_len)
    after = encode_histories(net, histories, history_len)
    assert history_len == 6
    assert np.allclose(before, after)
    assert np.allclose(np.linalg.norm(after, axis=1), 1.0, atol=1e-5)


def test_in_batch_mask_drops_duplicates_and_movies_the_user_rated():
    positives = torch.tensor([5, 7, 5, 9])
    users = torch.tensor([0, 1, 2, 3])
    known = torch.zeros(4, 10, dtype=torch.bool)
    known[0, [5, 9]] = True  # user 0 rated movie 5 (its positive) and movie 9 (row 3's positive)
    known[1, 7] = True
    known[2, 5] = True
    known[3, 9] = True

    # Without the lookup only the duplicate pair (rows 0 and 2 share movie 5) is masked.
    assert in_batch_mask(positives, users, None).nonzero().tolist() == [[0, 2], [2, 0]]
    # With it, row 0 also stops treating movie 9 as a negative; diagonals are never masked.
    assert in_batch_mask(positives, users, known).nonzero().tolist() == [[0, 2], [0, 3], [2, 0]]
