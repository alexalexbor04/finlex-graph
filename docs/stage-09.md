# Stage 09 — thematic publication corpus

Install into the project root after Stage 08. Before applying, run `python3 scripts/publish_relations.py verify` on the Stage 08 corpus; if the relation profile has not yet been published, use `python3 scripts/publish_relations.py apply` and verify it first. Do not execute a second simultaneous import.

## Reviewed scope

The three exact source PDFs are already in `data/raw` after Stage 08 preparation. Their bytes are verified by SHA-256. `data/processed/thematic.reviewed.json` is the reviewed extraction; candidate JSON and source PDFs are retained locally and are not overwritten. To regenerate the extraction (optional, requires PyMuPDF): `python3 scripts/recover_thematic.py`; it creates a separate unreviewed output. It does not automatically approve a new file.

* 5286-U: PDF page 37 only, preamble and five points, 11 passages. The next act starts on page 38 and is excluded. Superscript and publication footnote corrected.
* 2945-U: PDF pages 39–43, preamble, eight points, appendix 1 heading, 20 table rows and four notes, 44 passages. PDF pages 44–45 contain graphical forms (appendices 2 and 3), not indexed; original PDF remains linked. Table cell text is preserved by column coordinates rather than flattened across rows.
* 499-P: PDF pages 49–59, main text and three textual appendices, 84 structural elements and 138 passages. Appendix-qualified paths prevent number collisions. Text-layer recovery and selective visual checks, not independent legal review.

These are initial historical publications, not assertions about today's operative wording. No new validity intervals or changes to the verified history of 762-P are made. Search without an as-of date uses 522 publication passages; as-of search continues to use the 302 verified historical passages of 762-P.

## Commands

```
python3 -m unittest discover -s scripts/tests -v
python3 scripts/publish_thematic.py validate
python3 scripts/publish_thematic.py apply
python3 scripts/publish_thematic.py verify
docker compose up -d --build --no-deps --force-recreate api web
python3 scripts/smoke-thematic.py
python3 scripts/smoke-history.py
docker compose exec -T web npm run build
```

Preflight requires the exact preceding corpus (329 publication + 302 history passages) and all Stage 08 reviewed relation evidence. Identical retries can continue after a partial OpenSearch bulk write: existing documents are checked and never reindexed. New graph writes are in one Neo4j transaction, then OpenSearch bulk create; this is not a distributed transaction. Do not edit the reviewed dataset while retrying. Unknown or conflicting existing data aborts validation. No delete, reindex or volume reset operations are included.

## Relation reconciliation

The earlier evidence edges remain physically intact. A `RESOLVES_TO` identity edge maps two previously metadata-only references to the full Act node (5286-U, 2945-U). The graph repository resolves these aliases on reads, also exposing the incoming relation from the newly loaded act. Nine additional reviewed legal-basis/citation edges have provenance. The existing relation profile contains 39 legal edges including AMENDS; the new expected total is 48. The two identity links are not legal relationships. 17 of the original 19 reference nodes remain unresolved. The new importer validates and verifies the earlier graph profile, including all historical versions, without relying on the older stage-specific count tests. Stage 05 experiment outputs remain unchanged; its old script intentionally expects a 289-passage corpus, and Stage 06–08 publication count tests intentionally expect their earlier snapshots. Use Stage 09 verification after expansion.

## Verification

Offline: 54 Python tests, Go race tests, Go vet and Go build passed; TSX transpile diagnostics zero. No Docker daemon or real Neo4j/OpenSearch/React build available in the authoring environment. Run the provided smoke tests and production frontend build locally. No new current-law applicability claims or independent legal expertise.
