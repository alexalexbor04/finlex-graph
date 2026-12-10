# Technical design baseline (v0.1)

## Goal and scope

Deliver a functional local application for navigation in Russian financial legal
acts, limited initially to banking, payment systems and AML/CFT, including
related Bank of Russia acts. Use public official documents only. No generation
of legal answers is necessary: users obtain ranked original provisions with
source links, verified version information, and graph navigation.

## Architecture

React -> Go REST API -> OpenSearch (BM25 + vector retrieval), Python FastAPI
(embedding and reranking), Neo4j (legal graph). Ingestion is a separate worker/CLI
in the same repository. Use a versioned JSON interchange format for parsed
records; retain original files and provenance. Neo4j is the canonical structured
legal model; OpenSearch is a rebuildable projection. Use stable IDs to join.
No additional SQL database or message broker is required at this stage.

## Logical graph model

| Node | Key attributes |
|---|---|
| Authority | id, name |
| Act | id, type, normalized number, title, adoption date, authority ID, legal status |
| Edition | id, act ID, source URL/hash, version label, publication date |
| Provision | id, act ID, structural path, parent identity |
| ProvisionVersion | id, provision ID, edition ID, verbatim text, verified valid_from/valid_to, source URL/hash |
| Term | id, normalized name, scope |

Structural edges: (Act)-[:ISSUED_BY]->(Authority), (Act)-[:HAS_EDITION]->(Edition),
(Act)-[:HAS_PROVISION]->(Provision), (Provision)-[:CONTAINS]->(Provision),
(Provision)-[:HAS_VERSION]->(ProvisionVersion), (Edition)-[:INCLUDES]->(ProvisionVersion).
Legal relationships: CITES, AMENDS, REPEALS, IMPLEMENTS, DEFINES. Each has provenance
(source provision/version, source span, source URL), and effective date where
known. Unresolved references are kept as extraction records, not invented nodes
with inferred legal meaning. A term can have distinct definitions in different
acts. Deterministic IDs must distinguish authority/type/number/adoption date,
and preserve identity across version changes. A split or renumbered provision
needs explicit identity handling rather than assumed equivalence.

The edition label is not proof that every provision took effect that day. Verify
validity at provision level, using half-open [valid_from, valid_to) intervals.
Unknown dates remain unknown; an open-ended interval is only used where supported
by the collected material. Results are limited to the verified snapshot/corpus
coverage, not a promise of legal completeness or real-time updates.

## Ingestion plan

1. Register document/source metadata and retrieval date; save original file/hash.
2. Parse HTML/text-layer PDF; record parser warnings for scanned/complex documents.
3. Normalize identifiers, preserve original text and structure; split long
   provisions into retrieval chunks without losing parent/source information.
4. Extract references using deterministic rules; manually verify ambiguous
   relationships and dates. Preserve unresolved mentions for later review.
5. Upsert canonical graph by stable IDs; build search index from that graph.
   Use a versioned index and controlled reindexing; track ingestion errors and
   do not silently publish incomplete batches as complete.
6. Encode with E5-small (384 dimensions, query/passage prefixes); keep token budget
   below 512 including contextual text. Never present a truncated indexed chunk
   as the complete legal provision: return the canonical source text.

## Planned retrieval

- Modes: lexical, vector, hybrid, hybrid+rerank. Same corpus and date filters
  for experiments. Exact act number/article lookup is a separate deterministic
  path; it must not be overridden by semantic relevance.
- Initial tuning parameters (not measured results): top 50 from each BM25/vector
  branch, RRF k=60, rerank top 20, return top 10. Measure and adjust on held-out
  queries. Apply date/metadata filters to each branch before candidate retrieval.
- Merge chunks belonging to the same provision version for presentation and
  consistent evaluation. For graph expansion, keep original retrieval order and
  show related legal objects separately; measure graph-specific correctness.
- If inference is unavailable, show an explicit error or labeled lexical-only
  fallback; do not claim that hybrid search succeeded.

## Planned public REST API

| Method | Path | Contract |
|---|---|---|
| GET | /healthz | process health (implemented) |
| GET | /readyz | connectivity only (implemented) |
| POST | /api/v1/search | query, mode, as_of, filters, limit; ranked provisions |
| GET | /api/v1/acts | list/filter acts |
| GET | /api/v1/acts/{id} | metadata and editions |
| GET | /api/v1/acts/{id}/editions | available edition records |
| GET | /api/v1/provisions/{id} | text, verified version at requested date |
| GET | /api/v1/provisions/{id}/versions | available provision history |
| GET | /api/v1/graph | typed nodes/edges; depth and node count bounded |
| GET | /api/v1/corpus | snapshot date, coverage, ingestion status |

Search items must include act, provision and version identifiers, title,
structural path, text excerpt, source URL, validity status and relevant dates.
Return explicit empty results or unknown coverage instead of unsupported claims.
Use structured API errors and validation. The frontend will implement search,
filters, a document view with versions, and interactive graph navigation.

## Acceptance matrix (from chapter 1)

| Requirement | Verification |
|---|---|
| FT-1 | Import public acts and parse articles/points; compare selected fixtures to source. |
| FT-2 | Verify metadata, dates and legal status against official originals. |
| FT-3 | Natural-language vector retrieval on labeled queries. |
| FT-4 | BM25 and exact identifier lookups. |
| FT-5 | Verify all required typed relationships against source spans. |
| FT-6 | Navigate from a result to connected acts/provisions. |
| FT-7 | Correct as-of date selection for known intervals; unknown status explicit. |
| FT-8 | Source and edition information in each result. |
| FT-9 | Documented REST API with integration tests. |
| NFT-1 | Measure end-to-end latency, p50/p95/max, corpus size and hardware; target <=2s on thousands of documents per chapter 1. Not yet demonstrated. |
| NFT-2 | Public or anonymized inputs only; no proprietary data. |
| NFT-3 | Local inference; verify no outbound inference request after model prefetch. |
| NFT-4 | Add a new document/relationship type without redesigning the search API. |
| NFT-5 | Fixed corpus, labeled queries, model revisions, repeatable evaluation script and saved metrics. |

Evaluate lexical vs vector vs RRF vs RRF+rerank with Precision@k, Recall@k, MRR and
nDCG on manually verified relevance judgments (do not call them expert labels
unless a relevant expert actually reviews them). Report real sample size,
annotation process, hardware, model versions, and limits; do not fabricate a
performance gain or claim untested completeness.

## Stage gates

0. Scaffold and unit tests (this archive).
1. Local environment smoke test, then official source ingestion and provenance.
2. Canonical graph, version validation and repeatable indexing.
3. Search baseline, RRF integration, local reranking, error handling.
4. Search UI, graph/edition navigation, documented API.
5. Integration and retrieval evaluation, reproducible deployment and thesis
   chapters based on actual results.

## Technical references (for design validation, not additions to chapter 1)

- https://docs.opensearch.org/latest/vector-search/ai-search/hybrid-search/rrf/
- https://neo4j.com/docs/operations-manual/current/docker/
- https://huggingface.co/intfloat/multilingual-e5-small
- https://huggingface.co/BAAI/bge-reranker-v2-m3
- https://pravo.gov.ru/
- https://www.cbr.ru/about_br/publ/vestnik-search/
