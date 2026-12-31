# Movie Atlas ML: two-tower retrieval and offline evaluation

This package trains recommendation models on [MovieLens 1M](https://grouplens.org/datasets/movielens/1m/)
(6,040 users, 3,883 movies, 1,000,209 ratings), compares them offline on a time-based split, and serves
the two-tower model's top-k results from a FAISS index over HTTP. The Spring app can use that service as
one of its retrieval sources (`TwoTowerCandidateGenerator`, off by default).

| Module | What it does |
|---|---|
| [`movierec/data.py`](movierec/data.py) | Downloads and loads MovieLens 1M, maps movies to IMDb ids, builds the time-based split |
| [`movierec/baselines.py`](movierec/baselines.py) | Popularity, item-item CF, BPR matrix factorization |
| [`movierec/two_tower.py`](movierec/two_tower.py) | Two-tower model trained with in-batch negatives |
| [`movierec/retrieval.py`](movierec/retrieval.py) | FAISS index (exact or HNSW) with per-user exclusion of already-seen movies |
| [`movierec/metrics.py`](movierec/metrics.py) | Recall@k, NDCG@k, per-history-bucket reporting |
| [`movierec/evaluate.py`](movierec/evaluate.py) | Offline comparison: writes [`results/offline_eval.md`](results/offline_eval.md) |
| [`movierec/recall_at_k.py`](movierec/recall_at_k.py) | Recall at the candidate-pool size (k = 10, 24, 50): [`results/recall_at_k.md`](results/recall_at_k.md) |
| [`movierec/unseen_users.py`](movierec/unseen_users.py) | Users held out of training: BPR with fold-in vs the two-tower model: [`results/unseen_users.md`](results/unseen_users.md) |
| [`movierec/learned_ranker.py`](movierec/learned_ranker.py) | A learned ranker over all four retrievers, with ablations: [`results/learned_ranker.md`](results/learned_ranker.md) |
| [`movierec/export.py`](movierec/export.py) | Trains the serving model on all ratings and writes `artifacts/` |
| [`movierec/serve.py`](movierec/serve.py) | FastAPI retrieval service |

## Setup

```bash
cd ml
python3.12 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

MovieLens 1M and the `ml-latest-small` IMDb links are downloaded into `data/` on first use.

## Offline evaluation

```bash
python -m movierec.evaluate        # ~2 min on an Apple-silicon laptop CPU
```

### Protocol

- **Time-based split.** One wall-clock cutoff for every user, so no model trains on ratings made after the
  ones it is scored on. Ratings before the 90th-percentile timestamp (2000-12-29) are the training set and
  the rest (to 2003-02) are the test window. A validation split one step earlier (train before the
  80th percentile, evaluate up to the 90th) picks hyperparameters; the test window is scored once.
- **Relevance.** A movie the user rated 4 or 5 in the test window. All ratings, including low ones, count
  as training interactions, and movies the user already rated are never recommended.
- **Candidates.** Every model ranks the same set: movies with at least one rating before the cutoff.
- **Users with few ratings are reported separately**, bucketed by ratings before the cutoff: cold (0),
  sparse (1-19; MovieLens normally drops users below 20) and active (20+). Item-item CF and BPR have
  nothing to personalise from for cold users, so they fall back to popularity, as they would in serving.
- **Selection.** Item-item CF's neighbour count and the epoch count for BPR and the two-tower model are
  picked by validation Recall@10. BPR and the two-tower model are then retrained on the full training
  window with 3 seeds and the mean is reported.

### Models

- **Popularity**: rating count before the cutoff.
- **Item-item CF**: cosine-normalised co-occurrence, with the inverse-user-frequency weight and "both
  rated it 4+" bonus that `CollaborativeFilteringService` uses in the Spring app; top-N neighbours per movie.
- **BPR-MF**: 64-d matrix factorisation trained with the BPR pairwise loss and uniform negative sampling.
- **Two-tower**: see below.

### Results (test window, k = 10)

Full output with per-seed runs: [`results/offline_eval.md`](results/offline_eval.md) and
[`results/offline_eval.json`](results/offline_eval.json). ± is the standard deviation over 3 seeds.

| Recall@10 | all (1,188 users) | cold (29) | sparse 1-19 (99) | active 20+ (1,060) |
|---|---|---|---|---|
| popularity | 0.0525 | **0.0760** | 0.0502 | 0.0521 |
| item-item CF | 0.0557 | 0.0760 | 0.0489 | 0.0558 |
| BPR-MF | 0.0572 ± 0.0011 | 0.0760 | 0.0604 ± 0.0026 | 0.0563 ± 0.0014 |
| two-tower | **0.0583** ± 0.0006 | 0.0682 ± 0.0007 | **0.0696** ± 0.0014 | **0.0570** ± 0.0006 |

| NDCG@10 | all | cold | sparse 1-19 | active 20+ |
|---|---|---|---|---|
| popularity | 0.2071 | **0.4588** | 0.2456 | 0.1966 |
| item-item CF | 0.2050 | 0.4588 | 0.2259 | 0.1961 |
| BPR-MF | **0.2203** ± 0.0022 | 0.4588 | **0.2651** ± 0.0018 | **0.2096** ± 0.0025 |
| two-tower | 0.1845 ± 0.0026 | 0.4261 ± 0.0101 | 0.2586 ± 0.0096 | 0.1709 ± 0.0032 |

What the numbers say:

- **The two-tower model has the highest Recall@10 overall**: 11% above popularity and 2% above BPR-MF.
  The gap to BPR-MF is about one seed-to-seed standard deviation, so overall the two are roughly tied.
- **It is clearly best for sparse users** (1-19 ratings before the cutoff): Recall@10 of 0.0696, which is
  15% above BPR-MF and 39% above popularity, well beyond the seed-to-seed spread (though the bucket
  is only 99 users). Its user tower is built
  from item features and is trained on deliberately short histories, so a few ratings already place a
  user well. BPR-MF has to learn a separate vector for every user.
- **BPR-MF still ranks better within the top 10**: its NDCG@10 is higher in every bucket. The two-tower
  model finds slightly more of the movies a user will like, but places them lower in the list.
- **Cold users**: with demographics alone the two-tower model scores below popularity (29 users), so a
  production blend should route users with no ratings to popularity.
- **Popularity is a strong baseline on a time-based split.** Item-item CF beats it by only 6% in
  Recall@10, and BPR-MF by 9%.

### How the two-tower model got here

The first version predicted each rating from the 20 ratings made just before it (a "next rating"
objective). It scored 0.0402 Recall@10 on the test window, the worst of the four models. On the
validation window its recall for active users fell with every extra epoch. MovieLens users rate in
bursts whose order mostly follows the site's UI, so that objective learns ordering artifacts. Validation
experiments compared, in the same setup:

| Variant (validation window) | best Recall@10 |
|---|---|
| next-rating objective, 20-rating history (first version) | 0.0592 (epoch 1, then falls) |
| + user-id embedding | 0.0543 |
| + long-term history pooled next to the recent 20 | 0.0580 |
| + item popularity feature | 0.0525 |
| random sample of the user's other ratings | 0.0427 (cold users suffer) |
| random sample with varied size, 10% empty (**adopted**) | 0.0657 (0.0639 in the evaluation script's own run) |
| the adopted variant + popularity feature / LR decay / lower LR | 0.0640-0.0655 (within noise, not adopted) |

All design choices were made on the validation window. The test window was scored twice in total:
once for the first version, and once for the adopted design reported above.

- **Picked on validation**: item-item CF uses 50 neighbours; BPR-MF trains 4 epochs; the two-tower model
  trains 7 epochs. Validation also showed that removing the logQ correction cut the two-tower model's
  Recall@10 from 0.058 to 0.025.

### Later experiments

Each picks its settings on the validation window and reports on the test window, which has now been
scored several times in total, so treat small differences with caution.

- **Recall at the candidate-pool size** (`python -m movierec.recall_at_k`). The Spring app's generators
  each return 24 candidates, so Recall@24 is the retrieval-stage number. Same models and seeds as above
  (Recall@10 reproduces exactly). At 24, BPR-MF retrieves more than the two-tower model: 0.1106 vs
  0.1055 (popularity 0.1031, item-item CF 0.0998).
- **Users held out of training** (`python -m movierec.unseen_users`). Test users are split into two
  groups and each model trains without one group. BPR-MF gets vectors for unseen users by **fold-in**
  (`BPR(fold_in_steps=...)`: every item parameter frozen, only the new user's vector fitted with the same
  loss; 400 steps picked on validation). Recall@10 on unseen users: BPR-MF with fold-in 0.0590, the
  two-tower model 0.0545 (0.0528 without demographics); the two-tower model keeps an edge only for users
  with 1-19 ratings (0.0686 vs 0.0626, 99 users). With 0 fold-in steps, BPR-MF's item bias alone reaches
  0.0619 but the lowest NDCG of its rows (0.1790).
- **A learned ranker over all four retrievers** (`python -m movierec.learned_ranker`). The top 50 from
  each retriever are merged, and a ranker scores each candidate from 11 features (every retriever's score
  and 1/rank, popularity, release year, genre match, history length), trained with a listwise softmax
  loss on warm validation users. Recall@10: learned MLP 0.0703, learned linear 0.0658, untrained
  reciprocal rank fusion 0.0600, best single model 0.0583. Removing the two-tower model (its candidates
  and features) drops the MLP to 0.0598; removing BPR-MF to 0.0677. The two-tower model adds the most
  liked movies the others miss (candidate-pool recall 0.294 with it, 0.243 without). The learned rankers
  do not improve NDCG@10 (0.207 for the MLP vs 0.220 for BPR-MF): they were trained and early-stopped for
  recall. Labels are future ratings, not logged impressions.
- **Selecting settings on warm validation users only** (`python -m movierec.evaluate --select-on warm`,
  [`results/offline_eval_warm.md`](results/offline_eval_warm.md)). Item-item CF and BPR-MF pick the same
  settings; the two-tower model picks 6 epochs and scores 0.0552 ± 0.0030 on test, below the 7-epoch
  result. The single-seed epoch choice on a noisy curve is the weak point, not the cold-user share.

## Two-tower model

- **Item tower**: item-id, genre and release-year embeddings → MLP → L2-normalised 64-d vector.
- **User tower**: mean of the item features of the user's rated movies (the most recent 200 at
  inference) + gender, age and occupation embeddings → MLP → L2-normalised 64-d vector. There is no
  user-id embedding, so the tower embeds any watch history without retraining, including Movie Atlas
  users who are not in MovieLens. Demographics are dropped at random during training so the tower also
  works when they are unknown.
- **Training examples**: one per rating in the training window. The history is a fresh random sample
  of 1-50 of the user's *other* ratings from that window, and 10% of histories are empty, so the tower
  learns from short and empty histories too (sparse and cold users). Every one of those ratings
  precedes the evaluation window, so nothing leaks.
- **Loss**: sampled softmax over in-batch negatives (batch 1024, temperature 0.05) with logQ
  correction, which subtracts each movie's log sampling frequency from its logit. Without it, popular
  movies are over-penalised as negatives and validation Recall@10 drops by more than half. The same
  movie appearing twice in a batch is masked rather than treated as a negative.
- **Optional false-negative masking** (`TwoTower(mask_known_positives=True)`, off by default): on the
  test fit, 25.5% of in-batch negatives are movies that row's user rated in the training window. This
  option masks those too. Run through the same select / retrain / report protocol (3 seeds), it left
  test Recall@10 unchanged (0.0585 ± 0.0020 vs 0.0583 ± 0.0006) and raised NDCG@10 from 0.1845 to
  0.2114, but validation recall peaked after one epoch below the unmasked model's (0.0628 vs 0.0639)
  and sparse users dropped (0.0661 vs 0.0696). Selection is on validation, so it stays off. These runs
  are not part of `results/`.
- **Serving**: item vectors go into a FAISS inner-product index; a user vector queries it, and movies the
  user has already rated are filtered out.

## Serving

```bash
python -m movierec.export                                  # writes artifacts/
uvicorn movierec.serve:app --port 8000
```

```bash
curl -s localhost:8000/v1/recommend -H 'content-type: application/json' \
  -d '{"imdbIds": ["tt0133093", "tt0137523"], "k": 5}'
curl -s 'localhost:8000/v1/similar/tt0133093?k=5'
```

Both return `{"items": [{"imdbId", "movieId", "title", "score"}...], "ignored": [...]}`, where
`ignored` lists IMDb ids the model does not know. Environment variables:

- `CATALOG_CSV`: restrict results to the movies in a CSV with an `imdbId` column, for example the
  Spring app's `../src/main/resources/data/movie_catalog.csv`.
- `FAISS_INDEX`: `flat` (exact, default) or `hnsw` (approximate).
- `ARTIFACT_DIR`: where `export` wrote the model (default `artifacts/`).

`export` also writes `artifacts/index_report.json`. For the model trained on all ratings (3,706 movies,
64-d), single-query top-10 search on a laptop CPU takes 0.036 ms (p50) and 0.047 ms (p99) with the exact
flat index, versus 0.068 ms and 0.116 ms with HNSW. At this catalogue size exact search is faster than
the approximate index and returns the same top-10 for every user, so `flat` is the default.
The service only indexes the 2,936 movies that have an IMDb link.

To use it from the Spring app, start the service and run the app with `APP_TWO_TOWER_ENABLED=true`.
MovieLens 1M stops at 2000, so only the catalog movies from that era (The Matrix, Fight Club, Pulp
Fiction, ...) can be anchors or results. For the others the generator contributes no candidates and
the existing generators serve the request.

## Tests

```bash
python -m pytest
```

The tests use a small synthetic dataset, so they need no download. They cover the metrics, the
no-leakage guarantees of the split and of the sampled training histories, FAISS against brute-force
search, every model's recommend contract, save/load and the HTTP service.

macOS note: the torch and faiss-cpu wheels each ship their own OpenMP runtime, which crashes when both
run multi-threaded in one process. `movierec/__init__.py` pins OpenMP to one thread on macOS only.
