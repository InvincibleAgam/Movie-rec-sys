"""FAISS index over item embeddings: the top-k serving path for the two-tower model."""
from __future__ import annotations

import faiss
import numpy as np


class ItemIndex:
    """Inner-product FAISS index over L2-normalised item vectors, so scores are cosine similarities.

    "flat" is exact brute-force search, which is the right choice for a few thousand items;
    "hnsw" is the approximate graph index for catalogues where brute force gets too slow.
    """

    def __init__(self, item_ids: np.ndarray, vectors: np.ndarray, kind: str = "flat",
                 hnsw_m: int = 32, ef_search: int = 128):
        vectors = np.ascontiguousarray(vectors, dtype=np.float32)
        dim = vectors.shape[1]
        if kind == "flat":
            self.index = faiss.IndexFlatIP(dim)
        elif kind == "hnsw":
            self.index = faiss.IndexHNSWFlat(dim, hnsw_m, faiss.METRIC_INNER_PRODUCT)
            self.index.hnsw.efConstruction = 200
        else:
            raise ValueError(f"unknown index kind: {kind}")
        self.index.add(vectors)
        self.item_ids = np.asarray(item_ids, dtype=np.int64)
        self.kind = kind
        self.ef_search = ef_search

    def __len__(self) -> int:
        return self.index.ntotal

    def search(self, queries: np.ndarray, k: int,
               exclude: list[np.ndarray] | None = None) -> tuple[np.ndarray, np.ndarray]:
        """Top-k item ids and scores per query, skipping that query's `exclude` items.

        FAISS has no per-query filter, so we over-fetch by the longest exclusion list and drop
        excluded ids afterwards. Slots that cannot be filled hold id -1.
        """
        queries = np.ascontiguousarray(queries, dtype=np.float32)
        longest = max((len(e) for e in exclude), default=0) if exclude is not None else 0
        fetch = min(k + longest, len(self))
        if self.kind == "hnsw":
            self.index.hnsw.efSearch = max(self.ef_search, fetch)
        scores, positions = self.index.search(queries, fetch)
        ids = np.where(positions >= 0, self.item_ids[positions], -1)

        out_ids = np.full((len(queries), k), -1, dtype=np.int64)
        out_scores = np.full((len(queries), k), -np.inf, dtype=np.float32)
        for row in range(len(queries)):
            keep = ids[row] >= 0
            if exclude is not None and len(exclude[row]):
                keep &= ~np.isin(ids[row], exclude[row])
            chosen = np.flatnonzero(keep)[:k]
            out_ids[row, : len(chosen)] = ids[row, chosen]
            out_scores[row, : len(chosen)] = scores[row, chosen]
        return out_ids, out_scores
