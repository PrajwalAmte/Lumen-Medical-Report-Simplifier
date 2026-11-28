# Project Learnings — Lumen Medical Report Simplifier

This document captures every concept, technology, and lesson learned while building the Lumen project from scratch. Topics are explained simply first, then in more technical depth where the implementation was genuinely complex. Bug fixes are documented in a structured format at the end.

---

## Table of Contents

1. [Project Overview](#1-project-overview)
2. [FastAPI — The Backend Framework](#2-fastapi--the-backend-framework)
3. [Async Programming in Python](#3-async-programming-in-python)
4. [PostgreSQL and SQLAlchemy](#4-postgresql-and-sqlalchemy)
5. [Alembic — Database Migrations](#5-alembic--database-migrations)
6. [Redis — Queue and Cache](#6-redis--queue-and-cache)
7. [The Worker Pipeline](#7-the-worker-pipeline)
8. [OCR — Multi-Tier Text Extraction](#8-ocr--multi-tier-text-extraction)
9. [LLM Integration and Prompt Engineering](#9-llm-integration-and-prompt-engineering)
10. [RAG — Retrieval-Augmented Generation](#10-rag--retrieval-augmented-generation)
11. [pgvector — Vector Search in PostgreSQL](#11-pgvector--vector-search-in-postgresql)
12. [Jina AI Embeddings](#12-jina-ai-embeddings)
13. [Docker and Docker Compose](#13-docker-and-docker-compose)
14. [EC2 Deployment](#14-ec2-deployment)
15. [React Frontend Architecture](#15-react-frontend-architecture)
16. [Security Patterns Used](#16-security-patterns-used)
17. [Bug Fix Log](#17-bug-fix-log)
18. [Hybrid Extraction Architecture](#18-hybrid-extraction-architecture)
19. [Document Classifier](#19-document-classifier)
20. [Structural OCR — PaddleOCR PPStructure](#20-structural-ocr--paddleocr-ppstructure)
21. [Medical Validator](#21-medical-validator)
22. [Ontology Normalizer and Unit Conversion](#22-ontology-normalizer-and-unit-conversion)
23. [Vision LLM Tier](#23-vision-llm-tier)
24. [Fine-Tuning OpenBioLLM-8B](#24-fine-tuning-openbio-llm-8b)
25. [Extraction Accuracy — Reading Real Report Rows](#25-extraction-accuracy--reading-real-report-rows)
26. [Reconciliation — The Extraction Is the Source of Truth](#26-reconciliation--the-extraction-is-the-source-of-truth)
27. [Reliability Patterns](#27-reliability-patterns)
28. [Clean Architecture Refactor — Design Patterns in Practice](#28-clean-architecture-refactor--design-patterns-in-practice)
29. [Testing Lessons](#29-testing-lessons)
30. [Takeaways Checklist](#30-takeaways-checklist)
31. [MCP Server — Lumen as a Tool for AI Agents](#31-mcp-server--lumen-as-a-tool-for-ai-agents)

---

## 1. Project Overview

Lumen takes a medical report or prescription (uploaded as a PDF or image), extracts the text, validates the values, and returns a plain-English explanation. It identifies abnormal lab values, explains what medicines are for, flags urgent issues, and suggests questions to ask the doctor.

The architecture has two distinct layers that must never be confused:

- **Extraction layer** — deterministic. Three tiered OCR paths all feed into the same medical validator and ontology normalizer. No LLM is involved until values are already validated.
- **Explanation layer** — generative. The LLM receives a pre-validated, structured `ExtractionResult` JSON and explains it. It never sees raw OCR text and therefore cannot hallucinate extraction facts.

The full stack is:

- **Backend**: FastAPI (Python) with a queue-based async worker
- **Database**: PostgreSQL with the pgvector extension for AI-powered search
- **Cache**: Redis for job results (AOF persistence so the queue survives container restarts)
- **AI (extraction)**: 4-tier OCR pipeline — pdfplumber, PaddleOCR PPStructure, Tesseract, Vision LLM
- **AI (explanation)**: Groq LLM (llama-3.3-70b-versatile) via pluggable provider layer; fine-tuning in progress on `aaditya/Llama3-OpenBioLLM-8B`
- **Embeddings**: Jina AI for RAG retrieval
- **Frontend**: React + TypeScript + Tailwind CSS
- **Infrastructure**: Docker Compose, deployed on AWS EC2
- **Fine-tuning module**: Offline DAPT + SFT pipeline using Unsloth QLoRA on Kaggle, publishing to HuggingFace Hub

---

## 2. FastAPI — The Backend Framework

### Simple explanation

FastAPI is a Python library for building web APIs. It automatically validates incoming data, generates documentation, and handles HTTP requests. Think of it as the "receptionist" — it receives your file, checks it is valid, and hands it off to the right department.

### How it is used in Lumen

The API has four main routes:

- `POST /upload` — accepts a PDF or image file, saves it to S3, creates a job record, pushes the job ID to Redis, returns the job ID
- `GET /status/{job_id}` — returns the current stage and progress percentage of the job
- `GET /result/{job_id}` — returns the full structured JSON explanation once the job is complete
- `GET /health` — confirms the service is alive

### The lifespan pattern (important technical detail)

FastAPI has a concept called a "lifespan context manager" — a block of code that runs once when the app starts and once when it shuts down. In Lumen it is used to run database migrations and start the job scheduler:

```python
@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()       # run Alembic migrations
    scheduler.start()
    yield           # app runs here — handling requests
    scheduler.shutdown()
```

The `yield` keyword separates startup code (before) from shutdown code (after). This replaced the older `@app.on_event("startup")` pattern which FastAPI deprecated.

### Custom HTTP middleware

A middleware is a layer that wraps every request and response. Lumen adds custom `Cache-Control` headers depending on the route:

- `/status/` endpoints get `no-cache` — the progress changes frequently and should never be served from a browser cache
- `/result/` endpoints get `public, max-age=3600` — once a result is ready it is immutable, so it can be cached for one hour

---

## 3. Async Programming in Python

### Simple explanation

Normally Python runs one thing at a time. Async programming lets it pause one task (like waiting for a network response) and start another task during the wait. This means the server can handle many users at once without needing many threads.

### How it works in Lumen

The keyword `async def` marks a function as async. Inside it, `await` tells Python "pause here and let other things run while we wait."

The worker uses a combination of async and threads. The LLM call is truly async (the Groq client supports `await`). But OCR and file parsing are CPU-heavy code that was not written with async in mind — running them directly would block the entire server. The fix is `run_in_executor`, which runs them in a separate thread pool:

```python
raw_text = await loop.run_in_executor(_executor, extract_text, local_path)
```

This hands off `extract_text` to a `ThreadPoolExecutor` and awaits the result without blocking the main async loop.

### Semaphore for concurrency control

A Semaphore is a counter that limits how many things can run at once. The worker uses one to cap concurrent jobs:

```python
sem = asyncio.Semaphore(settings.WORKER_CONCURRENCY)
await sem.acquire()  # blocks if already at limit
asyncio.create_task(_guarded_process(sem, job_id))
```

`sem.release()` is always called in a `finally` block so a crashed job does not permanently reduce the capacity.

---

## 4. PostgreSQL and SQLAlchemy

### Simple explanation

PostgreSQL is the database where job records and results are stored. SQLAlchemy is the Python library that talks to it — instead of writing raw SQL strings, you define Python classes that map to database tables.

### Models in Lumen

There are four tables:

- `jobs` — one row per uploaded file (status, progress stage, file path, timestamps)
- `results` — one row per completed job (the full JSON explanation, confidence score, processing time)
- `feedback` — stores user ratings (not yet wired to the frontend)
- `medical_knowledge` — stores embedded knowledge chunks for RAG (explained in section 11)

### How SQLAlchemy sessions work

A "session" is a unit of work with the database. The pattern used in Lumen is:

1. Create a session: `db = SessionLocal()`
2. Query or write data
3. Commit changes: `db.commit()`
4. Always close in a `finally` block: `db.close()`

Never skip the `finally` close — a leaked session holds a database connection open and can exhaust the connection pool.

### JSONB in PostgreSQL

The `result_json` column stores the full AI-generated explanation as JSONB, which is PostgreSQL's binary JSON format. It compresses and indexes JSON efficiently. When SQLAlchemy does not natively know about `JSONB`, you use `.with_variant()` to tell it to use the PostgreSQL-specific type:

```python
result_json = Column(JSON().with_variant(JSONB(), "postgresql"))
```

---

## 5. Alembic — Database Migrations

### Simple explanation

A migration is a versioned script that modifies the database schema. Instead of manually running `ALTER TABLE` commands in production, Alembic tracks which scripts have run and applies only the new ones.

### How it works

Migrations live in `alembic/versions/`. Each file has a `revision` ID and a `down_revision` (the ID of the previous migration), forming a chain. When `init_db()` runs on startup, it calls `alembic upgrade head` programmatically, which applies all unapplied migrations in order.

Lumen has a single migration, `0001_initial_schema`, which creates the `jobs` and `results` tables, enables the `vector` PostgreSQL extension and creates the `medical_knowledge` table. The earlier chain was squashed into one before the first deployment, since no database needed upgrading; schema changes from now on get a new revision (`0002_…`) on top of it.

### Key lesson

Alembic migrations run automatically at startup. This means any mistake in a migration file will break every container restart. Always test migrations against a real database before pushing.

### Squashing migrations before the first deploy

While a project has never been deployed, a chain like `0001 → 0002 → 0003` is just history nobody needs: no database exists that has to be upgraded step by step. Folding them into one `0001` makes the schema readable in a single file. Once *any* real database exists, never rewrite applied migrations — add a new revision instead.

Side effect to remember: a local dev database that already ran the old `0002`/`0003` will fail with `Can't locate revision`. Recreate it (`docker compose down -v` — this deletes local data).

### Checking a migration without a database

`alembic upgrade head --sql` (or `command.upgrade(cfg, "head", sql=True)`) runs in *offline mode* and prints the SQL it would execute. It is a quick way to review the generated DDL — column types, defaults, constraints — before it ever touches Postgres. It does not replace running it against a real database.

---

## 6. Redis — Queue and Cache

### Simple explanation

Redis is an in-memory data store — it keeps data in RAM, making it extremely fast. Lumen uses it for two separate purposes: a job queue and a result cache.

### As a job queue

When a user uploads a file, the API pushes the job ID into a Redis list. The worker uses `BRPOP` (blocking pop) to wait for IDs to appear in the list. `BRPOP` is "blocking" — it sits there waiting and returns immediately when something arrives, without wasting CPU on polling.

This decouples the API from the worker completely. The API does not know or care if the worker is running. The worker does not know or care how jobs arrived — it just processes whatever it finds in the queue.

### As a result cache

Once a result is ready, the worker stores the full JSON in Redis with a TTL (time-to-live) of `REDIS_RESULT_TTL_SECONDS`, 24 hours by default (see Bug 11). When the frontend polls `/result/{job_id}`, the API checks Redis first. If the result is there, it returns it immediately without touching PostgreSQL. This makes repeated fetches very fast and reduces database load.

### Fallback DB polling

If Redis goes down or a job ID is somehow lost from the queue, the worker has a database fallback loop. Every `QUEUED_POLL_INTERVAL_SEC` it queries PostgreSQL for jobs that have been `queued` for more than 15 seconds and runs them directly. This ensures no job is silently lost.

The grace period used to be 60 seconds, because a shorter one risked the same job being run twice (once from Redis, once from the DB poll). Once job claiming became atomic (see section 27), double delivery stopped being dangerous and the grace could drop to 15 seconds — so a Redis outage now costs patients seconds, not a minute.

---

## 7. The Worker Pipeline

### Simple explanation

The worker is a separate process that runs an infinite loop. It picks up job IDs from Redis, processes each job through eight stages, and stores the result.

### The stages

Each stage updates the `jobs` table with the current `stage` name and a `progress` percentage (0-100). The frontend polls `/status/{job_id}` to display the progress bar.

```
extracting_text  (25%)   worker claims the job atomically, downloads the file,
                         ocr.extract_pages picks a tier per page:
                           PDF text layer → PaddleOCR (ruled tables) → Tesseract → Vision LLM
parsing          (45%)   parser.parse_pages   — test names, values, units, H/L flags, printed ranges
                         ontology.normalize   — convert value AND printed range to catalog units
                         medical_validator    — hard limits (in canonical units), unit coherence,
                                                inter-test consistency; rejected → extraction_artifacts
generating_      (70%)   RAG retrieval → LLM explanation (never sees raw OCR text)
explanation              → reconciler: extraction decides values/ranges/abnormal; LLM supplies prose
done             (100%)  sanitize, store result + mark completed in ONE transaction, cache in Redis
```

The code is split along the same lines (section 28): `workers/processor.py` runs the loop and the timeout, `services/pipeline.py` runs the stages and reports progress through a callback, and `services/job_store.py` is the only code that changes a job's state.

> **Order matters:** normalization used to run *after* validation. A glucose of `5.5 mmol/L` was therefore checked against a hard limit written in mg/dL (`10–800`) and rejected as impossible before it was ever converted to `99 mg/dL`. See Bug 16.

### Why the LLM no longer extracts

In the original design the LLM both extracted values from raw text _and_ explained them. This created an undetectable hallucination surface: the model could invent a value, assign a unit, and then generate a confident but entirely wrong explanation. By separating extraction (deterministic, auditable) from explanation (generative), any hallucination is now limited to the quality of the explanation — not the factual content of what was measured.

### Dead job recovery (crash resilience)

A "watchdog" checks for jobs stuck in `processing` status. If a job has been processing for longer than `STUCK_JOB_TIMEOUT_MINUTES`, the worker that held it must have crashed, so the watchdog re-queues it.

It originally ran only once, at worker startup. With more than one worker replica, a crash in one replica was never noticed by the others, so it now runs on every DB-poll cycle. Two guards make that safe:

- every job has a hard `JOB_TIMEOUT_SEC` (shorter than the stuck timeout), so a *live* job is never mistaken for a stuck one;
- every claim increments `jobs.attempts`; a job that has already crashed the worker `MAX_JOB_ATTEMPTS` times is failed with a plain-language message instead of being retried forever (a "poison job").

---

## 8. OCR — Multi-Tier Text Extraction

### Simple explanation

OCR (Optical Character Recognition) converts images or scanned PDFs into machine-readable text. The challenge is that Indian lab reports come in wildly different formats: crisp digital PDFs (Thyrocare, Metropolis), cleanly scanned table reports, and degraded or multi-modal documents (handwritten, ECG strips, echo images). One OCR approach cannot handle all three well.

### Four-tier cascade

Lumen selects the tier **per page** (`ocr.extract_pages`), so a hybrid PDF with some digital and some scanned pages gets the right path for each:

**Tier 0 — Native text (digital PDFs)**
pdfplumber extracts embedded text directly without any image conversion. This is the fastest and most accurate path. Most urban Indian lab reports are digital PDFs and hit this path. The output is a `List[PageContent]` where each page carries its lines separately, preserving structure for the parser.

**Tier 1 — Structural OCR (clean scans with tables)**
When a page has no real text layer, it is rasterised and `classify_page` checks for ruled table lines; table pages go to PaddleOCR PPStructure. "No real text layer" means fewer than 80 characters — a scanned page with only a header or watermark in its text layer used to be treated as digital and come back almost empty. Unlike regular OCR which reads the whole page as a flat string, PPStructure understands the spatial layout. It returns table cells — `<td>HbA1c</td><td>5.9</td><td>%</td><td>4.0-5.6</td>`. Each cell is OCR'd individually, which is dramatically more accurate than reading the full page.

**Tier 2 — Tesseract fallback**
For scanned pages that are not primarily tabular, Tesseract PSM 3 (auto page segmentation) is used, with `preserve_interword_spaces=1` so table columns stay separated.

Photos need preparation that scans don't: apply the EXIF rotation (Bug 19), upscale small images to ~2000 px on the long side, stretch contrast, and pick the black/white threshold **per image** with Otsu's method. The original fixed threshold (raised from 140 to 160 for laser-printed scans) erased text on dim phone photos.

**Tier 3 — Vision LLM (complex/degraded/multi-modal pages)**
For pages where structural extraction fails or returns sparse output, or for specialised sections (ECG, echocardiography), the page image is sent to a vision-capable LLM. The prompt is section-specific — a lab table page gets a constrained JSON extraction prompt; an ECG page gets a prompt that asks only for printed machine measurements, not waveform interpretation. See section 23.

Tesseract is a native binary, so it must be installed in the Docker image:

```dockerfile
RUN apt-get install -y tesseract-ocr
```

PaddleOCR is a Python package but has sizeable dependencies (~500 MB). It is installed in the worker image, not the API image, since OCR only runs in the worker.

---

## 9. LLM Integration and Prompt Engineering

### Simple explanation

An LLM (Large Language Model) is an AI that reads text and generates text. In Lumen, the LLM's role changed significantly during development: it went from being both extractor and explainer (unreliable) to being a pure explainer of pre-validated data (reliable).

### Groq as the LLM provider

Groq provides fast LLM inference. The model used is `llama-3.3-70b-versatile` — a 70-billion parameter open-source model. It is called via an API that is compatible with OpenAI's SDK, meaning the same `openai` Python library works by just changing the `base_url`.

### The role shift: extraction → explanation only

Originally the LLM received raw OCR text and was asked to both extract lab values and explain them. This created a critical failure mode: the LLM could hallucinate a non-existent value (e.g., invent `Potassium: 22 mEq/L`) and then confidently explain it as a dangerous hyperkalaemia. Because the extraction and explanation were one step, there was no checkpoint to catch this.

Now the LLM receives a pre-validated `ExtractionResult` JSON. It never sees raw text. The system prompt instruction changed from `"Extract EVERY test result from raw_text"` to:

```
You are explaining pre-extracted, validated medical test results to an Indian patient.
The extraction and validation has already been done by a separate system.
You must NOT re-extract values. Your job: for each value provided, explain
what it means in simple Indian English, what could cause it, and what action
the patient should take.
For values with confidence < 0.6, note that this value had extraction uncertainty
and the patient should verify it with their doctor.
```

**What the LLM payload now contains:**

```json
{
  "validated_values": [
    {
      "test_name": "HbA1c",
      "value": "5.9%",
      "canonical_value": 5.9,
      "unit": "%",
      "reference_range": "4.0–5.6%",
      "status": "above_normal",
      "confidence": 0.94,
      "source_page": 4
    }
  ],
  "medicines": [],
  "document_metadata": {
    "hospital": "Apollo Hospitals",
    "date": "2026-04-15"
  }
}
```

The `raw_text` field that previously cut off at 8,000 characters is no longer in the payload.

**JSON repair heuristics**

LLMs do not always return clean JSON. The `parse_or_repair_json` function tries four strategies in order:
1. Direct `json.loads()`
2. Strip markdown fences (the LLM sometimes wraps JSON in triple backticks)
3. Extract from the first `{` to the last `}` in the response
4. Detect truncation (if the response does not end with `}`, the LLM hit its token limit)

### Dual-model routing

There is a lightweight model for simple cases and a heavy model (`llama-3.3-70b-versatile`) for complex reports. The router picks based on the estimated complexity of the extraction result.

---

## 10. RAG — Retrieval-Augmented Generation

### Simple explanation

An LLM knows a lot from its training data, but that knowledge has a cutoff date and can be imprecise for specialised domains. RAG (Retrieval-Augmented Generation) is a technique where you give the LLM relevant reference material alongside the question — like letting a student bring a textbook into an exam.

In Lumen, the "textbook" is a pre-built database of 730 chunks of medical knowledge: what each lab test measures, what abnormal values mean, how medicines work.

### The process

1. When a job arrives, the parsed data (test names, medicine names) is converted into a text query string.
2. That query string is embedded — converted into a list of 512 numbers (a vector) that captures its meaning.
3. The vector database (pgvector) finds the stored chunks whose vectors are closest to the query vector.
4. The top matching chunks are injected into the LLM prompt.
5. The LLM uses these chunks as authoritative reference when generating its explanation.

### Why not just rely on the LLM's training?

LLMs can hallucinate — invent plausible-sounding but incorrect facts. By grounding the response in retrieved chunks from a curated catalog (Lumen's own `tests.json` and `medicines.json`), the explanations are more accurate and traceable.

### Important distinction: RAG is not learning

Every time a document is processed, RAG retrieves from the same fixed knowledge base. The model does not update or improve from the document. The knowledge base only changes when someone explicitly re-runs the indexing script. This is called "static RAG" and is the standard production pattern because it is predictable and deterministic.

---

## 11. pgvector — Vector Search in PostgreSQL

### Simple explanation

A vector is a list of numbers. When you embed a piece of text (convert it to a vector), similar texts produce similar vectors — numbers that are mathematically close to each other. pgvector is a PostgreSQL extension that lets you store vectors in a table and search for the nearest ones efficiently.

### Why pgvector instead of a dedicated vector database

The original implementation used ChromaDB (a dedicated vector database). This was removed for two reasons:
- ChromaDB's Python dependencies (specifically `sentence-transformers`) pull in PyTorch, which is 4+ GB. The Docker image grew to 12.7 GB.
- Adding another stateful service (ChromaDB) increases operational complexity.

pgvector integrates into the existing PostgreSQL instance, which is already part of the stack. The API image dropped from 12.7 GB to 561 MB.

### How it is set up

The Docker image for PostgreSQL is `pgvector/pgvector:pg15` — a pre-built image that has the vector extension compiled in. The extension is then enabled per-database in the Alembic migration:

```sql
CREATE EXTENSION IF NOT EXISTS vector;
```

The `medical_knowledge` table has a column typed `Vector(512)` — a list of 512 floats.

### How similarity search works

pgvector uses the cosine distance operator `<=>`:

```sql
SELECT content, (embedding <=> CAST(:qvec AS vector)) AS distance
FROM medical_knowledge
ORDER BY embedding <=> CAST(:qvec AS vector)
LIMIT 10
```

Cosine distance ranges from 0 (identical direction) to 2 (opposite direction). A threshold of 0.6 means: only return chunks that are at least 40% similar to the query.

### The CAST() syntax requirement (critical lesson)

SQLAlchemy's `text()` function processes named parameters (`:param_name`) before sending SQL to the database. PostgreSQL's type-cast syntax `::vector` also contains a colon, which confuses SQLAlchemy's parser.

Wrong — SQLAlchemy sees `:embedding` as a parameter name inside a string:
```sql
':embedding'::vector        -- SyntaxError
"'%s'::vector" % val        -- injection risk
```

Correct — `CAST()` is standard SQL and does not use colons:
```sql
CAST(:embedding AS vector)  -- works perfectly
CAST(:metadata AS jsonb)
```

---

## 12. Jina AI Embeddings

### Simple explanation

An embedding model converts text into a vector (a list of numbers). Similar texts produce similar vectors. Jina AI provides this as a cloud API — you send text, you receive vectors.

### Why Jina instead of a local model

Running a local embedding model (like `sentence-transformers/all-MiniLM`) requires PyTorch, which adds 4 GB to the Docker image. Jina AI's `jina-embeddings-v3` model is called via an HTTP API — no local model, no GPU, no PyTorch.

### Key parameters

- **Model**: `jina-embeddings-v3`
- **Dimensions**: 512 (number of floats per embedding)
- **Task**: `text-matching` — Jina accepts a task hint to tune the model for different use cases. Text-matching is appropriate for semantic search.
- **Batch size**: 64 — the Jina API processes up to 64 texts in one call. The indexing script batches all 730 chunks in groups of 64.
- **Truncate**: `True` — if a text is too long for the model's context window, truncate it rather than error

### The indexing script

`scripts/index_catalogs.py` reads `tests.json` and `medicines.json`, builds descriptive text chunks for each entry, and calls `index_documents()`. That function calls the Jina API in batches, then upserts all embeddings into the `medical_knowledge` table. It is a one-time operation run after each deployment.

---

## 13. Docker and Docker Compose

### Simple explanation

Docker packages an application and all its dependencies into a "container" — a lightweight, isolated environment that runs the same way on any machine. Docker Compose defines multiple containers and how they connect to each other.

### The five services

```
api         — FastAPI web server (port 8000)
worker      — Async job processor
postgres    — PostgreSQL 15 with pgvector
redis       — Queue and cache
ui          — Nginx serving the built React app (port 80)
```

### Multi-stage builds

The backend Dockerfiles use multi-stage builds to keep the final image small:

```dockerfile
FROM python:3.11-slim AS base
# ... install dependencies

FROM base AS runtime
# Copy only what is needed to run
```

The `slim` base image is a minimal Python image without documentation, test files, or extra utilities. Combined with removing `sentence-transformers` (and therefore PyTorch), this is how the API image shrank from 12.7 GB to 561 MB.

### Non-root user

Running as root inside a container is a security risk. If the container is compromised, the attacker has root on the container's virtual filesystem. Lumen creates a non-root user:

```dockerfile
RUN useradd --create-home appuser
USER appuser
```

### Health checks

A health check is a command Docker runs periodically to verify a container is alive. The PostgreSQL health check:

```yaml
healthcheck:
  test: ["CMD", "pg_isready", "-U", "lumen"]
  interval: 5s
  timeout: 5s
  retries: 5
```

Other services declare `depends_on` with `condition: service_healthy` — they wait for PostgreSQL to pass its health check before starting.

### Environment variable scoping (critical lesson)

Docker Compose supports `${VARIABLE}` substitution in the compose file itself. But this reads from the host machine's environment variables, not from any `env_file` declared under a service. If the variable is only defined inside the container's environment, it will be blank at compose-parse time.

This caused the PostgreSQL health check to fail silently — see Bug Fix 4 in section 17.

---

## 14. EC2 Deployment

### Simple explanation

EC2 (Elastic Compute Cloud) is an AWS service that provides virtual machines you can rent. Lumen runs on a single Ubuntu EC2 instance.

### Key lessons from this deployment

**Disk space management**

Docker images accumulate quickly. The original deployment with ChromaDB, PyTorch, and sentence-transformers used 4+ GB per image, filling the 29 GB disk. Useful commands:

```bash
docker system prune -af --volumes   # removes unused images, containers, volumes
docker images                       # list all images with sizes
df -h                               # check overall disk usage
```

**Environment file hygiene**

Multiple `.env` files in different locations caused confusion:
- Root `.env` (stale, old OpenAI key)
- `secrets/lumen.env` (backup, stale)
- `backend/.env` (correct, current)

Docker Compose was picking up the wrong values. Solution: delete all stale files, keep exactly one `backend/.env`, add root-level `*.env` to `.gitignore`.

**Verifying the deployment**

```bash
docker compose ps           # all containers should show "healthy" or "running"
docker compose logs api     # tail logs from the API service
docker compose exec api python -c "from app.core.config import settings; print(settings.JINA_API_KEY)"
```

---

## 15. React Frontend Architecture

### Simple explanation

The frontend is the user interface — the web page users see in their browser. It is built with React (a library for building UIs), TypeScript (JavaScript with type checking), Vite (a fast build tool), and Tailwind CSS (utility-based styling).

### Three-page flow

```
UploadPage       -- drag-and-drop file upload
    |
    v (after upload, job ID received)
ProcessingPage   -- polls /status/{job_id} every 2 seconds, shows progress bar
    |
    v (when status = completed)
ResultPage       -- displays the full explanation across four tabs
```

### Polling pattern

The frontend does not use WebSockets or server-sent events. It simply calls the API every 2 seconds with a GET request. This is "short polling" — simple to implement, easy to debug, and acceptable for a process that takes 10-60 seconds.

The polling logic lives in a custom hook, `useJobStatus`, rather than inside the page component. It treats errors in two classes: *transient* (network failure, 429, 5xx — keep polling) and *permanent* (404, 410 — stop and explain). It also has an overall timeout, so a job that is stuck server-side can never leave a spinner running forever. `useResult` does the same for the result fetch.

### Five result tabs

1. **Overview** — overall summary, urgency level, red flags
2. **Abnormal Values** — each out-of-range result with direction (high/low), severity, explanation, lifestyle advice
3. **Normal Values** — results within range
4. **Medicines** — each prescribed drug with purpose, mechanism, side effects, generic alternatives
5. **Action Plan** — next steps and questions for the doctor

Above every tab, an "extraction warnings" banner tells the patient what to double-check (a value that failed validation, a typical range used because the lab's range wasn't readable, a document read from a photo). Individual values carry a "Check" badge only when the validator flagged them or confidence is low — marking every row of a scanned report trains people to ignore the badge.

### Type safety with TypeScript

All API response shapes are defined as TypeScript interfaces in `types.ts`. If the API changes a field name, the TypeScript compiler immediately flags every place in the frontend that uses the old name. This catches integration errors before they reach users.

---

## 16. Security Patterns Used

### Timing-safe API key comparison

The original check used Python's `!=` operator: `if request_key != settings.API_KEY`. This is vulnerable to a timing attack — an attacker can measure how long the comparison takes. Equal strings take longer than unequal ones at the first differing byte, leaking information about what the correct key is. The fix:

```python
import hmac
if not hmac.compare_digest(request_key.encode(), settings.API_KEY.encode()):
    raise HTTPException(status_code=401)
```

`hmac.compare_digest` always takes the same amount of time regardless of where the strings differ.

### Separate admin token

Previously `/admin/cleanup` was guarded by the same `API_KEY` used on public routes. This means any user with a valid API key could trigger cleanup. A separate `ADMIN_TOKEN` config field now guards admin routes. These are rotated independently.

### CORS credentials and wildcard origins

Browser specification forbids `Access-Control-Allow-Credentials: true` together with `Access-Control-Allow-Origin: *`. Setting both causes browsers to reject the response silently. The fix: `allow_credentials=True` is only set when `ALLOWED_ORIGINS` does not contain `*`.

### Rate limiting on all routes

Rate limiting was initially only on `/upload`. The `/status/` and `/result/` endpoints were unprotected — a client could poll them thousands of times per second. Rate limiting was added to all three routes.

That fix then caused Bug 12: all three routes shared **one** 10-requests/minute counter per IP, and the UI's own status polling (every 2 s) used it up in 20 seconds. Limits are now counted in separate buckets: uploads at `RATE_LIMIT_PER_MINUTE` (10), status/result reads at `RATE_LIMIT_POLL_PER_MINUTE` (120). The limiter also *fails open*: if Redis is unreachable it logs a warning and lets the request through, because an outage of a protective feature should not become an outage of the product.

### No caching of patient data

`/result/` responses were sent with `Cache-Control: public, max-age=3600`. `public` allows any shared cache — a corporate proxy, a CDN — to store a patient's medical results and serve them to someone else. Status and result responses now send `Cache-Control: private, no-store`.

### Thread-safe singletons

The Redis client and LLM provider factory were module-level globals. In a multi-threaded worker, two threads could both find the global `None` and both create a new instance simultaneously, potentially creating two connections to the same resource. Double-checked locking with `threading.Lock()` ensures only one instance is ever created:

```python
if _instance is None:
    with _lock:
        if _instance is None:   # check again inside the lock
            _instance = create_instance()
```

For a factory function with no arguments, `functools.lru_cache(maxsize=1)` gives the same guarantee in one decorator, and `get_provider.cache_clear()` resets it in tests. The LLM provider factory now uses that.

### Lazy S3 client initialization

The S3 client was created at module import time. This meant that importing `storage.py` in a test environment (or local development without AWS credentials) would immediately attempt to authenticate with AWS and fail. The fix: wrap initialization in a `_get_s3()` function called only when actually needed.

### Redis AOF persistence

By default Redis stores data only in memory. A container restart loses all queued job IDs. Append-Only File (AOF) persistence writes every operation to disk — Redis can replay the log on restart and recover the queue. Enabled in `docker-compose.yml` with `command: redis-server --appendonly yes`.

### S3 for file storage

Uploaded files are stored in an S3 bucket, not on the server's local disk. This means:
- The server stays stateless — it can be restarted or replaced without losing files
- Files are not accessible via a public URL unless explicitly signed
- S3 handles durability and backup automatically

### Non-root Docker user

Described in section 13. Limits the blast radius of any container exploit.

### Scheduled cleanup

APScheduler runs a job periodically to delete old S3 files and expired database records. This limits data retention and prevents unbounded growth of stored medical files.

---

## 17. Bug Fix Log

Each bug is documented with: what the symptom was, what the root cause was, how it was fixed, and what the general lesson is.

---

### Bug 1 — Prescription dosages appearing as abnormal lab values

**Symptom**
A prescription uploaded by a user showed entries like `Magnesium Oxide — 1 tablet — abnormal` in the abnormal values tab. The value "1 tablet" was flagged with a severity of "moderate".

**Root Cause**
The LLM was given the raw text of a prescription and asked to fill out the full schema, which includes `abnormal_values`. It treated dosage quantities (e.g. "1 tablet", "60000 IU") as if they were numeric lab measurements and compared them against reference ranges.

**Fix — Two layers**

Layer 1 (prompt-level): Added explicit rules to the system prompt:

```
DOCUMENT TYPE RULE:
If the document is a PRESCRIPTION / DOCTOR's Rx:
  - abnormal_values MUST be []
  - normal_values MUST be []
  - Never put "1 tablet", "60000 IU", dosage amounts into abnormal_values
```

Layer 2 (code-level): Added `_is_dosage_value()` in `result_sanitizer.py` that scans the `value` field of every abnormal entry for dosage keywords:

```python
_DOSAGE_KEYWORDS = re.compile(
    r'\b(tablets?|tab|capsules?|cap|sachet|drop|drops|syrup|'
    r'injection|inj|patch|cream|ointment|gel|inhaler|spray|...)\b',
    re.IGNORECASE,
)
```

Any entry whose value matches this pattern is removed from `abnormal_values` regardless of what the LLM said.

Additionally, `result_sanitizer.py` checks the `document_type` field at the end:

```python
if "prescription" in doc_type or doc_type == "rx":
    data["abnormal_values"] = []
    data["normal_values"] = []
```

**Lesson**
Prompt engineering alone is not sufficient for safety-critical constraints. Important invariants (like "prescriptions have no lab values") must also be enforced in code as a hard filter after the LLM responds. Defense in depth: prompt first, code second.

**Update — superseded by the reconciler (section 26)**
Keyword filters treat symptoms: they catch "1 tablet" but not the next shape of hallucination. The root cause was that the LLM was allowed to decide *which values exist*. The reconciler now rebuilds every abnormal/normal entry from the deterministic extraction, so the LLM cannot introduce a value at all, and both filters above were deleted. Fix the source of truth, not the symptom.

---

### Bug 2 — Null fields in medicine entries

**Symptom**
The medicines tab was showing blank entries for `generic_name`, `mechanism`, `cost_saving_tip`, and `generic_alternative`. The LLM was returning `null` for these fields even when the information is well-known (e.g., Metformin's mechanism of action).

**Root Cause**
The system prompt did not clearly tell the LLM that these fields were required and expected to be filled from its own medical knowledge, not just from the document. The LLM defaulted to `null` when the information was not literally present in the uploaded report.

**Fix**
Added explicit instructions to the system prompt:

```
MEDICINE FIELDS RULE — use your medical knowledge, never leave these null:
- generic_name: official INN name (e.g. "Atorvastatin" for Lipitor)
- mechanism: how the drug works in 1-2 sentences in plain patient language
- generic_alternative: a cheaper Indian brand with dose (e.g. "Atorva 20mg by Cadila")
- cost_saving_tip: one practical India-specific tip (Jan Aushadhi stores, etc.)
```

**Lesson**
LLMs interpret "null is allowed" as "null is acceptable when unsure." If a field should always be filled, the prompt must say so explicitly and explain where the data should come from (the document vs. the model's own knowledge).

---

### Bug 3 — Docker images too large due to PyTorch (EC2 disk full)

**Symptom**
The EC2 instance ran out of disk space during `docker compose build`. The API Docker image was 12.7 GB. The instance had 29 GB total.

**Root Cause**
The original RAG implementation used `chromadb` and `sentence-transformers` to embed documents locally. `sentence-transformers` depends on PyTorch, which pulls in CUDA runtime libraries and `triton`. Combined, these added 4+ GB per image. With both the API and worker image, the build consumed most of the disk.

**Fix**
Architectural change: removed `sentence-transformers`, `chromadb`, and all local ML dependencies. Replaced with:
- Jina AI embeddings API (HTTP call — no local model)
- pgvector as the vector store inside the existing PostgreSQL container

API image: 12.7 GB → 561 MB
Worker image: ~5 GB → 981 MB

**Lesson**
External APIs for ML inference are far more practical than local models in constrained environments. PyTorch is enormous and requires GPU infrastructure to justify. For production applications that call an LLM API anyway, using a second embedding API adds negligible cost and eliminates gigabytes of dependencies.

---

### Bug 4 — Docker Compose `${POSTGRES_USER}` interpolated as blank

**Symptom**
All containers started, but the `api` and `worker` services stayed in "waiting for postgres to be healthy" state indefinitely. Checking `docker compose ps` showed postgres as "unhealthy."

**Root Cause**
The postgres health check in `docker-compose.yml` was:

```yaml
test: ["CMD", "pg_isready", "-U", "${POSTGRES_USER}"]
```

Docker Compose performs variable substitution on the compose file using the host machine's environment. `POSTGRES_USER` was defined in `backend/.env` (loaded into the container's environment via `env_file`), but Docker Compose reads it from the host shell, where it was not set. The result was:

```bash
pg_isready -U     # blank username — command fails
```

The container kept failing its health check because `pg_isready` with no username defaults to the OS user (`root` inside the container), which is not a valid PostgreSQL user.

**Fix**
Hardcode the username directly in the health check:

```yaml
test: ["CMD", "pg_isready", "-U", "lumen"]
```

**Lesson**
`${VARIABLE}` in a `docker-compose.yml` file resolves from the host environment, not from `env_file`. Variables that are only meaningful inside the container (like database credentials) must either be hardcoded in compose file references, or also exported to the host shell. For static values like a database username that never change between environments, hardcoding in the health check is the simplest and clearest option.

---

### Bug 5 — SQLAlchemy `::vector` syntax error in pgvector queries

**Symptom**
Running the catalog indexing script failed with:

```
sqlalchemy.exc.StatementError: (sqlalchemy.exc.CompileError)
Bind parameter ':embedding' without a value — SyntaxError at or near ":"
```

**Root Cause**
In PostgreSQL, you can cast a value to a type using the `::` syntax: `value::vector`. When used inside a SQLAlchemy `text()` block with named parameters (`:embedding`), the `:` in `::vector` is mistakenly interpreted as the start of another parameter name. SQLAlchemy tries to find a value for a parameter called `embedding` (from `::vector` → `:vector`), cannot find it, and raises a compile error.

The problematic pattern:

```sql
INSERT INTO medical_knowledge (embedding)
VALUES (':embedding'::vector)
-- SQLAlchemy sees ':embedding' and ':vector' as two parameters
```

**Fix**
Use standard SQL `CAST()` syntax instead, which has no colons:

```sql
INSERT INTO medical_knowledge (embedding)
VALUES (CAST(:embedding AS vector))
-- SQLAlchemy correctly identifies only ':embedding' as a parameter
```

Same fix applied to JSONB:

```sql
-- Wrong:  ':metadata'::jsonb
-- Right:  CAST(:metadata AS jsonb)
```

**Lesson**
When mixing SQLAlchemy `text()` with PostgreSQL-specific syntax, avoid any syntax that uses `:` for something other than named parameters. The `::` type cast is a PostgreSQL extension that SQLAlchemy's parser does not understand. The standard SQL `CAST(expr AS type)` syntax is always safe.

---

### Bug 6 — Stale root-level `.env` overriding correct configuration

**Symptom**
After updating `backend/.env` with new Jina and Groq API keys, the worker was still trying to connect to the old OpenAI endpoint and failing authentication. The correct keys were in `backend/.env` but the wrong keys were being loaded.

**Root Cause**
Three `.env` files existed in the repository:
1. `/.env` — root-level, stale (old OpenAI key, old ChromaDB settings)
2. `/secrets/lumen.env` — an old backup
3. `/backend/.env` — the correct, current configuration

Docker Compose was also reading the root `.env` because Docker Compose automatically loads a file named `.env` from the same directory as the compose file. Since `docker-compose.yml` is at the root, the root `.env` was being loaded first, and its values were overriding the correct ones.

**Fix**
- Deleted `/.env` (root-level)
- Deleted `/secrets/` directory
- Added `*.env` and `secrets/` to `.gitignore` to prevent re-creation
- Only `backend/.env` remains as the source of truth

**Lesson**
Docker Compose has automatic `.env` discovery — a file named `.env` in the compose file's directory is always loaded. When you have `env_file:` declarations and also a root `.env`, both are loaded and can conflict. Always keep exactly one env file per deployment environment and document its expected location clearly.

---

### Bug 7 — ChromaDB container marked unhealthy before it was ready (resolved by removal)

**Symptom**
In the earlier ChromaDB-based architecture, the API container was marked unhealthy because ChromaDB took about 25 seconds to initialise but the health check had no start period. Every attempt failed during the start-up window, and Docker marked it unhealthy before it was ready.

**Root Cause**
The health check `start_period` was not set. Without it, Docker starts counting failures from the moment the container starts, including during the normal initialisation window.

**Fix at the time**
Added `start_period: 30s` to the ChromaDB health check, giving the container 30 seconds to initialise before any failures are counted.

**Eventual resolution**
ChromaDB was removed entirely as part of the pgvector migration (Bug 3 fix). This bug no longer applies, but the lesson remains.

**Lesson**
Containers that have a slow startup phase (databases, ML servers) need `start_period` in their health check. Without it, Docker can mark a perfectly healthy container as failed during its normal boot sequence. Other services depending on it will then refuse to start.

---

### Bug 8 — Timing attack on API key comparison

**Symptom**
No visible symptom. Identified during security review.

**Root Cause**
The API key check used Python's `!=` operator: `if provided_key != settings.API_KEY`. Python strings are compared byte by byte and return False immediately at the first mismatch. An attacker sending thousands of requests can measure response times to determine, byte by byte, what the correct API key is. This is a timing side-channel attack.

**Fix**

```python
import hmac
if not hmac.compare_digest(
    provided_key.encode("utf-8"),
    settings.API_KEY.encode("utf-8")
):
    raise HTTPException(status_code=401)
```

`hmac.compare_digest` always compares the full string regardless of where the first mismatch occurs, taking constant time.

**Lesson**
Secret comparison must always use constant-time comparison. Python's string `==` and `!=` are fast but not timing-safe. `hmac.compare_digest` is in the standard library and has no additional dependencies.

---

### Bug 9 — CORS `allow_credentials=True` with wildcard origin rejected by browsers

**Symptom**
In certain browser/CORS configurations, API responses were rejected silently. No error appeared in the application, but authenticated cross-origin requests failed.

**Root Cause**
The CORS middleware was configured with both `allow_origins=["*"]` (wildcard) and `allow_credentials=True` simultaneously. This violates the browser CORS specification: a response with `Access-Control-Allow-Origin: *` and `Access-Control-Allow-Credentials: true` is forbidden by the spec. Browsers drop such responses.

**Fix**
`allow_credentials=True` is conditional on whether `ALLOWED_ORIGINS` contains a wildcard:

```python
allow_credentials = "*" not in settings.ALLOWED_ORIGINS
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.ALLOWED_ORIGINS,
    allow_credentials=allow_credentials,
)
```

In production where specific origins are listed, credentials work. In development with `["*"]`, credentials are disabled but all requests still succeed.

**Lesson**
Read the CORS spec. The credential + wildcard combination is a common mistake because both settings appear to "work" in most simple tests, but fail in specific browser security contexts. If you need credentials (cookies, Authorization headers), you must list exact origins.

---

### Bug 10 — Job lifecycle deleting files for active jobs

**Symptom**
Occasionally, a job in progress would fail with an S3 `NoSuchKey` error mid-processing. The file had been deleted while the worker was still reading it.

**Root Cause**
The `delete_old_job_files` scheduler function queried for jobs older than N days without filtering by status. It would find jobs in `processing` or `queued` status (e.g. large reports that took longer than expected) and delete their S3 files.

**Fix**
Added a status filter to the query:

```python
jobs = db.query(Job).filter(
    Job.created_at < cutoff,
    Job.status.in_(["completed", "failed", "expired"])
).all()
```

Only terminal-state jobs are eligible for file deletion.

**Lesson**
Cleanup queries on time alone are dangerous. Time + terminal status is the correct predicate. A job that is still in progress should never be touched by a cleanup scheduler, no matter how old it is.

---

### Bug 11 — Redis result TTL mismatch between setting and code

**Symptom**
Results disappeared from Redis after 1 hour, but the configured `REDIS_RESULT_TTL_SECONDS` was set to 86400 (24 hours). Users returning to check their result after a few hours found it gone and the API falling back to PostgreSQL.

**Root Cause**
The worker set the Redis TTL with a hardcoded literal:

```python
redis_client.setex(cache_key, 3600, json.dumps(result))
```

The `settings.REDIS_RESULT_TTL_SECONDS` setting existed and was correctly loaded by pydantic, but was never referenced here. The literal `3600` overrode whatever the operator configured.

**Fix**

```python
redis_client.setex(cache_key, settings.REDIS_RESULT_TTL_SECONDS, json.dumps(result))
```

**Lesson**
Constants are only useful if they are actually used. Hardcoded literals inside business logic invalidate configuration settings silently. Any value that an operator might reasonably want to tune (timeouts, TTLs, batch sizes) belongs in settings, and only in settings, with no fallback literal in code.

---

---

### Bug 12 — Every analysis longer than ~20 seconds ended in "Too many requests"

**Symptom**
Uploads succeeded, the progress bar moved, and then — usually around 20 seconds in — the processing page showed an error. Short documents worked; longer ones almost never did.

**Root Cause**
`/upload`, `/status` and `/result` all called the same `rate_limit(request)`, which counted against one key per IP: `rate:{ip}`, limit 10/minute. The UI polls `/status` every 2 seconds, so the tenth poll (~20 s) got a `429`. The frontend treated any 4xx as permanent and stopped.

**Fix**
Separate buckets with separate limits — `rate:upload:{ip}` at 10/min and `rate:status:{ip}` / `rate:result:{ip}` at 120/min — and the frontend now treats `429` as transient.

**Lesson**
A rate limit has to be sized against your *own* client's traffic first. Write down how often the UI calls each endpoint before choosing a number, and never share one budget between an expensive action (upload) and a cheap, chatty one (status polling).

---

### Bug 13 — The documented `.env.example` crashed the API on startup

**Symptom**
Copying `.env.example` to `.env` and starting the API failed immediately with `SettingsError: error parsing value for field "CORS_ORIGINS"`.

**Root Cause**
`CORS_ORIGINS` was declared as `List[str]`. pydantic-settings JSON-decodes environment values for list fields *before* any validator runs, so `CORS_ORIGINS=http://localhost:3000` (not valid JSON) blew up. The `@field_validator(mode="before")` that split on commas never got the chance to run.

**Fix**
Declare the field as `Union[List[str], str]`. For a union that includes `str`, pydantic-settings allows the JSON decode to fail and passes the raw string to the validator, which splits it. Tested with a plain URL, a comma list, a JSON list and `*`.

**Lesson**
Test your example config, not just your real one. And know your settings library's parsing order: "complex" field types are decoded from the environment before your validators see them.

---

### Bug 14 — The same job could be processed twice

**Symptom**
Occasional duplicate LLM calls and duplicate result rows for one job, mostly when the worker was busy.

**Root Cause**
Two sources hand jobs to the worker: Redis `BRPOP` and the DB poll for jobs "queued for more than 60 s". A busy worker leaves jobs waiting in Redis for over a minute, so the DB poll picks them up too. `process_job` checked `if job.status != "queued": return` and *then* set it to processing — a classic check-then-act race.

**Fix**
Claim with a single conditional `UPDATE`:

```python
claimed = db.query(Job).filter(Job.id == job_id, Job.status == "queued") \
            .update({Job.status: "processing", Job.attempts: Job.attempts + 1})
db.commit()
if claimed != 1:
    return  # someone else got it
```

The database guarantees only one caller's update matches. `results.job_id` is also `UNIQUE` now, as a second line of defence.

**Lesson**
"Read, check, then write" is never safe with more than one consumer. Make the check part of the write (a conditional UPDATE, a unique constraint, `SELECT … FOR UPDATE SKIP LOCKED`) and let the database arbitrate.

---

### Bug 15 — A Redis outage took down status pages and pinned a CPU core

**Symptom**
With Redis stopped: every `/status` and `/result` request returned 500, and the worker process sat at 100% CPU.

**Root Cause**
- The rate limiter called Redis with no error handling, so the exception became a 500.
- `pop_job()` caught the connection error and returned `None` instantly; the consumer loop called it again immediately — a busy loop.

**Fix**
The rate limiter fails open (logs and allows). `pop_job()` sleeps a few seconds after an error. The Redis client got `socket_connect_timeout=3` so calls fail fast instead of hanging. The DB poll keeps jobs moving meanwhile.

**Lesson**
For every dependency, decide what the system does when it is down — and test it by actually stopping it. A "retry" path that returns immediately is a busy loop.

---

### Bug 16 — SI-unit results rejected as "physiologically impossible"

**Symptom**
Reports from labs using SI units lost their glucose, haemoglobin and creatinine values entirely. `Fasting Glucose 5.5 mmol/L` appeared in the "isn't a realistic reading" list.

**Root Cause**
The pipeline ran `validate → normalize`. Hard limits are written in canonical units (glucose `10–800 mg/dL`), so `5.5` was rejected before the normalizer could convert it to `99 mg/dL`. The parser's candidate scoring made the same mistake earlier still. A second bug hid behind the first: when a value *was* converted, its printed reference range was not, so `99 mg/dL` was compared with `3.9–5.6`.

**Fix**
Order is now `parse → normalize → validate`; the parser scores candidates on the converted value; the printed range is converted with the same function as the value.

**Lesson**
Every rule written in a unit is only valid after values are in that unit. When a pipeline has a "convert" step, everything that compares numbers belongs after it — and a value and its range must always travel together.

---

### Bug 17 — CBC counts written in scientific notation were silently dropped

**Symptom**
`Total WBC Count 7.5 x10^3/uL` and `RBC 4.5 x10^6/uL` never appeared in results.

**Root Cause**
The formula detector — meant to skip lines like `eAG = 28.7 x HbA1c - 46.7` — matched `\d\s*x\s*\d`, so `7.5 x 10` looked like multiplication. The line was classified as a formula and its value scored below zero.

**Fix**
Mask scientific-notation multipliers (`x10^3`, `10*3`, `x10³`) before formula detection, and read them as part of the unit (`x10^3/uL`), which the unit converter then scales.

**Lesson**
A heuristic that is right for one example (the eAG formula) needs negative tests too: collect the legitimate lines that look similar and make sure they survive.

---

### Bug 18 — "HDL Cholesterol 45" read as Total Cholesterol = 45

**Symptom**
Lipid panels sometimes showed Total Cholesterol equal to the HDL value.

**Root Cause**
Total Cholesterol has the alias `cholesterol`. Each test's regex was matched independently, so `Cholesterol 45` inside `HDL Cholesterol 45` was a valid hit for Total Cholesterol. Whichever row appeared first won the tie.

**Fix**
Collect every alias hit on the line, then keep the longest non-overlapping ones: `HDL Cholesterol` claims the span, and the shorter `Cholesterol` inside it is discarded. The same rule stops `Mean Corpuscular Hemoglobin` from producing a Hemoglobin value.

**Lesson**
When several patterns can match the same text, resolve the overlaps explicitly. "Longest match wins" is the same rule tokenizers and lexers use, for the same reason.

---

### Bug 19 — Phone photos produced zero values

**Symptom**
Clear, well-lit phone photos of reports returned no test results at all; the OCR text was gibberish.

**Root Cause**
Phones store rotation in EXIF metadata rather than rotating the pixels. `Image.open()` ignores EXIF, so portrait photos were OCR'd sideways. A fixed binarisation threshold (160) also suited laser-printed scans but not dim photos.

**Fix**
`ImageOps.exif_transpose()` on open, upscale small images to ~2000 px on the long side, and choose the black/white threshold per image (Otsu's method). On the test photo: 0 values before, 11/11 after.

**Lesson**
Test with the input users actually send. Every test fixture was a clean PDF; most real uploads are phone photos.

---

### Bug 20 — The LLM could change values and invent tests

**Symptom**
No visible error — which is the problem. A test the parser read as `10.8` could appear as `11` in the result, a low value could be filed under "normal", and a test that was never on the report could appear with a confident explanation.

**Root Cause**
The architecture said "the LLM only explains", but the final `abnormal_values` / `normal_values` lists were taken straight from the LLM's JSON. Nothing checked them against what was extracted.

**Fix**
The reconciler (section 26) rebuilds both lists from the extraction. The LLM's text is kept only for tests it matched, and only when it agreed on normal/abnormal; unmatched LLM entries are dropped and logged.

**Lesson**
Saying "the model only explains" in a prompt is a request, not a guarantee. If you want the deterministic layer to be the source of truth, enforce it in code *after* the model responds.

---

### Bug 21 — Test settings were silently ignored for months

**Symptom**
Nothing visible; `asyncio_mode = auto` and the other options simply had no effect.

**Root Cause**
`pytest.ini` began with `[tool:pytest]`. That header belongs in `setup.cfg`; in `pytest.ini` the section must be `[pytest]`. pytest found no section it recognised and used defaults — without a warning.

**Fix**
`[pytest]`.

**Lesson**
Config that fails silently is the worst kind. When you add a setting, check that it actually changes behaviour once.

---

### Bug 22 — The worker died when it started before the API

**Symptom**
In a fresh environment the worker exited at startup with `no such table: jobs`.

**Root Cause**
Migrations run in the API's startup. The worker's startup crash-recovery queried `jobs` immediately and, if the API had not migrated yet, the exception killed the worker. (An earlier version ran migrations as a side effect of *importing* `app.main`, which hid the ordering problem in some setups and caused others.)

**Fix**
Migrations run in the FastAPI `lifespan`, never at import. The worker's startup recovery is wrapped in a `try/except`; the DB-poll loop retries it every cycle.

**Lesson**
Containers start in any order. Each process must tolerate its dependencies being "not ready yet", and importing a module should never touch a database.

---

### Bug 23 — `11,800 H /cumm` read with unit `"H /cumm"`

**Symptom**
On digital PDFs, flagged counts showed units like `H /cumm` and were not converted.

**Root Cause**
pdfplumber collapses column gaps to a single space. The unit pattern allowed `token /token`, so the lab flag `H` and the unit `/cumm` were read as one unit. Scanned documents (wider gaps) were unaffected, which is why it slipped through.

**Fix**
Before reading a unit, check whether the token is a lone flag (`H`, `L`, `High`, `Low`) followed by whitespace, and consume it as the flag.

**Lesson**
The same table can reach the parser with different whitespace depending on how it was extracted. Include both "wide" and "collapsed" spacing in your test fixtures.

---

### Bug 24 — Photos with wide column gaps lost every unit, flag and range

**Symptom**
A clean photo of a report returned all five values, but with no units and no ranges. `11,800` came back as `11`.

**Root Cause**
With PSM 3 (automatic page segmentation), Tesseract split the table into one block per column. Plain-text output then read "all test names, then all values, then all units, then all ranges", so no line held a complete row. An earlier test photo had narrower gaps and happened to segment row-wise, which hid the problem.

**Fix**
Read word boxes with `image_to_data` instead of `image_to_string`, then rebuild rows: Tesseract lines whose vertical extents overlap by at least half belong to the same printed row, joined left to right with a double space as the column gap. Each Tesseract line is still correct inside its block, so this also tolerates slightly skewed photos.

**Lesson**
OCR "text" is a layout decision made by the engine. When the structure matters (tables), take positions and rebuild the structure yourself rather than trusting the engine's reading order.

---

### Bug 25 — OCR's `11, 800` read as 11

**Symptom**
WBC values with thousands separators lost everything after the comma on scanned reports.

**Root Cause**
OCR inserts a space after commas. The number pattern only accepted `11,800`.

**Fix**
Accept one space after a grouping comma, but only before exactly three digits, so `Sodium 140, Potassium 4.5` is never merged into one number. Both cases are regression tests.

**Lesson**
Every "be tolerant of noise" rule needs a twin test proving it doesn't swallow a legitimate neighbouring case.

---

### Bug 26 — `pytesseract==0.3.10` crashed on Python 3.14+

**Symptom**
`ImportError: cannot import name 'find_loader' from 'pkgutil'` as soon as OCR was imported on a new machine.

**Root Cause**
`pkgutil.find_loader` was deprecated and then removed from Python. The pin had shown a `DeprecationWarning` for months, which nobody acted on. Docker uses Python 3.12, so production wasn't affected; the new local environment (3.15) was.

**Fix**
`pytesseract>=0.3.13`.

**Lesson**
Deprecation warnings in the test output are future breakages with a date attached. Read the warnings summary occasionally, and pin to "at least the fixed version", not to an exact old one.

---

### Bug 27 — "Vision off" in the MCP server depended on import order

**Symptom**
A test asserting that the cloud vision tier was disabled passed alone but failed in the full suite.

**Root Cause**
The server set `VISION_ENABLED=false` in the environment before importing the app, assuming settings would be read afterwards. In the full suite another module had already built `settings`, so the environment change came too late.

**Fix**
Set the environment variable *and* assign `settings.VISION_ENABLED` directly after import.

**Lesson**
A privacy guarantee must not depend on import order. Enforce it on the live object, and test it in the full suite, not just in isolation.

---

### Bug 28 — `claude mcp add` registered a broken server

**Symptom**
The server was added successfully but could never start.

**Root Cause**
The setup command used `$PWD` and was meant to run from `backend/`. Run from the repo root, it pointed at the old `.venv` (left behind by an uninstalled Anaconda) and a `PYTHONPATH` that didn't contain the package. "Added" only means the config was written, not that the command works.

**Fix**
Re-added with absolute paths, then checked with `claude mcp list` (✓ Connected).

**Lesson**
For tool configs that store a command, prefer absolute paths in instructions, and always verify with the tool's own health check right after adding.

---

## 18. Hybrid Extraction Architecture

### The core problem with a single pipeline

The original architecture had one pipeline that tried to handle everything: extract values from raw text and explain them. This failed in three compounding ways:

1. **OCR quality determines extraction quality**: A smudged scan produces noisy text, which confuses the parser, which passes garbage to the LLM, which hallucinates a plausible value. At no point was there a check that a value was physiologically possible.

2. **The LLM is not a reliable extractor**: LLMs are probabilistic. Given the same page, they sometimes extract 8 values and sometimes 6. They sometimes swap the value and reference range. They sometimes invent values from their training data when the actual text is ambiguous.

3. **No intermediate representation**: When extraction and explanation are one step, there is no auditable checkpoint. You cannot inspect what was extracted before explanation.

### The design principle

**Separate extraction (deterministic) from explanation (generative).** The extraction layer is a pipeline of code that can be tested with unit tests and regression fixtures. The explanation layer is a single bounded LLM call that receives clean structured input.

The intermediate representation `ExtractionResult` is the contract between these two layers. It carries every `ExtractedValue` with its source page, raw text, numeric value, unit, validator status, and confidence score.

```python
@dataclass
class ExtractedValue:
    test_id: str           # canonical LOINC-mapped ID: "hba1c"
    raw_name: str          # exactly as found: "Glycated Haemoglobin"
    raw_value: str         # exactly as found: "5.9%"
    value_numeric: float   # parsed float: 5.9
    unit: str              # normalized unit: "%"
    ref_range_raw: str     # as found: "4.0 - 5.6"
    source_page: int
    source_line: str
    extraction_tier: str   # "digital_text" | "paddle_table" | "vlm_cloud" | "vlm_local"
    validator_status: str  # "passed" | "clamped" | "flagged" | "rejected"
    confidence: float      # 0.0 – 1.0
```

**Lesson**: When an AI-generated result has safety implications, do not put the LLM in the extraction path. Build a deterministic extractor that the LLM cannot affect, then let the LLM work on clean validated data only.

---

## 19. Document Classifier

### What it does

> **Note:** this section describes the original design. The implemented classifier is simpler and works per page: `classify_page(img)` (ruled-line table detection → PaddleOCR or Tesseract), `detect_sections(text)` (ECG/echo/radiology keywords) and `needs_vision_tier(page)` (output too sparse to trust). No `DocumentProfile` object exists in the code. Keeping design notes next to what was actually built is a useful reminder of where plans and reality diverged.

The document classifier was designed to run immediately after the file is downloaded and produce a `DocumentProfile` that drives all downstream decisions: which extraction tier to use, what sections the document contains, how much to trust OCR output.

```python
@dataclass
class DocumentProfile:
    has_native_text: bool       # pdfplumber found embedded text
    native_text_ratio: float    # fraction of pages with native text
    page_count: int
    scan_quality: str           # "clean" | "moderate" | "degraded"
    has_tables: bool            # detected via whitespace alignment heuristics
    has_imaging: bool           # pages with very low text density
    detected_sections: List[str]  # ["lab_table", "ecg", "echo", "prescription"]
    suggested_tier: str         # "digital" | "structural_ocr" | "vision"
```

### How classification works

**`has_native_text`**: pdfplumber text extraction attempt. If more than 60% of pages return text, the document is digital.

**`scan_quality`**: For scanned pages, sample-render at 150 DPI and compute image variance. Low variance signals either a blank scan (underpopulated) or a black blob (degraded). A lightweight Tesseract pass measures per-character confidence scores and the ratio of high-confidence characters determines quality.

**`has_tables`**: Count whitespace-separated column alignment on at least three consecutive lines. This is a table. No ML needed — it is a spacing heuristic.

**`has_imaging`**: Pages where text density is below 20 tokens per page. Could be an ECG strip, X-ray scan, or graph.

**`detected_sections`**: Keyword triggers per page. First line keywords: "COMPLETE BLOOD COUNT" → `lab_table`. "ELECTROCARDIOGRAM" → `ecg`. "ECHOCARDIOGRAPHY" → `echo`. "Rx" or "Prescription" → `prescription`. These drive section-aware vision prompts.

**Why this matters**: Once you know a document has an ECG section, you can route that specific page to the vision tier with an ECG-specific prompt instead of a generic table extraction prompt. Section awareness turns one hard problem into several easier ones.

---

## 20. Structural OCR — PaddleOCR PPStructure

### The problem with reading tables as flat text

A lab report table has four logical columns: test name, value, unit, reference range. When Tesseract reads this as a flat page, it linearises everything left to right, top to bottom. A four-column table with 20 rows becomes 80 tokens in reading order: `HbA1c 5.9 % 4.0-5.6 Fasting Glucose 94 mg/dL 70-100...`. This is fine until columns misalign (common in low-quality scans), in which case values and names get transposed silently.

### What PPStructure does differently

PaddleOCR's PPStructure understands that a table is a 2D grid before it reads any text. It:

1. Detects the table bounding box using an object detection model
2. Identifies individual cell boundaries using a table structure model
3. Runs OCR on each cell independently
4. Returns the cells as an HTML table string

```html
<td>HbA1c</td><td>5.9</td><td>%</td><td>4.0-5.6</td>
```

Each OCR call is now on a small clean rectangular region containing 1-3 words. Accuracy goes from ~40% (PSM 6 on full page) to ~95% on per-cell recognition.

### Column mapping

The returned HTML table is parsed to identify which column corresponds to which field. The mapping is verified: column 0 must resolve to a known test alias, column 1 must parse as a number, column 2 must be a recognized unit string. If the mapping looks wrong, alternate column orderings are tried. This makes the pipeline robust to labs that put value before test name (some pathology formats do this).

### When to use it

PPStructure is used when the document classifier detects: no native text (`has_native_text=False`), scan quality is clean or moderate, and the page has tables. It is not used for image-only pages (ECG, X-ray) or for digital PDFs.

---

## 21. Medical Validator

### Why validation must be deterministic

If the validator were an LLM call, it would itself be subject to hallucination — you cannot use a probabilistic system to validate the output of another probabilistic system. All validation rules are deterministic Python code with no external dependencies.

### Three levels of checks

**Hard limits** — physiologically impossible values are unconditionally rejected:

```python
HARD_LIMITS = {
    "hba1c":     (2.0, 20.0),   # > 20% = OCR artifact
    "potassium": (1.5, 9.0),    # > 9 mEq/L = lethal, likely "9" OCR'd as "19"
    "sodium":    (100, 180),
    "glucose":   (10, 800),
    "hemoglobin": (2.0, 25.0),
    "wbc_count": (100, 200_000),
}
```

Rejected values are not silently dropped. They are moved to `extraction_artifacts` in the result, where the user can see that a value was detected but could not be validated. This is honest reporting.

**Unit coherence** — a value in the wrong unit class is flagged:

```python
UNIT_CLASSES = {
    "potassium":  {"mEq/L", "mmol/L"},    # NOT mg/dL
    "hba1c":      {"%", "mmol/mol"},       # IFCC or NGSP only
    "hemoglobin": {"g/dL", "g/L"},
}
```

**Inter-test consistency** — logical contradictions between values are flagged for human review:

```python
if hba1c.value < 5.7 and fasting_glucose.value > 126:
    flag("HbA1c normal range but fasting glucose diabetic — review extraction")
```

Hard limits are written in the catalog's canonical unit, so they are only meaningful *after* unit conversion. The validator therefore runs after the ontology normalizer (section 7, Bug 16).

### What happens to rejected values

The user sees a note like "One value (Potassium: 22 mEq/L) was detected but failed physiological validation. Check the original report." This is far better than passing an impossible value to the LLM which then generates a confident but wrong explanation.

---

## 22. Ontology Normalizer and Unit Conversion

### The synonym problem

The same lab test has many names. "HbA1c", "Glycated Haemoglobin", "Glycosylated Hb", "A1c", "GHb" all refer to the same measurement. The parser might extract "Glycated Haemoglobin" from one lab and "A1c" from another. Without normalization, the RAG lookup and the LLM prompt would receive different strings for the same test, fragmenting the knowledge retrieval.

### Canonical ID resolution

The ontology normalizer maps every known name variant to a canonical ID derived from the LOINC standard:

```
"Glycated Haemoglobin" | "HbA1c" | "A1c" → "hba1c"
"Serum Creatinine" | "Creatinine" | "Cr"  → "creatinine"
```

The `synonyms.json` catalog contains 1,468 mappings (tests and medicine brand names). The parser compiles every catalog alias, every synonym that points at a test, and a list of common Indian report spellings ("Glucose Fasting", "Total Leucocyte Count") into word-boundary regexes. There is no fuzzy matching — a false match on a medical report is worse than a miss, because a miss is visible and a wrong match is not. OCR digit/letter confusions are handled explicitly instead (`HbA1c` also matches `HbAlc`).

### Unit conversion

Some units express the same quantity in different scales. Before the LLM receives values, they are converted to the canonical form:

```python
UNIT_CONVERSIONS = {
    "hba1c": {
        "mmol/mol": lambda v: round((v / 10.929) + 2.15, 1),  # IFCC → NGSP %
    },
    "glucose": {
        "mmol/L": lambda v: round(v * 18.016, 1),  # mmol/L → mg/dL
    },
    "creatinine": {
        "μmol/L": lambda v: round(v / 88.4, 2),    # μmol/L → mg/dL
    },
}
```

The original value and unit are preserved in `raw_value`. The converted value goes into `value_numeric` and `unit`. The LLM always receives values in the canonical unit and never needs to perform unit arithmetic.

### Reference range unification

The lab's printed range wins; the catalog range is only a fallback. Labs calibrate their ranges to their own analysers and methods, so the printed range is the one the result should be judged against.

- The printed range is converted with the **same** function as the value. Converting `5.5 mmol/L` to `99 mg/dL` but leaving the printed range at `3.9 – 5.6` made every SI-unit glucose look wildly abnormal.
- One-sided printed ranges (`< 200`, `> 40`) are kept one-sided rather than "completed" with catalog numbers — otherwise an HDL of 70 against a catalog max of 60 is flagged high, when high HDL is good.
- When no range is printed, the catalog range is used, sex-specific when the header says "Age/Sex: 45 Y / F". It is marked `range_source = "catalog"` so the UI says "Typical range" instead of pretending it came from the lab.
- Cell counts are a unit problem of their own: `2.5 lakh/cumm`, `250 x10^3/µL`, `2,50,000 /cumm` and `250 x10^9/L` are the same platelet count. `units.count_unit_factor` reduces each to cells per µL before converting to the catalog unit.

**Lesson**: Normalization has to happen before the LLM sees anything. An LLM that receives `HbA1c 47 mmol/mol` (IFCC units, Nordic pathology format) will not reliably convert this to `6.5%` — it may convert it, may leave it, or may hallucinate an incorrect conversion. Code-based unit conversion is exact, testable, and free.

---

## 23. Vision LLM Tier

### When it activates

The vision tier activates for pages where all text-based extraction approaches fail or produce sparse output. Triggers:

- `scan_quality == "degraded"` — the classifier assessed the scan as low quality
- `has_imaging == True` — pages with <20 text tokens (ECG strips, graph images)
- Structural OCR returned fewer than 3 values from a page expected to have a full panel
- Sections detected: `ecg`, `echo` (these always route to vision regardless of scan quality)

### Section-aware prompting

Sending a 20-page PDF to one vision LLM call is expensive and inaccurate. Instead, each page is routed individually based on its detected section type:

**Lab table pages** — constrained JSON extraction prompt:
```
Return ONLY a JSON array for each row you can read:
[{"test_name": "...", "value": "...", "unit": "...", "ref_range": "..."}]
If a cell is unreadable, use null. Never guess or infer values.
Do not include any text outside the JSON array.
```

**ECG pages** — metadata-only prompt:
```
Extract ONLY the printed machine measurements from this ECG.
Return: {"heart_rate": ..., "rhythm": "...", "pr_interval_ms": ...,
         "qrs_duration_ms": ..., "qtc_ms": ..., "axis_degrees": ...,
         "machine_interpretation": "..."}
Do NOT interpret waveform morphology. Only extract values explicitly printed.
```

The narrow prompts reduce hallucination. A vision LLM asked only for numeric metadata cannot invent a rhythm interpretation — the prompt scope excludes it.

### Provider abstraction

The vision providers mirror the existing `llm_providers/` pattern exactly:

```
services/vision_providers/
    base.py              # VisionProvider ABC
    factory.py           # VISION_PROVIDER routing
    openai_vision.py     # GPT-4o / GPT-4o-mini
    gemini_vision.py     # Gemini 1.5 Flash
    local_vision.py      # Ollama (Qwen2-VL 7B / InternVL)
    vision_prompts.py    # section-specific prompt builders
```

### Local option for PHI compliance

`local_vision.py` calls Ollama's vision endpoint. Qwen2-VL 7B runs on 16 GB VRAM and outperforms GPT-4o-mini on document OCR benchmarks. Zero data leaves the hardware — relevant for enterprise deployments handling PHI (Personal Health Information).

Configuration:
```env
VISION_PROVIDER=local
VISION_ENDPOINT=http://localhost:11434
VISION_MODEL=qwen2-vl:7b
```

**Lesson**: Vision LLMs are not magic. They hallucinate less when constrained to narrow output schemas and specific page sections. Sending a full document to a single unconstrained vision call produces worse results than routing each page individually.

---

## 24. Fine-Tuning OpenBioLLM-8B

### Why fine-tune at all

The Groq-hosted `llama-3.3-70b-versatile` model gives good explanations but has two problems: it costs per token, and it cannot be deployed on-premise for PHI compliance. A fine-tuned 8B model that explains Indian lab reports specifically, in Indian English, with Jan Aushadhi references and local clinical context, is both cheaper and more relevant than a 70B general model.

### The base model

`aaditya/Llama3-OpenBioLLM-8B` (Apache 2.0 license) is a medical fine-tune of Meta's Llama 3 8B. It has been further trained on PubMed, medical textbooks, and clinical notes. Starting from this checkpoint rather than base Llama 3 means the first phase of training has less distance to cover.

### Two-phase training

**Phase 1 — DAPT (Domain-Adaptive Pre-Training)**

Standard causal language modelling on a corpus of Indian medical domain text, before any task-specific instruction is introduced. This shifts the model's token distribution toward:
- Indian drug brand names and dosage forms
- Indian reference range conventions (some labs report in different units)
- Indian pathology report section headers and layouts
- Clinical terminology from Indian epidemiology studies

The corpus has 41,218 records from three sources:
- PubMed abstracts filtered for India-relevant conditions (diabetes, anaemia, tuberculosis, cardiovascular)
- RxNorm drug descriptions expanded with Indian brand names
- Synthetic lab reports generated by `llama-3.1-8b-instant` via Groq free API

**Phase 2 — SFT (Supervised Fine-Tuning)**

The DAPT checkpoint is fine-tuned on instruction-following pairs. Each pair has:
- **Input**: a structured `ExtractionResult` JSON (what the Lumen extraction pipeline produces)
- **Output**: a plain-language explanation in Indian English (what the fine-tuned model must learn to produce)

SFT pairs are generated by a 3-call Groq pipeline per sample:
1. Simulate raw OCR extraction text for a plausible Indian lab report
2. Produce the structured `ExtractionResult` JSON (simulating what the deterministic pipeline would output)
3. Generate the patient-friendly explanation (the training target)

### QLoRA with Unsloth

Training 8B parameters from scratch would require hundreds of GPU-hours. QLoRA (Quantized Low-Rank Adaptation) freezes the base model weights at 4-bit precision and trains only a small set of adapter matrices (LoRA). The adapters are merged back into the base weights after training. This makes fine-tuning feasible on a single Kaggle T4 GPU (free).

Unsloth is a library that makes Llama QLoRA training roughly 2x faster than standard `transformers` + `peft` training, through hand-optimized kernels for attention and gradient operations.

Key hyperparameters:
- LoRA rank: 16, alpha: 32
- Batch size: 1 with gradient accumulation 16 (effective batch 16)
- Learning rate: 2e-4 with cosine schedule
- Max sequence length: 2048

### HuggingFace Hub checkpointing

The Kaggle notebook streams checkpoints to `PrajwalAmte/lumen-medical-8b` (private) every 50 training steps using `hub_strategy="checkpoint"`. This means a Kaggle session timeout does not lose all progress — training can resume from the last checkpoint uploaded to the Hub.

### Data collection scripts

```bash
cd training

# PubMed abstracts — no key needed, uses Entrez E-utilities
python collect_all.py --pubmed

# Drug descriptions from RxNorm catalog — no key needed
python collect_all.py --drugs

# Synthetic SFT pairs via Groq free tier (~120/day, 500K token/day limit)
python collect_all.py --synthetic --count 120 --groq-key gsk_YOUR_KEY

# Deduplicate and merge all sources into dapt_corpus.jsonl
python collect_all.py --deduplicate
```

### DailyQuotaError and resumption

The Groq free tier has a 500K token/day limit. The synthetic collector tracks this and raises `DailyQuotaError` when the limit is reached. The orchestrator catches this, saves progress, and prints a resume command so collection continues from where it left off the next day rather than starting over.

**Lesson**: Fine-tuning is not a silver bullet. It improves explanation quality and cultural relevance, but it does not fix extraction errors — that is the validator's job. A fine-tuned model that receives bad input will produce wrong explanations confidently. The extraction → validation → explanation separation must be maintained even if you swap in a fine-tuned model for the explanation step.


---

## 25. Extraction Accuracy — Reading Real Report Rows

### Simple explanation

The parser turns lines of text into `(test, value, unit, range)`. The first version assumed every row looks like `Hemoglobin: 13.5 g/dL`. Real Indian lab reports print the same row in dozens of shapes, and an audit with ten common shapes found that **nine** were dropped or misread.

```
Hemoglobin (Hb)        13.5   g/dL    13.0 - 17.0      ← abbreviation in brackets
TSH (Ultrasensitive) CLIA  5.8  uIU/mL  0.27 - 4.2     ← method column
Haemoglobin            10.8  L  g/dL   12.0 - 15.5     ← lab's own flag
Total WBC Count        7.5   x10^3/uL  4.0 - 11.0      ← scientific notation
CRP                    < 5   mg/L     0 - 6            ← qualifier
Platelet Count         2,50,000 /cumm                  ← Indian digit grouping
HDL Cholesterol 45 mg/dL   Total Cholesterol 190 mg/dL ← two tests, one line
```

### How a line is read now

1. **Classify the line** (`parser/lines.py`) — result row, formula, range note, prescription line. Scientific notation is masked first so `7.5 x 10^3` is not mistaken for multiplication.
2. **Find test names** (`parser/aliases.py`) — every alias, synonym and common local spelling is matched; overlaps are resolved longest-first.
3. **Read what follows each name** (`parser/reader.py`), up to the next name on the line: skip brackets, up to three method words and H/L flags; then read `qualifier → number → multiplier → unit → flag → printed range`.
4. **Score candidates** (`parser/scoring.py`) — when a test appears more than once, prefer the reading with the catalog unit, a printed range, a plausible value (after unit conversion) and a normal result line.

### Guarding short aliases

Aliases of one to three letters (`K`, `Na`, `mg`, `Hb`) are everywhere in ordinary text. They only count at the start of a row or when followed by a delimiter, and they may not have words between them and the value. Without that, `Tab Metformin 500 mg 2 tabs` becomes *magnesium = 2*.

### Designing for OCR mistakes

OCR confuses specific characters predictably: `1↔l↔I`, `0↔O`, a lost ascender turns `d` into `a`. Two targeted repairs handle most of it:

- name patterns accept `[1lI]` / `[0O]` next to letters (`HbAlc` → HbA1c);
- an unknown unit is corrected only if **exactly one** known unit is one substituted character away (`g/aL` → `g/dL`). `mg/l` is itself valid and is never "corrected" to `mg/dL` — a repair that can change meaning must be unambiguous.

### Patient context matters

Reference ranges differ by sex (haemoglobin: men 13–17, women 12–15.5 g/dL). The original fallback always used the male range, so a healthy woman with Hb 12.5 was flagged. The parser now reads `Age/Sex: 45 Y / F` from the header and uses the sex-specific typical range when the lab didn't print one.

**Lesson**: Build a corpus of real row shapes *before* writing the parser, and keep it as a test file (`tests/test_extraction_accuracy.py`). Every bug report becomes one more line in that corpus.

---

## 26. Reconciliation — The Extraction Is the Source of Truth

### Simple explanation

The LLM is good at explaining and bad at copying numbers. The reconciler runs after the LLM and rebuilds the patient-facing result from what was actually read off the document. The LLM only gets to supply words.

### What the reconciler decides

| Field | Comes from |
|---|---|
| Which tests exist | Extraction only — LLM entries with no matching test are dropped and logged |
| Value, unit, range | Extraction, formatted in code |
| Normal vs abnormal, high vs low | `compute_status` in code; the lab's printed H/L flag wins |
| Severity | Distance outside the range, in code; never "critical" (that needs lab panic values) |
| Explanation, causes, questions | LLM, *if* it matched the test and agreed on normal/abnormal; catalog text otherwise |
| Medicines | Only those extracted; LLM text attached when the names match |
| Confidence score | Extraction confidence, not the LLM's self-report |

### Matching LLM entries back to tests

The prompt asks the LLM to echo each test's `test_id`. Matching tries that first, then the display name and aliases, then a loose containment match (`Serum Creatinine` ↔ `creatinine`). An LLM entry that matched but filed a low value under "normal" has its prose discarded — the text describes the wrong situation.

### Telling the patient what to double-check

The reconciler also writes plain-language `extraction_warnings`: a value that failed validation ("we found Hemoglobin: 135 on page 2, but it isn't a realistic reading"), typical ranges used because the lab's range wasn't readable, a document read from an image, or AI explanations being unavailable.

### When the LLM is down

The fallback used to compute its own abnormal list with slightly different rules, so the summary could say "6 values are outside the range" while 9 were listed. Now the fallback is just an empty skeleton with a `_fallback` flag; the reconciler fills every test from the catalog and writes the summary from the reconciled values. **One code path decides what is abnormal.**

**Lesson**: "Generate, then verify against ground truth" beats "instruct the model to be careful". Treat model output as a proposal, and put the verification in code you can unit-test.

---

## 27. Reliability Patterns

| Problem | Pattern used | Where |
|---|---|---|
| Same job delivered twice | Atomic claim via conditional `UPDATE … WHERE status='queued'` | `JobStore.claim` |
| Job hangs forever | `asyncio.wait_for(…, JOB_TIMEOUT_SEC)` | `workers/processor.py` |
| Job crashes the worker on every retry | `attempts` counter + `MAX_JOB_ATTEMPTS` (poison-job cap) | `JobStore.requeue_stuck` |
| Worker replica dies mid-job | Watchdog on every poll cycle, not just startup | `recover_stuck_jobs` |
| Completed job without a result | Result row and "completed" status in one transaction | `JobStore.complete` |
| Redis down | DB poll keeps jobs moving; rate limiter fails open; cache misses fall back to Postgres | `processor`, `rate_limiter`, `cache` |
| Tight retry loop on errors | Back off after a failed `BRPOP` | `queue.pop_job` |
| Background tasks garbage-collected | Keep strong references in a set; discard on completion | `processor._running` |
| Dependency not ready at startup | Startup step wrapped in try/except; periodic loop retries | `run_worker_async` |
| Unclear failures for patients | `UserFacingError` + one module of patient-facing messages | `core/errors.py` |

### Errors the patient can act on

A failed job used to show `Processing failed` — or worse, `KeyError: 'value'`. Now there are two kinds of failure:

- `UserFacingError` — something the patient can fix (locked PDF, damaged file, unreadable photo, too many pages, no text found). Its message is shown as-is.
- Anything else — logged with the full stack trace, shown to the patient as a generic "please try again".

All messages live in `core/errors.py`, so wording is consistent and reviewable in one place.

### Make the "safety net" safe to tighten

The DB-poll grace period could only drop from 60 s to 15 s after claiming became atomic, and the watchdog could only run on every cycle after jobs got a hard timeout. Reliability features often depend on each other — add the guard first, then tighten the timing.

**Lesson**: For each external dependency, write down what happens when it is slow, down, or returns twice — then test by actually stopping it. The end-to-end run with Redis stopped and the LLM pointed at a dead address found three bugs no unit test had.

---

## 28. Clean Architecture Refactor — Design Patterns in Practice

### Splitting a god module

`workers/processor.py` had grown to 500 lines doing four jobs: the worker loop, database state changes, the analysis stages, and building the LLM payload. It became:

```
workers/processor.py     worker loop, timeout, recovery         (how jobs run)
services/job_store.py    every Job state transition             (Repository)
services/pipeline.py     extract → … → reconcile, no DB at all  (what analysis does)
```

`pipeline.analyse_document(path, on_stage=…)` reports progress through a callback (a simple **Observer**). The pipeline doesn't know progress is written to Postgres; a test can pass a lambda that records stages instead.

The 800-line `parser.py` became a package with one module per concern (`lines`, `aliases`, `reader`, `scoring`, `medicines`, `patient`), while `from app.services.parser import parse_pages` still works.

### Patterns used and why

| Pattern | Where | What it bought |
|---|---|---|
| **Repository** | `JobStore` | One place for state transitions; atomic claim and transactions are not scattered across the worker |
| **Template Method** | `LLMProvider.generate` → `_complete` | Groq and OpenAI were near-duplicate files; each provider now implements only its transport |
| **Factory + singleton** | `get_provider()` with `lru_cache` | Provider chosen by config, created once, resettable in tests |
| **Observer / callback** | `on_stage` | Pipeline decoupled from persistence |
| **Dependency injection** | FastAPI `Depends(get_job)` | The 404/410 job lookup written once, shared by status and result |
| **Single source of truth** | `units.py`, `core/errors.py`, `catalog.py` | Unit normalisation had three copies with subtle differences; now one |
| **Custom hooks** (React) | `useJobStatus`, `useResult` | Polling/retry logic out of page components; pages only render |
| **Data-driven UI** | `TABS` array, `InfoList`, urgency style map | 13 copies of the same bullet-list markup became one component |

### Smaller practices that added up

- **No side effects at import.** Importing `app.main` used to run database migrations. Now they run in the FastAPI `lifespan`.
- **Structured data over string parsing.** The reconciler used to regex `"Unit converted: 5.5 mmol/L → …"` out of a note. Now `ExtractedValue` has `original_value` / `original_unit` fields.
- **Explicit types over marker keys.** A `_from_abnormal_list` key injected into dicts became a small frozen dataclass.
- **Validate config in the model.** Module-level `if …: raise` checks became a pydantic `model_validator`, including a new rule that `JOB_TIMEOUT_SEC` must be shorter than the stuck-job timeout.
- **Delete dead code.** Legacy wrappers kept "for backward compatibility" had no callers except tests. Unused settings, an empty barrel file, a no-op schema validator: all gone. The codebase ended ~1,470 lines smaller with more features.
- **Every package has `__init__.py`** — implicit namespace packages work, but they make tooling and imports less predictable.

**Lesson**: Refactor toward boundaries you can test in isolation. The best sign the split was right: the worker tests now patch three functions in `pipeline` instead of six in the worker, and the pipeline can be exercised without a database.

---

## 29. Testing Lessons

- **A test suite that can't run protects nothing.** `test_api.py` couldn't even be collected (SQLite rejected Postgres pool arguments), and nobody noticed because the other files passed. Run the *whole* suite and read the summary line, not just "no red".
- **Reproduce before fixing.** Each accuracy fix started as a failing line in a scratch script (9/10 failing), then became a parametrised test. The fix is done when the line passes and stays in the suite.
- **Realistic fixtures beat synthetic ones.** One full report page — header, address, footer, notes, a formula line — found false positives that single-line tests never would. The full-page test asserts the *exact* set of extracted tests: no misses *and* no extras.
- **Test the negative space.** For every pattern that should match, add a look-alike that must not (`22K cells` is not potassium; `500 mg` is not magnesium; a date is not a value).
- **Mock at boundaries, not internals.** Tests that patched private helpers broke on every refactor. Tests that patch I/O (`download_file`, `extract_pages`, the LLM call) survived the whole restructure.
- **End-to-end catches what units can't.** A local harness (SQLite, local storage, Redis stopped, LLM unreachable, real Tesseract on a generated EXIF-rotated photo) found the CORS crash, the startup-order crash and the `H /cumm` unit bug.
- **Generate test documents in code.** The digital PDF (matplotlib text layer) and the rotated photo (Pillow + EXIF orientation tag) were generated by a script, so they are reproducible. Getting the EXIF tag itself wrong (8 vs 6) was a reminder to verify the fixture before trusting a failure.

---

## 30. Takeaways Checklist

A quick list to re-read before the next project.

**Accuracy**
- [ ] Collect real input samples (photos, not just clean PDFs) before designing the parser
- [ ] Convert units before any check that compares numbers; convert ranges with values
- [ ] Prefer the source's own reference/flag (the lab's range, the lab's H/L) over generic defaults
- [ ] Resolve overlapping matches explicitly (longest wins)
- [ ] Make OCR repairs only when unambiguous

**LLMs**
- [ ] The model proposes, code verifies — reconcile output against ground truth
- [ ] Ask the model to echo IDs so its output can be matched back
- [ ] Have one deterministic code path decide facts, including in fallback mode

**Reliability**
- [ ] Claim work atomically; never check-then-act across consumers
- [ ] Every job has a timeout and a retry cap
- [ ] Decide and test behaviour when each dependency is down
- [ ] Size rate limits against your own client's traffic
- [ ] Patient-facing errors are actionable and never leak internals

**Code health**
- [ ] No side effects at import time
- [ ] One source of truth per concept (units, messages, catalog)
- [ ] Pass structured data, not strings to be parsed later
- [ ] Delete dead code instead of keeping "compat" wrappers
- [ ] Squash migrations only before the first deploy

**Agent integrations (MCP)**
- [ ] Reuse the core pipeline; keep the adapter thin and free of web-only dependencies
- [ ] Return structured data plus explicit guidance for how the agent should present it
- [ ] Keep stdout clean on stdio servers; log to stderr
- [ ] Mark tools read-only when they are; default to local-only processing
- [ ] Verify with a real client and the host's health check, not just in-process tests

**Security & privacy**
- [ ] `Cache-Control: private, no-store` on personal data
- [ ] Constant-time comparison for secrets
- [ ] Don't promise what the product can't guarantee ("doctor-approved")


---

## 31. MCP Server — Lumen as a Tool for AI Agents

### Simple explanation

MCP (Model Context Protocol) lets an AI agent — Claude Code, Claude Desktop, Cursor — call tools provided by a separate program. Lumen now ships one: `python -m lumen_mcp` starts a server the agent talks to over stdin/stdout. When a user says "explain my blood report", the agent calls Lumen to read the report, gets back validated values, and writes the explanation itself.

### Why an MCP server instead of deploying the web app first

| | Web app | MCP server |
|---|---|---|
| Needs a database, queue, storage | Yes | No — stateless, reads a file and returns |
| Needs hosting | Yes | No — runs on the user's machine |
| Medical reports leave the user's machine | Yes, to your server | No (only the agent's own model provider sees results) |
| LLM cost | Yours | None — the agent's model does the writing |

So the MCP server could ship *before* deployment, and it's the safer way to share a tool that handles health data.

### Design

```
agent ──stdio──► lumen_mcp/server.py
                   analyze_report_file / analyze_report_text
                     └─ ocr.extract_pages → facts.extract_facts → reconcile({}, payload)
                   lookup_test, list_supported_tests   (catalog)
                   explain_report                      (prompt template)
```

- **Reuse, don't fork.** The deterministic part of the pipeline (parse → normalize → validate → payload) moved into `app/services/facts.py`. The web pipeline and the MCP server both call `extract_facts`, so an accuracy fix lands in both. The MCP server never imports the LLM, RAG or database code.
- **The agent writes, Lumen decides.** The reconciler runs with an empty explanation, so every value, range, high/low status and warning comes from code. A `guidance` field in every result tells the agent the rules: copy values exactly, never diagnose, surface every warning, call catalog ranges "typical".
- **Return structured data.** Tools return dicts, so the SDK publishes an output schema and the agent gets JSON rather than prose to re-parse. Empty fields are dropped so the model only sees what's known.
- **Mark tools honestly.** All four tools carry `readOnlyHint=True` and `openWorldHint=False`, so hosts can auto-approve them safely.
- **Errors the user can act on.** `UserFacingError` (damaged PDF, unreadable photo) becomes an MCP `ToolError` with the same plain-language message the web app shows. Bad paths, wrong file types and oversized files are refused with a clear reason.

### stdio servers: stdout is the protocol

With the stdio transport, every byte on stdout must be an MCP message. One stray `print` (an OCR library, a debug line) corrupts the session. Two rules keep it clean:

- logging goes to stderr (`logging.basicConfig(stream=sys.stderr)`), and the app's JSON-to-stdout logger is never set up;
- blocking pipeline calls run in a worker thread inside `contextlib.redirect_stdout(sys.stderr)`. This is safe because the SDK captured the real stdout when the transport started.

### Privacy defaults

- No LLM call and no API keys.
- The cloud vision tier (which would upload report images) is **off** unless `LUMEN_MCP_ALLOW_VISION=true` — enforced on the settings object itself (Bug 27).
- Settings that the web app requires (S3 bucket, database URL) are given harmless local defaults before the app is imported, so the server starts with zero configuration.

### Testing an MCP server

- **In process:** `await mcp.call_tool(name, args)` returns `(content, structured)`, which makes tool tests as fast as unit tests (20 tests in `tests/test_mcp_server.py`).
- **Over a real connection:** a small script using `mcp.client.stdio` spawned the server exactly as a host would (separate process, minimal environment) and exercised every tool and the prompt. That run is what found Bug 24 — the in-process tests used pasted text, which never touches OCR layout.
- **Know your test environment.** One failure under the minimal environment turned out to be the sandbox blocking Tesseract from reading `/tmp` when `TMPDIR` was unset — an artifact of the test setup, not a product bug. Reproduce the failing call outside the app (here: the exact `tesseract` command) before changing code.

### Registering it

```bash
claude mcp add lumen -e PYTHONPATH=/abs/path/backend -- /abs/path/backend/.venv/bin/python -m lumen_mcp
claude mcp list        # must show ✓ Connected
```

**Lesson**: A protocol adapter should be thin. Almost all of the value came from code that already existed; the work was isolating it from web-only dependencies, choosing safe defaults, and keeping stdout clean. Building the adapter also exercised the core pipeline in a new way and exposed a real OCR bug (Bug 24) that the web tests had missed.

---

*End of Learnings.md*
