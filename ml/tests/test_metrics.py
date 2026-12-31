import numpy as np
import pytest

from movierec.metrics import EvalTask, ndcg_at_k, recall_at_k, summarize, top_k


def test_recall_divides_hits_by_all_relevant_items():
    ranked = np.array([[1, 2, 3], [4, 5, 6]])
    relevant = [np.array([2, 9]), np.array([7])]
    assert recall_at_k(ranked, relevant).tolist() == [0.5, 0.0]


def test_ndcg_uses_log2_discount_and_ideal_ordering():
    ranked = np.array([[1, 2, 3]])
    relevant = [np.array([2, 9])]
    expected = (1 / np.log2(3)) / (1 + 1 / np.log2(3))
    assert ndcg_at_k(ranked, relevant)[0] == pytest.approx(expected)
    assert ndcg_at_k(np.array([[2, 9, 3]]), relevant)[0] == pytest.approx(1.0)


def test_top_k_skips_seen_and_disallowed_items():
    scores = np.array([[0.0, 9.0, 8.0, 7.0, 6.0, 5.0]])
    allowed = np.array([False, True, True, False, True, True])
    ranked = top_k(scores, [np.array([1])], allowed, 2)
    assert ranked.tolist() == [[2, 4]]


def test_summarize_reports_each_history_bucket():
    task = EvalTask(
        users=np.array([0, 1, 2]),
        histories=[np.array([], dtype=np.int64), np.arange(1, 6), np.arange(1, 30)],
        relevant=[np.array([1]), np.array([2]), np.array([3])],
        candidates=np.ones(40, dtype=bool),
    )
    ranked = np.array([[1, 5], [9, 9], [3, 4]])
    report = summarize(ranked, task)
    assert report["all"]["users"] == 3
    assert report["cold (0)"]["recall"] == 1.0
    assert report["sparse (1-19)"]["recall"] == 0.0
    assert report["active (20+)"]["recall"] == 1.0


def test_selection_recall_weights_warm_buckets_by_users():
    from movierec.evaluate import selection_recall

    summary = {
        "all": {"recall": 0.05, "users": 100},
        "cold (0)": {"recall": 0.10, "users": 50},
        "sparse (1-19)": {"recall": 0.02, "users": 10},
        "active (20+)": {"recall": 0.03, "users": 40},
    }
    assert selection_recall(summary, "all") == 0.05
    assert abs(selection_recall(summary, "warm") - (0.02 * 10 + 0.03 * 40) / 50) < 1e-12
