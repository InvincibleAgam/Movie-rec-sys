"""Two-tower retrieval over HTTP: embed a watch history with the user tower and return the top-k
movies from a FAISS index of item embeddings.

  cd ml && uvicorn movierec.serve:app --port 8000

Environment:
  ARTIFACT_DIR  directory written by movierec.export (default: ml/artifacts)
  CATALOG_CSV   optional CSV with an imdbId column; results are restricted to those movies
                (point it at the Spring app's src/main/resources/data/movie_catalog.csv)
  FAISS_INDEX   "flat" (exact, default) or "hnsw"

Endpoints:
  POST /v1/recommend {"imdbIds": [...], "k": 10}   recommendations for a watch history
  GET  /v1/similar/{imdbId}?k=10                   the same, for a one-movie history
  GET  /health
"""
from __future__ import annotations

import csv
import json
import os
from contextlib import asynccontextmanager
from pathlib import Path

import numpy as np
from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

from .export import ARTIFACT_DIR
from .retrieval import ItemIndex
from .two_tower import encode_histories, encode_items, load_net


class Retriever:
    def __init__(self, artifact_dir: Path, catalog_csv: Path | None = None, index_kind: str = "flat"):
        self.net, self.history_len = load_net(artifact_dir / "two_tower.pt")
        items = json.loads((artifact_dir / "items.json").read_text())
        self.items = {item["index"]: item for item in items}
        # Histories may mention any movie the model knows; only servable ones are returned.
        self.index_of = {item["imdbId"]: item["index"] for item in items if item["imdbId"]}
        servable = set(self.index_of)
        if catalog_csv is not None:
            with open(catalog_csv, newline="", encoding="utf-8") as handle:
                servable &= {row["imdbId"] for row in csv.DictReader(handle)}
        indices = np.array(sorted(self.index_of[imdb_id] for imdb_id in servable), dtype=np.int64)
        self.index = ItemIndex(indices, encode_items(self.net, indices), kind=index_kind)

    def recommend(self, imdb_ids: list[str], k: int) -> tuple[list[dict], list[str]]:
        history = np.array([self.index_of[i] for i in imdb_ids if i in self.index_of], dtype=np.int64)
        ignored = [i for i in imdb_ids if i not in self.index_of]
        query = encode_histories(self.net, [history], self.history_len)
        ids, scores = self.index.search(query, k, exclude=[history])
        results = [
            {"imdbId": self.items[i]["imdbId"], "movieId": self.items[i]["movieId"],
             "title": self.items[i]["title"], "score": float(score)}
            for i, score in zip(ids[0].tolist(), scores[0].tolist())
            if i >= 0
        ]
        return results, ignored


class RecommendRequest(BaseModel):
    imdbIds: list[str] = Field(default_factory=list, max_length=500)
    k: int = Field(default=10, ge=1, le=100)


class RecommendedMovie(BaseModel):
    imdbId: str
    movieId: int
    title: str
    score: float


class RecommendResponse(BaseModel):
    items: list[RecommendedMovie]
    ignored: list[str]


_state: dict[str, Retriever] = {}


@asynccontextmanager
async def lifespan(_: FastAPI):
    catalog = os.environ.get("CATALOG_CSV")
    _state["retriever"] = Retriever(
        Path(os.environ.get("ARTIFACT_DIR", ARTIFACT_DIR)),
        Path(catalog) if catalog else None,
        os.environ.get("FAISS_INDEX", "flat"),
    )
    yield
    _state.clear()


app = FastAPI(title="Movie Atlas two-tower retrieval", lifespan=lifespan)


@app.get("/health")
def health() -> dict:
    return {"status": "ok", "itemsIndexed": len(_state["retriever"].index)}


@app.post("/v1/recommend", response_model=RecommendResponse)
def recommend(request: RecommendRequest) -> RecommendResponse:
    items, ignored = _state["retriever"].recommend(request.imdbIds, request.k)
    return RecommendResponse(items=items, ignored=ignored)


@app.get("/v1/similar/{imdb_id}", response_model=RecommendResponse)
def similar(imdb_id: str, k: int = Query(default=10, ge=1, le=100)) -> RecommendResponse:
    retriever = _state["retriever"]
    if imdb_id not in retriever.index_of:
        raise HTTPException(status_code=404, detail=f"{imdb_id} is not in the MovieLens 1M catalogue")
    items, ignored = retriever.recommend([imdb_id], k)
    return RecommendResponse(items=items, ignored=ignored)
