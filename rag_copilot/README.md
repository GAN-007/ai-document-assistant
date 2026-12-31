# Secure local Document Intelligence Copilot

An additive research-driven feature of **AI Document Assistant**, maintaining the existing document editor and APIs. The RAG service has its own explicit local endpoint, SQLite credentials and tenant-scoped index: existing editor accounts are not migrated or silently shared. Authenticated users upload their own documents, ask questions, inspect source quotes and decide review items. No model is allowed to execute commands, change outside systems or send messages.

## Run locally (Python 3.11+; tested with 3.12)

From repo root:

```sh
python -m venv .venv
source .venv/bin/activate
pip install -r rag_copilot/requirements.txt
export RAG_DB_PATH="$PWD/rag-copilot.db"
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 python -m uvicorn rag_copilot.app:app --host 127.0.0.1 --port 8081
```

Open **http://127.0.0.1:8081/**. Create an account (email + at least 12 characters; no email delivery), sign in, upload UTF-8 TXT, text-based PDF or DOCX, then ask a question. Inspect source filenames, page/paragraph locators, offsets, content SHA-256 and exact quote. Duplicate bytes within one account are idempotent. The dashboard identifies unsupported answers, quarantined chunks, competing sources, and human reviews. To delete a source, use its Delete button; cited review snapshots are also removed. Sign out revokes the current session.

Open **http://127.0.0.1:8081/docs** for the API. Opaque bearer sessions expire in 1 hour and are not stored in the browser's persistent storage; registration does not verify email ownership (local workspace installation).

## Design

- **Retrieval:** BM25 lexical index, dense LSA representation (TF-IDF projected through seeded truncated SVD; tiny corpora use dense TF-IDF), reciprocal rank fusion candidate union and a distinct coverage-weighted reranker. All representations built from the authenticated user's corpus only. Indexes are bounded, cached per owner and invalidated on changes. This classical baseline is not a neural embedding model.
- **Optional local dense embeddings:** Set `RAG_EMBEDDING_MODEL=nomic-embed-text` (or an installed compatible embedding model) and start Ollama yourself at 127.0.0.1:11434. Requests go only to fixed loopback /api/embed, with no proxy or redirects, bounded response and timeout. Failures abstain at the service boundary with HTTP 503, never silently switch providers. This adapter is implemented but not benchmarked against a live installed model here. Unset the setting to use the measured offline baseline. No paid APIs.
- **Answering:** extractive quoted evidence only, no unconstrained generation, and conservative thresholds. Answers are exact source text (not verified real-world truth); query and source prompt-like content are untrusted. Policy-like injection patterns are quarantined or rejected; heuristic patterns are incomplete and not proof of general prompt-injection resistance. The service performs no external action or LLM tool execution.
- **Review:** suspicious near-tied and comparable sources with different numerical terms or differing negation route to a pending review with both citations and no answer. This is a heuristic, not a general contradiction classifier. User can request manual review of any query. An approval records a decision and rationale; it does not generate, send or execute anything.
- **Storage:** SQLite foreign keys, owner-scoped SQL, transactional writes, event audit, per-account SHA-256 deduplication, deletion/citation snapshot invalidation, PBKDF2-HMAC-SHA256 (600k iterations, random salt) and SHA-256 hashed opaque tokens. Tenant = individual account; do not market as enterprise org RBAC. Files are extracted locally, not forwarded. 5 MiB file limit, 100 documents/1,000 chunks per account, PDF 100 pages, DOCX expansion checks, text limit. PDF has no OCR. File is not used as executable content. No raw document files persisted; extracted chunks and review snapshots remain in local DB.
- **Deployment constraints:** intended for local single-worker operation. For networked operation require TLS, strong deployment-managed identity/email verification, externally enforced request limits (especially chunked multipart requests), shared rate limits, isolated parser subprocess/container and scanner, backup/retention policy, DB encryption/permissions, durable cross-process indexing and monitoring. SQLite file is restricted to owner, not encrypted at rest. Per-IP throttles are local and not DDoS controls. Some pathological documents may exhaust resources despite size checks. No production security certification.
- **Legacy editor:** known shared JWT default removed in both legacy config modules; an ephemeral random secret is generated when `JWT_SECRET` is absent. Configure a unique persistent value via environment for legacy sessions across restart/workers. The existing editor has separate dependencies and is not part of this offline RAG test suite.

## Reproduce evaluation and tests

```sh
pip install -r rag_copilot/requirements-dev.txt
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 python -m unittest discover -s rag_copilot/tests -v
python -m playwright install chromium
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 python -m rag_copilot.tests.browser_smoke
OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 python -m rag_copilot.evaluation.run --output /tmp/rag-evaluation
```

The reference execution in `evaluation/results/` includes separate corpus and labeled query inputs, per-query output and metrics, environment versions, and SHA-256 hashes. The deterministic fictional company policy corpus contains 180 records for tenant A and 150 distinct lookalike records for tenant B. Exactly 200 procedural held-out query scenarios were evaluated; labels are assigned by scenario design before retrieval (not by an LLM judge or independent human annotator). The corpus and questions share the policy taxonomy but not exact strings, so this is a bounded synthetic conformance test, not a domain-general semantic benchmark. No tuning on held-out results.

| Metric | Reference run |
|---|---:|
| Status correct | 190/200 (95%) |
| Appropriate supported answers | 140/150 (93.33%) |
| Recall@5 (160 queries with relevant source labels incl. conflicts) | 100% |
| Citation relevance precision | 160/160 (100%) |
| Citation integrity (quote/offset/hash) | 100% |
| Extractive grounding among answers | 100% (exact copied quote) |
| Unsupported / injection / conflict status correct | 50/50 |
| Cross-tenant retrieved or cited IDs | 0 |
| Warm in-process p95 | 1.0525 ms |
| Median | 0.741 ms |
| Build both synthetic indexes | 30.19 ms |

Ten answerable queries conservatively abstained despite source recall. They are not removed or scored as correct. The grounding metric is exact quote integrity, **not** independent entailment or fact-checking. The latency excludes upload, parsing, database I/O, network, UI, optional model inference and cold starts. The separate live Chromium smoke test exercised registration/login, upload, query, citations, human decision, mobile overflow and logout. Eleven integration/conformance tests passed. Neither a live Ollama model nor the previous editor was tested in the reference environment.

## Release

This is reproducible source + local service, not a claim of a live hosted deployment. No network hosting target is configured. GitHub Actions verification is provided; inspect actual run/check status before merging or deploying. No private employer documents, customer data, or API credentials are included.
