# Stage 03: Search API (v0.3)

Apply this patch over stage 02.2 at the repository root. No schema, model,
index, data, volume, Compose, or frontend changes. Existing 289 passages are reused.

```sh
docker compose up -d --build --no-deps api
curl -fsS http://localhost:8080/healthz
python3 scripts/smoke-search.py
```

## API

`POST /api/v1/search`, JSON body. Defaults: `mode=hybrid`, `limit=10` (1..20).
For ranked modes, `query` must be nonempty and at most 4000 Unicode characters.
For exact mode, omit query and provide `filters.number`. Other optional exact
keyword filters: `filters.path`, `filters.topic`, `filters.act_type`.
Act numbers normalize common dash variants, whitespace, case, and the number sign.
Paths are exact strings, not normalized legal identifiers.

```json
{"query":"Как долго действительно платежное поручение для представления в банк?","mode":"hybrid+rerank","limit":5,"filters":{"number":"762-П"}}
```

| Mode | Retrieval / score |
| --- | --- |
| lexical | OpenSearch multi_match (text, title boosted 1.5), BM25 default similarity |
| vector | E5 query embedding (384 dimensions), Lucene HNSW k-NN |
| hybrid | Reciprocal Rank Fusion over passage IDs, k=60 |
| hybrid+rerank | RRF then BGE cross-encoder for top 20 distinct provision versions |
| exact | Term filters and collapse by provision_version_id; no relevance score |

Lexical and vector retrieval each return at most 50 passages. Filters apply in
both branches before/during retrieval (Lucene efficient k-NN filtering).
RRF combines ordinal positions, not raw BM25 and vector scores. For display,
keep the highest-ranked passage of each provision version, then rerank up to 20
such representatives in hybrid+rerank mode. This is a fixed baseline for later
quality experiments, not a proven optimal setting. Long provisions may have
other, more relevant passages outside the candidate set. Exact mode returns
up to 50 distinct versions (then limit), sorted by version and passage IDs,
not by legal numbering; its representative excerpt is not a full text.

Every result includes stable IDs, act number, title, type, path, topic,
source URL, SHA-256, validity flag, optional validity boundaries, rank, excerpt,
and relevant algorithm scores. `score_kind` defines the final score semantics;
raw scores across modes must not be compared as probabilities. `text_scope`
explicitly states `passage_excerpt`. `elapsed_ms` is wall-clock search latency
inside the Go service (including upstream calls, not client/network overhead).
`candidates` reports returned candidate counts, not corpus totals.

Optional `as_of` is an ISO date (YYYY-MM-DD). Requires validity_verified=true,
valid_from <= as_of, and valid_to absent or > as_of. Importer stage 02.2 has
all validity flags false, so date-filtered queries must return no results.
This does not mean there was no applicable law. No historical reconstruction,
current-law certification, or graph expansion in this patch. Neo4j canonical
full text, edition and graph endpoints are the next implementation stage.

Two concurrent search requests allowed; overload returns 429. Overall search
budget 120 seconds (CPU inference, not a latency target); 400 for malformed
input, 503 for dependency errors, 504 for timeouts. No silent lexical fallback.
OpenSearch partial/timed-out results are rejected. ML uses existing service;
only localhost-bound ports are exposed by the unchanged Compose config.

Implementation references (OpenSearch 2.19):
- https://docs.opensearch.org/2.19/query-dsl/specialized/k-nn/
- https://docs.opensearch.org/2.19/search-plugins/knn/filter-search-knn/

## Verification

`go test -race -v ./...`, `go vet ./...`, `CGO_ENABLED=0 go build` passed in the
patch preparation environment using Go 1.23.2. Tests use httptest mocks for
OpenSearch and ML and exercise five modes, filters, duplicate suppression,
rank ordering, invalid requests, timeouts, partial results and dependency
failure. The real Docker deployment was not available in that environment.
`smoke-search.py` must be run on the user's existing running stage 02.2 stack;
its observed rank/latency values are not a statistically valid evaluation.
