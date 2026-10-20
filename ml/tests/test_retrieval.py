import numpy as np
import torch

from movierec.retrieval import ItemIndex


def _unit_vectors(n, dim, seed):
    vectors = np.random.default_rng(seed).normal(size=(n, dim)).astype(np.float32)
    return vectors / np.linalg.norm(vectors, axis=1, keepdims=True)


def test_flat_index_matches_brute_force_with_torch_loaded():
    # Run torch's thread pool first: on macOS this is the order that used to crash FAISS.
    torch.randn(512, 512) @ torch.randn(512, 512)
    items = _unit_vectors(500, 32, seed=1)
    queries = _unit_vectors(50, 32, seed=2)
    item_ids = np.arange(100, 600)
    ids, scores = ItemIndex(item_ids, items).search(queries, 10)
    expected = item_ids[np.argsort(-(queries @ items.T), axis=1)[:, :10]]
    assert (ids == expected).all()
    assert np.allclose(scores, np.sort(queries @ items.T, axis=1)[:, ::-1][:, :10], atol=1e-5)


def test_search_skips_excluded_items_and_still_returns_k():
    items = _unit_vectors(100, 16, seed=3)
    index = ItemIndex(np.arange(100), items)
    unfiltered, _ = index.search(items[:1], 10)
    excluded = unfiltered[0][:5]
    ids, _ = index.search(items[:1], 10, exclude=[excluded])
    assert not np.isin(ids[0], excluded).any()
    assert len(set(ids[0].tolist())) == 10


def test_unfillable_slots_are_marked_minus_one():
    index = ItemIndex(np.arange(3), _unit_vectors(3, 8, seed=4))
    ids, _ = index.search(_unit_vectors(1, 8, seed=5), 5)
    assert sorted(ids[0].tolist()) == [-1, -1, 0, 1, 2]


def test_hnsw_agrees_with_exact_search():
    items = _unit_vectors(2000, 32, seed=6)
    queries = _unit_vectors(100, 32, seed=7)
    exact, _ = ItemIndex(np.arange(2000), items).search(queries, 10)
    approx, _ = ItemIndex(np.arange(2000), items, kind="hnsw").search(queries, 10)
    overlap = np.mean([len(np.intersect1d(a, b)) / 10 for a, b in zip(exact, approx)])
    assert overlap > 0.95
