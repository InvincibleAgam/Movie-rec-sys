# Movie Atlas

Movie Atlas is a full-stack movie discovery and recommendation platform built with Spring Boot, MongoDB, Redis, RabbitMQ, and a custom frontend. It features a **two-stage recommendation pipeline** (retrieval + ranking) with collaborative filtering, an **event-driven architecture** with CQRS-style precomputed read models, and **circuit breaker resilience** around the cache.

## Architecture

See [ARCHITECTURE.md](ARCHITECTURE.md) for the full system design, including request paths, async pipeline, cache strategy, consistency model, failure modes, and tradeoffs.

## Highlights

- **Two-stage recommendation engine**: Stage 1 (retrieval) gathers candidates from content similarity, collaborative filtering, and genre-level popularity. Stage 2 (ranking) scores those candidates using 11 features including genre overlap, collaborative signal, recency, exploration factor and, when the two-tower model is enabled, the candidate's position in its list.
- **Item-item collaborative filtering** using an inverse-user-frequency weighted co-occurrence matrix, rebuilt on a schedule.
- **Two-tower retrieval model** (PyTorch) trained with in-batch negatives on MovieLens 1M, serving top-k results from a FAISS index behind a FastAPI service, and plugged into the retrieval stage as an opt-in candidate generator ([`ml/`](ml/))
- **Offline model comparison** of popularity, item-item CF, BPR matrix factorization and the two-tower model on a time-based split with Recall@10 and NDCG@10, reported separately for users with few ratings ([results](ml/results/offline_eval.md))
- **Learned ranker** over all four retrievers (listwise loss on 11 features): +21% Recall@10 over the best single model offline (0.0703 vs 0.0583), with ablations showing what each retriever adds ([results](ml/results/learned_ranker.md))
- **CQRS-style precomputed read models**: user preference profiles, collaborative signals, and recommendation snapshots are built in the background so reads never recompute from raw data.
- **Offline evaluation** of the Spring pipeline with NDCG@K on a leakage-free train/test split (the collaborative matrix is trained on train-only ratings).
- **Event-driven architecture** via RabbitMQ with dead-letter queue and idempotent consumers; a scheduled projector processes events from the durable event log.
- **Circuit breaker resilience** (Resilience4j) around Redis, with automatic fallback to the database when the cache is unavailable.
- **JWT authentication** with refresh token rotation and BCrypt-hashed token storage.
- **Rate limiting** (Bucket4j) for auth, review, and general API endpoints.

## Core Features

- User registration, login, logout, and profile lookup (JWT + refresh tokens)
- Movie catalog browsing, detail views, and search
- Ratings, reviews, and watchlist management
- Item-to-item recommendation API (two-stage pipeline)
- Personalized "for you" recommendations (collaborative + content hybrid)
- Offline evaluation metrics endpoint (NDCG@K)
- Materialized recommendation profile inspection
- Admin endpoints for signal rebuilds
- Health check endpoint

## Tech Stack

- Java 17 / Spring Boot 4
- Spring Data MongoDB / MongoDB
- Redis (cache with circuit breaker)
- RabbitMQ (event-driven pipeline)
- Resilience4j (circuit breakers, retry)
- JJWT (JWT authentication)
- Bucket4j (rate limiting)
- Python 3.12, PyTorch, FAISS, FastAPI (ML models and retrieval service in `ml/`)
- Vanilla JavaScript, HTML, CSS (frontend)
- Maven / Docker / Docker Compose

## Project Structure

- Backend application: [`src/main/java`](src/main/java)
- Static frontend assets: [`src/main/resources/static`](src/main/resources/static)
- Seed catalog: [`src/main/resources/data/movie_catalog.csv`](src/main/resources/data/movie_catalog.csv)
- Architecture document: [`ARCHITECTURE.md`](ARCHITECTURE.md)
- ML models, offline evaluation and the two-tower retrieval service: [`ml/`](ml/)
- Docker Compose: [`docker-compose.yml`](docker-compose.yml)

## Local Development

### Option 1: Run against MongoDB Atlas

1. Create a local `.env` file from [`.env.example`](.env.example).
2. Set `MONGO_URI` to your MongoDB Atlas connection string.
3. Set `MONGO_DATABASE=movie-api-db`.
4. Start the application:

```bash
./mvnw spring-boot:run
```

5. Open [http://localhost:8080](http://localhost:8080).

### Option 2: Run with Docker Compose (full stack)

```bash
docker compose up --build
```

This starts the Spring Boot app, MongoDB, Redis, and RabbitMQ (with the management UI at port 15672).

## Configuration

Common environment variables:

```text
MONGO_URI=your-mongodb-uri
MONGO_DATABASE=movie-api-db
APP_CATALOG_SEED_ON_STARTUP=true
APP_CACHE_REDIS_ENABLED=true
APP_MESSAGING_RABBITMQ_ENABLED=true
APP_AUTH_JWT_SECRET=your-256-bit-secret
PORT=8080
```

Notes:

- `APP_MESSAGING_RABBITMQ_ENABLED=false` disables RabbitMQ and uses scheduled polling (backward-compatible).
- `APP_CACHE_REDIS_ENABLED=false` disables Redis caching; the app serves directly from MongoDB.
- `APP_TWO_TOWER_ENABLED=true` adds the two-tower model as a retrieval source. It calls the service in [`ml/`](ml/README.md#serving) at `APP_TWO_TOWER_BASE_URL` (default `http://localhost:8000`) with a `APP_TWO_TOWER_TIMEOUT_MS` timeout (default 300); if the service is down, the other generators keep serving.
- The bundled movie catalog seeds on startup when the target database is empty.

## API Surface

### Recommendations
- `GET /api/v1/recommendations/movie/{imdbId}` — item-to-item (two-stage pipeline)
- `GET /api/v1/recommendations/for-you` — personalized (authenticated)
- `GET /api/v1/recommendations/profile` — user preference profile
- `GET /api/v1/recommendations/cache/stats` — cache hit/miss stats

### Evaluation
- `GET /api/v1/evaluation/run?k=10` — offline evaluation (NDCG@K)
- `POST /api/v1/evaluation/rebuild-collaborative` — rebuild collaborative signals

### Auth
- `POST /api/v1/auth/register`
- `POST /api/v1/auth/login`
- `GET /api/v1/auth/me`
- `DELETE /api/v1/auth/logout`

### Movies & Interactions
- `GET /api/v1/movies`
- `GET /api/v1/movies/{id}`
- `GET /api/v1/movies/imdb/{imdbId}`
- `GET /api/v1/movies/catalog`
- `POST /api/v1/reviews`
- `GET /api/v1/users/watchlist`
- `POST /api/v1/users/watchlist/{imdbId}`
- `DELETE /api/v1/users/watchlist/{imdbId}`
- `GET /api/v1/users/ratings`
- `POST /api/v1/users/ratings`

### Admin
- `POST /api/v1/admin/rebuild-collaborative`
- `POST /api/v1/admin/rebuild-snapshots`

### Health
- `GET /api/v1/health`

## Testing

```bash
./mvnw test

# ML module (synthetic data, no download needed)
cd ml && python -m pytest
```

## Security Notes

- Real credentials must never be committed to the repository.
- Keep `.env` files local and rotate any credential that is accidentally exposed.
- For public deployments, store connection strings, JWT secrets, and credentials in the hosting platform's environment-variable manager.
- The JWT secret must be at least 256 bits for HMAC-SHA256 signing.

## License

This repository currently does not include a separate license file. Add one before accepting external contributions or reusing the project commercially.
