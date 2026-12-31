import numpy as np
import torch

from movierec import learned_ranker as lr
from movierec.data import temporal_splits
from movierec.metrics import build_eval_task


def test_listwise_loss_is_lower_when_liked_movies_score_higher():
    labels = torch.tensor([[1.0, 0.0, 0.0, 0.0]])
    mask = torch.tensor([[True, True, True, False]])  # the last slot is padding and must be ignored
    good = lr.listwise_loss(torch.tensor([[3.0, 0.0, 0.0, 99.0]]), labels, mask)
    bad = lr.listwise_loss(torch.tensor([[0.0, 3.0, 0.0, 99.0]]), labels, mask)
    assert good < bad


def test_linear_ranker_learns_which_feature_predicts_likes():
    rng = np.random.default_rng(0)
    feats, labels = [], []
    for _ in range(80):
        label = (rng.random(20) < 0.2).astype(np.float32)
        signal = label + 0.3 * rng.standard_normal(20)
        noise = rng.standard_normal(20)
        feats.append(np.stack([signal, noise], axis=1).astype(np.float32))
        labels.append(label)
    model = lr.train_ranker("linear", feats, labels, [max(1, int(lab.sum())) for lab in labels], seed=0)
    signal_weight, noise_weight = model.weight.detach()[0].tolist()
    assert signal_weight > 3 * abs(noise_weight)


def test_pipeline_ranks_unseen_candidates_end_to_end(tiny_movielens, monkeypatch):
    monkeypatch.setattr(lr, "CANDIDATES_PER_SOURCE", 5)
    validation, _ = temporal_splits(tiny_movielens.ratings)
    task = build_eval_task(validation, tiny_movielens.num_items)
    models = lr._fit_retrievers(tiny_movielens, validation.fit, {"bpr": 1, "two_tower": 1}, 5, 0, "cpu")
    split = lr.SplitFeatures(tiny_movielens, task, models, "cpu")
    cands, feats, keep = split.feature_rows(lr.SOURCES)
    assert len(keep) == len(lr.FEATURES) and feats[0].shape[1] == len(lr.FEATURES)
    _, fewer, kept = split.feature_rows(("popularity", "item-item CF", "BPR-MF"))
    assert len(kept) == len(lr.FEATURES) - 2 and fewer[0].shape[1] == len(kept)
    for items, row in zip(cands, split.rows):
        assert not np.isin(items, task.histories[row]).any()
    assert 0.0 <= split.pool_recall(lr.SOURCES) <= 1.0
