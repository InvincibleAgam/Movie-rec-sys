import json

import numpy as np
import pytest
from fastapi.testclient import TestClient

from movierec import serve
from movierec.two_tower import TwoTower


@pytest.fixture
def artifact_dir(tiny_movielens, tmp_path):
    model = TwoTower(dim=8, history_len=4, batch_size=64)
    model.fit(tiny_movielens, tiny_movielens.ratings, epochs=1)
    model.save(tmp_path / "two_tower.pt")
    items = [
        {"index": int(i), "movieId": int(tiny_movielens.item_movie_id[i]),
         "imdbId": tiny_movielens.item_imdb_id[i], "title": tiny_movielens.item_title[i]}
        for i in np.flatnonzero(model.allowed)
    ]
    (tmp_path / "items.json").write_text(json.dumps(items))
    return tmp_path


def _client(monkeypatch, artifact_dir, catalog=None):
    monkeypatch.setenv("ARTIFACT_DIR", str(artifact_dir))
    if catalog is not None:
        monkeypatch.setenv("CATALOG_CSV", str(catalog))
    return TestClient(serve.app)


def test_recommend_returns_unseen_movies_and_reports_unknown_ids(monkeypatch, artifact_dir):
    with _client(monkeypatch, artifact_dir) as client:
        response = client.post("/v1/recommend", json={"imdbIds": ["tt0000001", "tt9999999"], "k": 5})
    assert response.status_code == 200
    body = response.json()
    returned = [item["imdbId"] for item in body["items"]]
    assert len(returned) == 5
    assert "tt0000001" not in returned
    assert body["ignored"] == ["tt9999999"]
    scores = [item["score"] for item in body["items"]]
    assert scores == sorted(scores, reverse=True)


def test_similar_404s_for_movies_outside_movielens(monkeypatch, artifact_dir):
    with _client(monkeypatch, artifact_dir) as client:
        assert client.get("/v1/similar/tt0000002?k=3").status_code == 200
        assert client.get("/v1/similar/tt9999999").status_code == 404


def test_catalog_csv_restricts_results(monkeypatch, artifact_dir, tmp_path):
    catalog = tmp_path / "catalog.csv"
    catalog.write_text("imdbId,title\ntt0000002,Movie 2\ntt0000003,Movie 3\n")
    with _client(monkeypatch, artifact_dir, catalog) as client:
        assert client.get("/health").json()["itemsIndexed"] == 2
        body = client.post("/v1/recommend", json={"imdbIds": ["tt0000002"], "k": 10}).json()
    assert [item["imdbId"] for item in body["items"]] == ["tt0000003"]
