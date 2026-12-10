# Stage 02.2: historical pilot corpus review

The original PDF hashes match the two sources in the uploaded Poppler draft.
- 762-P: PDF pages 19–39 (printed pages 17–37); main text only. Appendix 1 begins on PDF page 40, and all appendices are outside this batch.
- 6497-U: PDF page 38 (printed page 36).

QA: rendered layouts of the selected 22 pages; inspected the first and last pages of the base act, pages with superscript references, and the amendment page at readable resolution. Extracted the PDF text layer with PyMuPDF, using superscript span flags and discretionary hyphens, preserving hard hyphens and using indentation for paragraph boundaries. Compared all provision paths and normalized text against the Poppler draft (whitespace, hyphen forms, superscript formatting ignored for the character comparison). The only normalized text differences were the removal of footnotes and signature from provision bodies; they are retained separately in the reviewed dataset. This was not an independent character-by-character legal certification or a current-law review. Some paragraph formatting is reconstructed from geometry.

The `reviewed` flag in this dataset means technical extraction QA within this historical scope. It does not assert current legal validity, completeness of the act's appendices, or reconstruction of later editions. `validity_verified=false` for all indexed passages. No inferred effective intervals. The 6497-U footnote mentions 6104-U, not yet imported.

Expected empty-store initial import: 2 Act, 2 Edition, 1 Authority, 155 Provision, 155 ProvisionVersion; 141 structural CONTAINS relations, one verified document-level AMENDS relation, 289 indexed passages (281 for 762-P and 8 for 6497-U). 47 body reference occurrences plus one separate footnote reference candidate; candidates are stored as edition metadata and not blindly converted to graph relations.

Install from project root, preserve your original draft, then copy `data/processed/pilot.reviewed.json` to `data/processed/pilot.json`. Run `python3 -m unittest discover -s scripts/tests -v`, `python3 scripts/ingest.py validate`, then `python3 scripts/ingest.py apply`. No container rebuild needed. The importer validates PDF hashes; it will refuse conflicting previously imported editions. Same-input retry is supported if OpenSearch indexing fails after the graph transaction. Do not remove volumes or change data to bypass a mismatch.

Tested: 12 unit tests including the reviewed corpus with actual original PDFs; deterministic plan, index mapping compatibility and mocked import request/control flow (test vectors only). Real Neo4j/OpenSearch/ML integration must be tested on the user's running local environment. Optional `scripts/recover_pilot.py` reproduces extraction with PyMuPDF for these exact PDFs; its output is unreviewed and does not replace existing files.
